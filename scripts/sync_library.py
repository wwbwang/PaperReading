#!/usr/bin/env python3
"""Cache public metadata and export inspectable, source-attributed venue/year datasets."""

import argparse
import concurrent.futures
import fcntl
import hashlib
import html
import json
import re
import sys
import time
import threading
import tempfile
import unicodedata
from datetime import datetime, timezone
from collections import Counter, defaultdict
from difflib import SequenceMatcher
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import quote, urlencode, urljoin
from urllib.request import ProxyHandler, Request, build_opener
from xml.etree import ElementTree

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.abstract_backfill import OPENALEX_JOURNAL_ABSTRACT, apply_abstracts, openalex_abstract, openalex_doi_url, title_key
from scripts.abstract_preprints import apply_author_preprints, public_roster, roster_signature
from scripts.external_abstracts import apply_external_abstracts, apply_publication_notices, sciencedirect_abstract_url
from scripts.metadata_http import can_retry_dns_with_proxy
from scripts.archive_ratings import apply_archive_ratings
from scripts.track_sources import ARCHIVES
from scripts.paper_links import openreview_id, publication_exclusions, valid_forum, verified_links
from scripts.paper_venues import ISSNS, VENUES, YEARS, not_held
from scripts.paper_keywords import apply_manuscript_keywords, keyword_search_text, public_author_names
from scripts.raw_sources import crossref_deposits, preserve_previous_source, source_bytes
from scripts.review_coverage import build_report
from scripts.sync_iclr import numeric

DATA = ROOT / "library"
CVF_MIRROR_EDITIONS = {("cvpr", 2025), ("iccv", 2025), ("wacv", 2025)}
CVF_FINDINGS = {
    ("cvpr", 2026): ("/CVPR2026_findings?day=all", "/content/CVPR2026F/html/", "Findings"),
    ("iccv", 2025): ("/ICCV2025_workshops/Findings", "/content/ICCV2025W/Findings/html/", "Findings Workshop"),
}
MIRROR_INDEX_URL = "https://api.github.com/repos/papercopilot/paperlists/git/trees/main?recursive=1"
_crossref_lock = threading.Lock()
_crossref_next = 0


def now():
    return datetime.now(timezone.utc).isoformat()


def write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, prefix=path.name + ".", suffix=".tmp", delete=False) as stream:
        temporary = Path(stream.name)
        try:
            stream.write(json.dumps(data, ensure_ascii=False, indent=2) + "\n")
            stream.close()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def clean(text):
    return html.unescape(re.sub(r"<[^>]*>", "", str(text or ""))).strip()


MATHML_TITLE = re.compile(r"<(?:mml:)?math\b[^>]*>.*?</(?:mml:)?math\s*>", re.I | re.S)
MATH_SCRIPTS = {
    "msub": ("₍", "₎", str.maketrans("0123456789+-−=()pn", "₀₁₂₃₄₅₆₇₈₉₊₋₋₌₍₎ₚₙ")),
    "msup": ("⁽", "⁾", str.maketrans("0123456789+-−=()pn", "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁻⁼⁽⁾ᵖⁿ")),
}
TITLE_MARKUP = re.compile(
    r"</?(?:[\w-]+:)?(?:title|b|i|em|strong|sub|sup|span|italic|bold|sc|p|br)\b[^>]*>", re.I
)
IEEE_TITLE_MARKUP = re.compile(r"<(b|i|u|sub|sup)>([^<>]+)</\1>", re.I)
IEEE_EMPHASIZED_LETTER = re.compile(r"(?<=[a-z])\n[ \t]+<(b|u)>([a-z])</\1>")
IEEE_SCRIPT = re.compile(r"\s*<(su[bp])>([^<>]+)</\1>(\s*)", re.I)
IEEE_SCRIPT_SUFFIX = re.compile(r"[-+,:;.)]|[A-Z0-9]{2}|[A-Z]\s*(?::|<su[bp]>)")
IEEE_MODEL_SUFFIX = re.compile(r"[A-Za-z][A-Za-z0-9-]*\s*:")


def mathml_title(title):
    """Flatten publisher title markup into searchable text with readable scripts."""
    if not MATHML_TITLE.search(title):
        return title

    def render(element):
        tag = element.tag.rsplit("}", 1)[-1]
        if tag in MATH_SCRIPTS and len(element) == 2:
            left, right, mapping = MATH_SCRIPTS[tag]
            script = render(element[1])
            raised = script.translate(mapping) if all(ord(c) in mapping or c == "," for c in script) else left + script + right
            return render(element[0]) + raised
        return (element.text or "").strip() + "".join(render(child) + (child.tail or "").strip() for child in element)

    def replace(match):
        fragment = match[0].replace("<</", "&lt;</")
        try:
            return render(ElementTree.fromstring(fragment))
        except ElementTree.ParseError:
            return clean(fragment)

    text = " ".join(MATHML_TITLE.sub(replace, title).split())
    return re.sub(r" (?=[₀-₉₍ₚₙ⁰-⁹¹²³⁽ᵖⁿ:\-])|(?<=-) ", "", text)


def normalize_mathml_title(paper):
    title = mathml_title(paper["title"])
    if title == paper["title"]:
        return False
    paper["title"] = title
    plain = unicodedata.normalize("NFKC", title)
    if plain != title and plain not in paper.get("title_aliases", []):
        paper.setdefault("title_aliases", []).append(plain)
    return True


class Cache:
    def __init__(self, directory, refresh=False, *, keep_versions=False, opener=None):
        self.directory = directory
        self.refresh = refresh
        self.keep_versions = keep_versions
        self.opener = opener
        directory.mkdir(parents=True, exist_ok=True)
        self.sources = []
        self.attempted_sources = []

    def get(self, url):
        self.attempted_sources.append(url)
        key = hashlib.sha256(url.encode()).hexdigest()
        path = self.directory / key
        meta = path.with_suffix(".json")
        if not self.refresh and path.exists() and meta.exists():
            content = path.read_bytes()
            record = json.loads(meta.read_text())
            if hashlib.sha256(content).hexdigest() != record["sha256"]:
                raise ValueError("Raw cache checksum mismatch")
        else:
            opener = self.opener or build_opener(ProxyHandler({}))
            using_proxy = self.opener is not None
            for attempt in range(3):
                try:
                    if url.startswith("https://api.crossref.org/"):
                        global _crossref_next
                        with _crossref_lock:
                            time.sleep(max(0, _crossref_next - time.monotonic()))
                            _crossref_next = time.monotonic() + 1.5
                    with opener.open(Request(url, headers={"User-Agent": "PaperReading/1.0 (public research metadata)"}), timeout=40) as response:
                        content = response.read()
                    break
                except Exception as error:
                    if isinstance(error, HTTPError) and error.code in (400, 401, 403, 404):
                        raise
                    if attempt == 2:
                        raise
                    if not using_proxy and can_retry_dns_with_proxy(error, url):
                        opener = build_opener()
                        using_proxy = True
                        continue
                    delay = error.headers.get("Retry-After", "") if isinstance(error, HTTPError) else ""
                    time.sleep(min(45, int(delay) if delay.isdigit() else 10 * (attempt + 1) if isinstance(error, HTTPError) and error.code == 429 else 2 ** attempt))
            record = {"url": url, "retrieved_at": now(), "sha256": hashlib.sha256(content).hexdigest(), "bytes": len(content)}
            with (path.parent / ".cache-write.lock").open("ab") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                if self.keep_versions or url.startswith("https://api.crossref.org/"):
                    preserve_previous_source(path, record["sha256"])
                with tempfile.NamedTemporaryFile(dir=path.parent, prefix=path.name + ".", suffix=".tmp", delete=False) as stream:
                    temporary = Path(stream.name)
                    try:
                        stream.write(content)
                        stream.close()
                        temporary.replace(path)
                    finally:
                        temporary.unlink(missing_ok=True)
                write_json(meta, record)
        self.sources.append(record)
        return content

    def json(self, url):
        return json.loads(self.get(url))

    def has(self, url):
        path = self.directory / hashlib.sha256(url.encode()).hexdigest()
        return path.is_file() and path.with_suffix(".json").is_file()


def strip_title_markup(title):
    # Strip publication markup, preserving literal model tokens such as <SEG>.
    return html.unescape(TITLE_MARKUP.sub("", str(title or ""))).strip()


def crossref_styled_title(title, *, acm=False):
    """Read inline scripts and emphasis before flattening publisher indentation."""
    if acm:
        title = re.sub(r"(?<=\d)\s*<sup>(st|nd|rd|th)</sup>", r"\1", title, flags=re.I)
        title = re.sub(r"(?<=[A-Z])\s+<i>([A-Z])</i>(?=\s*<sup>\d+</sup>)", r"\1", title)
    title = re.sub(r"(</(?:b|u)>)\n[ \t]+(?=[a-z]{2})", r"\1", title)
    title = IEEE_EMPHASIZED_LETTER.sub(r"\2", title)
    title = re.sub(r"(?<=[A-Z])\n[ \t]+<i>([a-z])</i>\n[ \t]+(?=[A-Z]{1,3}\b)", r"\1", title)

    def script(match):
        tag, value, whitespace = match[1].lower(), html.unescape(match[2]).strip(), match[3]
        if value in {"°", "*"}:
            return value + whitespace
        left, right, mapping = MATH_SCRIPTS["m" + tag]
        rendered = value.translate(mapping) if all(ord(char) in mapping for char in value) else left + value + right
        tail = title[match.end():]
        prefix = strip_title_markup(IEEE_SCRIPT.sub(r"\2", title[:match.start()]))
        if (IEEE_SCRIPT_SUFFIX.match(tail) or (acm and re.match(r"[A-Z][)\s]", tail))
                or (re.fullmatch(r"[A-Za-z0-9-]+", prefix) and IEEE_MODEL_SUFFIX.match(tail))):
            return rendered
        return rendered + whitespace

    text = " ".join(strip_title_markup(re.sub(r"</?u>", "", IEEE_SCRIPT.sub(script, title), flags=re.I)).split())
    return re.sub(r" (?=[:;,.)])| (?=-\S)|(?<=-) (?=\w)", "", text)


def set_crossref_styled_title(paper, raw_title):
    title = crossref_styled_title(raw_title, acm=paper["doi"].startswith("10.1145/"))
    if not title or title == paper["title"] or title_key(title) != title_key(paper["title"]):
        return False
    legacy = paper["title"]
    aliases = [*paper.get("title_aliases", ()), legacy, " ".join(legacy.split()), unicodedata.normalize("NFKC", title)]
    paper.update(title=title, title_aliases=list(dict.fromkeys(alias for alias in aliases if alias != title)))
    return True


def base(venue, year, identity, title, url):
    title = strip_title_markup(title)
    paper = {"id": identity, "title": title, "abstract": "", "authors": [], "keywords": "",
             "paper_url": url, "pdf_url": "", "status": "Published", "ratings": [], "rating_mean": None,
             "reviews": [], "venue": venue, "year": year}
    normalize_mathml_title(paper)
    return paper


