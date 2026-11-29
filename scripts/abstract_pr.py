#!/usr/bin/env python3
"""Recover missing journal abstracts from public university portals and scholarly deposits."""

from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
import argparse
import json
from pathlib import Path
import re
import shutil
import sys
import time
import unicodedata
from urllib.error import URLError
from urllib.parse import urlencode

if __package__:
    from .abstract_backfill import LIBRARY, ROOT, abstract_text, acquire, read_entries, save, title_key
    from .abstract_repositories import deposit_abstract
else:
    from abstract_backfill import LIBRARY, ROOT, abstract_text, acquire, read_entries, save, title_key
    from abstract_repositories import deposit_abstract


# Public research portals of the authors' home institutions.
PORTALS = {
    "City University of Hong Kong": "scholars.cityu.edu.hk",
    "Hong Kong Polytechnic University": "research.polyu.edu.hk",
    "Hong Kong University of Science and Technology": "researchportal.hkust.edu.hk",
    "Hong Kong Baptist University": "scholars.hkbu.edu.hk",
    "Lingnan University": "scholars.ln.edu.hk",
    "Xi’an Jiaotong-Liverpool University": "scholar.xjtlu.edu.cn",
    "Korea University": "pure.korea.ac.kr",
    "Yonsei University": "yonsei.elsevierpure.com",
    "Seoul National University": "snu.elsevierpure.com",
    "Kyung Hee University": "khu.elsevierpure.com",
    "Korea Advanced Institute of Science and Technology": "pure.kaist.ac.kr",
    "University of Birmingham": "research.birmingham.ac.uk",
    "University of Manchester": "research.manchester.ac.uk",
    "University of Bristol": "research-information.bris.ac.uk",
    "University of Bath": "researchportal.bath.ac.uk",
    "University of Edinburgh": "www.research.ed.ac.uk",
    "University of Strathclyde": "pureportal.strath.ac.uk",
    "Queen’s University Belfast": "pure.qub.ac.uk",
    "University of Huddersfield": "pure.hud.ac.uk",
    "Macquarie University": "researchers.mq.edu.au",
    "Monash University": "research.monash.edu",
    "University of Western Australia": "research-repository.uwa.edu.au",
    "Flinders University": "researchnow.flinders.edu.au",
    "University of Twente": "research.utwente.nl",
    "Delft University of Technology": "research.tudelft.nl",
    "Aalborg University": "vbn.aau.dk",
    "Aalto University": "research.aalto.fi",
    "Sungkyunkwan University": "pure.skku.edu",
    "Ewha Womans University": "pure.ewha.ac.kr",
    "Kyushu University": "kyushu-u.elsevierpure.com",
    "Tohoku University": "tohoku.elsevierpure.com",
    "Okayama University": "okayama.elsevierpure.com",
    "Waseda University": "waseda.elsevierpure.com",
    "Tokyo University of Science": "tus.elsevierpure.com",
    "National Yang Ming Chiao Tung University": "scholar.nycu.edu.tw",
    "National Cheng Kung University": "researchoutput.ncku.edu.tw",
    "National Taiwan Normal University": "scholar.lib.ntnu.edu.tw",
    "Taipei Medical University": "hub.tmu.edu.tw",
    "University of Canberra": "researchprofiles.canberra.edu.au",
    "United Arab Emirates University": "research.uaeu.ac.ae",
    "Manipal Academy of Higher Education": "researcher.manipal.edu",
    "Eindhoven University of Technology": "research.tue.nl",
    "Technical University of Denmark": "orbit.dtu.dk",
    "Lund University": "portal.research.lu.se",
    "University of Groningen": "research.rug.nl",
    "University of Amsterdam": "pure.amsterdamumc.nl",
    "King’s College London": "kclpure.kcl.ac.uk",
    "University of East Anglia": "research-portal.uea.ac.uk",
    "University of Dundee": "discovery.dundee.ac.uk",
    "University of Aberdeen": "abdn.elsevierpure.com",
    "University of the West of Scotland": "research-portal.uws.ac.uk",
    "Ulster University": "pure.ulster.ac.uk",
    "University of Southern Denmark": "portal.findresearcher.sdu.dk",
    "Chinese University of Hong Kong": "research.cuhk.edu.hk",
    "Macao Polytechnic University": "research.mpu.edu.mo",
    "Sejong University": "sejong.elsevierpure.com",
    "Gachon University": "pure.gachon.ac.kr",
    "Heriot-Watt University": "researchportal.hw.ac.uk",
    "Northumbria University": "researchportal.northumbria.ac.uk",
    "Universitat Autònoma de Barcelona": "portalrecerca.uab.cat",
    "University of Illinois Urbana-Champaign": "experts.illinois.edu",
}
PORTALS = {title_key(label): host for label, host in PORTALS.items()}


