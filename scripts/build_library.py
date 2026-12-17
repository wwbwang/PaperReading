#!/usr/bin/env python3
"""Build the same Data dashboard for every registered venue/year, preserving ICLR."""

import argparse
import base64
import errno
import hashlib
from heapq import nlargest
import html
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unicodedata
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from fractions import Fraction
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.paper_venues import VENUES, YEARS
from scripts.abstract_backfill import OPENALEX_JOURNAL_ABSTRACT, is_author_preprint, openalex_doi_url
from scripts.daily_papers import refresh_daily_feed
from scripts.external_abstracts import PUBLICATION_NOTICE_STATUSES
from scripts.paper_keywords import keyword_search_text
from scripts.research_topics import AREA_GROUPS, OPTIONS
from scripts.library_search import build_index as build_library_index
from scripts.paper_links import matched_related_source, publication_doi_links, valid_forum, verified_links
from scripts.paper_topics import prepare_snapshot_ranking
from scripts.publication_details import doi_library_routes, verified_crossref_details, verified_program_topics, verified_publisher_details
from scripts.search_index import MIN_INDEXED_PAPERS, prepare_search_index
from scripts.snapshot_chunks import reuse_latest_chunks
from scripts.snapshot_indexes import compact_edition, edition_publication
from scripts.storage import atomic_text, file_lock
from scripts.build_iclr_web import compress, installed_builder, snapshot as iclr_snapshot, ARTIFACT_IDS, LARGE_SNAPSHOT_BYTES
from scripts.author_tracking import build_tracking
from scripts.review_coverage import review_policy

WEB = ROOT / "web"
ARXIV_ABSTRACT_URL = re.compile(r"https://arxiv\.org/abs/\d{4}\.\d{4,5}(?:v[1-9]\d*)?")
FIELDS = ["rating", "confidence", "quality", "clarity", "soundness", "presentation", "contribution", "informativeness", "significance", "originality"]
ACCEPTED_STATUSES = {"accepted", "accept", "published", "poster", "oral", "spotlight", "highlight", "award candidate"}
NON_ACCEPTED_STATUSES = {"reject", "rejected", "desk reject", "withdraw", "withdrawn", "retracted acceptance"}
NO_DECISION_STATUSES = {"journal presentation", "work-in-progress", "mirror only", "findings",
                        *map(str.casefold, PUBLICATION_NOTICE_STATUSES)}


def decision_counts(rows, statistics=None):
    excluded_tracks = set((statistics or {}).get("excluded_program_types", []))
    statuses = [str(row.get("status") or "").strip().casefold() for row in rows
                if row.get("program_type") not in excluded_tracks]
    # Program-only appearances and publication notices do not establish a paper decision.
    statuses = [status for status in statuses if status not in NO_DECISION_STATUSES and not status.endswith(" (program only)")]
    accepted = sum(status in ACCEPTED_STATUSES for status in statuses)
    counts = {"acceptedPaperCount": accepted,
              "pendingDecisionCount": sum(status not in ACCEPTED_STATUSES | NON_ACCEPTED_STATUSES for status in statuses),
              # Public rejects do not establish coverage of all submissions either.
              "totalPaperCount": None}
    if statistics is not None:
        admitted, submitted = statistics["accepted"], statistics["submitted"]
        listed = statistics.get("acceptance_list_count")
        if statistics.get("includes_journal_presentations"):
            # Older statistics stored the mixed list count as the accepted count.
            listed, admitted = admitted, None
        rate = statistics.get("reported_acceptance_rate")
        approximate = statistics.get("approximate_counts")
        published = statistics.get("proceedings_count")
        if approximate is not None and (not isinstance(approximate, dict) or any(
                type(approximate.get(key)) is not int or approximate[key] <= 0 for key in ("accepted", "submitted"))):
            raise ValueError("Approximate statistics require positive reported counts")
        if ((admitted is None and submitted is None and rate is None and approximate is None and listed is None and published is None)
                or (rate is not None and (type(rate) not in (int, float) or not 0 <= rate <= 100))
                or (admitted is not None and (type(admitted) is not int or admitted < 0))
                or (listed is not None and (type(listed) is not int or listed < 0))
                or (published is not None and (type(published) is not int or published < 0))
                or (submitted is not None and (type(submitted) is not int or submitted <= 0))
                or (admitted is not None and submitted is not None and admitted > submitted)
                or not statistics.get("sources")):
            raise ValueError("Submission statistics require valid counts and sources")
        counts.update(acceptedPaperCount=admitted, totalPaperCount=submitted,
                      localAcceptedPaperCount=accepted, statistics=statistics)
        if listed is not None:
            counts["acceptanceListCount"] = listed
    return counts


def conference_count_display(entry, source, *, public_submissions=None):
    verified = entry.get("statistics")
    scope_detail = f"；{verified['scope'].rstrip('。')}" if verified else ""
    listed = entry.get("acceptanceListCount")
    admitted = entry["acceptedPaperCount"]
    submitted = entry["totalPaperCount"]
    collected = entry["paperCount"]
    if verified and submitted is None and (approximate := verified.get("approximate_counts")):
        accepted = f"{admitted:,}" if admitted is not None else f'约 {approximate["accepted"]:,}'
        accepted_label = verified.get("approximate_accepted_label", "录取") if admitted is None else "录取"
        total = f'{approximate["submitted"]:,}'
        submitted_label = verified.get("submitted_label", "投稿")
        return (f"<span>{html.escape(accepted_label)}</span> {accepted} · <span>{html.escape(submitted_label)}</span>约 {total}",
                f"{accepted_label} {accepted}，{submitted_label}约 {total}{scope_detail}；本地收录 {collected:,}")
    if verified and admitted is None and submitted is None and listed is None:
        if (published := verified.get("proceedings_count")) is not None:
            return (f"<span>已刊</span> {published:,} · <span>总投稿待核实</span>",
                    f"本地收录 {collected:,}；官方总投稿仍待核实{scope_detail}")
        rate = f'{verified["reported_acceptance_rate"]:g}%'
        return (f"<span>录取率</span> {rate} · <span>收录</span> {collected:,}",
                f"本地收录 {collected:,}{scope_detail}")
    accepted = f"{admitted:,}" if admitted is not None else "—"
    if (admitted is None or (not verified and admitted == 0)) and entry["pendingDecisionCount"]:
        accepted = "待定"
    accepted_label = "录取"
    if listed is not None and admitted is None:
        accepted_label, accepted = "录取名单", f"{listed:,}"
    if submitted is None and (collected or listed is not None):
        label = "本地录取" if not verified and accepted != "待定" else accepted_label
        scope = "镜像收录" if "镜像" in source else "本地收录"
        accepted_scope = f"（{'已核实' if verified else '本地记录'}）" if accepted != "待定" else ""
        info = f"{accepted_label} {accepted}{accepted_scope} / {scope} {collected:,}；官方总投稿仍待核实"
        info += scope_detail
        if public_submissions:
            count = public_submissions["count"]
            snapshot_label = public_submissions.get("label", "公开投稿")
            info += f"；{public_submissions['checked_at']} 核对的{snapshot_label} {count:,}"
            return f"<span>{label}</span> {accepted} · <span>{html.escape(snapshot_label)}</span> {count:,}", info
        if verified and listed is None and admitted == collected:
            return f"<span>{label}</span> {accepted} · <span>总投稿待核实</span>", info
        return f"<span>{label}</span> {accepted} · <span>收录</span> {collected:,}", info

    total = f"{submitted:,}" if submitted is not None else "—"
    submitted_label = verified.get("submitted_label", "总投稿")
    rate_label = "送审录取率" if submitted_label == "送审" else "录取率"
    rate = f"；{rate_label} {100 * admitted / submitted:.2f}%" if admitted is not None and submitted is not None else ""
    participant_reported = verified.get("participant_reported_submissions")
    participant_source = "；投稿据参会机构" if participant_reported else ""
    source_label = ""
    if verified.get("author_reported_statistics"):
        source_label = " <span>（作者披露）</span>"
    elif participant_reported:
        source_label = " <span>（参会机构披露）</span>"
    separator = " · " if accepted_label == "录取名单" else " / "
    return (f"<span>{accepted_label}</span> {accepted}{separator}<span>{html.escape(submitted_label)}</span> {total}{source_label}",
            f"{accepted_label} {accepted}{separator}{submitted_label} {total}{participant_source}{scope_detail}{rate}")