def repair_mirror_links(venue, year, papers):
    """Apply verified publication metadata without changing saved paper IDs."""
    verified = verified_links(venue, year)
    changed = 0
    for paper in papers:
        pdf = paper.get("pdf_url", "")
        forum = openreview_id(pdf)
        updated = {"pdf_url": ""} if forum and not valid_forum(forum) else {}
        source = verified.get(str(paper["id"]))
        doi = source.get("doi") if source else None
        if (source and source.get("schedule_url") and (not doi or paper.get("doi") in (None, "", doi))
                and paper.get("paper_url") in (source["schedule_url"], source["publisher_url"],
                                               f'https://openreview.net/forum?id={source.get("forum_id", "")}')):
            landing = f'https://openreview.net/forum?id={source["forum_id"]}' if "forum_id" in source else source["publisher_url"]
            updated["paper_url"] = landing
            if not doi or source["pdf_url"]:
                updated["pdf_url"] = source["pdf_url"]
            if doi:
                updated["doi"] = doi
                if source["schedule_url"] != landing:
                    updated["program_url"] = source["schedule_url"]
            updated.update((k, source[k]) for k in ("title", "status", "program_type") if k in source)
            authors = public_author_names(source.get("authors"))
            if authors or source.get("authors") == []:
                updated["authors"] = authors
        verified_doi = doi and doi == updated.get("doi", paper.get("doi"))
        if verified_doi:
            published_title = source.get("published_title")
            if published_title and published_title != updated.get("title", paper.get("title")):
                updated["title_aliases"] = list(dict.fromkeys([*paper.get("title_aliases", ()), published_title]))
            if abstract := source.get("published_abstract"):
                updated.update(abstract=abstract, abstract_source="出版方正式摘要", abstract_url=source["publisher_url"])
            publisher_pdf = source.get("pdf_url") or ""
            if not updated.get("pdf_url", pdf) and re.fullmatch(
                    r"https://www\.sciencedirect\.com/science/article/pii/S00313203\d{7}[0-9X]/pdf", publisher_pdf):
                updated["pdf_url"] = publisher_pdf
        arxiv = (source or {}).get("arxiv_url") or ""
        if re.fullmatch(r"https://arxiv\.org/abs/\d{4}\.\d{4,5}v[1-9]\d*", arxiv):
            roster = source.get("arxiv_author_roster_hash")
            verified_arxiv = verified_doi
            if roster:
                manuscript_title = keyword_search_text(source.get("arxiv_title"))
                titles = (updated.get("title", paper["title"]), *updated.get("title_aliases", paper.get("title_aliases", ())))
                verified_arxiv = ((not doi or verified_doi)
                                  and bool(manuscript_title) and manuscript_title in map(keyword_search_text, titles)
                                  and roster == roster_signature(updated.get("authors", paper.get("authors"))))
            if verified_arxiv:
                updated["arxiv_url"] = arxiv
            elif roster and paper.get("arxiv_url") == arxiv:
                updated["arxiv_url"] = ""
        if any(paper.get(key) != value for key, value in updated.items()):
            paper.update(updated)
            changed += 1
    return changed


def program_display_title(title):
    # Some proceedings and programs expose a LaTeX line break after a colon.
    return re.sub(r"(\$\$.*?\$\$|\$[^$]+\$|\\\(.*?\\\)|\\\[.*?\\\])|(?<=:)\\{2}[ \t]+",
                  lambda match: match[1] or " ", title)


def apply_program_titles(directory, papers):
    path = directory / "program-titles.jsonl"
    if not path.is_file():
        return 0
    corrections = {row["id"]: row for row in map(json.loads, path.read_text().splitlines())}
    changes = 0
    for paper in papers:
        record = corrections.get(paper["id"])
        if not record or record["program_url"] not in (paper.get("paper_url"), paper.get("program_url")):
            continue
        cvf_wacv = ((paper.get("venue"), paper.get("year"), paper.get("source"))
                    == ("wacv", 2027, "CVF 官方公开论文集"))
        title = paper["title"] if cvf_wacv else program_display_title(record["title"])
        aliases = list(dict.fromkeys(t for t in [*record["aliases"], *paper.get("title_aliases", ()),
                                               paper["title"], record["title"]] if t != title))
        updated = {"title": title, "title_aliases": aliases}
        if record.get("pdf_url") and not (cvf_wacv and paper.get("pdf_url")):
            forum = openreview_id(paper.get("pdf_url"))
            if (forum == paper["id"] and valid_forum(forum)
                    and not openreview_id(paper.get("paper_url")) and not openreview_id(record["pdf_url"])):
                updated["review_forum_id"] = forum
            updated["pdf_url"] = record["pdf_url"]
        if any(paper.get(key) != value for key, value in updated.items()):
            paper.update(updated)
            changes += 1
    return changes


def apply_program_authors(directory, papers):
    path = directory / "program-authors.jsonl"
    if not path.is_file():
        return 0
    records = {row["id"]: row for row in map(json.loads, path.read_text().splitlines())}
    changes = 0
    for paper in papers:
        record = records.get(paper["id"])
        if (record and (record["program_url"] in (paper.get("paper_url"), paper.get("program_url"))
                        or (record.get("doi") and record["doi"] == paper.get("doi")))
                and title_key(record["title"]) in map(title_key, (paper["title"], *paper.get("title_aliases", ())))
                and paper.get("authors") == record["previous_authors"]):
            authors = public_author_names(record["authors"])
            if authors and authors != paper["authors"]:
                paper["authors"] = authors
                changes += 1
    return changes


def mirror(cache, venue, year, tree):
    slug = "nips" if venue == "neurips" else venue
    path = f"{slug}/{slug}{year}.json"
    if path not in tree["paths"]:
        return []
    url = f'https://raw.githubusercontent.com/papercopilot/paperlists/{tree["sha"]}/{path}'
    content = cache.get(url)
    if content.startswith(b"version https://git-lfs"):
        pointer = re.search(rb"oid sha256:([a-f0-9]{64})", content)
        if not pointer:
            raise ValueError("Invalid mirror Git LFS pointer")
        sha = pointer[1].decode()
        content = cache.get(f'https://media.githubusercontent.com/media/papercopilot/paperlists/{tree["sha"]}/{path}')
        if hashlib.sha256(content).hexdigest() != sha:
            raise ValueError("Mirror Git LFS checksum mismatch")
    records = json.loads(content)
    if not isinstance(records, list) or any(not isinstance(raw, dict) for raw in records):
        raise ValueError("Invalid mirror paper list")
    rows = []
    for raw in records:
        if raw.get("track", "main") not in {"main", "Main"}:
            continue
        if venue == "siggraph" and raw.get("status") != "Technical Paper":
            continue
        forum = raw.get("openreview_forum") or raw.get("id", "")
        explicit = openreview_id(raw.get("openreview"))
        forum_id = explicit if valid_forum(explicit) else str(forum) if valid_forum(forum) and venue in {"iclr", "icml", "neurips"} else ""
        review_url = f"https://openreview.net/forum?id={forum_id}" if forum_id else ""
        paper_url = raw.get("oa") or raw.get("site") or review_url
        if venue == "siggraph":
            paper_url = raw.get("url_paper") or paper_url
        if not paper_url:
            continue
        # An OpenReview submission link alone does not establish acceptance.
        # CVF's edition-specific proceedings URLs do establish publication.
        published = paper_url.startswith(f"https://openaccess.thecvf.com/content/{venue.upper()}{year}/html/")
        paper = base(venue, year, re.sub(r"[^A-Za-z0-9_-]", "", str(forum)) or hashlib.sha256(paper_url.encode()).hexdigest()[:24], raw["title"], paper_url)
        paper.update(abstract=raw.get("abstract") or "", authors=public_author_names(raw.get("author")),
                     keywords=raw.get("keywords") or "", pdf_url=raw.get("pdf") or (f"https://openreview.net/pdf?id={forum_id}" if review_url else ""),
                     status=raw.get("status") or ("Published" if published else "Unknown"), source="Paper Copilot 公开镜像（未核实官方全量覆盖）")
        if venue == "siggraph":
            paper.update(status="Accepted", program_type=raw["status"])
        aliases = str(raw.get("reviewers") or "").split(";") if raw.get("reviewers") else []
        ratings = str(raw["rating"] if raw.get("rating") is not None else "").split(";")
        # A mirror's aggregate rating is never a substitute for individual reviews.
        if aliases and len(aliases) == len(ratings):
            for i, alias in enumerate(aliases):
                review = {"reviewer": alias}
                for field in ["rating", "confidence", "soundness", "presentation", "contribution", "informativeness"]:
                    values = str(raw[field] if raw.get(field) is not None else "").split(";")
                    if len(values) == len(aliases):
                        review[field] = numeric(values[i])
                paper["reviews"].append(review)
            paper["ratings"] = [r.get("rating") for r in paper["reviews"]]
        valid = [n for n in paper["ratings"] if n is not None]
        paper["rating_mean"] = sum(valid) / len(valid) if valid else None
        rows.append(paper)
    repair_mirror_links(venue, year, rows)
    return rows


def siggraph_program(cache, year):
    """Read Technical Papers only; invited TOG presentations/posters are separate."""
    url = f"https://s{year}.conference-schedule.org/"
    page = cache.get(url).decode()
    sources = re.findall(rf'source="(/wp-content/linklings_snippets/wp_program_view_all_{year}-[^"]+)"', page)
    if not sources:
        raise ValueError("No public SIGGRAPH daily program found")
    papers = {}
    for source in dict.fromkeys(sources):
        schedule = cache.get(urljoin(url, html.unescape(source))).decode()
        for identity, block in re.findall(r'<tr\b[^>]*ssid="(papers_\d+)"[^>]*>(.*?)</tr>', schedule, re.S):
            title = re.search(r'<a[^>]*data-link-type="[^"]+\.presentation"[^>]*href="([^"]+)"[^>]*>(.*?)</a>', block, re.S)
            if not title or identity in papers:
                continue
            paper = base("siggraph", year, identity, title[2], urljoin(url, html.unescape(title[1])))
            paper.update(status="Accepted", source="SIGGRAPH 官方 Technical Papers 日程",
                         authors=public_author_names([clean(name) for name in re.findall(
                             r'<div class="presenter-name"><a[^>]*>(.*?)</a>', block, re.S)]))
            papers[identity] = paper
    if not papers:
        raise ValueError("No SIGGRAPH Technical Papers parsed")

    def detail(paper):
        try:
            page = cache.get(paper["paper_url"]).decode()
            description = re.search(r'<span class="abstract">(.*?)</span></div>', page, re.S)
            paper["abstract"] = clean(description[1]) if description else ""
            paper["abstract_source"] = "官方日程 Description（可能是短简介，并非出版全文摘要）"
            keywords = re.search(r'<div class="keyword tag-group-list[^"\n]*">(.*?)(?=<div class="[^"\n]*tag-group-list|</div></div></span>)', page, re.S)
            if keywords:
                paper["program_topics"] = [tag for v in re.findall(
                    r'<div class="program-track [^"]+">(.*?)</div>', keywords[1], re.S) if (tag := clean(v))]
            doi = re.search(r'href="https://doi.org/(10\.[^"]+)"', page)
            if doi:
                paper.update(program_url=paper["paper_url"], doi=html.unescape(doi[1]).lower(),
                             paper_url="https://doi.org/" + html.unescape(doi[1]))
        except Exception as error:
            paper["abstract_error"] = type(error).__name__
        return paper

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        rows = []
        for i, paper in enumerate(pool.map(detail, papers.values()), 1):
            rows.append(paper)
            if i % 100 == 0:
                print(f"siggraph {year}: official descriptions {i}/{len(papers)}", flush=True)
    return rows


def migrate_siggraph_program_topics(papers):
    """Move the schedule's classification tags out of legacy author keyword fields."""
    changed = 0
    for paper in papers:
        if (paper.get("source") == "SIGGRAPH 官方 Technical Papers 日程" and paper.get("keywords")
                and not (paper.get("program_topics") or paper.get("keywords_source") or paper.get("keywords_url"))):
            paper["program_topics"] = [tag.strip() for tag in paper["keywords"].split(";") if tag.strip()]
            paper["keywords"] = ""
            changed += 1
    return changed


