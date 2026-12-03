"""Import Author Keywords from public IEEE Xplore records matched to the local catalog."""

import argparse
from collections import Counter
from datetime import datetime, timezone
import fcntl
from hashlib import sha256
from pathlib import Path
import re
from time import sleep
from urllib.request import build_opener

from scripts.abstract_backfill import LIBRARY, ROOT, acquire, ieee_journal_article_numbers, read_entries, title_key
from scripts.abstract_programs import ieee_document_metadata, plain
from scripts.paper_links import publication_doi_links
from scripts.paper_venues import VENUES, YEARS
from scripts.sync_cvf_publication_dois import PROCEEDINGS, ieee_records
from scripts.sync_library import Cache, write_papers


def author_keywords(data):
    keywords = data.get("keywords")
    if not isinstance(keywords, list):
        return []
    groups = [group.get("kwd") for group in keywords
              if isinstance(group, dict) and group.get("type") == "Author Keywords"]
    if len(groups) != 1 or not isinstance(groups[0], list):
        return []
    terms = [" ".join(plain(value).split()) for value in groups[0] if isinstance(value, str)]
    if len(terms) != len(groups[0]) or not all(0 < len(term) <= 120 and ";" not in term for term in terms):
        return []
    return list(dict.fromkeys(terms))


def article_numbers(edition, papers):
    venue, year = edition
    numbers = ieee_journal_article_numbers({edition: papers})
    if volumes := PROCEEDINGS.get(edition):
        cache = Cache(LIBRARY / venue / str(year) / "raw", opener=build_opener())
        wanted = {paper["doi"] for paper in papers}
        for volume in volumes:
            for doi, work in ieee_records(cache, volume.volume).items():
                if doi not in wanted:
                    continue
                primary = (work.get("resource") or {}).get("primary") or {}
                if match := re.fullmatch(r"https://ieeexplore\.ieee\.org/document/(\d+)/?", primary.get("URL") or ""):
                    numbers[doi] = match[1]
    for paper in papers:
        doi = paper["doi"]
        if match := re.fullmatch(r"10\.1109/[^/\s]+\.\d{4}\.(\d{8})", doi):
            numbers.setdefault(doi, match[1])
    return numbers


def collect_edition(edition, cache, limit):
    venue, year = edition
    path = LIBRARY / "keywords" / f"{venue}-{year}.jsonl"
    prior = {row["id"]: row for row in read_entries(path)}
    papers = read_entries(LIBRARY / venue / str(year) / "papers.jsonl")
    links = publication_doi_links(venue, year, papers)
    pending = []
    for paper in papers:
        doi = (paper.get("doi") or links.get(paper["id"], "").removeprefix("https://doi.org/")).lower()
        if doi.startswith("10.1109/") and paper["id"] not in prior and not paper.get("keywords"):
            pending.append({**paper, "doi": doi})
    if not pending:
        print(f"{venue}/{year}: no remaining IEEE records with verified DOI", flush=True)
        return True

    numbers = article_numbers(edition, pending)
    eligible = [paper for paper in pending if paper["doi"] in numbers]
    print(f"{venue}/{year}: {len(eligible)} pending papers with an IEEE article number", flush=True)
    counts = Counter()
    opener = build_opener()
    fetched = 0
    try:
        for paper in eligible:
            number = numbers[paper["doi"]]
            url = f"https://ieeexplore.ieee.org/abstract/document/{number}"
            if not (cache / sha256(url.encode()).hexdigest()).is_file():
                if limit is not None and fetched >= limit:
                    continue
                fetched += 1
                sleep(0.7)
            try:
                raw = acquire(url, cache, max_bytes=4_000_000, opener=opener)
            except (RuntimeError, OSError, ValueError) as exc:
                status = re.match(r"HTTP (\d+)", str(exc))
                counts[status[0] if status else "unavailable"] += 1
                if status and status[1] in ("403", "418", "429"):
                    return False
                continue
            titles = [paper["title"], *paper.get("title_aliases", ())]
            data = ieee_document_metadata(raw.decode(errors="replace"), paper["doi"], number, titles, title_key)
            if data is None:
                counts["unmatched"] += 1
                continue
            terms = author_keywords(data)
            if not terms:
                counts["no author keywords"] += 1
                continue
            prior[paper["id"]] = dict(id=paper["id"], title=paper["title"], keywords=terms,
                                        source_url=f"{url}/keywords", doi=paper["doi"], article_number=number,
                                        source_sha256=sha256(raw).hexdigest(),
                                        verified_at=datetime.now(timezone.utc).date().isoformat())
            counts["added"] += 1
    finally:
        if counts["added"]:
            path.parent.mkdir(parents=True, exist_ok=True)
            write_papers(path, prior.values())
        print(f"{venue}/{year}: {fetched} requests, {dict(counts)}", flush=True)
    return True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--editions", nargs="+", required=True, choices=[f"{venue}/{year}" for venue in VENUES for year in YEARS])
    parser.add_argument("--limit", type=int, help="Maximum new IEEE requests per edition; saved responses are always checked")
    parser.add_argument("--cache", type=Path, default=ROOT / ".runtime/abstract-sources")
    args = parser.parse_args()
    if args.limit is not None and args.limit < 0:
        parser.error("--limit cannot be negative")
    args.cache.mkdir(parents=True, exist_ok=True)
    lock_path = ROOT / ".runtime/arxiv-keywords.lock"
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        for edition in args.editions:
            venue, year = edition.split("/")
            if not collect_edition((venue, int(year)), args.cache, args.limit):
                break


if __name__ == "__main__":
    main()
