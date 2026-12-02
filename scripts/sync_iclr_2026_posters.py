"""Match official and archived ICLR 2026 presentations to main-track records."""
import argparse
import csv
import hashlib
import io
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.paper_links import openreview_id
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

    matches = set()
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
            matches.add(paper_id)
    return matches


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
    for event in posters.values():
        forum = openreview_id(event.get("paper_url"))
        if (forum in papers and POSTER_BOARD.fullmatch(event.get("poster_position") or "")
                and event.get("starttime") and event.get("endtime")):
            evidence["Poster"][forum] = "https://iclr.cc" + event["virtualsite_url"]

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
    return evidence


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--refresh", action="store_true", help="Fetch the current official schedule")
    args = parser.parse_args()
    directory = DATA / "iclr/2026"
    schedule = Cache(directory / "raw", refresh=args.refresh, keep_versions=True)
    official = schedule.json(SCHEDULE)
    archive = Cache(directory / "raw").get(ARCHIVE)
    if hashlib.sha256(archive).hexdigest() != ARCHIVE_SHA256:
        raise ValueError("Unexpected ICLR 2026 schedule archive checksum")
    papers = {row["id"]: row for row in rows_from(ROOT / "iclr2026/papers.jsonl")
              if row["status"] in {"Oral", "Poster"}}
    aliases = {row["id"]: row for row in rows_from(directory / "program-titles.jsonl")}
    evidence = match_official_schedule(official, papers)
    if not all(evidence.values()):
        raise ValueError("ICLR 2026 schedule did not match both poster and oral presentations")
    archived = match_posters(archive, papers, aliases) - evidence["Poster"].keys()
    matches = evidence["Poster"].keys() | archived
    counts = Counter(row["status"] for row in papers.values())
    with_oral = sum(papers[key]["status"] == "Oral" for key in matches)
    audit_path = DATA / "presentations/ml.json"
    audits = json.loads(audit_path.read_text())
    audit = audits["iclr/2026"]
    audit["groupIds"]["Poster"] = sorted(matches)
    audit["groupEvidence"] = evidence
    audit["groupSources"]["Poster"] = SCHEDULE
    audit["scheduleSnapshot"] = schedule.sources[-1]
    audit["sources"] = list(dict.fromkeys([*audit.get("sources", []), SCHEDULE, INDEX, ARCHIVE]))
    audit["note"] = (
        f"本地快照有 {len(papers):,} 篇主会录取，录取类别为 Oral 的有 {counts['Oral']:,} 篇、"
        f"Poster 的有 {counts['Poster']:,} 篇。按 OpenReview 论坛核对，官方结构化日程列出 "
        f"{len(evidence['Oral']):,} 篇口头报告和 {len(evidence['Poster']):,} 篇有时段及展板的海报。"
        f"另保留 {len(archived):,} 篇仅在历史日程存档中有展板的海报。"
        f"Poster 筛选共 {len(matches):,} 篇，含 {with_oral:,} 篇 Oral。"
        f"{len(papers) - len(matches):,} 篇录取论文尚未核实到展板。"
    )
    write_json(audit_path, audits)
    print(f"ICLR 2026: {len(matches):,} assigned posters, including {with_oral:,} Oral papers")


if __name__ == "__main__":
    main()
