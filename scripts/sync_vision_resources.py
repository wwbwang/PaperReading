"""Link vision conference papers to resources listed in their public schedules."""

import argparse
from collections import defaultdict
from pathlib import Path
import sys
from urllib.request import build_opener

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.abstract_arxiv_snapshot import latin_roster
from scripts.abstract_backfill import read_entries, title_key
from scripts.abstract_preprints import public_roster
from scripts.paper_links import program_resource_url, verified_links
from scripts.sync_library import Cache, DATA, write_json

EDITIONS = ("cvpr/2025", "cvpr/2026", "iccv/2025", "eccv/2026", "wacv/2026", "wacv/2027")
OPENREVIEW_GROUP = "https://openreview.net/group?id="


def schedule_site(venue):
    return "https://eccv.ecva.net" if venue == "eccv" else f"https://{venue}.thecvf.com"


def match_resources(venue, year, papers, events, links):
    by_reference = defaultdict(list)
    for paper in papers:
        if roster := latin_roster(public_roster(paper.get("authors"))):
            for title in {title_key(name) for name in (paper["title"], *paper.get("title_aliases", ()))}:
                by_reference[title, roster].append(paper)

    group = f"thecvf.com/{venue.upper()}/{year}/Conference"
    groups = {group}
    if (venue, year) == ("wacv", 2027):
        groups = {f"{group}_Round_{round}" for round in (1, 2)}
    resources, conflicts = {}, set()
    for event in events:
        track = (event.get("sourceurl") or "").removeprefix(OPENREVIEW_GROUP)
        if event.get("eventtype") != "Poster" or track not in groups or not event.get("visible"):
            continue
        path = f"/virtual/{year}/poster/{event['id']}"
        if event.get("virtualsite_url") != path or not (url := program_resource_url(event.get("url"))):
            continue
        roster = latin_roster(public_roster([author.get("fullname") for author in (event.get("authors") or ())]))
        candidates = by_reference[title_key(event["name"]), roster]
        if len(candidates) != 1:
            continue
        paper, = candidates
        paper_id = paper["id"]
        known = links.get(paper_id, {})
        if known.get("related_source") or url in (paper["paper_url"], paper.get("pdf_url"), paper.get("arxiv_url"),
                                                 known.get("arxiv_url"), schedule_site(venue) + path):
            continue
        record = {"title": paper["title"], "original_url": paper["paper_url"], "url": url,
                  "label": "官方日程列出的资源", "evidence_url": schedule_site(venue) + path}
        if resources.setdefault(paper_id, record) != record:
            conflicts.add(paper_id)
    return {paper_id: record for paper_id, record in resources.items() if paper_id not in conflicts}


def sync(edition, *, refresh=False):
    venue, year_text = edition.split("/")
    year = int(year_text)
    source = f"{schedule_site(venue)}/static/virtual/data/{venue}-{year}-orals-posters.json"
    folder = DATA / venue / year_text
    cache = Cache(folder / "raw", refresh=refresh, keep_versions=True, opener=build_opener())
    schedule = cache.json(source)
    rows = schedule["results"]
    total = schedule["count"]
    if not rows or len(rows) > total or (not schedule.get("next") and len(rows) != total):
        raise ValueError("Unexpected official program coverage")
    links = verified_links(venue, year)
    resources = match_resources(venue, year, read_entries(folder / "papers.jsonl"), rows, links)
    if resources:
        for paper_id, record in resources.items():
            links.setdefault(paper_id, {})["related_source"] = record
        write_json(DATA / "paper-links" / f"{venue}-{year}.json", links)
    print(f"{edition}: {len(resources):,} new resources from {len(rows):,}/{total:,} public schedule records", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--editions", nargs="+", choices=EDITIONS, default=EDITIONS)
    parser.add_argument("--refresh", action="store_true")
    args = parser.parse_args()
    for edition in args.editions:
        sync(edition, refresh=args.refresh)


if __name__ == "__main__":
    main()
