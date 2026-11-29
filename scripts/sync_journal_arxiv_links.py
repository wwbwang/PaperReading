#!/usr/bin/env python3
"""Verify versioned arXiv reading links for published journal articles."""
import argparse
from collections import defaultdict
import json
import re
from urllib.parse import urlencode
from urllib.request import build_opener

from scripts.abstract_arxiv_snapshot import has_conflict, latin_roster, published_dois
from scripts.abstract_backfill import LIBRARY, ROOT, acquire, read_entries, title_key
from scripts.abstract_preprints import arxiv_versions, public_roster, roster_signature
from scripts.abstract_repositories import openalex_arxiv_ids
from scripts.build_library import write_json
from scripts.paper_venues import VENUES, YEARS


def candidates(papers, fetch):
    dois = sorted(papers)
    matches = defaultdict(set)
    for start in range(0, len(dois), 65):
        batch = dois[start:start + 65]
        params = {"filter": "doi:" + "|".join(batch), "select": "id,doi,locations", "per_page": 100}
        payload = json.loads(fetch("https://api.openalex.org/works?" + urlencode(params)))
        for work in payload["results"]:
            doi = (work.get("doi") or "").lower().removeprefix("https://doi.org/")
            source = work.get("id") or ""
            if doi in batch and re.fullmatch(r"https://openalex\.org/W\d+", source):
                matches[doi].update((identifier, source) for identifier in openalex_arxiv_ids(work))
        if start % 650 == 0:
            print(f"OpenAlex DOI {start + len(batch)}/{len(dois)}", flush=True)
    by_arxiv = defaultdict(list)
    for doi, links in matches.items():
        if len(links) == 1:
            identifier, source = next(iter(links))
            by_arxiv[identifier].append((doi, source))
    # A single manuscript linked to different publication DOIs needs individual review.
    return {identifier: group[0] for identifier, group in by_arxiv.items() if len(group) == 1}


def verified_version(paper, version_doi, title, names, reference, comment):
    doi = paper["doi"].lower()
    authors = latin_roster(public_roster(paper["authors"]))
    same_authors = bool(authors) and authors == latin_roster(public_roster(names))
    same_title = title_key(title) == title_key(paper["title"])
    asserted_dois = published_dois(version_doi + " " + reference)
    if asserted_dois - {doi} or re.search(r"\b(?:withdrawn|retracted)\b", comment, re.I):
        return False
    if doi in asserted_dois:
        return same_title or same_authors
    return same_title and same_authors and not has_conflict(paper, reference, comment)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--venues", nargs="+", choices=[v for v, data in VENUES.items() if data[1] == "journal"], required=True)
    parser.add_argument("--years", nargs="+", choices=YEARS, type=int, required=True)
    args = parser.parse_args()
    cache = ROOT / ".runtime/journal-arxiv-sources"
    cache.mkdir(parents=True, exist_ok=True)
    papers = defaultdict(list)
    for venue in args.venues:
        for year in args.years:
            for paper in read_entries(LIBRARY / venue / str(year) / "papers.jsonl"):
                if paper.get("doi") and paper["status"] == "Published" and not paper.get("arxiv_url"):
                    papers[paper["doi"].lower()].append(paper)
    papers = {doi: records[0] for doi, records in papers.items() if len(records) == 1}
    opener = build_opener()

    def fetch(url):
        return acquire(url, cache, 8_000_000, opener=opener)
    links = candidates(papers, fetch)
    print(f"Checking {len(links):,} distinct arXiv candidates", flush=True)
    updates = defaultdict(dict)
    for identifier, url, version_doi, title, names, _, reference, comment in arxiv_versions(links, fetch, batch_size=60):
        doi, source = links[identifier]
        paper = papers[doi]
        if not verified_version(paper, version_doi, title, names, reference, comment):
            continue
        entry = {"doi": doi, "source_url": source, "arxiv_url": url}
        if roster := roster_signature(paper["authors"]):
            entry.update(arxiv_title=paper["title"], arxiv_author_roster_hash=roster)
        updates[paper["venue"], paper["year"]][paper["id"]] = entry
    for (venue, year), entries in sorted(updates.items()):
        path = LIBRARY / "paper-links" / f"{venue}-{year}.json"
        previous = json.loads(path.read_bytes()) if path.is_file() else {}
        for paper_id, entry in entries.items():
            previous[paper_id] = {**previous.get(paper_id, {}), **entry}
        write_json(path, dict(sorted(previous.items())))
        print(f"{venue}/{year}: {len(entries):,} verified arXiv links", flush=True)


if __name__ == "__main__":
    main()
