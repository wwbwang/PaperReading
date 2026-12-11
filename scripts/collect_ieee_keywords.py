"""Import Author Keywords from public IEEE Xplore records matched to the local catalog."""

import argparse
from collections import Counter, deque
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
import re
from time import sleep
from urllib.parse import urlencode
from urllib.request import build_opener

from scripts.abstract_backfill import LIBRARY, ROOT, acquire, ieee_journal_article_numbers, read_entries, title_key
from scripts.abstract_programs import ieee_publication_metadata, plain
from scripts.paper_keywords import author_search_text, public_keyword_terms
from scripts.paper_links import publication_doi_links
from scripts.paper_venues import VENUES, YEARS
from scripts.storage import file_lock
from scripts.sync_cvf_publication_dois import PROCEEDINGS, ieee_records
from scripts.sync_library import Cache, write_papers

IEEE_ARTICLE_URL = re.compile(r"https://ieeexplore\.ieee\.org/(?:abstract/)?document/(\d+)/?")
CHECKPOINT_SIZE = 50


def author_keywords(data):
    keywords = data.get("keywords")
    if not isinstance(keywords, list):
        return []
    groups = [group.get("kwd") for group in keywords
              if isinstance(group, dict) and group.get("type") == "Author Keywords"]
    if len(groups) != 1 or not isinstance(groups[0], list):
        return []
    if not all(isinstance(value, str) for value in groups[0]):
        return []
    # Some publisher records pack several author terms into one semicolon-separated string.
    terms = [" ".join(term.split()) for value in groups[0] for term in plain(value).split(";") if term.strip()]
    if any(len(term) > 120 for term in terms):
        return []
    return public_keyword_terms(terms)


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
                if match := IEEE_ARTICLE_URL.fullmatch(primary.get("URL") or ""):
                    numbers[doi] = match[1]
    for paper in papers:
        doi = paper["doi"]
        if match := IEEE_ARTICLE_URL.fullmatch(paper.get("paper_url") or ""):
            numbers.setdefault(doi, match[1])
        if match := re.fullmatch(r"10\.1109/[^/\s]+\.\d{4}\.(\d{8})", doi):
            numbers.setdefault(doi, match[1])
    return numbers


def presentation_article_numbers(papers, unresolved, cache, *, cached_only):
    """Resolve journal talks through their exact publication DOIs."""
    pending = {p["doi"]: {title_key(t) for t in (p["title"], *p.get("title_aliases", ()))}
               for p in papers if re.fullmatch(r"10\.1109/[a-z0-9._-]+", p["doi"])}
    numbers = {}
    dois = sorted(pending)
    for start in range(0, len(dois), 25):
        batch = dois[start:start + 25]
        # Keep batches stable as papers acquire keywords, so the same deposits can be replayed.
        if unresolved.isdisjoint(batch):
            continue
        params = {"filter": ",".join(f"doi:{doi}" for doi in batch), "rows": len(batch), "select": "DOI,title,resource,author"}
        url = "https://api.crossref.org/works?" + urlencode(params)
        if cached_only and not cache.has(url):
            continue
        seen = set()
        for work in cache.json(url)["message"]["items"]:
            doi = work["DOI"].lower()
            if doi not in batch or doi in seen:
                raise ValueError("Crossref returned an unexpected or repeated presentation DOI")
            seen.add(doi)
            title = title_key((work.get("title") or [""])[0])
            primary = (work.get("resource") or {}).get("primary") or {}
            if doi in unresolved and title and title in pending[doi] and (match := IEEE_ARTICLE_URL.fullmatch(primary.get("URL") or "")):
                numbers[doi] = match[1]
    return numbers


def publisher_title_matches(paper, data, record, url, digest):
    source_title = data.get("title")
    if not isinstance(source_title, str):
        return False, None
    title = " ".join(plain(source_title).split())
    title = re.sub(r"\$\\([A-Za-z]+)\$", r"\1", title)
    paper_url = paper.get("paper_url")
    same_record = record and record["program_url"] == paper_url
    aliases = record["aliases"] if same_record else ()
    existing = (paper["title"], *paper.get("title_aliases", ()), *aliases)
    key = title_key(title)
    if not key:
        return False, None
    if key in map(title_key, existing):
        return True, None

    # The DOI and article number already matched. Require the full author order
    # before treating a different publisher title as a variant of this paper.
    authors = [author_search_text(name) for name in paper.get("authors", ())]
    entries = data.get("authors")
    if not isinstance(entries, list) or not all(isinstance(entry, dict) for entry in entries):
        return False, None
    roster = [author_search_text(f'{entry.get("firstName") or ""} {entry.get("lastName") or ""}') for entry in entries]
    if not authors or not all(authors) or authors != roster:
        return False, None
    if not paper_url or (record and not same_record):
        return False, None
    correction = record or dict(id=paper["id"], title=paper["title"], aliases=[], program_url=paper_url)
    source = {"url": url, "doi": paper["doi"], "sha256": digest}
    return True, {**correction, "aliases": [*correction["aliases"], title],
                  "title_alias_sources": {**correction.get("title_alias_sources", {}), title: source}}