def write_json(path, value):
    # Staging files may share an inode with the editable project. Replace the
    # staging directory entry rather than overwriting a hard-linked source.
    with atomic_text(path) as stream:
        stream.write(json.dumps(value, ensure_ascii=False, separators=(",", ":")) + "\n")


@contextmanager
def publish_portal_file(path):
    with tempfile.TemporaryDirectory(dir=path.parent) as staging:
        staged = Path(staging) / path.name
        yield staged
        staged.replace(path)


def publish_html(path, content):
    with publish_portal_file(path) as page:
        page.write_text(content, encoding="utf-8")


def publish_asset(source, path):
    with publish_portal_file(path) as staged:
        # Give the published asset a fresh mtime so the server rejects old compression variants.
        shutil.copyfile(source, staged)


def arxiv_source_links(papers):
    links = {}
    for paper in papers:
        if paper.get("arxiv_url"):
            continue
        for text_field, url_field in (("abstract", "abstract_url"), ("preprint_abstract", "preprint_url")):
            url = paper.get(url_field) or ""
            if paper.get(text_field) and ARXIV_ABSTRACT_URL.fullmatch(url) and url != paper.get("unavailable_paper_url"):
                links[paper["id"]] = url
                break
    return links


def keyword_source_url(paper):
    if paper.get("keywords"):
        for field in ("keywords_url", "keywords_source"):
            url = paper.get(field)
            if not isinstance(url, str) or not url.startswith("https://") or re.search(r"[\s\\\x00-\x1f\x7f]", url):
                continue
            try:
                source = urlsplit(url)
                if source.hostname and source.username is None:
                    return url
            except ValueError:
                continue
    return None


CROSSREF_DETAIL_SCHEMA = 1