def siggraph_publication_coverage(year, papers):
    receipt = DATA / "presentations/siggraph-publication-coverage.json"
    if not receipt.is_file() or not (edition := json.loads(receipt.read_text()).get(str(year))):
        return {}
    by_track = defaultdict(list)
    for paper in papers:
        by_track[paper.get("program_type")].append((paper.get("doi") or "").casefold())
    tracks = edition["tracks"]
    fingerprints = {label: (len(dois), hashlib.sha256("\n".join(sorted(dois)).encode()).hexdigest())
                    for label, dois in by_track.items()}
    expected = {label: (track["count"], track["doi_set_sha256"]) for label, track in tracks.items()}
    if fingerprints != expected:
        return {"official_coverage_verified": False,
                "coverage_note": "本地 DOI 名单与已核对的 ACM 出版目录有差异，完整覆盖待核实。"}
    conference = tracks["Conference Papers"]["count"]
    journal = tracks["Journal (ACM TOG)"]["count"]
    return {"official_coverage_verified": True,
            "coverage_note": f"已逐 DOI 核对 ACM 正式出版目录，含 {conference} 篇 Conference Papers 和 {journal} 篇 ACM TOG。"
                             "来源为日程简介的摘要附有标注，官方日程主题单列于论文详情。"}


def cvf_index(cache, venue, year, url):
    text = cache.get(url).decode()
    blocks = re.split(r'<dt class=["\']ptitle["\']>', text)[1:]
    if not blocks:
        raise ValueError("Official proceedings not available at this endpoint")
    rows = []
    for block in blocks:
        link = re.search(r'<a href="([^"]+)">(.*?)</a>', block.partition("</dt>")[0], re.S)
        if not link:
            raise ValueError("Official proceedings contain an unparseable title row")
        page = urljoin(url, link[1])
        paper = base(venue, year, hashlib.sha256(page.encode()).hexdigest()[:24], link[2], page)
        paper["authors"] = [html.unescape(v) for v in re.findall(r'name="query_author" value="([^"]+)"', block)]
        pdf = re.search(r'<a href="([^"]+\.pdf)">pdf</a>', block)
        paper["pdf_url"] = urljoin(url, pdf[1]) if pdf else ""
        paper["source"] = "CVF 官方公开论文集"
        rows.append(paper)
    return rows


def audit_cvf_mirror(cache, venue, year, papers, *, cached_only=False):
    """Compare CVF publication URLs and restore official PDFs without changing mirror IDs."""
    url = f"https://openaccess.thecvf.com/{venue.upper()}{year}?day=all"
    if cached_only and not cache.has(url):
        return 0, {}
    published = cvf_index(cache, venue, year, url)
    official = {row["paper_url"]: row for row in published}
    local = [row["paper_url"] for row in papers if row.get("status") not in {"Mirror only", "Findings"}]
    complete = set(local) == official.keys() and len(local) == len(official) == len(published)
    updated = 0
    for paper in papers:
        source = official.get(paper["paper_url"])
        if not source:
            continue
        fields = {}
        if source["pdf_url"]:
            fields["pdf_url"] = source["pdf_url"]
        authors = [" ".join(name.split()) for name in public_author_names(source["authors"])]
        if authors:
            fields["authors"] = authors
        if any(paper.get(key) != value for key, value in fields.items()):
            paper.update(fields)
            updated += 1
    label = "Paper Copilot 公开镜像"
    if complete:
        label += " · 已核对 CVF 论文集"
    return updated, {"official_coverage_verified": complete, "source_label": label}


def cvf(cache, venue, year):
    if venue == "aim":
        if year != 2025:
            raise ValueError("AIM proceedings host has not been confirmed for this edition")
        url = "https://openaccess.thecvf.com/ICCV2025_workshops/AIM"
    elif venue == "ntire":
        url = f"https://openaccess.thecvf.com/CVPR{year}_workshops/NTIRE"
    else:
        url = f"https://openaccess.thecvf.com/{venue.upper()}{year}?day=all"
    return cvf_abstracts(cache, venue, year, cvf_index(cache, venue, year, url))


def cvf_abstracts(cache, venue, year, rows, *, cached_only=False):
    def abstract(paper):
        if cached_only and not cache.has(paper["paper_url"]):
            return paper
        try:
            page = cache.get(paper["paper_url"]).decode()
            found = re.search(r'<div id="abstract"[^>]*>(.*?)</div>', page, re.S)
            paper["abstract"] = clean(found[1]) if found else ""
        except Exception as error:
            paper["abstract_error"] = type(error).__name__
        return paper

    with concurrent.futures.ThreadPoolExecutor(max_workers=10) as pool:
        result = []
        for i, paper in enumerate(pool.map(abstract, rows), 1):
            result.append(paper)
            if i % 250 == 0:
                print(f"{venue} {year}: abstracts {i}/{len(rows)}", flush=True)
    return result


def merge_cvf_findings(cache, venue, year, papers, previous, *, cached_only=False):
    index, prefix, track = CVF_FINDINGS[venue, year]
    origin = "https://openaccess.thecvf.com"
    findings = cvf_index(cache, venue, year, origin + index)
    repair_mirror_links(venue, year, findings)
    urls = {paper["paper_url"] for paper in findings}
    ids = {paper["id"] for paper in findings}
    if (len(urls) != len(findings) or any(not url.startswith(origin + prefix) for url in urls)
            or any(url not in urls and paper["id"] not in ids for url, paper in previous.items()
                   if paper.get("status") == "Findings")):
        raise ValueError("Unexpected or incomplete CVF Findings index")
    findings = cvf_abstracts(cache, venue, year, findings, cached_only=cached_only)
    positions = {paper["paper_url"]: index for index, paper in enumerate(papers)}
    saved_positions = {paper["id"]: index for index, paper in enumerate(papers)}
    previous_ids = {paper["id"]: paper for paper in previous.values()}
    changed = False
    for paper in findings:
        url = paper["paper_url"]
        position = positions.get(url, saved_positions.get(paper["id"]))
        current = papers[position] if position is not None else None
        prior = previous.get(url) or previous_ids.get(paper["id"], {})
        saved = current or prior
        updated = {**paper, **saved, "status": "Findings", "program_type": track,
                   "source": "CVF 官方 Findings 论文集"}
        for field in ("title", "authors", "paper_url", "pdf_url", "abstract"):
            if paper[field]:
                updated[field] = paper[field]
        if not updated["abstract"] and prior.get("abstract"):
            updated["abstract"] = prior["abstract"]
        if updated["abstract"]:
            updated.pop("abstract_error", None)
        if current is None:
            papers.append(updated)
        elif current != updated:
            papers[position] = updated
        changed |= current != updated
    return changed, len(findings)


def retain_program_ids(rows, supplement, *, program_source=None):
    """Keep reading and presentation IDs when a scheduled paper gains a publication record."""
    def titles(paper):
        return tuple(filter(None, (paper["title"], paper.get("previous_title"))))

    def match_key(title):
        return keyword_search_text(title).replace(" ", "")

    scheduled = defaultdict(list)
    for line in supplement.read_text().splitlines():
        paper = json.loads(line)
        if program_source and (paper.get("source") != program_source or paper.get("doi")):
            continue
        authors = roster_signature(paper["authors"])
        if authors:
            for key in {match_key(title) for title in titles(paper)}:
                scheduled[key, authors].append(paper)
    matches = []
    for paper in rows:
        candidates = scheduled.get((match_key(paper["title"]), roster_signature(paper["authors"])), ())
        if len(candidates) == 1:
            matches.append((paper, candidates[0]))
    claims = Counter(previous["id"] for _, previous in matches)
    for paper, previous in matches:
        if claims[previous["id"]] == 1:
            paper["id"] = previous["id"]
            if previous.get("paper_url"):
                paper["previous_paper_url"] = previous["paper_url"]
            aliases = list(dict.fromkeys(title for title in titles(previous) if title != paper["title"]))
            if aliases:
                paper["title_aliases"] = aliases


def acm_pdf(doi, links):
    if not re.fullmatch(r"10\.1145/\d+(?:\.\d+)*", doi):
        return ""
    # ACM also registers publisher PDFs with an unspecified content type.
    published_pdf = f"https://dl.acm.org/doi/pdf/{doi}"
    return next((link["URL"] for link in links if link.get("content-version") == "vor"
                 and link.get("URL") == published_pdf), "")


def crossref_paper(raw, venue, year):
    doi = raw.get("DOI", "").lower()
    title = (raw.get("title") or [""])[0]
    paper = base(venue, year, hashlib.sha256(doi.encode()).hexdigest()[:24], title, "https://doi.org/" + doi)
    paper.update(doi=doi, abstract=clean(raw.get("abstract")),
                 authors=[" ".join(filter(None, [a.get("given"), a.get("family")])) or a.get("name", "") for a in raw.get("author", [])],
                 source="Crossref 出版机构登记元数据")
    if doi.startswith(("10.1109/", "10.1145/")) and IEEE_TITLE_MARKUP.search(title):
        set_crossref_styled_title(paper, title)
    paper["authors"] = public_author_names(paper["authors"])
    links = raw.get("link", [])
    pdf = next((link["URL"] for link in links if link.get("content-type") == "application/pdf"
                and link.get("URL", "").startswith("https://")), "")
    paper["pdf_url"] = pdf or acm_pdf(doi, links)
    paper["publication_date"] = raw.get("published", raw.get("issued", {})).get("date-parts", [[]])[0]
    if venue == "pr" and not paper["abstract"] and (url := sciencedirect_abstract_url(raw)):
        paper["publisher_abstract_url"] = url
    return paper


def recover_cached_crossref_styled_titles(raw_directory, papers, sources):
    """Repair older exports from the exact Crossref pages they used."""
    by_doi = {paper["doi"]: paper for paper in papers if paper.get("doi", "").startswith(("10.1109/", "10.1145/"))}
    if not by_doi:
        return 0
    count = 0
    for source in sources:
        if not re.fullmatch(r"https://api\.crossref\.org/(?:journals/[^/]+/)?works\?.+", source["url"]):
            continue
        content = source_bytes(raw_directory, source)
        if content is None:
            continue
        for entry in json.loads(content)["message"].get("items", []):
            paper = by_doi.get(entry.get("DOI", "").lower())
            raw_title = (entry.get("title") or [""])[0]
            if paper and IEEE_TITLE_MARKUP.search(raw_title) and paper["title"] == strip_title_markup(raw_title):
                count += set_crossref_styled_title(paper, raw_title)
    return count


def recover_cached_acm_pdfs(cache, papers):
    """Apply PDF metadata from earlier Crossref queries to the current DOI records."""
    pending = {paper["doi"]: paper for paper in papers
               if not paper.get("pdf_url") and paper.get("doi", "").startswith("10.1145/")}
    count = 0
    for path in sorted(cache.directory.glob("*.json")):
        if not pending:
            break
        url = json.loads(path.read_text()).get("url", "")
        if not url.startswith("https://api.crossref.org/works?") or not cache.has(url):
            continue
        for raw in cache.json(url)["message"].get("items", []):
            doi = raw.get("DOI", "").lower()
            if doi in pending and (pdf := acm_pdf(doi, raw.get("link", []))):
                pending.pop(doi)["pdf_url"] = pdf
                count += 1
    return count


def recover_cached_pr_abstract_urls(raw_directory, papers, sources):
    """Replay publisher links for older snapshots from verified Crossref cache pages."""
    pending = {paper["doi"]: paper for paper in papers if paper.get("doi") and not (
        paper.get("publisher_abstract_url") or paper.get("abstract") or paper.get("preprint_abstract"))}
    count = 0
    for source in sources:
        if not pending:
            break
        url = source["url"]
        if not url.startswith("https://api.crossref.org/journals/0031-3203/works?"):
            continue
        content = source_bytes(raw_directory, source)
        if content is None:
            continue
        for raw in json.loads(content)["message"].get("items", []):
            doi = (raw.get("DOI") or "").lower()
            paper = pending.get(doi)
            if (paper and title_key(paper["title"]) == title_key(mathml_title((raw.get("title") or [""])[0]))
                    and (link := sciencedirect_abstract_url(raw))):
                pending.pop(doi)["publisher_abstract_url"] = link
                count += 1
    return count