def collect_edition(edition, cache, limit, *, journal_presentations=False, workers=1):
    venue, year = edition
    path = LIBRARY / "keywords" / f"{venue}-{year}.jsonl"
    prior = {row["id"]: row for row in read_entries(path)}
    directory = LIBRARY / venue / str(year)
    papers = read_entries(directory / "papers.jsonl")
    title_path = directory / "program-titles.jsonl"
    title_records = {row["id"]: row for row in read_entries(title_path)}
    links = publication_doi_links(venue, year, papers)
    candidates = []
    for paper in papers:
        if journal_presentations and paper.get("status") != "Journal Presentation":
            continue
        doi = (paper.get("doi") or links.get(paper["id"], "").removeprefix("https://doi.org/")).lower()
        if doi.startswith("10.1109/"):
            candidates.append({**paper, "doi": doi})
    pending = [p for p in candidates if p["id"] not in prior and not p.get("keywords")]
    if not pending:
        print(f"{venue}/{year}: no remaining IEEE records with verified DOI", flush=True)
        return True

    numbers = article_numbers(edition, pending)
    if journal_presentations:
        unresolved = {p["doi"] for p in pending} - numbers.keys()
        crossref = Cache(directory / "raw", opener=build_opener())
        numbers.update(presentation_article_numbers(candidates, unresolved, crossref, cached_only=limit == 0))
    eligible = [paper for paper in pending if paper["doi"] in numbers]
    print(f"{venue}/{year}: {len(eligible)} pending papers with an IEEE article number", flush=True)
    counts = Counter()
    opener = build_opener()
    fetched = 0
    saved = Counter()

    def checkpoint():
        if counts["title aliases"] > saved["title aliases"]:
            write_papers(title_path, title_records.values())
        if counts["added"] > saved["added"]:
            path.parent.mkdir(parents=True, exist_ok=True)
            write_papers(path, prior.values())
        saved.update(counts - saved)

    def pages(pool):
        nonlocal fetched
        pending = deque()
        for paper in eligible:
            number = numbers[paper["doi"]]
            url = f"https://ieeexplore.ieee.org/abstract/document/{number}"
            if not (cache / sha256(url.encode()).hexdigest()).is_file():
                if limit is not None and fetched >= limit:
                    continue
                fetched += 1
                sleep(0.7)
            pending.append((paper, number, url, pool.submit(acquire, url, cache, max_bytes=4_000_000, opener=opener)))
            if len(pending) == workers:
                yield pending.popleft()
        yield from pending

    pool = ThreadPoolExecutor(max_workers=workers)
    try:
        for index, (paper, number, url, reply) in enumerate(pages(pool)):
            if index and index % CHECKPOINT_SIZE == 0:
                checkpoint()
                print(f"{venue}/{year}: {index}/{len(eligible)} checked, {counts['added']} added", flush=True)
            try:
                raw = reply.result()
            except (RuntimeError, OSError, ValueError) as exc:
                status = re.match(r"HTTP (\d+)", str(exc))
                counts[status[0] if status else "unavailable"] += 1
                if status and status[1] in ("403", "418", "429"):
                    return False
                continue
            data = ieee_publication_metadata(raw.decode(errors="replace"), paper["doi"], number)
            if data is None:
                counts["unmatched"] += 1
                continue
            digest = sha256(raw).hexdigest()
            matches, correction = publisher_title_matches(paper, data, title_records.get(paper["id"]), url, digest)
            if not matches:
                counts["unmatched"] += 1
                continue
            if correction:
                title_records[paper["id"]] = correction
                counts["title aliases"] += 1
            terms = author_keywords(data)
            if not terms:
                counts["no author keywords"] += 1
                continue
            prior[paper["id"]] = dict(id=paper["id"], title=paper["title"], keywords=terms,
                                        source_url=f"{url}/keywords", doi=paper["doi"], article_number=number,
                                        source_sha256=digest,
                                        verified_at=datetime.now(timezone.utc).date().isoformat())
            counts["added"] += 1
    finally:
        try:
            checkpoint()
        finally:
            pool.shutdown(cancel_futures=True)
        print(f"{venue}/{year}: {fetched} requests, {dict(counts)}", flush=True)
    return True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--editions", nargs="+", required=True, metavar="VENUE/YEAR",
                        choices=[f"{venue}/{year}" for venue in VENUES for year in YEARS])
    parser.add_argument("--limit", type=int, help="Maximum new IEEE requests per edition; saved responses are always checked")
    parser.add_argument("--workers", type=int, choices=range(1, 5), default=1,
                        help="Maximum requests in flight, with at least 0.7 seconds between new requests")
    parser.add_argument("--journal-presentations", action="store_true",
                        help="Only check journal presentations, resolving their publication DOIs through Crossref")
    parser.add_argument("--cache", type=Path, default=ROOT / ".runtime/abstract-sources")
    args = parser.parse_args()
    if args.limit is not None and args.limit < 0:
        parser.error("--limit cannot be negative")
    args.cache.mkdir(parents=True, exist_ok=True)
    lock_path = ROOT / ".runtime/arxiv-keywords.lock"
    with file_lock(lock_path):
        for edition in args.editions:
            venue, year = edition.split("/")
            if not collect_edition((venue, int(year)), args.cache, args.limit,
                                   journal_presentations=args.journal_presentations, workers=args.workers):
                break


if __name__ == "__main__":
    main()