def snapshot(venue, year, assets):
    folder = ROOT / "library" / venue / str(year)
    manifest = json.loads((folder / "manifest.json").read_text())
    path = folder / "papers.jsonl"
    if manifest["status"] == "available":
        if hashlib.sha256(path.read_bytes()).hexdigest() != manifest["sha256"]:
            raise ValueError("Normalized paper snapshot checksum mismatch")
        with path.open() as stream:
            papers = [json.loads(line) for line in stream]
    else:
        papers = []
    schema = "library-v6" if VENUES[venue][1] == "journal" else "library-v5"
    links = verified_links(venue, year, ROOT / "library/paper-links")
    review_forums = {paper["id"]: forum for paper in papers if (link := links.get(paper["id"], {}))
                     and (forum := link.get("forum_id")) and valid_forum(forum)
                     and paper.get("paper_url") == link.get("publisher_url")}
    review_forums.update({paper["id"]: paper["review_forum_id"] for paper in papers
                          if paper.get("review_forum_id") == paper["id"] and valid_forum(paper["id"])})
    revision_inputs = {"manifest": manifest, "schema": schema}
    if review_forums:
        revision_inputs["review_forums"] = review_forums
    arxiv_sources = arxiv_source_links(papers)
    if arxiv_sources:
        revision_inputs["arxiv_sources"] = arxiv_sources
    publication_dois = publication_doi_links(venue, year, papers, ROOT / "library/publications")
    if publication_dois:
        revision_inputs["publication_dois"] = publication_dois
    publisher_details = verified_publisher_details(venue, year, papers, publication_dois, directory=ROOT / "library")
    if publisher_details:
        revision_inputs["publisher_details"] = publisher_details
    crossref = verified_crossref_details(venue, year, papers, directory=ROOT / "library")
    if crossref:
        revision_inputs["crossref_detail_schema"] = CROSSREF_DETAIL_SCHEMA
        routes = doi_library_routes(ROOT / "library")
        for details in crossref.values():
            for ref in details.get("references", ()):
                if link := routes.get(ref.get("doi")):
                    ref["library_url"] = link
        revision_inputs["crossref_details"] = crossref
    program_topics = verified_program_topics(venue, year, papers, directory=ROOT / "library")
    if program_topics:
        revision_inputs["program_topics"] = program_topics
    related_sources = {paper["id"]: source for paper in papers
                       if (source := matched_related_source(paper, links.get(paper["id"], {})))}
    if related_sources:
        revision_inputs["related_sources"] = related_sources
    presentation_media = {paper["id"]: media for paper in papers
                          if (media := matched_related_source(paper, links.get(paper["id"], {}), field="presentation_media"))}
    if presentation_media:
        revision_inputs["presentation_media"] = presentation_media
    keyword_sources = {paper["id"]: url for paper in papers if (url := keyword_source_url(paper))}
    if keyword_sources:
        revision_inputs["keyword_sources"] = keyword_sources
    revision = hashlib.sha256(json.dumps(revision_inputs, sort_keys=True).encode()).hexdigest()
    assets.mkdir(parents=True)
    with closing(sqlite3.connect(assets / "_search.sqlite3")) as db, db:
        db.execute("CREATE TABLE papers (id TEXT PRIMARY KEY, search TEXT NOT NULL, keywords TEXT NOT NULL, keyword_search TEXT NOT NULL, title_search TEXT NOT NULL, abstract_search TEXT NOT NULL)")
        db.execute("CREATE TABLE abstracts (id TEXT PRIMARY KEY, text TEXT NOT NULL) WITHOUT ROWID")
        db.execute("CREATE TABLE authors (paper_id TEXT NOT NULL, name TEXT NOT NULL, search TEXT NOT NULL)")
        db.execute("CREATE INDEX authors_paper_id ON authors (paper_id)")
        db.execute("CREATE TABLE metadata (revision TEXT NOT NULL)")
        db.execute("INSERT INTO metadata VALUES (?)", (revision,))
        score_scales = {}
        if (venue, year) == ("neurips", 2025):
            score_scales = {"six": {"min": 1, "max": 6, "label": "主赛道及 Datasets and Benchmarks"},
                            "ten": {"min": 1, "max": 10, "label": "Position Paper Track"}}
        rows, chunks, values, reference_chunks = [], {}, [], {}
        author_preprints = 0
        for paper in papers:
            ratings = [n for n in paper["ratings"] if n is not None]
            if any(not isinstance(n, (int, float)) for n in ratings):
                raise ValueError("Non-numeric review rating")
            values.extend(ratings)
            mean = sum((Fraction(str(n)) for n in ratings), Fraction()) / len(ratings) if ratings else None
            chunk = hashlib.sha256(paper["id"].encode()).hexdigest()[:1]
            rows.append({"id": paper["id"], "title": paper["title"], "status": paper["status"],
                         "rating_mean": float(mean) if mean is not None else None, "rating_count": len(ratings),
                         "bin": f"{mean.numerator}/{mean.denominator}" if mean is not None else None,
                         "ratings_json": json.dumps(paper["ratings"]), "detail_chunk": chunk})
            if score_scales:
                track = paper.get("program_type")
                scale_key = {"Position Paper Track": "ten", "Creative AI Track": None}.get(track, "six")
                if paper["status"] == "Journal Presentation":
                    scale_key = None
                rows[-1]["score_scale_key"] = scale_key
                if ratings and (not scale_key or any(n < 1 or n > score_scales[scale_key]["max"] for n in ratings)):
                    raise ValueError(f"Score outside the scale for {paper['id']}")
            detail = {key: paper[key] for key in ["id", "abstract", "paper_url", "pdf_url", "authors"]}
            if source_url := keyword_sources.get(paper["id"]):
                detail["keywords_url"] = source_url
            unavailable_url = paper.get("unavailable_paper_url")
            if unavailable_url and detail["paper_url"] == unavailable_url:
                detail["paper_url"] = ""
            if paper["id"] in review_forums:
                detail["review_forum_id"] = review_forums[paper["id"]]
            if arxiv_url := paper.get("arxiv_url") or arxiv_sources.get(paper["id"]):
                detail["arxiv_url"] = arxiv_url
            if doi_url := publication_dois.get(paper["id"]):
                detail["doi_url"] = doi_url
            if publisher := publisher_details.get(paper["id"]):
                detail["publisher_details"] = publisher
            if record := crossref.get(paper["id"]):
                detail["crossref_details"] = {k: v for k, v in record.items() if k != "references"}
                if refs := record.get("references"):
                    ref_chunk = hashlib.sha256(paper["id"].encode()).hexdigest()[:2]
                    detail["crossref_details"].update(
                        reference_url=f"/data/{venue}/{year}/{revision}/references-{ref_chunk}.json",
                        reference_count=len(refs))
                    reference_chunks.setdefault(ref_chunk, {})[paper["id"]] = refs
            if related := related_sources.get(paper["id"]):
                detail["related_source"] = related
            if media := presentation_media.get(paper["id"]):
                detail["presentation_media"] = media
            if paper.get("title_aliases"):
                detail["title_aliases"] = paper["title_aliases"]
            reading_abstract = paper["abstract"] or paper.get("preprint_abstract", "")
            if paper["abstract"] and is_author_preprint(paper.get("abstract_source", "")):
                rows[-1]["preprint_preview"] = True
                author_preprints += 1
            if not paper["abstract"] and reading_abstract:
                rows[-1]["preprint_preview"] = True
                detail.update({key: paper[key] for key in ("preprint_abstract", "preprint_source", "preprint_url")})
            if not reading_abstract and paper.get("external_abstract"):
                rows[-1]["external_abstract"] = detail["external_abstract"] = paper["external_abstract"]
            if paper.get("program_type"):
                rows[-1]["program_type"] = detail["program_type"] = paper["program_type"]
            if paper.get("program_topics"):
                detail["program_topics"] = paper["program_topics"]
            elif paper["id"] in program_topics:
                detail.update(program_topics[paper["id"]])
            if detail.get("program_topics"):
                rows[-1]["official_topics"] = detail["program_topics"]
            if ((program_url := paper.get("program_url")) and program_url.startswith("https://")
                    and program_url not in (paper["paper_url"], unavailable_url)):
                detail["program_url"] = program_url
            if (report_url := paper.get("challenge_report_url", "")).startswith("https://openaccess.thecvf.com/content/"):
                detail["challenge_report_url"] = report_url
            abstract_url = paper.get("abstract_url")
            if not abstract_url and paper["abstract"] and paper.get("abstract_source") == OPENALEX_JOURNAL_ABSTRACT:
                abstract_url = openalex_doi_url(paper.get("doi"))
            if abstract_url:
                detail["abstract_source"] = paper.get("abstract_source", "摘要来源")
                if abstract_url != unavailable_url:
                    detail["abstract_url"] = abstract_url
            if paper.get("rating_archive"):
                detail["rating_archive"] = paper["rating_archive"]
            detail["reviews_json"] = json.dumps(paper["reviews"], ensure_ascii=False)
            chunks.setdefault(chunk, {})[paper["id"]] = detail
            titles = "\n".join([paper["title"], *paper.get("title_aliases", ())])
            db.execute("INSERT INTO papers VALUES (?, ?, ?, ?, ?, ?)", (paper["id"], (titles + "\n" + reading_abstract).lower(),
                       paper["keywords"], keyword_search_text(paper["keywords"]), keyword_search_text(titles), keyword_search_text(reading_abstract)))
            db.execute("INSERT INTO abstracts VALUES (?, ?)", (paper["id"], reading_abstract))
            db.executemany("INSERT INTO authors VALUES (?, ?, ?)", [(paper["id"], name, keyword_search_text(name)) for name in paper["authors"]])
    for chunk, data in chunks.items():
        write_json(assets / f"{chunk}.json", data)
    # Observed values are not asserted to be the complete official scale.
    scale = {"min": min(values) if values else 0, "max": max(values) if values else 10}
    if (venue, year) == ("neurips", 2026) and values and all(1 <= value <= 6 for value in values):
        scale = {"min": 1, "max": 6}
    label, kind, name, homepage = VENUES[venue]
    source_label = manifest.get("source_label", "Crossref 出版机构登记元数据" if kind == "journal" or papers else "公开来源检查")
    if manifest.get("program_supplement"):
        source_label += "、会议官方日程"
    coverage = (f"已收录 {len(papers):,} 篇；站内摘要 {manifest['abstract_count']:,} 篇、公开作者 {manifest['author_count']:,} 篇、Keywords {manifest['keyword_count']:,} 篇。"
                if papers else manifest["message"])
    if author_preprints:
        coverage += f" 上述摘要中有 {author_preprints:,} 篇源自作者预印本。"
    if manifest.get("preprint_abstract_count"):
        coverage += f" 另有 {manifest['preprint_abstract_count']:,} 篇提供作者稿摘要。"
    if manifest.get("external_abstract_count"):
        coverage += f" 另有 {manifest['external_abstract_count']:,} 篇仅提供外部摘要入口。"
    missing_abstracts = sum(not (paper["abstract"] or paper.get("preprint_abstract") or paper.get("external_abstract"))
                            for paper in papers if paper["status"] not in PUBLICATION_NOTICE_STATUSES)
    if missing_abstracts:
        coverage += f" {missing_abstracts:,} 篇尚未收录摘要或外部摘要入口。"
    notices = sum(paper["status"] in PUBLICATION_NOTICE_STATUSES for paper in papers)
    if notices:
        coverage += f" 收录记录中含 {notices:,} 条出版通知或编辑文章。"
    coverage += " 审稿评分及正文只在来源提供时展示；不以录用结果推测评分。"
    if manifest.get("coverage_note"):
        coverage += " " + manifest["coverage_note"]
    if retained := manifest.get("retained_publication_count"):
        coverage += f" {retained:,} 篇沿用上次核实的年份，等待核对最新出版登记。"
    if kind == "journal":
        coverage += " 年份使用 Crossref 的 published/issued 年；Early Access 与卷期年份可能不同。"
    if values:
        coverage += " 评分范围为当前快照中的观测值，不代表完整官方量表。"
    for key, values_by_id in reference_chunks.items():
        write_json(assets / f"references-{key}.json", values_by_id)
    write_json(assets / "manifest.json", manifest)
    return {"id": f"dashboard:paperreading-{venue}-{year}", "title": "PaperReading", "surface": "dashboard",
            "status": "reviewed", "buildStatus": "complete", "generatedAt": manifest["retrieved_at"], "filters": [],
            "iclr": {"venue": venue, "year": year, "label": label, "kind": kind, "conference": f"{label} {year}",
                     "homepage": homepage, "datasetStatus": manifest["status"], "coverageMessage": coverage,
                     "ratingScale": scale, **({"scoreScales": score_scales} if score_scales else {}), "exactScores": True, "authorPaperCount": manifest["author_count"],
                     "keywordPaperCount": manifest.get("keyword_count"),
                     "reviewFields": [key for key in FIELDS if any(r.get(key) is not None for p in papers for r in p["reviews"])],
                     "retrievedAt": manifest["retrieved_at"], "source": source_label,
                     "officialCoverageVerified": manifest.get("official_coverage_verified", False),
                     "revision": revision, "detailBase": f"/data/{venue}/{year}/{revision}/"},
            "queries": {"papers": {"rows": rows, "payloadColumns": ["ratings_json"],
                "source": {"label": f"{label} {year} · {source_label}",
                           "files": [str(path.relative_to(ROOT)), str((folder / 'manifest.json').relative_to(ROOT))],
                           "executedAt": manifest["retrieved_at"], "links": [{"label": "原始来源", "url": homepage}],
                           "caveats": [coverage] if manifest.get("official_coverage_verified") else
                               [coverage, "镜像和索引覆盖未与官方全量逐条核对；无记录不等于没有论文。"],
                           "metricDefinitions": [{"label": "论文数", "definition": "按来源记录 ID 或 DOI 去重的本地公开记录数量。"},
                                                 {"label": "平均分", "definition": "来源逐审稿人有效评分的算术平均；不补零，不从状态推断。"}]},
                "methods": [{"language": "python", "code": f"python scripts/sync_library.py --venues {venue} --years {year}\npython scripts/build_library.py --venues {venue} --years {year}"}]}}}