SPRINGER = "https://link.springer.com"
ECCV_PROCEEDINGS = {2026: "/book/10.1007/978-3-032-36984-0"}


def springer_keywords(page, doi):
    """Read the displayed keyword list, excluding Springer subject taxonomy."""
    identity = re.search(r'<meta name="citation_doi" content="([^"]+)"', page)
    if not identity or identity[1].lower() != doi:
        return ""
    keywords = re.search(r'>\s*Keywords\s*</h[1-6]>\s*<ul class="c-article-subject-list"[^>]*>(.*?)</ul>', page, re.S)
    if not keywords:
        return ""
    return ";".join(filter(None, map(clean, re.findall(r'<li\b[^>]*>(.*?)</li>', keywords[1], re.S))))


def fill_springer_keywords(cache, papers, venue, year):
    pending = [paper for paper in papers if not paper["keywords"]]
    if not pending:
        return 0

    def read(url):
        try:
            return cache.get(url).decode()
        except (OSError, ValueError):
            return ""

    def chapter_title(value):
        return keyword_search_text(html.unescape(clean(value))).replace(" ", "")

    def matches_paper(page, paper):
        title = re.search(r'<meta name="citation_title" content="([^"]+)"', page)
        if not title or chapter_title(title[1]) != chapter_title(paper["title"]):
            return False
        authors = [tuple(sorted(keyword_search_text(clean(name)).split())) for name in
                   re.findall(r'<meta name="citation_author" content="([^"]+)"', page)]
        program = [tuple(sorted(keyword_search_text(name).split())) for name in paper["authors"]]
        if authors and authors[0] == program[0]:
            return True
        # Publisher names can include middle names, initials, or a revised author order.
        # Require the same abstract and a name in both public author lists in that case.
        if not set(authors).intersection(program):
            return False
        abstract = re.search(r'id="Abs1-content"[^>]*>(.*?)</div>', page, re.S)
        expected = keyword_search_text(paper.get("abstract"))
        return bool(abstract and len(expected) >= 400 and
                    SequenceMatcher(None, expected, keyword_search_text(clean(abstract[1])), autojunk=False).ratio() >= .98)

    def fill(task):
        paper, doi, path = task
        url = SPRINGER + path
        page = read(url)
        keywords = springer_keywords(page, doi)
        if keywords and venue == "eccv" and not matches_paper(page, paper):
            return False
        if keywords:
            paper.update(keywords=keywords, keywords_source=url)
        return bool(keywords)

    def volume_chapters(book, page):
        pages = set(re.findall(r'href="' + re.escape(book) + r'\?page=(\d+)#toc"', page)) - {"1"}
        for extra in [page, *(read(f"{SPRINGER}{book}?page={number}") for number in sorted(pages))]:
            for doi, title in re.findall(r'<a\b[^>]*href="/chapter/(10\.1007/[\d-]+_\d+)"[^>]*>(.*?)</a>', extra, re.S):
                yield chapter_title(title), doi

    with concurrent.futures.ThreadPoolExecutor(max_workers=12 if venue == "eccv" else 6) as pool:
        if venue == "ijcv":
            tasks = [(paper, doi, f"/article/{doi}") for paper in pending
                     if re.fullmatch(r"10\.1007/s11263-[a-z0-9-]+", doi := paper.get("doi", ""))]
        else:
            book = ECCV_PROCEEDINGS.get(year)
            if not book:
                return 0
            first = read(SPRINGER + book)
            volumes = sorted(set(re.findall(r'href="(/book/10\.1007/97[89][\d-]+)"', first)) - {book})
            chapters = defaultdict(set)
            for title, doi in volume_chapters(book, first):
                chapters[title].add(doi)
            for result in pool.map(lambda path: list(volume_chapters(path, read(SPRINGER + path))), volumes):
                for title, doi in result:
                    chapters[title].add(doi)
            tasks = []
            for paper in pending:
                candidates = chapters[chapter_title(paper["title"])]
                if paper["authors"] and len(candidates) == 1:
                    doi = next(iter(candidates))
                    tasks.append((paper, doi, f"/chapter/{doi}"))

        count = 0
        futures = [pool.submit(fill, task) for task in tasks]
        for checked, future in enumerate(concurrent.futures.as_completed(futures), 1):
            count += future.result()
            if checked % 100 == 0:
                print(f"{venue.upper()} {year}: checked {checked}/{len(tasks)} keyword pages", flush=True)
        return count


def journal(cache, venue, year):
    cursor = "*"
    result = {}
    expected = None
    seen = set()
    while True:
        url = f"https://api.crossref.org/journals/{ISSNS[venue]}/works?" + urlencode({
            "filter": f"from-pub-date:{year}-01-01,until-pub-date:{year}-12-31,type:journal-article",
            "rows": 1000, "cursor": cursor})
        page = cache.json(url)["message"]
        if expected is None:
            expected = page["total-results"]
        elif page["total-results"] != expected:
            raise ValueError("Crossref journal count changed during pagination")
        for row in page["items"]:
            doi = row["DOI"].lower()
            if doi in seen:
                raise ValueError("Crossref journal pagination returned a repeated DOI")
            seen.add(doi)
            # Crossref's 'pub-date' range matches any publication date; use the
            # canonical published/issued year to avoid duplicate year assignments.
            date = row.get("published", row.get("issued", {})).get("date-parts", [[]])[0]
            if date and date[0] == year and row.get("title"):
                result[doi] = crossref_paper(row, venue, year)
        if len(page["items"]) < 1000:
            break
        next_cursor = page.get("next-cursor")
        if not next_cursor or next_cursor == cursor:
            raise ValueError("Crossref pagination did not advance")
        cursor = next_cursor
        time.sleep(.3)
    if len(seen) != expected:
        raise ValueError(f"Crossref journal pagination returned {len(seen)} of {expected} records")
    # OpenAlex contributes abstracts only on exact DOI joins. Formal author names
    # remain the publisher-deposited Crossref names, never preprint guesses.
    page_number = 1
    enrichment_error = None
    try:
        while result and any(not paper["abstract"] for paper in result.values()):
            params = {"filter": f"primary_location.source.issn:{ISSNS[venue]},publication_year:{year}",
                      "per-page": 200, "page": page_number, "select": "doi,abstract_inverted_index,primary_location"}
            page = cache.json("https://api.openalex.org/works?" + urlencode(params))
            for raw in page["results"]:
                doi = (raw.get("doi") or "").removeprefix("https://doi.org/").lower()
                if doi not in result:
                    continue
                paper = result[doi]
                if not paper["abstract"] and (abstract := openalex_abstract(raw.get("abstract_inverted_index"))):
                    paper["abstract"] = abstract
                    paper["abstract_source"] = OPENALEX_JOURNAL_ABSTRACT
                    paper["abstract_url"] = openalex_doi_url(doi)
                location = raw.get("primary_location") or {}
                if not paper["pdf_url"] and location.get("pdf_url"):
                    paper["pdf_url"] = location["pdf_url"]
            if len(page["results"]) < 200:
                break
            page_number += 1
            time.sleep(.15)
    except Exception as error:
        enrichment_error = str(error)
    return list(result.values()), {"api_reported_count": expected, "abstract_enrichment_error": enrichment_error,
                                  "source_label": "Crossref 出版机构元数据；OpenAlex 摘要（按已发表 DOI 精确关联）",
                                  "abstract_enriched_count": sum(bool(p.get("abstract_source")) for p in result.values())}


def write_papers(path, papers):
    temporary = path.with_suffix(".jsonl.tmp")
    with temporary.open("w") as out:
        for paper in sorted(papers, key=lambda p: p["id"]):
            out.write(json.dumps(paper, ensure_ascii=False) + "\n")
    temporary.replace(path)
    return hashlib.sha256(path.read_bytes()).hexdigest()


def retain_journal_records(path, checksum, papers, *, keep_missing):
    """Keep reading material and published papers awaiting verified year reconciliation."""
    by_doi = {paper["doi"]: paper for paper in papers if paper.get("doi")}
    if not keep_missing and all(paper["abstract"] for paper in by_doi.values()):
        return
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != checksum:
        raise ValueError("Normalized paper snapshot checksum mismatch")
    for saved in map(json.loads, raw.splitlines()):
        doi = saved.get("doi")
        if not doi:
            continue
        paper = by_doi.get(doi)
        if paper is None and keep_missing and saved["status"] == "Published":
            saved["retained_publication"] = True
            papers.append(saved)
        elif paper and not paper["abstract"] and saved["abstract"] and title_key(saved["title"]) == title_key(paper["title"]):
            paper.update({field: saved[field] for field in ("abstract", "abstract_source", "abstract_url") if field in saved})


def retained_publication_metadata(venue, directory, previous, papers):
    dates = {paper["doi"]: paper.get("publication_date") for paper in papers if paper.get("retained_publication")}
    sources = [*previous.get("sources", ()), *previous.get("retained_publication_sources", ())]
    prefix = f"https://api.crossref.org/journals/{ISSNS[venue]}/works?"
    deposits = crossref_deposits(directory, sources, prefix, dates)
    receipts = {(source["url"], source["sha256"]): source for _, source in deposits.values()}
    return {"retained_publication_count": len(dates),
            "retained_publication_sources": [receipts[key] for key in sorted(receipts)]}