def batches(keys, size=50):
    for offset in range(0, len(keys), size):
        yield keys[offset : offset + size]


def metadata(targets, fetch):
    for batch in batches(sorted(targets)):
        params = {
            "filter": "doi:" + "|".join(batch),
            "select": "id,title,doi,locations,open_access,authorships",
            "per_page": 100,
        }
        url = "https://api.openalex.org/works?" + urlencode(params)
        yield from json.loads(fetch(url))["results"]


def slug(title):
    ascii_title = unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", ascii_title.replace("'", "")).strip("-")[:65].rstrip("-")


def universities(targets, works, fetch, emit):
    from bs4 import BeautifulSoup

    grouped = defaultdict(dict)
    for work in works:
        doi = (work.get("doi") or "").lower().removeprefix("https://doi.org/")
        paper = targets.get(doi)
        if not paper:
            continue
        for authorship in work.get("authorships") or []:
            for institution in authorship.get("institutions") or []:
                host = PORTALS.get(title_key(institution.get("display_name") or ""))
                if host:
                    grouped[host][doi] = paper

    def read_host(item):
        host, papers = item
        matches = []
        for paper in papers.values():
            url = f"https://{host}/en/publications/{slug(paper['title'])}/"
            try:
                raw = fetch(url)
            except (RuntimeError, URLError, TimeoutError, ValueError) as exc:
                if any(
                    s in str(exc)
                    for s in (
                        "HTTP 429",
                        "HTTP 401",
                        "HTTP 403",
                        "CERTIFICATE_VERIFY_FAILED",
                        "Name or service not known",
                    )
                ):
                    break
                continue
            soup = BeautifulSoup(raw, "html.parser")
            citation = soup.find("meta", attrs={"name": "citation_doi"})
            doi = (citation.get("content") if citation else "") or ""
            if doi.lower().removeprefix("https://doi.org/") == paper["doi"].lower():
                text = deposit_abstract(raw, paper, title_key, abstract_text)
                if text:
                    matches.append((paper, text, "大学公开存档（机构论文页核对出版 DOI 和题名）", url))
            time.sleep(0.25)
        return matches

    with ThreadPoolExecutor(max_workers=7) as pool:
        for matches in pool.map(read_host, grouped.items()):
            for match in matches:
                emit(*match)


def datacite(targets, fetch, emit):
    # Only link relation types denoting the work itself. Datasets citing the article are common.
    versions = {"IsVersionOf", "IsIdenticalTo", "IsPreprintOf", "IsNewVersionOf", "IsPreviousVersionOf"}
    for batch in batches(sorted(targets)):
        query = "relatedIdentifiers.relatedIdentifier:(" + " OR ".join('"' + d + '"' for d in batch) + ")"
        page = json.loads(fetch("https://api.datacite.org/dois?" + urlencode({"query": query, "page[size]": 100})))
        for work in page["data"]:
            a = work["attributes"]
            kind = a.get("types", {}).get("resourceTypeGeneral")
            if kind not in ("Text", "Preprint", "JournalArticle"):
                continue
            publications = {
                r["relatedIdentifier"].lower()
                for r in a["relatedIdentifiers"]
                if r.get("relatedIdentifierType") == "DOI"
                and r["relationType"] in versions
                and r["relatedIdentifier"].lower() in targets
            }
            if len(publications) != 1:
                continue
            paper = targets[next(iter(publications))]
            names = {title_key(t["title"]) for t in a["titles"]}
            exact = title_key(paper["title"]) in names
            if not exact:
                # Author-deposited version relation. Require a second check for a revised title.
                submitted = (
                    " ".join(str(a["creators"][0].get(k) or "") for k in ("givenName", "familyName"))
                    if a["creators"]
                    else ""
                )
                tokens = lambda text: set(re.findall(r"[^\W_]+", text.casefold()))
                author = tokens(paper["authors"][0]) if paper["authors"] else set()
                first = tokens(submitted)
                if len(first & author) < 2:
                    continue
                s1 = tokens(paper["title"])
                s2 = tokens(a["titles"][0]["title"])
                if len(s1 & s2) < 3:
                    continue
            for description in a.get("descriptions") or []:
                if (
                    description.get("descriptionType") == "Abstract"
                    and len(abstract_text(description["description"]).split()) >= 30
                ):
                    label = (
                        "大学公开存档（DataCite 出版 DOI 版本关系与题名匹配）"
                        if kind == "JournalArticle"
                        else "arXiv 作者预印本（DataCite 出版 DOI 版本关系已核对）"
                    )
                    if kind != "JournalArticle" and not work["id"].lower().startswith("10.48550/arxiv."):
                        label = "作者预印本（DataCite 出版 DOI 版本关系已核对）"
                    emit(paper, abstract_text(description["description"]), label, "https://doi.org/" + work["id"])
                    break