def apply_presentations(data, audit):
    presentation = dict(audit)
    if schedule_note := presentation.pop("scheduleNote", ""):
        presentation["note"] = schedule_note + (presentation.get("note") or "")
    data["iclr"]["presentations"] = presentation
    if not audit.get("authoritative"):
        return

    def key(title):
        return "".join(c for c in unicodedata.normalize("NFKC", title).lower() if c.isalnum())

    titles = {label: {key(title) for title in entries} for label, entries in audit.get("groups", {}).items()}
    ids = {label: set(entries) for label, entries in audit.get("groupIds", {}).items()}
    for row in data["queries"]["papers"]["rows"]:
        label = row["status"]
        if label not in audit["authoritative"]:
            continue
        title = key(row["title"])
        if title not in titles.get(label, ()) and row["id"] not in ids.get(label, ()):
            row["status"] = next((group for group in ("Oral", "Spotlight", "Highlight")
                                  if title in titles.get(group, ()) or row["id"] in ids.get(group, ())), "Accepted")


def clear_retired_edition(path):
    try:
        shutil.rmtree(path)
    except FileNotFoundError:
        pass
    except OSError as error:
        if error.errno not in (errno.EBUSY, errno.ENOTEMPTY):
            raise
        # NFS retains unlinked files while an existing reader still has them open.
        if not any(path.rglob(".nfs*")):
            shutil.rmtree(path)


def dashboard_bootstrap(directory):
    try:
        with (directory / "index.html").open("rb") as page:
            match = re.search(rb'<meta name="data-app-local-snapshot" content="(snapshot\.[a-f0-9]{64}\.json)">',
                              page.read(8192))
    except FileNotFoundError:
        return None
    return match[1].decode("ascii") if match else None


def dashboard_preview(snapshot):
    data = json.loads(snapshot.read_bytes())
    rows = data["queries"]["papers"]["rows"]
    scored = sum(row["rating_mean"] is not None for row in rows)
    counts = f"{len(rows):,} 篇论文" + (f" · {scored:,} 篇有评分" if scored else "")
    measured = (row for row in rows if row["rating_mean"] is not None and re.fullmatch(r"[A-Za-z0-9_-]{1,100}", row["id"]))
    papers = nlargest(5, measured, key=lambda row: row["rating_mean"])
    links = "".join(f'<li><a href="?paper={row["id"]}">{html.escape(row["title"])}</a>'
                    f'<span>{row["rating_mean"]:.2f}</span></li>' for row in papers)
    return f'''<section id="paperreading-preview" aria-labelledby="paperreading-preview-title" hidden>
<nav aria-label="论文库导航"><a href="/">← 论文库首页</a><a href="/reading-list/">待阅读</a></nav>
<h1 id="paperreading-preview-title">{html.escape(data["iclr"]["conference"])}</h1>
<p>{counts}</p>
{f'<h2>高分论文</h2><ul>{links}</ul>' if links else ''}
</section>
<style>
#paperreading-preview {{ box-sizing: border-box; width: min(100%, 1080px); padding: 12px 16px; color: var(--text); }}
#paperreading-preview a {{ color: var(--text); text-decoration: none; }}
#paperreading-preview a:hover, #paperreading-preview a:focus-visible {{ color: var(--chart-1); text-decoration: underline; }}
#paperreading-preview nav {{ display: flex; gap: 20px; margin-bottom: 24px; font-size: 14px; }}
#paperreading-preview h1 {{ font-size: 30px; margin: 0 0 10px; }}
#paperreading-preview p {{ margin: 0 0 24px; color: var(--secondary); text-align: left; }}
#paperreading-preview h2 {{ font-size: 17px; margin-bottom: 6px; }}
#paperreading-preview ul {{ list-style: none; padding: 0; margin: 0; }}
#paperreading-preview li {{ display: flex; justify-content: space-between; gap: 16px; padding: 11px 0; border-bottom: 1px solid var(--border); }}
#paperreading-preview li a {{ overflow-wrap: anywhere; }}
#paperreading-preview li span {{ flex: none; font-variant-numeric: tabular-nums; }}
</style>'''


def prepare_dashboard_delivery(folder, dist):
    """Give the local server a cacheable version of the verified dashboard."""
    path = folder / "index.html"
    online = folder / "_dashboard.html"
    assets = dist / "dashboard-assets"
    snapshot_name = dashboard_bootstrap(folder)
    snapshot = folder / snapshot_name if snapshot_name else None
    preview = snapshot is not None and snapshot.is_file() and snapshot.stat().st_size >= LARGE_SNAPSHOT_BYTES
    if online.is_file() and online.stat().st_mtime_ns >= path.stat().st_mtime_ns:
        previous = online.read_text()
        names = re.findall(r'<script defer src="/dashboard-assets/([a-f0-9]{64}\.js)"', previous)
        has_preview = '<div data-data-status><section id="paperreading-preview"' in previous
        if (preview == has_preview and len(names) == 2
                and all((assets / name).is_file() and (assets / name).stat().st_size for name in names)):
            compress(online)
            return
    original = path.read_text()
    scripts = list(re.finditer(r"<script>(.*?)</script>", original, re.S))
    runtime = re.search(r'<meta name="data-app-runtime-sha256" content="([a-f0-9]{64})">', original)
    if (len(scripts) != 2 or not runtime or "<head>" not in original or 'content="deferred-content-v1"' not in original
            or hashlib.sha256(scripts[0][1].encode()).hexdigest() != runtime[1]):
        return

    assets.mkdir(exist_ok=True)
    tags = []
    for script in scripts:
        source = script[1]
        digest = hashlib.sha256(source.encode())
        name = f"{digest.hexdigest()}.js"
        asset = assets / name
        if not asset.is_file() or asset.stat().st_size == 0:
            publish_html(asset, source)
        compress(asset, brotli=True)
        integrity = base64.b64encode(digest.digest()).decode("ascii")
        tags.append(f'<script defer src="/dashboard-assets/{name}" integrity="sha256-{integrity}"></script>')
    page = re.sub(r"<script>.*?</script>", "", original, flags=re.S)
    page = page.replace("<head>", "<head>\n" + "\n".join(tags), 1)
    if preview:
        status = '<div data-data-status role="status">Loading dashboard…</div>'
        page = page.replace(status, '<div data-data-status>' + dashboard_preview(snapshot) + '''
<p role="status">正在加载筛选和完整论文列表…</p>
</div>
<script>
try {
  if (!history.state?.paperreadingFilters && localStorage.getItem("paperreading.hide-read.v1") !== "1") {
    document.getElementById("paperreading-preview").hidden = false;
  }
} catch { /* Wait for the full dashboard when saved preferences are unavailable. */ }
</script>''', 1)
    publish_html(online, page)
    compress(online)


