"""Verify ICLR 2025 presentation links against the official conference schedule."""
import argparse
import json
import re
import sys
from pathlib import Path
from urllib.request import build_opener

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.abstract_backfill import read_entries, title_key
from scripts.sync_library import DATA, Cache, write_json
from scripts.sync_ml_resources import presentation_identity, schedule_event

SITE = "https://iclr.cc"
SCHEDULE = SITE + "/static/virtual/data/iclr-2025-orals-posters.json"
MAIN_TRACK = "https://openreview.net/group?id=ICLR.cc/2025/Conference"


def match_schedule(papers, schedule):
    if schedule.get("next") or schedule["count"] != len(schedule["results"]):
        raise ValueError("Incomplete official ICLR 2025 schedule")
    published = {paper["id"]: paper for paper in papers if paper["status"] in {"Poster", "Oral", "Spotlight"}}
    events = {event["id"]: event for event in schedule["results"]
              if event.get("sourceurl") == MAIN_TRACK and event.get("event_type") in {"Poster", "Oral"}
              and schedule_event(event, 2025)}
    evidence = {label: {} for label in ("Poster", "Oral", "Spotlight")}
    assigned_boards = set()
    for event in events.values():
        forum, event_titles = presentation_identity(event, events)
        paper = published.get(forum)
        if not paper:
            continue
        if not event_titles.intersection(map(title_key, (paper["title"], *paper.get("title_aliases", ())))):
            raise ValueError(f"Title mismatch for ICLR 2025 forum {forum}")
        kind = event["event_type"]
        if kind == "Oral" and not (paper["status"] == "Oral" and event.get("starttime") and event.get("endtime")):
            raise ValueError(f"Unconfirmed ICLR 2025 oral slot for {forum}")
        if forum in evidence[kind]:
            raise ValueError(f"Repeated ICLR 2025 {kind} listing for {forum}")
        url = SITE + event["virtualsite_url"]
        evidence[kind][forum] = url
        if kind != "Poster":
            continue
        if (paper["status"] == "Spotlight" and event.get("decision") == "Accept (Spotlight)"):
            evidence["Spotlight"][forum] = url
        if (re.fullmatch(r"#[1-9][0-9]*", event.get("poster_position") or "")
                and all(event.get(field) for field in ("session", "starttime", "endtime"))):
            assigned_boards.add(forum)
    expected = {label: {key for key, paper in published.items() if paper["status"] == label}
                for label in ("Oral", "Spotlight")}
    expected["Poster"] = published.keys()
    if not published or any(evidence[label].keys() != ids for label, ids in expected.items()):
        raise ValueError("Official schedule does not cover the published ICLR 2025 records")
    return evidence, assigned_boards


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--refresh", action="store_true")
    args = parser.parse_args()
    directory = DATA / "iclr/2025"
    cache = Cache(directory / "raw", refresh=args.refresh, keep_versions=True, opener=build_opener())
    evidence, boards = match_schedule(read_entries(directory / "papers.jsonl"), cache.json(SCHEDULE))
    path = DATA / "presentations/ml.json"
    audits = json.loads(path.read_text())
    audit = audits["iclr/2025"]
    for label, items in evidence.items():
        audit["groupIds"][label] = sorted(items)
        audit["groupSources"][label] = SCHEDULE
    audit.setdefault("groupEvidence", {}).update({label: dict(sorted(items.items())) for label, items in evidence.items()})
    audit["scheduleSnapshot"] = cache.sources[-1]
    audit["sources"] = list(dict.fromkeys([*audit.get("sources", ()), SCHEDULE, SITE + "/Downloads/2025"]))
    audit["note"] = (
        f"主会 {len(evidence['Poster']):,} 篇正式论文均关联官方海报页面，"
        f"其中 {len(boards):,} 篇有展示时段和展板号。"
        f"已逐篇核对 {len(evidence['Oral']):,} 篇 Oral 和 {len(evidence['Spotlight']):,} 篇 Spotlight。"
        "官方日程另保留两条撤稿记录，已单独处理。"
    )
    write_json(path, audits)
    print(f"ICLR 2025: {len(evidence['Poster']):,} poster pages, {len(boards):,} assigned poster boards, "
          f"{len(evidence['Oral']):,} oral slots and {len(evidence['Spotlight']):,} spotlights")


if __name__ == "__main__":
    main()
