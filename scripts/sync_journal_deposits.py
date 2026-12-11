"""Supplement journal snapshots from recent Crossref publisher deposits."""

import argparse
from collections import defaultdict
from datetime import date
import json
from urllib.parse import urlencode
from urllib.request import build_opener

from scripts.abstract_backfill import read_entries
from scripts.paper_links import publication_exclusions
from scripts.paper_venues import ISSNS, YEARS
from scripts.raw_sources import source_candidates
from scripts.storage import atomic_text, file_lock
from scripts.sync_library import Cache, DATA, ROOT, crossref_paper


def sync(venue, since):
    known = set()
    for year in YEARS:
        snapshot = DATA / venue / str(year) / "papers.jsonl"
        supplement = DATA / "publications" / f"{venue}-{year}.jsonl"
        for row in [*read_entries(snapshot), *read_entries(supplement)]:
            doi = row.get("doi") or (row.get("paper_url") or "").removeprefix("https://doi.org/")
            if doi.startswith("10."):
                known.add(doi.lower())
    excluded = {year: publication_exclusions(venue, year, DATA) for year in YEARS}
    cache = Cache(ROOT / ".runtime/crossref-deposits" / venue, refresh=True, opener=build_opener())
    prefix = f"https://api.crossref.org/journals/{ISSNS[venue]}/works?"
    seen, additions, cursor, expected = set(), defaultdict(list), "*", None
    page_size = 250
    while True:
        url = prefix + urlencode({"filter": f"from-deposit-date:{since},type:journal-article",
                                  "rows": page_size, "cursor": cursor})
        page = cache.json(url)["message"]
        digest = cache.sources[-1]["sha256"]
        if expected is None:
            expected = page["total-results"]
        elif expected != page["total-results"]:
            raise ValueError(f"{venue}: Crossref deposit count changed during pagination")
        for raw in page["items"]:
            doi = raw["DOI"].lower()
            if doi in seen:
                raise ValueError(f"{venue}: repeated DOI during Crossref pagination")
            seen.add(doi)
            parts = raw.get("published", raw.get("issued", {})).get("date-parts", [[]])[0]
            if doi in known or not parts or parts[0] not in YEARS or not raw.get("title"):
                continue
            year = parts[0]
            paper = crossref_paper(raw, venue, year)
            if (paper["id"] in excluded[year] or not paper["title"] or not paper["authors"]
                    or not (DATA / venue / str(year) / "manifest.json").is_file()):
                continue
            paper.update(publication_source_url=url, publication_source_sha256=digest)
            additions[year].append(paper)
        if len(page["items"]) < page_size:
            break
        if not page.get("next-cursor"):
            raise ValueError(f"{venue}: missing Crossref cursor")
        cursor = page["next-cursor"]
    if len(seen) != expected:
        raise ValueError(f"{venue}: Crossref did not return the full deposit interval")
    for year, papers in sorted(additions.items()):
        versions = DATA / venue / str(year) / "raw/versions"
        versions.mkdir(parents=True, exist_ok=True)
        for url, digest in {(p["publication_source_url"], p["publication_source_sha256"]) for p in papers}:
            target = versions / digest
            if not target.exists():
                current, archived = source_candidates(cache.directory, {"url": url, "sha256": digest})
                cached = archived if archived.is_file() else current
                target.hardlink_to(cached)
        print(f"{venue} {year}: {len(papers)} new DOI records")
        supplement = DATA / "publications" / f"{venue}-{year}.jsonl"
        existing = supplement.read_text().splitlines() if supplement.is_file() else []
        new_lines = [json.dumps(paper, ensure_ascii=False, separators=(",", ":")) for paper in papers]
        with atomic_text(supplement) as stream:
            stream.writelines(line + "\n" for line in sorted([*existing, *new_lines], key=lambda line: json.loads(line)["id"]))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--since", required=True, type=date.fromisoformat)
    parser.add_argument("--venues", nargs="+", required=True, choices=sorted(set(ISSNS) - {"aaai"}))
    args = parser.parse_args()
    with file_lock(ROOT / ".runtime/catalog.lock"):
        for venue in args.venues:
            sync(venue, args.since)


if __name__ == "__main__":
    main()