def intact_build(dist, target, fingerprint):
    try:
        stamp = json.loads((target / "authored-build.json").read_text())
        paths = [dist / path for path in stamp["requiredFiles"]]
        return (stamp["inputSha256"] == fingerprint
                and bool(paths) and all(path.is_file() and path.stat().st_size > 0 for path in paths))
    except (FileNotFoundError, KeyError, ValueError, TypeError):
        return False


def render_program_archive(edition, label, data, links):
    source = data["source"]
    if not source.startswith("https://"):
        raise ValueError("Expected an HTTPS programme source")
    original = data["archive"]
    captured = datetime.fromisoformat(original["retrieved_at"]).date()
    sessions, known, anchors = [], {}, set()
    base = f"/{edition}/"
    for session in data["sessions"]:
        start, end = (datetime.fromisoformat(session[key]) for key in ("start", "end"))
        if start.tzinfo is None or end.tzinfo is None or start >= end:
            raise ValueError("Invalid archived session time")
        kind = session["label"]
        title = html.escape(session["code"] + " · " + session["title"])
        rooms = html.escape("、".join(session["rooms"]))
        entries = []
        for paper in session["papers"]:
            key, event = paper["id"], paper["event"]
            if not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", key) or type(event) is not int:
                raise ValueError("Invalid paper or event ID")
            anchor = f"event-{event}"
            if (kind, key) in known or anchor in anchors:
                raise ValueError("Duplicate archived presentation")
            known[kind, key] = base + f"program.html#{anchor}"
            anchors.add(anchor)
            entries.append(f'<li><span class="program-anchor" id="{anchor}"></span>'
                           f'<a href="{base}?paper={key}">{html.escape(paper["title"])}</a></li>')
        sessions.append(f'<section><h2>{title}</h2>'
                        f'<p>{html.escape(kind)} · {start:%Y-%m-%d %H:%M}–{end:%H:%M} '
                        f'(UTC{start.isoformat()[-6:]}) · {rooms}</p><ul>{"".join(entries)}</ul></section>')
    if known != links:
        raise ValueError("Programme archive does not match the published presentation links")
    heading = html.escape(label) + " · 日程存档"
    return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{heading} | PaperReading</title><link rel="stylesheet" href="/library.css">