def merge_program_papers(venue, year, rows, path=None):
    """Merge maintained paper metadata without replacing existing IDs or richer fields."""
    path = path or DATA / "presentations" / f"{venue}-{year}-papers.jsonl"
    if not path.exists():
        return 0
    by_id = {p["id"]: p for p in rows}
    title_key = lambda p: keyword_search_text(p["title"]).replace(" ", "")
    def doi(row):
        url = row.get("paper_url", "")
        return (row.get("doi") or (url.removeprefix("https://doi.org/") if url.startswith("https://doi.org/") else "")).lower()

    by_title = defaultdict(list)
    known_dois = set()
    for row in rows:
        by_title[title_key(row)].append(row)
        if doi(row):
            known_dois.add(doi(row))
    changes = 0
    for line in path.read_text().splitlines():
        paper = json.loads(line)
        if paper["venue"] != venue or paper["year"] != year:
            raise ValueError(f"Wrong edition in {path.name}")
        key = title_key(paper)
        same_id = by_id.get(paper["id"])
        prior_title = paper.pop("previous_title", None)
        if same_id:
            updated = {}
            if doi(same_id) and doi(paper) and doi(same_id) != doi(paper):
                raise ValueError(f"Conflicting publication DOI: {paper['id']}")
            siggraph_publication = (venue == "siggraph" and paper.get("source") == "ACM 正式出版记录（Crossref DOI）"
                                    and doi(paper) and doi(paper) == doi(same_id))
            cvf_wacv = ((venue, year) == ("wacv", 2027) and same_id.get("source") == "CVF 官方公开论文集"
                        and paper.get("source") == "WACV 2027 官方录用名单")
            if title_key(same_id) != key and not (cvf_wacv and paper["title"] in same_id.get("title_aliases", ())):
                verified_earlier_title = siggraph_publication and same_id["title"] in paper.get("title_aliases", ())
                if same_id["title"] != prior_title and not verified_earlier_title:
                    raise ValueError(f"Conflicting program ID: {paper['id']}")
                updated["title"] = paper["title"]
                updated["title_aliases"] = list(dict.fromkeys(
                    alias for alias in (*same_id.get("title_aliases", ()), same_id["title"])
                    if alias != paper["title"]))
            for field in ("authors", "keywords", "abstract", "pdf_url", "doi"):
                if paper.get(field) and not same_id.get(field):
                    updated[field] = paper[field]
            if siggraph_publication:
                if paper.get("authors") and paper["authors"] != same_id.get("authors"):
                    updated["authors"] = paper["authors"]
                original_titles = same_id.get("title_aliases", [])
                aliases = dict.fromkeys([*original_titles, *paper.get("title_aliases", ()), prior_title, same_id["title"]])
                aliases = [title for title in aliases if title and title != paper["title"]]
                if aliases != original_titles:
                    updated["title_aliases"] = aliases
            if ((venue, year) == ("wacv", 2027)
                    and same_id.get("source") == paper.get("source") == "WACV 2027 官方录用名单"
                    and paper.get("authors_source") == "https://wacv.thecvf.com/Conferences/2027/AcceptedPapers"
                    and paper.get("program_url") and paper["program_url"] == same_id.get("program_url")
                    and paper.get("authors") and paper["authors"] != same_id.get("authors")):
                updated["authors"] = paper["authors"]
            if (same_id.get("abstract_source", "").startswith("官方日程 Description") and paper.get("abstract")
                    and doi(paper) and (doi(paper) == doi(same_id) or paper.get("program_url") == same_id.get("paper_url"))):
                updated["abstract"] = paper["abstract"]
            if (venue == "neurips" and prior_title and doi(paper)
                    and paper.get("abstract_url", "").startswith("https://proceedings.neurips.cc/paper_files/")):
                for field in ("abstract", "authors", "pdf_url", "abstract_source", "abstract_url"):
                    if paper.get(field) and paper[field] != same_id.get(field):
                        updated[field] = paper[field]
            if venue == "icml" and year == 2025 and paper.get("abstract_url", "").startswith("https://proceedings.mlr.press/v267/"):
                for field in ("abstract", "abstract_source", "abstract_url", "authors", "pdf_url"):
                    if paper.get(field) and same_id.get(field) != paper[field]:
                        updated[field] = paper[field]
            if "abstract" in updated:
                for field in ("abstract_source", "abstract_url"):
                    if paper.get(field):
                        updated[field] = paper[field]
            elif (paper.get("abstract_source") and paper.get("abstract_url")
                  and paper["abstract_url"] == same_id.get("paper_url") and not same_id.get("abstract_url")
                  and paper.get("abstract") and paper["abstract"] == same_id.get("abstract")):
                updated.update(abstract_source=paper["abstract_source"], abstract_url=paper["abstract_url"])
            elif (same_id.get("abstract_source", "").startswith("官方日程 Description")
                  and same_id.get("program_url") and not same_id.get("abstract_url")):
                updated["abstract_url"] = same_id["program_url"]
            for field in ("program_type", "program_url", "program_topics", "challenge_report_url"):
                if cvf_wacv and paper.get("unavailable_paper_url") and field in {"program_type", "program_url"}:
                    continue
                if paper.get(field) and paper[field] != same_id.get(field):
                    updated[field] = paper[field]
            if paper.get("paper_url") and paper["paper_url"] != same_id.get("paper_url") and (not same_id.get("paper_url") or "#:~:text=" in same_id["paper_url"] or same_id["paper_url"] == paper.get("program_url") or
                    (venue == "bmvc" and same_id["paper_url"].rstrip("/").endswith("accepted_papers"))):
                updated["paper_url"] = paper["paper_url"]
            if (paper.get("status") in {"Oral", "Highlight", "Poster", "Spotlight"}
                    and same_id.get("status") in {"Accepted", "Published", "Unknown"}
                    and not same_id.get("unavailable_paper_url")):
                updated["status"] = paper["status"]
            if (venue == "neurips" and year == 2026 and same_id.get("status") == "Mirror only"
                    and paper.get("source") == "NeurIPS 官方研究赛道日程"
                    and paper.get("status") in {"Oral", "Spotlight", "Poster"}
                    and same_id.get("program_type") == paper.get("program_type")
                    and paper["paper_url"] == same_id.get("paper_url") == f'https://openreview.net/forum?id={paper["id"]}'):
                for field in ("status", "source", "authors", "pdf_url"):
                    if paper.get(field):
                        updated[field] = paper[field]
                if (paper.get("abstract_source") == paper["source"] and paper.get("abstract_url")
                        and paper["abstract_url"] == paper.get("program_url") and paper.get("abstract")):
                    updated.update(abstract=paper["abstract"], abstract_source=paper["abstract_source"],
                                   abstract_url=paper["abstract_url"])
            if (venue == "icassp" and year == 2026 and same_id.get("status") == "Poster"
                    and same_id.get("program_type") == "海报 · 仅见于官方日程" and not doi(same_id)
                    and paper.get("status") == "Poster (program only)"):
                updated["status"] = paper["status"]
            if ((venue, year) == ("wacv", 2027) and same_id.get("source") == "WACV 2027 官方录用名单"
                    and same_id.get("status") in {"Poster", "Unknown"} and paper.get("status") == "Unknown"
                    and paper.get("program_url") == same_id.get("program_url")):
                if same_id["status"] != paper["status"]:
                    updated["status"] = paper["status"]
                if (unavailable := paper.get("unavailable_paper_url")) and same_id.get("unavailable_paper_url") != unavailable:
                    updated["unavailable_paper_url"] = unavailable
            restore_wacv_poster = (
                (venue, year) == ("wacv", 2027)
                and same_id.get("source") == paper.get("source") == "WACV 2027 官方录用名单"
                and same_id.get("status") == "Unknown" and paper.get("status") == "Poster"
                and not paper.get("unavailable_paper_url")
                and (program_url := paper.get("program_url"))
                and program_url == same_id.get("program_url") == same_id.get("unavailable_paper_url")
                and program_url == paper.get("paper_url") == same_id.get("paper_url")
            )
            if restore_wacv_poster:
                updated["status"] = "Poster"
                same_id.pop("unavailable_paper_url")
                if not paper.get("program_type"):
                    same_id.pop("program_type", None)
            if updated:
                if "title" in updated:
                    by_title[title_key(same_id)].remove(same_id)
                    by_title[key].append(same_id)
                same_id.update(updated)
                if doi(same_id):
                    known_dois.add(doi(same_id))
                changes += 1
        else:
            identifier = doi(paper)
            matches = by_title[key]
            if identifier in known_dois or (matches and (not identifier or any(not doi(row) for row in matches))):
                continue
            rows.append(paper)
            by_id[paper["id"]] = paper
            matches.append(paper)
            if identifier:
                known_dois.add(identifier)
            changes += 1
    return changes


def apply_public_submissions(venue, year, papers):
    indexed = {p["id"]: p for p in papers}
    added = 0
    for archive in ARCHIVES.values():
        if (archive.venue, archive.year) != (venue, year):
            continue
        path = DATA / "openreview-submissions" / f"{archive.filename}.jsonl"
        if not path.is_file():
            continue
        with path.open() as stream:
            for row in map(json.loads, stream):
                if (row["venue"], row["year"], row["status"], row["submission_archive"]) != (venue, year, "Reject", archive.url):
                    raise ValueError(f"Unconfirmed public submission in {path}")
                if row["id"] not in indexed:
                    indexed[row["id"]] = row
                    papers.append(row)
                    added += 1
    return added


def paper_counts(rows):
    preprints = sum(bool(p.get("preprint_abstract")) and not p["abstract"] for p in rows)
    return dict(paper_count=len(rows), preprint_abstract_count=preprints, abstract_count=sum(bool(p["abstract"]) for p in rows),
                external_abstract_count=sum(bool(p.get("external_abstract")) for p in rows),
                author_count=sum(bool(p["authors"]) for p in rows), keyword_count=sum(bool(p["keywords"]) for p in rows),
                scored_count=sum(p["rating_mean"] is not None for p in rows))


def publication_supplement_sources(rows, directory):
    """Retain the publisher deposits used by normalized publication supplements."""
    receipts = {
        (url, digest) for row in rows
        if (url := row.get("publication_source_url") or "").startswith("https://api.crossref.org/")
        and isinstance(digest := row.get("publication_source_sha256"), str)
    }
    sources = []
    for url, digest in sorted(receipts):
        source = {"url": url, "sha256": digest}
        if content := source_bytes(directory, source):
            sources.append({**source, "bytes": len(content)})
    return sources


def remove_publication_matter(rows, exclusions):
    if not exclusions:
        return 0
    by_id = {row["id"]: row for row in rows}
    keep = []
    for row in rows:
        entry = exclusions.get(row["id"])
        if not entry:
            keep.append(row)
            continue
        doi = row.get("doi") or row.get("paper_url", "").removeprefix("https://doi.org/")
        if entry.get("schedule_url"):
            canonical = by_id.get(entry["canonical_id"])
            if not canonical or canonical["paper_url"] != entry["source_url"] or canonical["title"] != entry["canonical_title"]:
                raise ValueError(f"Missing canonical publication for program ID: {row['id']}")
            identity_matches = row["paper_url"] == entry["schedule_url"]
        else:
            identity_matches = entry["doi"].lower() == doi.lower()
        matching_title = keyword_search_text(entry["title"])
        if not identity_matches or matching_title not in map(keyword_search_text, (row["title"], *row.get("title_aliases", ()))):
            raise ValueError(f"Publication exclusion does not match its source: {row['id']}")
    removed = len(rows) - len(keep)
    rows[:] = keep
    return removed


def program_metadata(venue, year):
    fields = {"program_supplement": f"library/presentations/{venue}-{year}-papers.jsonl"}
    if (venue, year) == ("acmmm", 2026):
        fields["coverage_note"] = ("已按 ACM MM 官方日程核对 1,703 篇主赛道论文。有正式 DOI 的记录使用出版社登记信息，"
                                   "仅见于日程的论文附官方日程链接。论文目录另含其他赛道和部分同期活动。")
    if (venue, year) == ("icml", 2025):
        fields["coverage_note"] = "主赛道官方最初录取 3,260 篇。随后有 3 篇经程序主席批准撤稿，现存有效录取 3,257 篇。另收录立场论文 73 篇、公开拒稿和受邀期刊展示。"
    if (venue, year) == ("neurips", 2025):
        fields["coverage_note"] = ("主赛道官方录取 5,290 篇、有效投稿 21,575 篇。公开日程列出其中 5,287 篇，正式论文集收录 5,286 篇。"
                                   "另单列 Datasets and Benchmarks 497 篇、Position Papers 40 篇、Creative AI 独立论文集 64 篇。"
                                   "另有 34 篇受邀期刊展示，其中 JMLR 14 篇、《Annals of Statistics》20 篇。主赛道录取率仅使用主赛道的录取数和投稿数。")
    if (venue, year) == ("neurips", 2026):
        fields["coverage_note"] = "论文目录包含主赛道、Evaluations and Datasets Track 和 Position Paper Track。另单列 Creative AI 公开索引、受邀期刊展示及 MLRC 复现赛道的 TMLR 论文，首页录取率仅使用主赛道的录取数和投稿数。"
    if (venue, year) == ("icip", 2026):
        fields["coverage_note"] = ("官网录取名单含 649 篇常规及特别场次论文，含 635 篇已关联出版 DOI 的论文，"
                                   "另有 14 篇按录取名单收录。另单列 30 篇期刊论文展示和 62 条一页摘要。"
                                   "展示类型按官网逐日日程标注。")
    if (venue, year) == ("ntire", 2026):
        fields["coverage_note"] = "CVF 论文集收录 106 篇。另有 7 条仅见于官方海报日程的记录，单列展示，未计入已发表或已录取论文。"
    return fields