def semantic_page(targets, page, emit):
    for work in page.get("data") or []:
        doi = ((work.get("externalIds") or {}).get("DOI") or "").lower()
        paper = targets.get(doi)
        text = abstract_text(work.get("abstract"))
        if paper and len(text.split()) >= 30 and title_key(work.get("title") or "") == title_key(paper["title"]):
            emit(
                paper,
                text,
                "Semantic Scholar（按出版 DOI 和题名匹配）",
                "https://www.semanticscholar.org/paper/" + work["paperId"],
            )


def abstract_from_pdf(data, paper):
    """Read an explicit, complete abstract, allowing for cover and highlights pages."""
    import subprocess

    if not data.startswith(b"%PDF-"):
        return ""
    result = subprocess.run(
        ["pdftotext", "-f", "1", "-l", "5", "-raw", "-", "-"], input=data, capture_output=True, timeout=15
    )
    if result.returncode:
        return ""
    text = result.stdout.decode("utf8", "replace").replace("\u00ad", "")
    if title_key(paper["title"]) not in title_key(text[:12500]):
        return ""
    start = re.search(r"(?im)^(?:a\s*b\s*s\s*t\s*r\s*a\s*c\s*t)\s*(?:[.:—–-]\s*|\n+)", text)
    if not start:
        return ""
    body = text[start.end() :]
    # pdftotext inserts first-page correspondence footnotes in the middle of a continued abstract.
    # Only discard a footer with an email address immediately before a physical page break.
    body = re.sub(
        r"(?im)^\s*[∗*†]+\s*Corresponding authors?\b(?=[^\f]{0,900}@)[^\f]{0,900}\f",
        "\n",
        body,
    )
    end = re.search(
        r"(?im)^\s*(?:index terms\b|key\s*words?\b|highlights\b|(?:1\s*[.)]\s*|I\.\s+)introduction\b|introduction\s*$|©\s*20\d\d|(?:[12]\d{3}\s+)?Published by Elsevier|ACM Reference Format|1\s*\n\s*Introduction\b)",
        body,
    )
    if not end:
        return ""
    value = " ".join(re.sub(r"(?<=[a-z])-\s*\n(?=[a-z])", "", body[: end.start()]).split())
    if not 45 <= len(value.split()) <= 550 or not re.search(r'[.!?][)"\]]?$', value):
        return ""
    if re.search(r"(?i)Available online|www\.sciencedirect|Corresponding author|ARTICLE INFO", value):
        return ""
    return value


