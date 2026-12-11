"""Verify arXiv URLs supplied by the public conference schedule."""

from collections import defaultdict
import re
from urllib.request import build_opener

from scripts.abstract_backfill import LIBRARY, ROOT, acquire, read_entries
from scripts.collect_program_topics import SITES, matched_posters
from scripts.paper_links import verified_links
from scripts.storage import file_lock
from scripts.sync_library import Cache, apply_program_titles, write_json
from scripts.sync_neurips_arxiv_links import DOI_PREFIX, lookup

ARXIV_LINK = re.compile(r"https://arxiv\.org/(?:abs|pdf)/(\d{4}\.\d{4,5})(?:v\d+)?(?:\.pdf)?")
EDITIONS = [(venue, year) for venue in ("iclr", "icml", "neurips") for year in (2025, 2026)]


def candidates(venue, year, papers, events, previous):
    result = defaultdict(dict)
    for paper, event, url in matched_posters(venue, year, papers, events):
        if not (match := ARXIV_LINK.fullmatch(event.get("url") or "")):
            continue
        paper_id = paper["id"]
        if paper.get("arxiv_url") or previous.get(paper_id, {}).get("arxiv_url"):
            continue
        authors = paper.get("authors") or [a["fullname"] for a in event.get("authors", ()) if a.get("fullname")]
        if authors:
            result[DOI_PREFIX + match[1]][paper_id] = ({**paper, "authors": authors, "venue": venue, "year": year}, url)
    return {doi: next(iter(papers.values())) for doi, papers in result.items() if len(papers) == 1}


def main():
    cache = ROOT / ".runtime/program-arxiv-candidates"
    cache.mkdir(parents=True, exist_ok=True)
    opener = build_opener()
    all_matches = defaultdict(dict)
    for venue, year in EDITIONS:
        folder = LIBRARY / venue / str(year)
        snapshot = ROOT / "iclr2026/papers.jsonl" if (venue, year) == ("iclr", 2026) else folder / "papers.jsonl"
        program = f"{SITES[venue]}/static/virtual/data/{venue}-{year}-orals-posters.json"
        events = Cache(folder / "raw", opener=opener).json(program)
        if events.get("next") or events["count"] != len(events["results"]):
            raise ValueError(f"Incomplete official schedule for {venue}/{year}")
        papers = read_entries(snapshot)
        apply_program_titles(folder, papers)
        for doi, (paper, source) in candidates(venue, year, papers, events["results"], verified_links(venue, year)).items():
            all_matches[doi][venue, year, paper["id"]] = (paper, source)
    unique = {doi: next(iter(rows.values())) for doi, rows in all_matches.items() if len(rows) == 1}
    links = lookup({doi: paper for doi, (paper, _) in unique.items()},
                   lambda url: acquire(url, cache, 4_000_000, opener=opener))
    updates = defaultdict(dict)
    for paper, source in unique.values():
        if link := links.get(paper["id"]):
            updates[paper["venue"], paper["year"]][paper["id"]] = {**link, "arxiv_program_url": source}
    with file_lock(ROOT / ".runtime/catalog.lock"):
        for (venue, year), entries in updates.items():
            previous = verified_links(venue, year)
            for paper_id, record in entries.items():
                if not previous.get(paper_id, {}).get("arxiv_url"):
                    previous.setdefault(paper_id, {}).update(record)
            write_json(LIBRARY / f"paper-links/{venue}-{year}.json", previous)
            print(f"{venue}/{year}: {len(entries)} verified arXiv links", flush=True)


if __name__ == "__main__":
    main()