def ijcai_details(cache, paper):
    page = paper["paper_url"]
    match = re.fullmatch(r"https://(?:www\.)?ijcai\.org(/proceedings/(\d{4})/(\d+))", page)
    if not match or int(match[2]) != paper["year"]:
        raise ValueError("Unexpected IJCAI proceedings URL")
    raw = cache.json(page + ".json")
    doi = raw.get("doi")
    urls = {f"https://{host}{match[1]}" for host in ("ijcai.org", "www.ijcai.org")}
    if (raw.get("url") not in urls or title_key(raw.get("title") or "") != title_key(paper["title"])
            or (doi and doi != f"10.24963/ijcai.{match[2]}/{match[3]}")):
        raise ValueError("IJCAI detail does not match this paper")
    keywords = raw.get("keywords") or []
    if isinstance(keywords, str):
        keywords = [keywords]
    fields = {"abstract": clean(raw.get("abstract")),
              "keywords": ";".join(k.strip() for k in keywords if k.strip()), "keywords_source": page + ".json"}
    track = clean(raw.get("track"))
    if track:
        fields["program_type"] = track
    if doi:
        fields["doi"] = doi
    return fields


def fill_ijcai_keywords(cache, papers):
    def fill(paper):
        fields = ijcai_details(cache, paper)
        if fields["keywords"]:
            paper.update({key: value for key, value in fields.items() if key != "abstract"})
            return True
        return False

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        pending = (paper for paper in papers if not paper["keywords"] or not paper.get("keywords_source"))
        return sum(pool.map(fill, pending))


def backfill_keywords(venue, year, refresh_sources=False):
    directory = DATA / venue / str(year)
    manifest_path = directory / "manifest.json"
    path = directory / "papers.jsonl"
    if not manifest_path.is_file() or not path.is_file():
        return
    manifest = json.loads(manifest_path.read_text())
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != manifest["sha256"]:
        raise ValueError(f"{venue} {year}: normalized snapshot checksum mismatch")
    papers = [json.loads(line) for line in raw.splitlines()]
    cache = Cache(directory / "raw", refresh=refresh_sources)
    count = fill_ijcai_keywords(cache, papers) if venue == "ijcai" else fill_springer_keywords(cache, papers, venue, year)
    if count:
        sources = {record["url"]: record for record in manifest["sources"] + cache.sources}
        manifest.update(keyword_count=sum(bool(paper["keywords"]) for paper in papers),
                        sources=sorted(sources.values(), key=lambda s: s["url"]))
        # Successful requests already have individual provenance records in sources.
        attempts = set(manifest.get("attempted_sources", ())) | (set(cache.attempted_sources) - sources.keys())
        if attempts:
            manifest["attempted_sources"] = sorted(attempts)
        manifest["sha256"] = write_papers(path, papers)
        write_json(manifest_path, manifest)
    print(f"{venue.upper()} {year}: added {count} keyword lists; {manifest['keyword_count']}/{len(papers)} available", flush=True)


def matches_container(container, venue):
    if re.search(r"workshop|companion|abstracts|tutorial", container, re.I):
        return False
    if venue == "acmmm":
        return bool(re.search(r"\bACM (?:International Conference on Multimedia|Multimedia)(?:\s+\d{4})?\s*$", container, re.I))
    if venue in {"eccv", "accv"}:
        return bool(re.search(r"\b" + venue + r"\s+20\d\d\b", container, re.I))
    normalized = re.sub(r"[^a-z0-9]", "", container.lower())
    full = re.sub(r"[^a-z0-9]", "", VENUES[venue][2].lower())
    return full in normalized or bool(re.search(r"\b" + re.escape(VENUES[venue][0]) + r"\b", container, re.I))


def conference_crossref(cache, venue, year):
    """Search candidate proceedings, then reject every unrelated container/year."""
    label, _, title, _ = VENUES[venue]
    result = {}
    containers = set()
    for offset in range(0, 10000, 1000):
        url = "https://api.crossref.org/works?" + urlencode({"query.container-title": f"{year} {title}",
            "filter": "from-pub-date:2025-01-01,until-pub-date:2027-12-31,type:proceedings-article",
            "rows": 1000, "offset": offset})
        page = cache.json(url)["message"]
        matched = 0
        for raw in page["items"]:
            container = " ".join(raw.get("container-title", []))
            if not matches_container(container, venue):
                continue
            date = raw.get("published", raw.get("issued", {})).get("date-parts", [[]])[0]
            edition = re.search(r"\b(20\d\d)\b", container)
            event_date = raw.get("event", {}).get("start", {}).get("date-parts", [[]])[0]
            edition_year = int(edition[1]) if edition else (event_date or date or [None])[0]
            if edition_year != year or not raw.get("DOI") or not raw.get("title"):
                continue
            containers.add(container);matched += 1
            result[raw["DOI"].lower()] = crossref_paper(raw, venue, year)
        if not matched or len(page["items"]) < 1000:
            break
    return list(result.values()), {"matched_containers": sorted(containers), "official_coverage_verified": False}


def ijcai(cache, year):
    url = f"https://www.ijcai.org/proceedings/{year}/"
    text = cache.get(url).decode()
    rows = []
    for match in re.finditer(r'<div class="paper_wrapper[^\"]*"[^>]*>(.*?)(?=<div class="paper_wrapper|$)', text, re.S):
        block = match[1]
        title = re.search(r'class="title"[^>]*>(.*?)</(?:a|div)>', block, re.S)
        link = re.search(r'href="([^\"]+)"[^>]*>\s*(?:Details|Abstract)', block, re.I)
        if not title or not link:
            continue
        page = urljoin(url, link[1])
        paper = base("ijcai", year, hashlib.sha256(page.encode()).hexdigest()[:24], title[1], page)
        authors = re.search(r'class="authors"[^>]*>(.*?)</div>', block, re.S)
        paper["authors"] = [a.strip() for a in clean(authors[1]).split(",")] if authors else []
        pdf = re.search(r'href="([^\"]+\.pdf)"', block, re.I)
        paper["pdf_url"] = urljoin(url, pdf[1]) if pdf else ""
        paper["source"] = "IJCAI 官方论文集"
        rows.append(paper)
    if not rows:
        raise ValueError("No public IJCAI proceedings parsed")
    def detail(paper):
        try:
            paper.update(ijcai_details(cache, paper))
        except Exception as error:
            paper["abstract_error"] = type(error).__name__
        return paper
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        return list(pool.map(detail, rows))


def official_list(cache, venue, year):
    """Parse edition-specific official lists; no author/abstract inference."""
    if venue == "eccv":
        url = f"https://eccv.ecva.net/Conferences/{year}/AcceptedPapers"
    elif venue == "accv":
        url = f"https://accv{year}.org/conference-program/"
    else:
        url = f"https://bmvc{year}.bmva.org/" + ("proceedings/conference-proceedings/" if year == 2025 else "programme/accepted_papers/")
    text = cache.get(url).decode()
    rows = []
    if venue == "eccv":
        for block in re.findall(r'<tr(?:\s[^>]*)?>(.*?)</tr>', text, re.S):
            link = re.search(r'<a href="(/virtual/20\d\d/poster/\d+)"[^>]*>(.*?)</a>', block, re.S)
            if not link:
                continue
            page = urljoin(url, link[1])
            paper = base(venue, year, hashlib.sha256(page.encode()).hexdigest()[:24], link[2], page)
            authors = re.search(r'<i>(.*?)</i>', block, re.S)
            paper["authors"] = [a.strip() for a in clean(authors[1]).split("⋅")] if authors else []
            rows.append(paper)
    elif venue == "accv":
        for attributes, block in re.findall(r'<li class="paper"([^>]*)>(.*?)</li>', text, re.S):
            link = re.search(r'<a href="(https://openreview.net/forum\?id=([A-Za-z0-9_-]+))"[^>]*>(.*?)</a>', block, re.S)
            if not link:
                continue
            paper = base(venue, year, link[2], link[3], html.unescape(link[1]))
            # The schedule uses the same O-prefixed ID in both the oral and poster sessions.
            presentation = re.search(r'\bdata-presentation-id="(([OP])(\d+)-\d+)"', attributes)
            if presentation:
                paper["status"] = {"O": "Oral", "P": "Poster"}[presentation[2]]
                session = paper["status"].lower()
                paper["program_url"] = f"{url}#{session}-{presentation[3]}:~:text={presentation[1]}"
            else:
                paper["status"] = "Accepted"
            authors = re.search(r'class="paper-authors"[^>]*>(.*?)</div>', block, re.S)
            paper["authors"] = public_author_names(clean(authors[1])) if authors else []
            paper["pdf_url"] = f"https://openreview.net/pdf?id={link[2]}"
            rows.append(paper)
    else:
        for block in re.findall(r'<tr[^>]*>(.*?)</tr>', text, re.S):
            if year == 2025:
                link = re.search(r'<a href="(/proceedings/(\d+)/)"[^>]*>(.*?)</a>', block, re.S)
                if not link:
                    continue
                paper = base(venue, year, f"bmvc-{year}-{link[2]}", link[3], urljoin(url, link[1]))
                pdf = re.search(r'href="([^\"]+/paper.pdf)"', block)
                paper["pdf_url"] = pdf[1] if pdf else ""
                authors = re.match(r'\s*</strong>\s*<br\s*/?>(.*?)<br\b', block[link.end():], re.S | re.I)
                if authors:
                    paper["authors"] = [re.sub(r"\s*\(.*", "", a).strip() for a in clean(authors[1]).split(";")]
            else:
                cells = re.findall(r'<td[^>]*>(.*?)</td>', block, re.S)
                if len(cells) != 2 or not clean(cells[0]).isdigit():
                    continue
                paper = base(venue, year, f"bmvc-{year}-{clean(cells[0])}", cells[1], url)
            rows.append(paper)
    if not rows:
        raise ValueError("No papers parsed from official edition list")

    def detail(paper):
        paper["source"] = "会议官方录用名单／论文集"
        if venue == "accv":
            return paper
        paper["status"] = "Accepted"
        if venue == "bmvc" and year != 2025:
            return paper
        try:
            page = cache.get(paper["paper_url"]).decode()
            abstract = re.search(r'class="abstract-text-inner"[^>]*>(.*?)</div>', page, re.S) if venue == "eccv" else re.search(r'<h[1-6][^>]*>\s*Abstract\s*</h[1-6]>\s*(.*?)(?:</p>|<h[1-6])', page, re.S | re.I)
            paper["abstract"] = clean(abstract[1]) if abstract else ""
            if venue == "eccv":
                pdf = re.search(r'href="(https://media.eventhosts.cc/Conferences/ECCV\d+/pdfs/[^\"]+\.pdf)"', page)
                paper["pdf_url"] = pdf[1] if pdf else ""
        except Exception as error:
            paper["abstract_error"] = type(error).__name__
        return paper
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        result = []
        for i, paper in enumerate(pool.map(detail, rows), 1):
            result.append(paper)
            if i % 250 == 0:
                print(f"{venue} {year}: official details {i}/{len(rows)}", flush=True)
        return result