def public_pdfs(targets, works, extra, fetch, emit):
    from urllib.parse import urlsplit

    locations = defaultdict(dict)

    def add(doi, url):
        if doi not in targets or not url:
            return
        link = urlsplit(url)
        if link.scheme not in ("http", "https") or not link.hostname:
            return
        # Follow publicly marked university copies; preprints are resolved via scholarly version metadata.
        if not link.hostname.endswith(
            (".ac.uk", ".edu.sg", ".edu.au", ".edu.hk", ".edu", ".ac.be", ".ac.jp", ".worktribe.com")
        ):
            return
        locations[link.hostname][doi] = link._replace(scheme="https").geturl()

    for work in works:
        doi = (work.get("doi") or "").lower().removeprefix("https://doi.org/")
        for location in work.get("locations") or []:
            if location.get("is_oa") and (location.get("source") or {}).get("type") == "repository":
                add(doi, location.get("pdf_url"))
                landing = location.get("landing_page_url") or ""
                if urlsplit(landing).path.lower().endswith(".pdf"):
                    add(doi, landing)
    for work in extra:
        accepted = work.get("openAccessPdf") or {}
        add(((work.get("externalIds") or {}).get("DOI") or "").lower(), accepted.get("url"))

    def read_host(entries):
        import subprocess

        matches = []
        for doi, url in entries.items():
            try:
                text = abstract_from_pdf(fetch(url), targets[doi])
            except (RuntimeError, ValueError, URLError, TimeoutError, subprocess.TimeoutExpired) as exc:
                if any(s in str(exc) for s in ("HTTP 429", "HTTP 403", "HTTP 401")):
                    break
                continue
            if text:
                matches.append((targets[doi], text, "大学公开存档（开放 PDF 按出版 DOI 关联及文内题名核对）", url))
        return matches

    with ThreadPoolExecutor(max_workers=6) as pool:
        for matches in pool.map(read_host, locations.values()):
            for match in matches:
                emit(*match)


def ssrn_crossref(targets, works, fetch, emit):
    from urllib.parse import urlsplit

    linked = defaultdict(set)
    for work in works:
        doi = (work.get("doi") or "").lower().removeprefix("https://doi.org/")
        if doi not in targets:
            continue
        for location in work.get("locations") or []:
            link = urlsplit(location.get("landing_page_url") or "")
            if link.hostname in ("doi.org", "dx.doi.org") and re.fullmatch(
                r"/10\.2139/ssrn\.\d+", link.path, re.I
            ):
                linked[link.path[1:].lower()].add(doi)
    unique = sorted(d for d, related in linked.items() if len(related) == 1)
    for batch in batches(unique, 40):
        query = {"filter": ",".join("doi:" + d for d in batch), "select": "DOI,title,abstract,author", "rows": 100}
        page = json.loads(fetch("https://api.crossref.org/works?" + urlencode(query)))["message"]
        for work in page["items"]:
            preprint = work["DOI"].lower()
            if len(linked.get(preprint, ())) != 1:
                continue
            text = abstract_text(work.get("abstract"))
            if len(text.split()) < 30:
                continue
            paper = targets[next(iter(linked[preprint]))]
            title = (work.get("title") or [""])[0]
            exact = title_key(title) == title_key(paper["title"])
            if not exact:
                # A graph association alone is insufficient for renamed manuscripts.
                # Require a distinctive common title and the same first author plus a second exact author.
                words = lambda s: {w for w in re.findall(r"[a-z0-9]+", s.lower()) if len(w) > 3}
                left, right = words(title), words(paper["title"])
                if not left or not right or len(left & right) / len(left | right) < 0.45:
                    continue
                names = [
                    " ".join((a.get("given") or "", a.get("family") or "")).strip()
                    for a in work.get("author") or []
                ]
                norm = lambda n: tuple(sorted(re.findall(r"[^\W_]+", n.casefold())))
                formal = [norm(n) for n in paper.get("authors") or []]
                submitted = [norm(n) for n in names]
                if (
                    not formal
                    or not submitted
                    or formal[0] != submitted[0]
                    or len(set(formal) & set(submitted)) < 2
                ):
                    continue
            emit(
                paper,
                text,
                "SSRN 作者预印本（出版 DOI 关联，Crossref 登记摘要已核对）",
                "https://doi.org/" + preprint,
            )

    for batch in batches(unique, 45):
        params = {
            "filter": "ids.doi:" + "|".join(batch),
            "select": "mainTitle,pids,descriptions,authors",
            "page_size": 100,
        }
        page = json.loads(fetch("https://api.openaire.eu/graph/v4/research-products?" + urlencode(params)))
        ssrn_archive_page(targets, linked, page, emit)


