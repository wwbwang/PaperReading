"""Match official and archived ICLR 2026 presentations to main-track records."""
import argparse
import csv
import hashlib
import io
import json
import re
import sys
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.paper_links import openreview_id, verified_links
from scripts.sync_library import DATA, ROOT, Cache, write_json
from scripts.sync_neurips_program import title_key

INDEX = "https://iclr.cc/virtual/2026/papers.html?layout=mini"
SCHEDULE = "https://iclr.cc/static/virtual/data/iclr-2026-orals-posters.json"
MAIN_TRACK = "https://openreview.net/group?id=ICLR.cc/2026/Conference"
ARCHIVE = (
    "https://raw.githubusercontent.com/naufalso/ICLR-2026-Explorer/"
    "627cdcfc16997a512c80fde7610b5a5896340b16/data/iclr2026/papers.csv"
)
ARCHIVE_SHA256 = "4a7f58e95d99cb3d5590b1d5c38bbe6f4fc7ee820187986c56b900392208c8c7"
# The captured page times agree with the UTC−07:00 schedule timestamps for the same boards.
ARCHIVE_OFFSET = "-07:00"
ORAL_ACCEPTANCE_FORUM = "m04JJNeRK6"
ORAL_ACCEPTANCE_SOURCE = "https://cmu-l3.github.io/iclr-2026/#lean-hammer-title"
BOARD = re.compile(r"Pavilion [34] (?:P[34]-#|#P[34]-)\d+")
PAPER_PAGE = re.compile(r"https://iclr\.cc/virtual/2026/poster/\d+")
POSTER_BOARD = re.compile(r"P[34]-#\d+")
SCHEDULE_PAGE = re.compile(r"/virtual/2026/(poster|oral)/\d+")


def rows_from(path):
    with path.open() as stream:
        return list(map(json.loads, stream))


def match_posters(archive, papers, aliases):
    by_title = defaultdict(set)
    by_page = {}
    for paper_id, paper in papers.items():
        record = aliases.get(paper_id, {})
        for title in [paper["title"], record.get("title", ""), *record.get("aliases", [])]:
            if title:
                by_title[title_key(title)].add(paper_id)
        if url := record.get("schedule_url"):
            by_page[url] = paper_id

    matches = {}
    for event in csv.DictReader(io.StringIO(archive.decode("utf-8"))):
        page = event["paper_url"]
        if (event["source_list_url"] != INDEX or event["session_type"] != "Poster"
                or event["schedule_source"] != "detail_page"
                or not PAPER_PAGE.fullmatch(page) or not BOARD.fullmatch(event["room"])
                or not all(event[field] for field in ("session_date", "session_start", "session_end"))):
            continue
        candidates = by_title[title_key(event["title"])]
        paper_id = by_page.get(page)
        if paper_id is None and len(candidates) == 1:
            paper_id = next(iter(candidates))
        if paper_id:
            if paper_id in matches:
                raise ValueError(f"Duplicate ICLR 2026 archived poster for {paper_id}")
            matches[paper_id] = event
    return matches


def archived_poster_program(archived, papers, metadata):
    sessions, links = [], {}
    for paper_id, row in sorted(archived.items()):
        event = int(row["paper_url"].rsplit("/", 1)[1])
        start, end = (datetime.fromisoformat(f"{row['session_date']}T{row[field]}{ARCHIVE_OFFSET}")
                      for field in ("session_start", "session_end"))
        pavilion, board = row["room"].rsplit(" ", 1)
        sessions.append({
            "label": "Poster", "code": board,
            "title": "海报场次", "start": start.isoformat(timespec="minutes"), "end": end.isoformat(timespec="minutes"),
            "rooms": [pavilion], "papers": [{"event": event, "id": paper_id, "title": papers[paper_id]["title"]}],
        })
        links[paper_id] = f"/iclr/2026/program.html#event-{event}"
    return {
        "source": INDEX,
        "archive": {**metadata, "retrieved_at": min((row["scraped_at"] for row in archived.values()),
                                                    default=metadata["retrieved_at"])},
        "sessions": sessions,
    }, links