def accv_official_papers(cache, year, directory):
    def comparable_roster(names):
        # The accepted roster uses Rafal where the schedule prints Rafał.
        return public_roster([
            "".join(unicodedata.normalize("NFD", ch)[0] if unicodedata.name(ch, "").startswith("LATIN ") else ch
                    for ch in unicodedata.normalize("NFC", name).casefold().replace("ł", "l"))
            for name in names
        ])

    schedule = {}
    for paper in official_list(cache, "accv", year):
        prior = schedule.setdefault(paper["id"], paper)
        if prior["title"] != paper["title"]:
            raise ValueError("Conflicting ACCV schedule titles for one forum")
    apply_program_titles(directory, schedule.values())
    by_title = defaultdict(set)
    for paper in schedule.values():
        for title in (paper["title"], *paper.get("title_aliases", ())):
            by_title[title_key(title)].add(paper["id"])

    url = f"https://accv{year}.org/accepted-papers/"
    text = cache.get(url).decode()
    blocks = re.findall(r"<table\b[^>]*>(.*?)</table>", text, re.S | re.I)
    table = next((block for block in blocks if [clean(cell).upper() for cell in
                  re.findall(r"<th\b[^>]*>(.*?)</th>", block, re.S | re.I)]
                  == ["PAPER ID", "PAPER TITLE", "AUTHORS"]), "")
    prefix = f"accv-{year}-accepted-"
    previous = directory / "papers.jsonl"
    saved = []
    if previous.is_file():
        with previous.open() as stream:
            saved = list(map(json.loads, stream))
    saved_ids = {row["id"] for row in saved if row["id"].startswith(prefix)}
    by_previous_title = defaultdict(dict)
    for row in saved:
        if valid_forum(openreview_id(row.get("paper_url"))):
            for title in (row["title"], *row.get("title_aliases", ())):
                by_previous_title[title_key(title)][row["id"]] = row
    # The maintained supplement preserves IDs when rebuilding a new local snapshot.
    supplement = DATA / "presentations" / f"accv-{year}-papers.jsonl"
    if supplement.is_file():
        with supplement.open() as stream:
            saved_ids.update(row["id"] for row in map(json.loads, stream))

    papers, accepted_ids, matched, used_ids = [], set(), set(), set()
    for block in re.findall(r"<tr\b[^>]*>(.*?)</tr>", table, re.S | re.I):
        cells = [clean(cell) for cell in re.findall(r"<td\b[^>]*>(.*?)</td>", block, re.S | re.I)]
        if not cells:
            continue
        number, title, authors = cells
        if not re.fullmatch(r"[0-9]+", number) or number in accepted_ids or not title or not authors:
            raise ValueError("Invalid or repeated ACCV accepted paper")
        accepted_ids.add(number)
        names = [name.strip() for name in authors.split(",")]
        candidates = by_title.get(title_key(title), set())
        if len(candidates) > 1 or candidates & matched:
            raise ValueError(f"Ambiguous ACCV schedule match for accepted paper {number}")
        stable_id = prefix + number
        if candidates:
            forum_id, = candidates
            matched.add(forum_id)
            paper = schedule[forum_id]
            if paper["authors"]:
                listed = comparable_roster(names)
                if not listed or listed != comparable_roster(paper["authors"]):
                    raise ValueError(f"Conflicting ACCV author lists for accepted paper {number}")
            if stable_id in saved_ids:
                paper["id"] = stable_id
            if not paper["authors"]:
                paper["authors"] = names
        else:
            link = url + "#:~:text=" + quote(title, safe="")
            listed = comparable_roster(names)
            prior = [row for row in by_previous_title[title_key(title)].values()
                     if listed and listed == comparable_roster(row["authors"])
                     and row["id"] in (stable_id, openreview_id(row["paper_url"]))]
            if len(prior) == 1:
                paper = base("accv", year, prior[0]["id"], prior[0]["title"], prior[0]["paper_url"])
                paper.update(pdf_url=prior[0]["pdf_url"], title_aliases=prior[0].get("title_aliases", []))
            else:
                paper = base("accv", year, stable_id, title, link)
            paper.update(status="Accepted", authors=names, source="ACCV 官方录取名单", program_type="官方录取名单")
        if paper["id"] in used_ids:
            raise ValueError(f"Multiple ACCV accepted entries resolve to paper {paper['id']}")
        used_ids.add(paper["id"])
        papers.append(paper)
    if not papers or matched != schedule.keys():
        raise ValueError("ACCV accepted roster does not cover the complete official schedule")
    return papers


def iclr_reference(local_path):
    directory = ROOT / local_path
    path = directory / "manifest.json"
    native = json.loads(path.read_text())
    manifest = {
        "status": "existing", "local_path": local_path,
        "message": "本届使用独立的 ICLR 主会论文快照和审稿正文缓存。",
        "source_manifest": str(path.relative_to(ROOT)),
    }
    provenance = native["provenance"]
    if provenance.get("retrieved_at"):
        manifest["retrieved_at"] = provenance["retrieved_at"]
    if "official_coverage_verified" in provenance:
        manifest["official_coverage_verified"] = provenance["official_coverage_verified"]
    count = native["paper_count"]
    manifest.update(paper_count=count, abstract_count=count - native["papers_without_abstract"],
                    scored_count=count - native["papers_without_ratings"], author_count=None, keyword_count=None)
    mirror_path = directory / "raw/papercopilot.json"
    papers_path = directory / "papers.jsonl"
    if not papers_path.is_file():
        return manifest
    by_id = {}
    if provenance["source"] == "papercopilot":
        if not mirror_path.is_file():
            return manifest
        mirror_raw = mirror_path.read_bytes()
        if hashlib.sha256(mirror_raw).hexdigest() != provenance["sha256"]:
            raise ValueError("ICLR coverage source differs from the pinned mirror")
        by_id = {(p.get("openreview_forum") or p["id"]): (p.get("author"), p.get("keywords"))
                 for p in json.loads(mirror_raw)}
        del mirror_raw
    authors = keywords = 0
    with papers_path.open() as papers:
        for line in papers:
            paper = json.loads(line)
            names, terms = by_id.get(paper["id"], (None, None))
            authors += bool(public_author_names(paper.get("authors", names)))
            keywords += bool(paper.get("keywords", terms))
    manifest.update(author_count=authors, keyword_count=keywords)
    return manifest


def uses_mirror(venue, year):
    return (venue not in ISSNS and venue != "accv"
            and (venue, year) not in {("iclr", 2026), ("iclr", 2027), ("wacv", 2027)}
            and not not_held(venue, year))