<style>
main {{ padding-bottom: 40px }}
header {{ margin-bottom: 18px; padding-top: 24px }}
header a, section a {{ color: var(--accent) }}
header h1 {{ margin: 10px 0 6px }}
section {{ position: relative; background: var(--surface); border: 1px solid var(--border); border-radius: 10px; margin: 12px 0; padding: 15px 20px }}
section h2 {{ font-size: 18px; margin-bottom: 4px }}
section p, header p {{ color: var(--secondary); margin-bottom: 8px }}
section ul {{ padding-left: 18px; margin: 0 }}
section li {{ padding: 5px }}
.program-anchor {{ position: absolute; inset-block-start: 0; scroll-margin: 20px }}
section li:has(.program-anchor:target) {{ background: var(--soft); outline: 2px solid var(--accent); border-radius: 4px }}
</style></head><body><main><header>
<a href="{base}">← {html.escape(label)}</a>
<h1>{heading}</h1>
<p>以下为站内保存的官方展示日程，时间为场次时间。归档于 {captured}。 <a href="{html.escape(source)}">官方日程 ↗</a></p>
</header>{"".join(sessions)}</main></body></html>"""


def build_one(venue, year, project=None, builder=None):
    dist = WEB / "dist"
    with edition_publication(dist, venue, year) as edition:
        publish_edition(venue, year, project, builder)
        try:
            indexes, chunks, savings = compact_edition(dist, edition, apply=True)
        except (OSError, ValueError) as exc:
            print(f"Snapshot archive deferred for {venue} {year}: {exc}", file=sys.stderr, flush=True)
        else:
            if indexes or chunks:
                print(f"Archived {indexes} indexes and {chunks} detail chunks for {venue} {year}, "
                      f"saved {savings / 2**20:.1f} MiB", flush=True)


def publish_edition(venue, year, project, builder):
    dist = WEB / "dist"
    target = dist / venue / str(year)
    digest = hashlib.sha256()
    statistics = json.loads((ROOT / "library/conference-statistics.json").read_text())
    edition_statistics = statistics.get(f"{venue}/{year}")
    digest.update(json.dumps(edition_statistics, sort_keys=True).encode())
    notice_path = ROOT / "library/abstracts" / f"{venue}-publisher-notices.jsonl"
    notices = {}
    if notice_path.is_file():
        for line in notice_path.read_text().splitlines():
            note = json.loads(line)
            if note["venue"] == venue and note["year"] == year and note["abstract_status"] == "publisher_page_without_abstract":
                notices[note["id"]] = note["source_url"]
    digest.update(json.dumps(notices, sort_keys=True).encode())
    policy = review_policy(venue, year)
    digest.update(json.dumps(policy, sort_keys=True).encode())
    review_coverage = None
    coverage_path = ROOT / "library/review-coverage/editions.json"
    if policy["code"] in {"open_discussion", "accepted_and_opt_in"} and coverage_path.is_file():
        coverage_report = json.loads(coverage_path.read_text())
        record = next((row for row in coverage_report["editions"] if (row["venue"], row["year"]) == (venue, year)), None)
        if record and record["papers"]:
            review_coverage = {key: record[key] for key in
                               ("papers", "with_text", "checked_empty", "without_verified_result", "review_notes")}
            review_coverage.update(checked_at=record.get("checked_at", coverage_report["checked_at"]),
                                   journal_presentations=record.get("journal_presentations", 0))
            if record.get("latest_text_cache_date"):
                review_coverage["latest_text_cache_date"] = record["latest_text_cache_date"]
            for key in ("reproduction_presentations", "demo_presentations"):
                if record.get(key):
                    review_coverage[key] = record[key]
            if record.get("tracks"):
                review_coverage["tracks"] = record["tracks"]
    digest.update(json.dumps(review_coverage, sort_keys=True).encode())
    edition = f"{venue}/{year}"
    calendar_path = ROOT / "library/edition-notices.json"
    availability = json.loads(calendar_path.read_text()).get(edition) if calendar_path.exists() else None
    digest.update(json.dumps(availability, sort_keys=True).encode())
    recognition = {}
    for source in sorted((ROOT / "library/presentations").glob("*.json")):
        record = json.loads(source.read_text()).get(edition)
        if record is not None:
            if recognition:
                raise ValueError(f"Duplicate presentation audit for {edition}")
            recognition = record
    digest.update(json.dumps(recognition, sort_keys=True).encode())
    program_links = {(label, paper): url for label, evidence in recognition.get("groupEvidence", {}).items()
                     for paper, url in evidence.items() if url.startswith(f"/{edition}/program.html#")}
    archive_data = None
    if program_links:
        source = ROOT / "library" / edition / "program-schedule.json"
        raw_archive = source.read_bytes()
        digest.update(raw_archive)
        archive_data = json.loads(raw_archive)
    inputs = [*sorted((WEB / "src/content").rglob("*")), Path(__file__), ROOT / "tools/reader/index.mjs",
              ROOT / "scripts/build_iclr_web.py", ROOT / "scripts/paper_keywords.py", ROOT / "scripts/paper_venues.py"]
    inputs.extend(ROOT / "scripts" / name for name in ("abstract_backfill.py", "paper_links.py", "paper_topics.py", "publication_details.py", "search_index.py",
                                                        "snapshot_abstracts.py"))
    inputs.append(ROOT / f"library/paper-links/{venue}-{year}.json")
    inputs.append(ROOT / f"library/publication-details/{venue}-{year}.jsonl")
    crossref_path = ROOT / f"library/crossref-details/{venue}-{year}.jsonl"
    inputs.append(crossref_path)
    if crossref_path.is_file():
        digest.update(f"crossref-detail-schema={CROSSREF_DETAIL_SCHEMA}".encode())
        digest.update(json.dumps(doi_library_routes(ROOT / "library"), sort_keys=True).encode())
    inputs.append(ROOT / f"library/{venue}/{year}/program-topics.jsonl")
    inputs.append(ROOT / f"library/publications/{venue}-{year}-dois.jsonl")
    inputs.append(ROOT / f"iclr{year}/manifest.json" if venue == "iclr" and year in (2026, 2027) else ROOT / "library" / venue / str(year) / "manifest.json")
    if venue == "iclr" and year in (2026, 2027):
        inputs.append(ROOT / f"library/iclr/{year}/program-titles.jsonl")
    for path in inputs:
        if path.is_file():
            digest.update(str(path.relative_to(ROOT)).encode());digest.update(path.read_bytes())
    # A manifest match cannot conceal a missing or modified normalized export.
    source = ROOT / (f"iclr{year}" if venue == "iclr" and year in (2026, 2027) else f"library/{venue}/{year}")
    manifest = json.loads((source / "manifest.json").read_text())
    expected = manifest.get("sha256") or manifest.get("output_sha256", {}).get("papers.jsonl")
    if expected and hashlib.sha256((source / "papers.jsonl").read_bytes()).hexdigest() != expected:
        raise ValueError("Normalized paper snapshot checksum mismatch")
    fingerprint = digest.hexdigest()
    if intact_build(dist, target, fingerprint):
        print(f"Unchanged {venue} {year}", flush=True)
        return
    with tempfile.TemporaryDirectory(prefix="library-build-", dir=ROOT / ".runtime") as temp:
        temporary = Path(temp)
        assets = temporary / "assets"
        if venue == "iclr" and year in (2026, 2027):
            data = iclr_snapshot(year, assets)
            data["id"] = ARTIFACT_IDS[year]
            data["iclr"].update(venue="iclr", label="ICLR", kind="conference")
        else:
            data = snapshot(venue, year, assets)
        apply_presentations(data, recognition)
        data["iclr"]["reviewPolicy"] = policy
        if review_coverage and review_coverage["papers"] == len(data["queries"]["papers"]["rows"]):
            data["iclr"]["reviewCoverage"] = review_coverage
        if data["iclr"].get("datasetStatus") == "unavailable":
            if availability:
                data["iclr"]["availabilityNotice"] = availability
            elif data["iclr"].get("kind") == "journal" and manifest.get("api_reported_count") == 0:
                journal_url = next((s["url"] for s in manifest.get("sources", [])
                                    if s["url"].startswith("https://api.crossref.org/journals/")), None)
                if journal_url:
                    data["iclr"]["availabilityNotice"] = {
                        "label": "登记库暂无记录",
                        "description": f"快照检查时，Crossref 尚无该刊 {year} 年的论文登记记录。",
                        "url": journal_url,
                    }
        if notices:
            data["iclr"]["publisherAbstractNotices"] = notices
        data["iclr"]["officialSubmissionCount"] = None
        if edition_statistics:
            data["iclr"]["statisticsSources"] = edition_statistics["sources"]
            field = ("reportedSubmissionCount" if edition_statistics.get("participant_reported_submissions")
                     else "officialSubmissionCount")
            # A screened subset does not establish the overall submission count.
            if edition_statistics["submitted"] is not None and edition_statistics.get("submitted_label") != "送审":
                data["iclr"][field] = edition_statistics["submitted"]
            elif approximate := edition_statistics.get("approximate_counts"):
                data["iclr"]["reportedSubmissionCount"] = approximate["submitted"]
            rows = data["queries"]["papers"]["rows"]
            counts = {"paperCount": len(rows), **decision_counts(rows, edition_statistics)}
            _, scope = conference_count_display(counts, data["iclr"].get("source", ""))
            coverage = data["iclr"].get("coverageMessage", "")
            data["iclr"]["coverageMessage"] = f"{coverage} {scope.rstrip('。')}。".strip()
        if (availability and availability.get("show_when_available")
                and data["iclr"].get("datasetStatus", "existing") in {"available", "existing"}):
            coverage = data["iclr"].get("coverageMessage", "")
            data["iclr"]["coverageMessage"] = f"{coverage} {availability['description']}".strip()
            data["iclr"]["coverageNoticeSource"] = {"label": availability["label"], "url": availability["url"]}
        previous = json.loads((WEB / "src/data.json").read_text())
        if "exportPreferences" in previous:
            data["exportPreferences"] = previous["exportPreferences"]
        if project is None:
            project = temporary / "project"
            shutil.copytree(WEB, project, copy_function=os.link, ignore=shutil.ignore_patterns("dist", "node_modules", ".data-app-offline", ".git"))
        write_json(project / "src/data.json", data)
        subprocess.run(["node", str(builder or installed_builder()), "build", "--project-dir", str(project), "--separate-data"], check=True, stdout=subprocess.DEVNULL)
        subprocess.run(["node", "--disable-warning=ExperimentalWarning", str(ROOT / "tools/reader/index.mjs"),
                        str(project / "src/data.json"), str(assets), str(project / "dist/_reader.sqlite3")], check=True)
        ready = project / "dist"
        bootstrap = dashboard_bootstrap(ready)
        if not bootstrap or not (ready / bootstrap).is_file():
            raise ValueError("Compiled dashboard is missing its data snapshot")
        previous_bootstrap = dashboard_bootstrap(target)
        if previous_bootstrap == bootstrap:
            previous_bootstrap = next((path.name for path in target.glob("snapshot.*.json")
                                       if path.name != bootstrap and re.fullmatch(r"snapshot\.[a-f0-9]{64}\.json", path.name)), None)
        if previous_bootstrap:
            for suffix in ("", ".gz", ".br"):
                previous_file = target / (previous_bootstrap + suffix)
                if previous_file.is_file():
                    os.link(previous_file, ready / previous_file.name)
        required = [target / name for name in ("index.html", "_reader.sqlite3", bootstrap)]
        if archive_data is not None:
            archive_html = render_program_archive(edition, f"{VENUES[venue][0]} {year}", archive_data, program_links)
            (ready / "program.html").write_text(archive_html, encoding="utf-8")
            required.append(target / "program.html")
        if assets.is_dir():
            destination = dist / "data" / venue / str(year) / data["iclr"]["revision"]
            destination.parent.mkdir(parents=True, exist_ok=True)
            required.extend(destination / asset.name for asset in assets.iterdir() if asset.is_file())
            search = destination / "_search.sqlite3"
            if (not search.is_file() or search.stat().st_size == 0) and len(data["queries"]["papers"]["rows"]) >= MIN_INDEXED_PAPERS:
                prepare_search_index(assets / search.name)
            if not destination.exists():
                compress(assets)
                reuse_latest_chunks(assets, destination.parent)
                assets.rename(destination)
            else:
                for asset in assets.iterdir():
                    published = destination / asset.name
                    if not published.is_file() or published.stat().st_size == 0:
                        asset.replace(published)
                compress(destination)
            if data["queries"]["papers"]["rows"]:
                prepare_snapshot_ranking(search.resolve())
        write_json(ready / "authored-build.json", {"inputSha256": fingerprint,
                   "requiredFiles": [str(path.relative_to(dist)) for path in required]})
        compress(ready)
        prepare_dashboard_delivery(ready, dist)
        target.parent.mkdir(parents=True, exist_ok=True)
        old = temporary / "old"
        retired = temporary.parent / "retired-editions"
        retired.mkdir(exist_ok=True)
        with file_lock(dist / "_edition-swap.lock"):
            try:
                if target.exists():
                    target.rename(old)
                ready.rename(target)
            except BaseException:
                if not target.exists() and old.exists():
                    old.rename(target)
                raise
        if old.exists():
            # Keep deferred cleanup outside the compiler's temporary-directory teardown.
            retired_edition = old.rename(retired / temporary.name)
            clear_retired_edition(retired_edition)
    print(f"Built {venue} {year}", flush=True)


def paper_aliases(library):
    path = library / "presentations/excluded-publication-records.jsonl"
    aliases = {}
    if path.exists():
        with path.open() as stream:
            for row in map(json.loads, stream):
                if row.get("canonical_id"):
                    prefix = f"{row['venue']}/{row['year']}/"
                    year = row.get("canonical_year", row["year"])
                    aliases[prefix + row["id"]] = f"{row['venue']}/{year}/{row['canonical_id']}"
    return aliases


def publish_katex_styles(source, assets):
    fonts = assets / "fonts"
    fonts.mkdir(exist_ok=True)
    css_path = assets / "katex.css"
    with tempfile.TemporaryDirectory(dir=assets) as directory:
        staging = Path(directory)

        def external_font(match):
            data = base64.b64decode(match[1], validate=True)
            name = hashlib.sha256(data).hexdigest()[:20] + ".woff2"
            target = fonts / name
            if not target.is_file():
                temporary = staging / name
                temporary.write_bytes(data)
                temporary.replace(target)
            return f"url(fonts/{name})"

        css = re.sub(r"url\(data:font/woff2;base64,([A-Za-z0-9+/=]+)\)", external_font, source.read_text())
        css = css.replace("WOFF2 fonts embedded for offline rendering", "WOFF2 fonts served from the local fonts directory")
        if not css_path.is_file() or css_path.read_text() != css:
            temporary = staging / css_path.name
            temporary.write_text(css)
            temporary.replace(css_path)


def portal_header(current):
    links = []
    for url, label in [("/", "论文库"), ("/search/", "全库搜索"), ("/daily-papers/", "Daily Papers"),
                       ("/reading-list/", "待阅读"), ("/history/", "阅读记录"), ("/authors/", "作者跟踪")]:
        active = ' aria-current="page"' if url == current else ""
        links.append(f'<a href="{url}"{active}>{label}</a>')
    return ('<header class="topbar"><a class="brand" href="/"><span class="brand-icon" aria-hidden="true">'
            'P<span>r</span></span>PaperReading</a><nav aria-label="主导航">' + "".join(links) + '</nav></header>')


def directory_cell(entry, year, notices):
    missing = '<span class="edition-empty"><span aria-hidden="true">—</span><span class="sr-only">暂无本地论文</span></span>'
    if entry is None:
        return f'<td data-year="{year}">{missing}</td>'
    count, venue = entry["paperCount"], entry["venue"]
    note = scope = ""
    if entry["kind"] != "journal" and (count or entry.get("statistics")):
        public = notices.get(f"{venue}/{year}", {}).get("public_submissions")
        value, scope = conference_count_display(entry, "镜像" if public and "镜像" in public.get("label", "") else "", public_submissions=public)
        if count and "<span>收录</span>" not in value:
            note = f'<small class="edition-note">库内收录 {count:,}</small>'
        elif count:
            value = value.replace("<span>收录</span>", "<span>库内收录</span>")
        stats = entry.get("statistics") or {}
        if (stats and entry["totalPaperCount"] and entry["acceptedPaperCount"] is not None
                and not stats.get("participant_reported_submissions") and not stats.get("author_reported_statistics")):
            rate = entry["acceptedPaperCount"] / entry["totalPaperCount"]
            label = "送审录取率" if stats.get("submitted_label") == "送审" else "录取率"
            note = f'<small class="edition-note">{label} {rate:.2%} · 库内收录 {count:,}</small>'
        if not count:
            note = '<small class="edition-note">暂无逐篇记录</small>'
    elif count:
        value = f'<span>库内收录</span> {count:,}'
    elif entry["status"] == "not_held":
        value = "本年不举办"
    else:
        # Empty editions are small. Preserve the notice on the published year page,
        # including publisher notices that are not in edition-notices.json.
        folder = WEB / "dist" / venue / str(year)
        build = json.loads((folder / "data-app-build.json").read_bytes())
        meta = json.loads((folder / build["snapshot"]["path"]).read_bytes())["iclr"]
        value = html.escape(meta.get("availabilityNotice", {}).get("label", "暂未获取"))
    readable = " data-readable" if count else ""
    label = html.escape(entry["conference"])
    tip = f' title="{html.escape(scope)}"' if scope else ""
    return (f'<td data-year="{year}"{readable}><a class="edition-link"{tip} href="/{venue}/{year}/">'
            f'<span class="sr-only">{label} {year} · </span><span class="edition-value">{value}{note}</span>'
            f'<span class="edition-arrow" aria-hidden="true">→</span></a>{"" if count else missing}</td>')


def publish_portal_pages(entries, aliases):
    years = list(reversed(YEARS))
    editions = {(entry["venue"], entry["year"]): entry for entry in entries}
    notices = json.loads((ROOT / "library/edition-notices.json").read_bytes())
    rows = []
    for venue, (label, kind, name, homepage) in VENUES.items():
        kind_label = {"conference": "会议", "journal": "期刊", "workshop": "Workshop"}[kind]
        cells = "".join(directory_cell(editions.get((venue, year)), year, notices) for year in years)
        rows.append(f'<tr data-kind="{kind}"><th scope="row"><div class="venue-heading">'
                    f'<span class="venue-label">{html.escape(label)}</span><span class="venue-kind">{kind_label}</span>'
                    f'<a class="venue-site" href="{html.escape(homepage)}" target="_blank" rel="noopener noreferrer" '
                    f'aria-label="{html.escape(label)} 官方网站（新窗口）">官网 <span aria-hidden="true">↗</span></a></div>'
                    f'<span class="venue-name">{html.escape(name)}</span></th>{cells}</tr>')
    template = (WEB / "portal/index.html").read_text()
    template = template.replace("__PORTAL_HEADER__", portal_header("/"))
    template = template.replace("__VENUE_COUNT__", str(len(VENUES)))
    for kind in ("conference", "journal", "workshop"):
        template = template.replace(f"__{kind.upper()}_COUNT__", str(sum(v[1] == kind for v in VENUES.values())))
    template = template.replace("__YEAR_OPTIONS__", "".join(f"<option>{year}</option>" for year in years))
    template = template.replace("__YEAR_HEADERS__", "".join(f'<th scope="col" data-year="{year}">{year}</th>' for year in years))
    dist = WEB / "dist"
    pages = {"index.html": template.replace("__VENUE_ROWS__", "\n".join(rows))}

    # The single-paper template still has placeholders for the server to expand.
    inline_aliases = (json.dumps(aliases, ensure_ascii=False, separators=(",", ":"))
                      .replace("<", r"\u003c").replace("__", r"\u005f\u005f"))
    for source, destination, current in [("paper-reader.html", "_paper-reader.html", None),
                                         ("edition.html", "_edition.html", "/"),
                                         ("authors.html", "authors/index.html", "/authors/"),
                                         ("history.html", "history/index.html", "/history/"),
                                         ("reading-list.html", "reading-list/index.html", "/reading-list/"),
                                         ("daily-papers.html", "daily-papers/index.html", "/daily-papers/"),
                                         ("search.html", "search/index.html", "/search/")]:
        page = (WEB / "portal" / source).read_text().replace("__PORTAL_HEADER__", portal_header(current))
        if current == "/search/":
            for key, choices in OPTIONS.items():
                def option(value):
                    return f'<option value="{value}">{html.escape(choices[value])}</option>'
                options = "".join(map(option, choices))
                if key == "area":
                    options = "".join(f'<optgroup label="{label}">{"".join(map(option, group))}</optgroup>'
                                      for label, group in AREA_GROUPS.items())
                page = page.replace(f"__{key.upper()}_OPTIONS__", options)
            page = page.replace("__YEAR_OPTIONS__", "".join(f"<option>{year}</option>" for year in years))
        pages[destination] = page.replace("__PAPER_ALIASES__", inline_aliases)
    for destination, content in pages.items():
        output = dist / destination
        output.parent.mkdir(exist_ok=True)
        if not output.is_file() or output.read_bytes() != content.encode("utf-8"):
            publish_html(output, content)
        compress(output, brotli=destination == "index.html")
    for asset in ["library.css", "reading-state.mjs", "portal.js", "authors.js", "reading-list.js", "paper-title.mjs",
                  "daily-papers.js", "history.js", "search.js", "saved-topics.mjs"]:
        source, output = WEB / "portal" / asset, dist / asset
        if not output.is_file() or source.read_bytes() != output.read_bytes():
            publish_asset(source, output)
        compress(output)


def portal():
    entries, datasets = [], []
    aliases = paper_aliases(ROOT / "library")
    write_json(WEB / "dist/paper-aliases.json", aliases)
    statistics = json.loads((ROOT / "library/conference-statistics.json").read_text())
    for venue, (label, kind, _, _) in VENUES.items():
        for year in reversed(YEARS):
            folder = WEB / "dist" / venue / str(year)
            if not folder.exists():
                continue
            prepare_dashboard_delivery(folder, WEB / "dist")
            build = json.loads((folder / "data-app-build.json").read_text())
            data = json.loads((folder / build["snapshot"]["path"]).read_text())
            meta, rows = data["iclr"], data["queries"]["papers"]["rows"]
            datasets.append(({**meta, "venue": venue, "year": year}, rows))
            entry = {"conference": label, "venue": venue, "kind": kind, "year": year, "paperCount": len(rows),
                     "status": meta.get("datasetStatus", "available"), "reviewCount": sum(r["rating_count"] for r in rows),
                     "url": f"/{venue}/{year}/"}
            entry.update(decision_counts(rows, statistics.get(f"{venue}/{year}")))
            entries.append(entry)
    coverage = build_library_index(WEB / "dist", entries)
    for entry in entries:
        entry["coverage"] = coverage[f"{entry['venue']}/{entry['year']}"]
    publish_portal_pages(entries, aliases)
    tools = ROOT / "tools/reader"
    if not (tools / "node_modules/esbuild/package.json").is_file():
        subprocess.run(["npm", "ci", "--prefix", str(tools), "--no-audit", "--no-fund"], check=True)
    with tempfile.TemporaryDirectory(dir=WEB / "dist") as staging:
        subprocess.run(["node", str(tools / "build.mjs"), staging], check=True)
        for name in ["reader.js", "reader.css", "edition.js", "edition.css"]:
            (Path(staging) / name).replace(WEB / "dist" / name)
    author_assets = WEB / "dist/author-assets"
    author_assets.mkdir(exist_ok=True)
    katex_source = WEB / "src/content/assets/katex"
    for asset in ["katex.mjs", "LICENSE"]:
        publish_asset(katex_source / asset, author_assets / asset)
    publish_katex_styles(katex_source / "katex.css", author_assets)
    for name in ("katex-loader.mjs", "katex-runtime.js"):
        publish_asset(WEB / "portal" / name, author_assets / name)
    publish_asset(WEB / "src/content/dashboard/abstract-math.mjs", author_assets / "abstract-math.mjs")
    publish_asset(WEB / "src/content/shared/copy-text.mjs", author_assets / "copy-text.mjs")
    for asset in ("paper-reading-state.mjs", "personal-backup.mjs"):
        publish_asset(WEB / "src/content/shared" / asset, author_assets / asset)
    publish_asset(WEB / "src/content/shared/reading-group-menu.mjs", author_assets / "reading-group-menu.mjs")
    write_json(WEB / "dist/catalog.json", {"title": "PaperReading", "datasets": entries})
    refresh_daily_feed(ROOT / "library", WEB / "dist", datetime.now(timezone.utc).date())
    build_tracking(WEB / "dist", datasets, paper_aliases=aliases)
    # Each edition compresses its own build and data. The portal owns only these entries.
    for path in (WEB / "dist").iterdir():
        if path.is_file() or path.name in {"authors", "reading-list", "history", "daily-papers", "author-assets"}:
            compress(path, brotli=path.name == "index.html")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--venues", nargs="+", choices=list(VENUES), default=list(VENUES))
    parser.add_argument("--years", nargs="+", type=int, choices=YEARS, default=YEARS)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--portal-only", action="store_true")
    mode.add_argument("--portal-pages-only", action="store_true",
                      help="Rebuild portal templates, CSS and plain JS from the published catalog and aliases")
    args = parser.parse_args()
    with file_lock(ROOT / ".runtime/catalog.lock"):
        build(args)


def build(args):
    if args.portal_pages_only:
        dist = WEB / "dist"
        catalog, aliases = dist / "catalog.json", dist / "paper-aliases.json"
        if not catalog.is_file() or not aliases.is_file():
            raise SystemExit("Portal data has not been published. Build the library first.")
        publish_portal_pages(json.loads(catalog.read_bytes())["datasets"], json.loads(aliases.read_bytes()))
        return
    for edition in (ROOT / ".runtime/retired-editions").glob("library-build-*"):
        clear_retired_edition(edition)
    if not args.portal_only:
        with tempfile.TemporaryDirectory(prefix="library-compiler-", dir=ROOT / ".runtime") as directory:
            project = Path(directory) / "project"
            shutil.copytree(WEB, project, copy_function=os.link, ignore=shutil.ignore_patterns("dist", "node_modules", ".data-app-offline", ".git"))
            for venue in args.venues:
                for year in args.years:
                    build_one(venue, year, project)
    portal()


if __name__ == "__main__":
    main()