def match_official_schedule(schedule, papers):
    events = schedule["results"]
    if schedule.get("next") is not None or schedule.get("count") != len(events):
        raise ValueError("Incomplete ICLR 2026 schedule")
    posters, orals = {}, []
    for event in events:
        if not event.get("visible") or event.get("sourceurl") != MAIN_TRACK:
            continue
        kind = event.get("event_type")
        page = event.get("virtualsite_url") or ""
        if kind not in {"Oral", "Poster"} or not SCHEDULE_PAGE.fullmatch(page) or f"/{kind.lower()}/" not in page:
            continue
        if kind == "Poster":
            posters[event["id"]] = event
        elif event.get("starttime") and event.get("endtime"):
            orals.append(event)

    evidence = {"Poster": {}, "Oral": {}}
    poster_pages = {}
    for event in posters.values():
        forum = openreview_id(event.get("paper_url"))
        if forum not in papers:
            continue
        page = "https://iclr.cc" + event["virtualsite_url"]
        if forum in poster_pages and poster_pages[forum] != page:
            raise ValueError(f"Duplicate ICLR 2026 poster page for {forum}")
        poster_pages[forum] = page
        if POSTER_BOARD.fullmatch(event.get("poster_position") or "") and event.get("starttime") and event.get("endtime"):
            evidence["Poster"][forum] = page

    for event in orals:
        # Oral events can carry synthetic OpenReview IDs. Their related poster
        # events retain the submission's real forum, even without a board.
        related = [event, *(posters[key] for key in event.get("related_events_ids", []) if key in posters)]
        forums = {openreview_id(row.get("paper_url")) for row in related}
        candidates = forums & papers.keys()
        if len(candidates) != 1:
            continue
        forum = candidates.pop()
        if papers[forum]["status"] == "Oral":
            evidence["Oral"][forum] = "https://iclr.cc" + event["virtualsite_url"]
    return evidence, poster_pages


def write_unassigned_poster_pages(pages, assigned, links):
    for forum, record in links.items():
        if forum in assigned or forum not in pages:
            record.pop("unassigned_poster_url", None)
    for forum in sorted(pages.keys() - assigned):
        links.setdefault(forum, {})["unassigned_poster_url"] = pages[forum]
    write_json(DATA / "paper-links/iclr-2026.json", {forum: record for forum, record in links.items() if record})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--refresh", action="store_true", help="Fetch the current official schedule")
    args = parser.parse_args()
    directory = DATA / "iclr/2026"
    schedule = Cache(directory / "raw", refresh=args.refresh, keep_versions=True)
    official = schedule.json(SCHEDULE)
    archive_cache = Cache(directory / "raw")
    archive = archive_cache.get(ARCHIVE)
    if hashlib.sha256(archive).hexdigest() != ARCHIVE_SHA256:
        raise ValueError("Unexpected ICLR 2026 schedule archive checksum")
    papers = {row["id"]: row for row in rows_from(ROOT / "iclr2026/papers.jsonl")
              if row["status"] in {"Oral", "Poster"}}
    aliases = {row["id"]: row for row in rows_from(directory / "program-titles.jsonl")}
    evidence, poster_pages = match_official_schedule(official, papers)
    if not all(evidence.values()):
        raise ValueError("ICLR 2026 schedule did not match both poster and oral presentations")
    official_count = {label: len(links) for label, links in evidence.items()}
    archived = {key: row for key, row in match_posters(archive, papers, aliases).items()
                if key not in evidence["Poster"]}
    program, archive_links = archived_poster_program(archived, papers, archive_cache.sources[-1])
    evidence["Poster"].update(archive_links)
    accepted_oral = ORAL_ACCEPTANCE_FORUM in papers and papers[ORAL_ACCEPTANCE_FORUM]["status"] == "Oral"
    if accepted_oral and ORAL_ACCEPTANCE_FORUM not in evidence["Oral"]:
        evidence["Oral"][ORAL_ACCEPTANCE_FORUM] = ORAL_ACCEPTANCE_SOURCE
    matches = evidence["Poster"].keys()
    write_unassigned_poster_pages(poster_pages, matches, verified_links("iclr", 2026))
    counts = Counter(row["status"] for row in papers.values())
    with_oral = sum(papers[key]["status"] == "Oral" for key in matches)
    audit_path = DATA / "presentations/ml.json"
    audits = json.loads(audit_path.read_text())
    audit = audits["iclr/2026"]
    audit["groupIds"]["Poster"] = sorted(matches)
    audit.setdefault("groupEvidence", {}).update(evidence)
    audit["groupSources"]["Poster"] = SCHEDULE
    audit["scheduleSnapshot"] = schedule.sources[-1]
    audit["sources"] = list(dict.fromkeys([*audit.get("sources", []), SCHEDULE, INDEX, ARCHIVE]))
    if accepted_oral and ORAL_ACCEPTANCE_SOURCE not in audit["sources"]:
        audit["sources"].append(ORAL_ACCEPTANCE_SOURCE)
    audit["note"] = (
        f"本地快照有 {len(papers):,} 篇主会录取，录取类别为 Oral 的有 {counts['Oral']:,} 篇、"
        f"Poster 的有 {counts['Poster']:,} 篇。按 OpenReview 论坛核对，官方结构化日程列出 "
        f"{official_count['Oral']:,} 篇口头报告和 {official_count['Poster']:,} 篇有时段及展板的海报。"
        f"另有 {len(archived):,} 篇海报可打开历史日程存档。"
        f"Poster 筛选共 {len(matches):,} 篇，含 {with_oral:,} 篇 Oral。"
        f"{len(papers) - len(matches):,} 篇录取论文尚未核实到展板。"
    )
    write_json(directory / "program-schedule.json", program)
    write_json(audit_path, audits)
    print(f"ICLR 2026: {len(matches):,} assigned posters, including {with_oral:,} Oral papers")


if __name__ == "__main__":
    main()