def sync_one(venue, year, tree, refresh=False, refresh_sources=False):
    directory = DATA / venue / str(year)
    cache = Cache(directory / "raw", refresh=refresh_sources)
    existing = directory / "manifest.json"
    previous = json.loads(existing.read_text()) if existing.exists() else None
    supplement = DATA / "presentations" / f"{venue}-{year}-papers.jsonl"
    publications = DATA / "publications" / f"{venue}-{year}.jsonl"
    abstract_path = DATA / "abstracts" / f"{venue}-{year}.jsonl"
    keyword_path = DATA / "keywords" / f"{venue}-{year}.jsonl"
    preprint_dir = abstract_path.parent / "author-preprints"
    exclusions = publication_exclusions(venue, year, DATA)
    check_cvf = (venue, year) in CVF_MIRROR_EDITIONS
    findings_edition = CVF_FINDINGS.get((venue, year))
    if not refresh and previous and (previous.get("status") == "available" or supplement.is_file()):
        check_cvf = check_cvf and previous.get("source_label", "").startswith("Paper Copilot 公开镜像")
        has_preprints = (preprint_dir / f"{venue}-{year}.jsonl").is_file() or previous.get("preprint_abstract_count")
        has_external = (abstract_path.parent / f"{venue}-external-abstracts.jsonl").is_file() or previous.get("external_abstract_count")
        has_ratings = (DATA / "ratings" / f"{venue}-{year}.jsonl").is_file()
        has_keywords = keyword_path.is_file() or previous.get("keyword_supplement")
        has_program_edits = any((directory / f"program-{field}.jsonl").is_file() for field in ("titles", "authors"))
        has_findings = findings_edition and not refresh_sources and cache.has("https://openaccess.thecvf.com" + findings_edition[0])
        if (supplement.is_file() or publications.is_file() or abstract_path.is_file() or has_keywords
                or has_preprints or has_external or has_ratings or has_program_edits or exclusions or check_cvf or has_findings
                or venue in {"acmmm", "siggraph"} or venue in ISSNS or verified_links(venue, year)):
            path = directory / "papers.jsonl"
            raw = path.read_bytes() if previous.get("paper_count") else b""
            if previous.get("sha256") and hashlib.sha256(raw).hexdigest() != previous["sha256"]:
                raise ValueError("Normalized paper snapshot checksum mismatch")
            papers = [json.loads(line) for line in raw.splitlines()]
            program_topic_changes = migrate_siggraph_program_topics(papers) if venue == "siggraph" else 0
            findings_changes, findings_count = (merge_cvf_findings(
                cache, venue, year, papers, {paper["paper_url"]: paper for paper in papers}, cached_only=True)
                if has_findings else (False, 0))
            math_title_changes = sum(map(normalize_mathml_title, papers)) if venue in ISSNS else 0
            styled_title_changes = recover_cached_crossref_styled_titles(cache.directory, papers, previous.get("sources", ()))
            program_changes = (0 if venue == "accv" and previous.get("official_coverage_verified")
                               else merge_program_papers(venue, year, papers))
            publication_changes = merge_program_papers(venue, year, papers, publications)
            submission_changes = apply_public_submissions(venue, year, papers)
            abstract_changes = apply_abstracts(venue, year, papers, directory=abstract_path.parent)
            excluded = remove_publication_matter(papers, exclusions)
            link_changes = repair_mirror_links(venue, year, papers)
            preprint_changes = apply_author_preprints(venue, year, papers, preprint_dir)
            publisher_abstracts = (recover_cached_pr_abstract_urls(cache.directory, papers, previous.get("sources", ()))
                                   if venue == "pr" and not refresh_sources else 0)
            publication_notices = apply_publication_notices(venue, papers, year=year, directory=abstract_path.parent)
            external_changes = apply_external_abstracts(venue, year, papers, abstract_path.parent)
            pdf_changes = recover_cached_acm_pdfs(cache, papers) if venue == "acmmm" and not refresh_sources else 0
            score_changes = apply_archive_ratings(venue, year, papers, DATA)
            title_changes = apply_program_titles(directory, papers)
            keyword_changes = apply_manuscript_keywords(papers, keyword_path) if has_keywords else 0
            cvf_changes, coverage = audit_cvf_mirror(cache, venue, year, papers, cached_only=True) if check_cvf else (0, {})
            author_changes = apply_program_authors(directory, papers)
            if has_findings:
                coverage["findings_count"] = findings_count
            if coverage or pdf_changes:
                coverage["sources"] = list({source["url"]: source for source in
                                            [*previous.get("sources", ()), *cache.sources]}.values())
                if has_findings:
                    coverage["sources"].sort(key=lambda source: source["url"])
            if publications.is_file():
                sources = publication_supplement_sources(papers, cache.directory)
                if sources:
                    existing_sources = coverage.get("sources", previous.get("sources", ()))
                    coverage["sources"] = sorted({source["url"]: source for source in [*sources, *existing_sources]}.values(),
                                                 key=lambda source: source["url"])
            if supplement.is_file():
                coverage.update(program_metadata(venue, year))
            if venue == "siggraph":
                coverage.update(siggraph_publication_coverage(year, papers))
            if excluded and previous.get("retained_publication_count"):
                coverage.update(retained_publication_metadata(venue, cache.directory, previous, papers))
            changed = (program_changes or publication_changes or submission_changes or abstract_changes or preprint_changes
                       or external_changes or score_changes or link_changes or title_changes or author_changes or keyword_changes or excluded
                       or cvf_changes or pdf_changes or publisher_abstracts or publication_notices or math_title_changes or styled_title_changes
                       or findings_changes or program_topic_changes)
            if changed:
                if publications.is_file():
                    previous["publication_supplement"] = f"library/publications/{publications.name}"
                if abstract_changes:
                    previous["abstract_supplement"] = f"library/abstracts/{abstract_path.name}"
                if keyword_changes:
                    if keyword_path.is_file():
                        previous["keyword_supplement"] = f"library/keywords/{keyword_path.name}"
                    else:
                        previous.pop("keyword_supplement", None)
                if not previous["paper_count"]:
                    previous.update(source_label="会议官方录用名单", errors=[],
                                    message="已收录会议正式公布的论文。", retrieved_at=now())
                previous.update(paper_counts(papers), sha256=write_papers(path, papers), status="available")
            if changed or any(previous.get(key) != value for key, value in coverage.items()):
                previous.update(coverage)
                write_json(existing, previous)
        print(f"{venue} {year}: reuse normalized snapshot", flush=True)
        return
    meta = {"venue": venue, "year": year, "label": VENUES[venue][0], "kind": VENUES[venue][1],
            "homepage": VENUES[venue][3], "retrieved_at": now(), "sources": [], "errors": [],
            "official_coverage_verified": False, "review_policy": "仅展示来源提供的公开评分和正文；缺失不计为零分。"}
    rows = []
    if not_held(venue, year):
        meta.update(status="not_held", message="该会议按单双年轮换，本年份不举办。")
    elif venue == "iclr" and year in (2026, 2027):
        meta.update(iclr_reference(f"iclr{year}"))
        write_json(existing, meta)
        print(f'{venue} {year}: {meta["paper_count"]} papers in main-track snapshot', flush=True)
        return
    else:
        try:
            if venue in ISSNS:
                rows, extra = journal(cache, venue, year);meta.update(extra)
            elif venue == "accv":
                rows = accv_official_papers(cache, year, directory)
                meta.update(source_label="ACCV 官方录取名单及主会议程", official_coverage_verified=True)
            elif (venue, year) == ("wacv", 2027):
                rows = cvf(cache, venue, year)
                meta.update(source_label="CVF 官方公开论文集", official_coverage_verified=True)
            else:
                mirror_error = tree.get("error")
                if mirror_error:
                    cache.attempted_sources.append(MIRROR_INDEX_URL)
                else:
                    try:
                        rows = mirror(cache, venue, year, tree)
                    except (OSError, ValueError, KeyError, TypeError) as error:
                        mirror_error = f"{type(error).__name__}: {error}"
                if mirror_error:
                    meta["errors"].append(f"Paper Copilot: {mirror_error}")
                if rows:
                    meta["source_label"] = "Paper Copilot 公开镜像"
                elif (previous and previous.get("status") == "available"
                      and "Paper Copilot" in previous.get("source_label", "")):
                    # A proceedings fallback may omit the submissions and reviews in the mirror.
                    if not mirror_error:
                        meta["errors"].append("Paper Copilot returned no usable records")
                elif venue == "siggraph":
                    rows = siggraph_program(cache, year)
                    meta["source_label"] = "SIGGRAPH 官方 Technical Papers 日程"
                elif (venue, year) == ("aim", 2026):
                    cache.get("https://eccv.ecva.net/Conferences/2026/Workshops")
                    meta["source_label"] = "ECCV 官方 Workshop 名单"
                elif venue in {"cvpr", "iccv", "wacv", "ntire", "aim"}:
                    rows = cvf(cache, venue, year);meta["source_label"] = "CVF 官方公开论文集"
                    meta["official_coverage_verified"] = True
                elif venue == "ijcai":
                    rows = ijcai(cache, year);meta["source_label"] = "IJCAI 官方论文集"
                elif venue in {"eccv", "bmvc"}:
                    rows = official_list(cache, venue, year);meta["source_label"] = "会议官方录用名单／论文集"
                else:
                    rows, extra = conference_crossref(cache, venue, year);meta.update(extra)
            if venue in {"ijcv", "eccv"}:
                fill_springer_keywords(cache, rows, venue, year)
        except Exception as error:
            meta["errors"].append(f"{type(error).__name__}: {error}")
        meta.update(status="available" if rows else "unavailable",
                    message="已缓存公开记录；字段覆盖见下方统计。" if rows else "本次尚未取得可核实的公开论文记录；不代表该年份没有论文。")
    if venue == "siggraph":
        meta["coverage_note"] = "仅收录 Technical Papers；不含独立 Posters、受邀 TOG 论文展示或 SIGGRAPH Asia。日程 Description 可能为短简介；未核实 Journal / Conference 两轨的完整覆盖，未取得公开审稿评分。"
    if rows and findings_edition:
        prior_findings = {}
        if previous and previous.get("findings_count"):
            raw = (directory / "papers.jsonl").read_bytes()
            if hashlib.sha256(raw).hexdigest() != previous["sha256"]:
                raise ValueError("Normalized paper snapshot checksum mismatch")
            for line in raw.splitlines():
                paper = json.loads(line)
                if paper.get("status") == "Findings":
                    prior_findings[paper["paper_url"]] = paper
        try:
            _, meta["findings_count"] = merge_cvf_findings(cache, venue, year, rows, prior_findings)
        except (OSError, ValueError) as error:
            meta["errors"].append(f"CVF Findings: {type(error).__name__}: {error}")
            if prior_findings:
                rows = []
    unique = {}
    if not rows and previous and previous.get("status") == "available":
        # A failed/empty refresh is not evidence that the previous papers vanished.
        write_json(directory / "refresh-error.json", {"checked_at": now(),
                   "errors": meta["errors"] or ["Refresh returned no records"],
                   "attempted_sources": cache.attempted_sources})
        print(f"{venue} {year}: refresh failed; retained previous snapshot", flush=True)
        return
    program_only = not rows
    if (venue, year) == ("wacv", 2027) and meta.get("source_label") == "CVF 官方公开论文集" and supplement.is_file():
        retain_program_ids(rows, supplement)
    if (venue, year) == ("acmmm", 2026) and supplement.is_file():
        main_proceedings = [paper for paper in rows if re.fullmatch(r"10\.1145/3767308\.\d+", paper.get("doi") or "")]
        retain_program_ids(main_proceedings, supplement, program_source="ACM MM 2026 官方 Technical Programme")
    if not (venue == "accv" and meta["official_coverage_verified"]) and merge_program_papers(venue, year, rows):
        meta.update(program_metadata(venue, year), status="available")
        if program_only:
            meta.update(source_label="会议官方录用名单", message="已收录会议正式公布的论文。")
    if publications.is_file():
        merge_program_papers(venue, year, rows, publications)
        meta["publication_supplement"] = f"library/publications/{publications.name}"
        observed_urls = {source["url"] for source in cache.sources}
        cache.sources.extend(source for source in publication_supplement_sources(rows, cache.directory)
                             if source["url"] not in observed_urls)
    apply_public_submissions(venue, year, rows)
    if apply_abstracts(venue, year, rows, directory=abstract_path.parent):
        meta["abstract_supplement"] = f"library/abstracts/{abstract_path.name}"
    if venue in ISSNS and previous and previous.get("sha256"):
        retain_journal_records(directory / "papers.jsonl", previous["sha256"], rows,
                               keep_missing=VENUES[venue][1] == "journal")
    remove_publication_matter(rows, exclusions)
    if any(paper.get("retained_publication") for paper in rows):
        meta.update(retained_publication_metadata(venue, cache.directory, previous, rows))
    repair_mirror_links(venue, year, rows)
    apply_author_preprints(venue, year, rows, preprint_dir)
    apply_publication_notices(venue, rows, year=year, directory=abstract_path.parent)
    apply_external_abstracts(venue, year, rows, abstract_path.parent)
    apply_program_titles(directory, rows)
    if keyword_path.is_file() and apply_manuscript_keywords(rows, keyword_path):
        meta["keyword_supplement"] = f"library/keywords/{keyword_path.name}"
    apply_archive_ratings(venue, year, rows, DATA)
    if check_cvf and meta.get("source_label") == "Paper Copilot 公开镜像":
        try:
            _, coverage = audit_cvf_mirror(cache, venue, year, rows)
            meta.update(coverage)
        except (OSError, ValueError) as error:
            meta["errors"].append(f"CVF proceedings: {type(error).__name__}: {error}")
    apply_program_authors(directory, rows)
    if venue == "siggraph":
        meta.update(siggraph_publication_coverage(year, rows))
    for paper in rows:
        if paper["id"] in unique:
            if paper["title"] != unique[paper["id"]]["title"]:
                raise ValueError("Conflicting paper IDs")
            continue
        unique[paper["id"]] = paper
    directory.mkdir(parents=True, exist_ok=True)
    if unique:
        meta["sha256"] = write_papers(directory / "papers.jsonl", unique.values())
    meta.update(paper_counts(unique.values()), sources=sorted(cache.sources, key=lambda s: s["url"]), attempted_sources=sorted(set(cache.attempted_sources)))
    write_json(existing, meta)
    (directory / "refresh-error.json").unlink(missing_ok=True)
    print(f'{venue} {year}: {meta["status"]}, {len(unique)} papers, {meta["abstract_count"]} abstracts', flush=True)


def write_catalog():
    catalog = []
    for path in sorted(DATA.glob("*/*/manifest.json")):
        raw = path.read_bytes()
        manifest = json.loads(raw)
        if manifest["status"] == "existing":
            resolved = {**manifest, **iclr_reference(manifest["local_path"])}
            if manifest != resolved:
                write_json(path, resolved)
                raw = path.read_bytes()
            manifest = resolved
        catalog.append({**{key: value for key, value in manifest.items()
                           if key not in {"sources", "retained_publication_sources"}},
                        "manifest_path": str(path.relative_to(ROOT)), "manifest_sha256": hashlib.sha256(raw).hexdigest(),
                        "raw_response_count": len(manifest.get("sources", []))})
    write_json(DATA / "catalog.json", {"generated_at": now(), "venues": len(VENUES), "datasets": catalog})


def publish_catalog():
    write_catalog()
    write_json(DATA / "review-coverage/editions.json", build_report(ROOT))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--venues", nargs="+", choices=list(VENUES), default=list(VENUES))
    parser.add_argument("--years", nargs="+", type=int, choices=YEARS, default=YEARS)
    parser.add_argument("--catalog-only", action="store_true", help="Reconcile the local coverage catalog without network access")
    parser.add_argument("--apply-local", action="store_true", help="Apply maintained program and abstract supplements to existing snapshots without network access")
    parser.add_argument("--keywords-only", action="store_true", help="Backfill publisher keywords in existing IJCAI, IJCV or ECCV snapshots")
    parser.add_argument("--refresh", action="store_true", help="Rebuild normalized records from cached and newly available public responses")
    parser.add_argument("--refresh-sources", action="store_true", help="Request fresh public source responses, including the mirror index")
    args = parser.parse_args()
    if args.catalog_only:
        publish_catalog()
        return
    if args.apply_local:
        for venue in args.venues:
            for year in args.years:
                manifest = DATA / venue / str(year) / "manifest.json"
                if manifest.is_file() and (json.loads(manifest.read_text()).get("status") == "available" or
                        (DATA / "presentations" / f"{venue}-{year}-papers.jsonl").is_file()):
                    sync_one(venue, year, {})
        publish_catalog()
        return
    if args.keywords_only:
        targets = [(venue, year) for venue in sorted(set(args.venues) & {"ijcai", "ijcv", "eccv"})
                   for year in sorted(set(args.years)) if venue != "eccv" or year in ECCV_PROCEEDINGS]
        if not targets:
            parser.error("--keywords-only currently supports IJCAI, IJCV and ECCV 2026")
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            list(pool.map(lambda target: backfill_keywords(*target, args.refresh_sources), targets))
        publish_catalog()
        return
    targets = [(v, y) for v in args.venues for y in args.years]
    tree = {}
    if any(uses_mirror(*target) for target in targets):
        cache = Cache(DATA / "raw", refresh=args.refresh_sources)
        try:
            raw_tree = cache.json(MIRROR_INDEX_URL)
            if not isinstance(raw_tree, dict) or raw_tree.get("truncated"):
                raise ValueError("GitHub returned an incomplete mirror index")
            tree = {"sha": raw_tree["sha"], "paths": {r["path"] for r in raw_tree["tree"]}}
        except (OSError, ValueError, KeyError, TypeError) as error:
            tree = {"error": f"{type(error).__name__}: {error}"}
            print(f"Paper Copilot index unavailable: {tree['error']}", file=sys.stderr, flush=True)
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(lambda item: sync_one(*item, tree, refresh=args.refresh or args.refresh_sources, refresh_sources=args.refresh_sources), targets))
    publish_catalog()


if __name__ == "__main__":
    main()
