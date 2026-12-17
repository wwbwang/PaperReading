"""Build and refresh the recent reading feed from local snapshots."""
import argparse
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
import fcntl
import gzip
import json
import logging
import os
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.abstract_backfill import read_entries
from scripts.paper_venues import valid_dataset
from scripts.raw_sources import source_bytes


DATE_TYPES = ("published-online", "published", "issued", "created")
PAPER_STATUSES = {"published", "accepted", "poster", "oral", "highlight", "spotlight"}


def exact_day(parts):
    if not isinstance(parts, list) or len(parts) != 3 or any(type(part) is not int for part in parts):
        return None
    try:
        return date(*parts)
    except ValueError:
        return None


def crossref_dates(folder, dois, today):
    manifest = folder / "manifest.json"
    if not dois or not manifest.is_file():
        return {}
    dates = {}
    metadata = json.loads(manifest.read_bytes())
    sources = {(source["url"], source.get("sha256")): source
               for field in ("sources", "retained_publication_sources") for source in metadata.get(field, [])
               if source["url"].startswith("https://api.crossref.org/")}
    for source in sources.values():
        content = source_bytes(folder / "raw", source)
        if content is None:
            continue
        response = json.loads(content).get("message")
        if not isinstance(response, dict):
            continue
        for record in response.get("items", [response]):
            doi = (record.get("DOI") or "").lower()
            if doi not in dois:
                continue
            for rank, field in enumerate(DATE_TYPES):
                metadata = record.get(field) or {}
                day = exact_day(next(iter(metadata.get("date-parts") or []), None))
                if day is not None and day <= today:
                    value = rank, day
                    if doi not in dates or value < dates[doi]:
                        dates[doi] = value
                    break
    return dates


def daily_papers(library, datasets, today, seen=None, *, baseline=False, aliases=None):
    cutoff = today - timedelta(days=89)
    days, added = defaultdict(list), defaultdict(list)
    # A renamed or reassigned paper retains its original observation date.
    if seen is not None:
        for old, new in (aliases or {}).items():
            if old in seen:
                seen[new] = min(seen[old], seen.get(new, today.isoformat()))
    for meta, rows in datasets:
        venue, year = meta["venue"], meta["year"]
        folder = library / venue / str(year)
        if seen is not None:
            for row in rows:
                key = f"{venue}/{year}/{row['id']}"
                first = seen.setdefault(key, "" if baseline else today.isoformat())
                if cutoff.isoformat() <= first <= today.isoformat():
                    added[first].append({"key": key, "title": row["title"], "venue": venue, "year": year,
                                         "label": meta.get("label", venue.upper()), "date_type": "added"})
        eligible = {row["id"]: row for row in rows if (row.get("status") or "").lower() in PAPER_STATUSES}
        if not eligible:
            continue
        papers = [p for p in read_entries(folder / "papers.jsonl")
                  if p["id"] in eligible and (p.get("doi") or p.get("publication_date"))]
        dates = crossref_dates(folder, {(p.get("doi") or "").lower() for p in papers}, today)
        for paper in papers:
            rank, day = dates.get((paper.get("doi") or "").lower(), (None, None))
            registered = rank == DATE_TYPES.index("created")
            if day is None or registered:
                # Prefer a known publication day to an index registration day.
                published = exact_day(paper.get("publication_date"))
                if published is not None and published <= today:
                    rank, day = DATE_TYPES.index("published"), published
            if day is None or not cutoff <= day <= today:
                continue
            row = eligible[paper["id"]]
            days[day.isoformat()].append({
                "key": f"{venue}/{year}/{paper['id']}", "title": row["title"], "venue": venue,
                "label": meta.get("label", venue.upper()), "year": year, "date_type": DATE_TYPES[rank],
            })
    def entries(grouped):
        return [{"date": day, "papers": sorted(grouped[day], key=lambda row: (row["label"], row["title"].casefold(), row["key"]))}
                for day in sorted(grouped, reverse=True)]

    return {"through": today.isoformat(), "days": entries(days), "added": entries(added)}


def file_version(path):
    try:
        info = path.stat()
    except FileNotFoundError:
        return None
    return info.st_ino, info.st_size, info.st_mtime_ns


def deployed_sources(library, dist):
    sources = {}
    for paper_file in sorted(library.glob("*/*/papers.jsonl")):
        venue, year, _ = paper_file.relative_to(library).parts
        if not valid_dataset(venue, year):
            continue
        build = dist / venue / year / "data-app-build.json"
        if version := file_version(build):
            sources[build] = version, file_version(paper_file), file_version(paper_file.with_name("manifest.json"))
    return sources


def deployed_datasets(sources):
    for build in sources:
        snapshot = json.loads(build.read_bytes())["snapshot"]["path"]
        data = json.loads(build.with_name(snapshot).read_bytes())
        venue, year = build.parent.parent.name, int(build.parent.name)
        yield {**data["iclr"], "venue": venue, "year": year}, data["queries"]["papers"]["rows"]


def refresh_daily_feed(library, dist, today, previous=None):
    folder = dist / "daily-papers"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "feed.json"
    compressed = path.with_suffix(".json.gz")
    # The server and manual builds can both request a refresh.
    with (folder / "_refresh.lock").open("ab") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        sources = deployed_sources(library, dist)
        ledger = library.parent / ".runtime/daily-first-seen.json"
        aliases = dist / "paper-aliases.json"
        signature = today, sources, file_version(aliases)
        raw_version, compressed_version = file_version(path), file_version(compressed)
        current_pair = raw_version and compressed_version and compressed_version[2] >= raw_version[2]
        if signature == previous and current_pair:
            return signature
        if not sources:
            raise ValueError("No deployed paper snapshots found for Daily Papers")
        previous_seen = ledger.read_bytes() if ledger.exists() else None
        seen = json.loads(previous_seen) if previous_seen else {}
        feed = daily_papers(library, deployed_datasets(sources), today, seen, baseline=previous_seen is None,
                            aliases=json.loads(aliases.read_bytes()) if aliases.exists() else {})
        encoded = json.dumps(seen, separators=(",", ":")).encode()
        if sources != deployed_sources(library, dist):
            raise ValueError("Daily Papers snapshots changed during refresh")
        if previous_seen != encoded:
            ledger.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(dir=ledger.parent) as temp:
                staged = Path(temp) / ledger.name
                staged.write_bytes(encoded)
                staged.replace(ledger)
        body = (json.dumps(feed, ensure_ascii=False, separators=(",", ":")) + "\n").encode()
        if current_pair and path.read_bytes() == body:
            return signature
        with tempfile.TemporaryDirectory(dir=folder, prefix="_refresh-") as directory:
            staged = Path(directory) / "feed.json"
            zipped = staged.with_suffix(".json.gz")
            staged.write_bytes(body)
            zipped.write_bytes(gzip.compress(body, compresslevel=6, mtime=0))
            info = staged.stat()
            os.utime(zipped, ns=(info.st_atime_ns, info.st_mtime_ns))
            staged.replace(path)
            zipped.replace(compressed)
    return signature


def refresh_daily_feed_periodically(library, dist, stop):
    previous = None
    while not stop.is_set():
        try:
            previous = refresh_daily_feed(library, dist, datetime.now(timezone.utc).date(), previous)
        except (OSError, ValueError, KeyError, TypeError):
            logging.exception("Daily Papers refresh failed")
        stop.wait(15 * 60)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args()
    refresh_daily_feed(ROOT / "library", ROOT / "web/dist", datetime.now(timezone.utc).date())