def ssrn_archive_page(targets, linked, page, emit):
    def author_key(name):
        # DBLP sometimes disambiguates otherwise identical author names with a four-digit suffix.
        return tuple(sorted(re.findall(r"[^\W_]+", re.sub(r" \d{4}$", "", name).casefold())))

    for work in page.get("results") or []:
        versions = {p["value"].lower() for p in work.get("pids") or [] if p.get("scheme") == "doi"}
        versions = {v for v in versions if len(linked.get(v, ())) == 1}
        if len(versions) != 1:
            continue
        preprint = next(iter(versions))
        paper = targets[next(iter(linked[preprint]))]
        authors = [author_key(a.get("fullName") or "") for a in work.get("authors") or []]
        if not authors or authors != [author_key(n) for n in paper.get("authors") or []]:
            continue
        words = lambda title: {w for w in re.findall(r"[a-z0-9]+", title.casefold()) if len(w) > 3}
        old_title = work.get("mainTitle") or ""
        if title_key(old_title) != title_key(paper["title"]) and len(words(old_title) & words(paper["title"])) < 3:
            continue
        for description in work.get("descriptions") or []:
            text = abstract_text(description)
            if len(text.split()) >= 50 and not text.endswith(("...", "…")):
                emit(
                    paper,
                    text,
                    "SSRN 作者预印本（出版 DOI 关联，OpenAIRE 题名与全体作者已核对）",
                    "https://doi.org/" + preprint,
                )
                break


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--editions",
        nargs="+",
        default=["pr/2025", "pr/2026", "pr/2027"],
        help="venue/year of each local journal or conference edition",
    )
    parser.add_argument("--cache", type=Path, default=ROOT / ".runtime/abstract-detailed")
    parser.add_argument("--output", type=Path, default=LIBRARY / "abstracts")
    parser.add_argument(
        "--sources",
        nargs="+",
        choices=["institutions", "datacite", "ssrn", "pdf"],
        default=["institutions", "datacite", "ssrn", "pdf"],
    )
    parser.add_argument(
        "--semantic-pages",
        type=Path,
        nargs="*",
        default=[],
        help="Optional local bulk-search JSON pages from the Semantic Scholar Graph API",
    )
    args = parser.parse_args()
    if "pdf" in args.sources and not shutil.which("pdftotext"):
        args.sources = [source for source in args.sources if source != "pdf"]
        if not args.sources and not args.semantic_pages:
            parser.error("The PDF source requires pdftotext (Poppler).")
        print("PDF abstracts skipped because pdftotext (Poppler) is unavailable.", file=sys.stderr)
    args.cache.mkdir(parents=True, exist_ok=True)
    targets = {}
    records = defaultdict(list)
    for edition in args.editions:
        venue, year = edition.split("/")
        for row in read_entries(LIBRARY / venue / year / "papers.jsonl"):
            doi = row.get("doi")
            if not row.get("abstract") and doi and row["title"].casefold() != "editorial board":
                records[doi.lower()].append(row)
                targets.setdefault(doi.lower(), row)
    collected = defaultdict(dict)

    def put(paper, text, source, url):
        for record in records[paper["doi"].lower()]:
            edition = collected[record["venue"], record["year"]]
            if title_key(record["title"]) == title_key(paper["title"]) and record["id"] not in edition:
                edition[record["id"]] = dict(
                    id=record["id"], title=record["title"], abstract=text, abstract_source=source, abstract_url=url
                )

    fetch = lambda url: acquire(url, args.cache, 16_000_000)
    works = (
        list(metadata(targets, fetch)) if any(s in args.sources for s in ("institutions", "pdf", "ssrn")) else []
    )
    semantic = [json.loads(path.read_bytes()) for path in args.semantic_pages]
    try:
        for source in args.sources:
            pending = {d: p for d, p in targets.items() if p["id"] not in collected[p["venue"], p["year"]]}
            if source == "institutions":
                universities(pending, works, lambda url: acquire(url, args.cache, 2_000_000), put)
            elif source == "datacite":
                datacite(pending, fetch, put)
            elif source == "ssrn":
                ssrn_crossref(pending, works, fetch, put)
            elif source == "pdf":
                public_pdfs(
                    pending,
                    works,
                    [r for p in semantic for r in p.get("data", [])],
                    lambda url: acquire(url, args.cache, 20_000_000),
                    put,
                )
        for page in semantic:
            semantic_page(targets, page, put)
    finally:
        save(args.output, {edition: r for edition, r in collected.items() if r})
    print({f"{v}/{y}": len(r) for (v, y), r in collected.items() if r})


if __name__ == "__main__":
    main()
