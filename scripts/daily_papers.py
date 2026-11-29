"""Build a recent reading feed from publication dates and first Crossref deposits."""
from collections import defaultdict
from datetime import date, timedelta
import hashlib
import json

from scripts.abstract_backfill import read_entries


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
    for source in json.loads(manifest.read_bytes()).get("sources", []):
        url = source["url"]
        if not url.startswith("https://api.crossref.org/"):
            continue
        path = folder / "raw" / hashlib.sha256(url.encode()).hexdigest()
        if not path.is_file():
            continue
        content = path.read_bytes()
        if source.get("sha256") and hashlib.sha256(content).hexdigest() != source["sha256"]:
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


def daily_papers(library, datasets, today):
    cutoff = today - timedelta(days=89)
    days = defaultdict(list)
    for meta, rows in datasets:
        venue, year = meta["venue"], meta["year"]
        folder = library / venue / str(year)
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
    return {
        "through": today.isoformat(),
        "days": [{"date": day, "papers": sorted(days[day], key=lambda row: (row["label"], row["title"].casefold(), row["key"]))}
                 for day in sorted(days, reverse=True)],
    }
