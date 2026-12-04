"""Report local public review coverage separately from the publication policy of each edition."""
import argparse
import hashlib
import json
import re
import sqlite3
import sys
from collections import Counter, defaultdict
from contextlib import closing
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.paper_venues import VENUES
from scripts.paper_links import verified_links
from scripts.openreview_tracks import NEURIPS_TRACKS, paper_review_track
from scripts.review_text import cache_priority, read_review_file, review_directory, save
from scripts.raw_sources import source_bytes, source_candidates
from scripts.storage import file_lock

COUNT_FIELDS = ("papers", "with_text", "checked_empty", "without_verified_result", "review_notes",
                "journal_presentations", "reproduction_presentations", "demo_presentations")


@lru_cache(maxsize=8)
def policies(root=ROOT):
    return json.loads((root / "library/review-coverage/policy-sources.json").read_text())


def review_policy(venue, year, root=ROOT):
    venue = venue or "iclr"
    source = policies(root)
    edition = f"{venue}/{year}"
    code, url = source["editions"].get(edition, source["publishers"].get(venue, ("release_unconfirmed", "")))
    homepage = VENUES[venue][-1] if venue in VENUES else ""
    policy = {"code": code, "label": source["policies"][code], "url": url or homepage}
    if tracks := source.get("tracks", {}).get(edition):
        policy["tracks"] = {name: {"code": track_code, "label": source["policies"][track_code], "url": track_url}
                            for name, (track_code, track_url) in tracks.items()}
    return policy


def review_statistics(row):
    return f"""{row}.paper_id, {row}.cached_at, json_extract({row}.result, '$.status'),
        (SELECT count(*) FROM json_each({row}.result, '$.reviews')
         WHERE json_array_length(value, '$.sections') > 0)"""


def has_review_index(database):
    return database.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='review_statistics'"
    ).fetchone() is not None


def prepare_review_index(directory):
    """Create a compact count table and keep it in the same transaction as each review."""
    path = directory / "review_text.sqlite3"
    if not path.is_file():
        return False
    with closing(sqlite3.connect(path, timeout=30)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        if has_review_index(db):
            return False
        db.execute("""CREATE TABLE review_statistics (
            paper_id TEXT PRIMARY KEY, cached_at REAL NOT NULL, status TEXT,
            notes INTEGER NOT NULL
        ) WITHOUT ROWID""")
        db.execute(f"INSERT INTO review_statistics SELECT {review_statistics('reviews')} FROM reviews")
        upsert = f"INSERT OR REPLACE INTO review_statistics SELECT {review_statistics('NEW')};"
        remove = "DELETE FROM review_statistics WHERE paper_id=OLD.paper_id;"
        db.execute(f"CREATE TRIGGER review_statistics_insert AFTER INSERT ON reviews BEGIN {upsert} END")
        db.execute(f"""CREATE TRIGGER review_statistics_update AFTER UPDATE OF result, cached_at, paper_id ON reviews
                       BEGIN {remove} {upsert} END""")
        db.execute(f"CREATE TRIGGER review_statistics_delete AFTER DELETE ON reviews BEGIN {remove} END")
    return True


def storage_fingerprint(path):
    try:
        stat = path.stat()
    except FileNotFoundError:
        return None
    return stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns


def legacy_review_copy(path):
    try:
        review, timestamp = read_review_file(path)
    except (FileNotFoundError, ValueError):
        return None
    notes = sum(bool(entry["sections"]) for entry in review["reviews"])
    return path.stem, (timestamp, review["status"], notes)


@lru_cache(maxsize=16)
def legacy_review_copies(directory, version):
    if version is None:
        return {}
    # Legacy writes replace a file atomically and update the directory timestamp.
    index = directory.parent / "raw" / "legacy-review-counts-v1.json"
    try:
        cached = json.loads(index.read_text(encoding="utf-8"))
        if cached["fingerprint"] == list(version):
            copies = {}
            for key, (timestamp, status, notes) in cached["copies"].items():
                if not (type(timestamp) in (int, float) and status in ("available", "empty")
                        and type(notes) is int and notes >= 0):
                    raise ValueError("Invalid legacy review count")
                copies[key] = (timestamp, status, notes)
            return copies
    except (OSError, ValueError, KeyError, AttributeError, TypeError):
        pass

    copies = dict(copy for path in directory.glob("*.json") if (copy := legacy_review_copy(path)) is not None)
    if storage_fingerprint(directory) == version:
        try:
            save(index, {"fingerprint": version, "copies": copies})
        except OSError:
            pass  # The derived index is optional in a read-only workspace.
    return copies


def read_review_copies(directory, ids):
    copies = {}
    database = directory / "review_text.sqlite3"
    if database.is_file():
        with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as db:
            query = ("SELECT paper_id, cached_at, status, notes FROM review_statistics" if has_review_index(db)
                     else f"SELECT {review_statistics('reviews')} FROM reviews")
            for key, ts, status, notes in db.execute(query):
                if key in ids:
                    copies[key] = (ts, status, notes)
    legacy = directory / "review_text"
    for key, copy in legacy_review_copies(legacy, storage_fingerprint(legacy)).items():
        if key not in ids:
            continue
        prior = copies.get(key)
        if prior is None or cache_priority(copy[1], copy[0]) >= cache_priority(prior[1], prior[0]):
            copies[key] = copy
    return copies


def count_coverage(ids, copies):
    entries = [copies[key] for key in ids if key in copies]
    with_text = sum(n > 0 and status == "available" for _, status, n in entries)
    checked_empty = sum(status == "empty" and n == 0 for _, status, n in entries)
    return {"papers": len(ids), "with_text": with_text, "checked_empty": checked_empty,
            "without_verified_result": len(ids) - with_text - checked_empty,
            "review_notes": sum(n for _, status, n in entries if status == "available")}


def review_counts(directory, ids):
    return count_coverage(ids, read_review_copies(directory, ids))


def review_scope(papers, venue, year, root):
    ids, forum_keys = set(), set()
    presentations = Counter()
    tracks = defaultdict(set)
    labels = NEURIPS_TRACKS.get(year, {}) if venue == "neurips" else {}
    for paper in papers:
        key = paper["id"]
        if key in ids:
            raise ValueError(f"Duplicate local paper {venue}/{year}/{key}")
        ids.add(key)
        if paper.get("status") == "Demo (program only)":
            presentations["demo_presentations"] += 1
            continue
        if paper.get("status") == "Journal Presentation":
            field = ("reproduction_presentations" if (paper.get("program_type") or "").startswith("MLRC 复现赛道")
                     else "journal_presentations")
            presentations[field] += 1
            continue
        forum_keys.add(key)
        if labels:
            label = labels.get(paper_review_track(venue, year, paper)) or paper.get("program_type") or "其他论文"
            tracks[label].add(key)
    # The review cache uses the OpenReview forum ID, including for old numeric bookmarks.
    links = verified_links(venue, year, root / "library/paper-links")

    def forums(keys):
        return {links.get(key, {}).get("forum_id") or key for key in keys}

    forum_ids = forums(forum_keys)
    if len(forum_ids) != len(forum_keys):
        raise ValueError(f"Two local papers refer to one forum in {venue}/{year}")
    names = [*labels.values(), *sorted(tracks.keys() - set(labels.values()))]
    return forum_ids, presentations, {name: forums(tracks[name]) for name in names if name in tracks}


def scope_coverage(directory, scope):
    forum_ids, presentations, tracks = scope
    copies = read_review_copies(directory, forum_ids)
    counts = count_coverage(forum_ids, copies)
    latest = max((timestamp for timestamp, status, notes in copies.values() if status == "available" and notes > 0),
                 default=None)
    if latest is not None:
        counts["latest_text_cache_date"] = datetime.fromtimestamp(latest, timezone.utc).date().isoformat()
    counts["papers"] += sum(presentations.values())
    counts.update(presentations)
    if tracks:
        counts["tracks"] = [{"label": name, **count_coverage(ids, copies)} for name, ids in tracks.items()]
    return counts


@lru_cache(maxsize=8)
def deployed_scope(path, venue, year, revision, root):
    snapshot = json.loads(path.read_text())
    metadata = snapshot["iclr"]
    if metadata["revision"] != revision or not metadata.get("reviewCoverage"):
        raise FileNotFoundError("No coverage for this deployed snapshot")
    return review_scope(snapshot["queries"]["papers"]["rows"], venue, year, root)


@lru_cache(maxsize=16)
def deployed_coverage(path, venue, year, revision, root, storage_version):
    scope = deployed_scope(path, venue, year, revision, root)
    counts = scope_coverage(review_directory(root, venue, year), scope)
    return {"journal_presentations": 0, **counts, "checked_at": datetime.now(timezone.utc).date().isoformat()}


def review_storage_version(directory):
    # SQLite can commit to the journal or WAL. Legacy JSON writes replace an
    # entry in the directory, so its timestamp changes with a new copy.
    return tuple(storage_fingerprint(directory / name) for name in (
        "review_text.sqlite3", "review_text.sqlite3-journal", "review_text.sqlite3-wal", "review_text"))


def live_coverage(directory, venue, year, revision, root):
    build = json.loads((directory / "data-app-build.json").read_text())
    name = build["snapshot"]["path"]
    if not re.fullmatch(r"snapshot\.[a-f0-9]{64}\.json", name):
        raise ValueError("Invalid deployed snapshot path")
    version = review_storage_version(review_directory(root, venue, year))
    return deployed_coverage(directory / name, venue, year, revision, root, version)


def publisher_relations(directory, sources, dois):
    """Crossref relations are publisher deposits. Absence of a deposited link is not a proof of privacy."""
    examined, reviews = set(), {}
    for source in sources:
        if not source["url"].startswith("https://api.crossref.org/"):
            continue
        content = source_bytes(directory / "raw", source)
        if content is None:
            continue
        result = json.loads(content).get("message", {})
        if not isinstance(result, dict):
            continue
        for work in result.get("items", []):
            doi = str(work.get("DOI", "")).lower()
            if doi not in dois:
                continue
            examined.add(doi)
            for rel, entries in work.get("relation", {}).items():
                if rel.lower().replace("-", "") in ("hasreview", "isreviewedby"):
                    reviews.setdefault(doi, []).extend(e.get("id", "") for e in entries)
    return {"examined_local_dois": len(examined), "article_review_links": reviews}


def edition_coverage(root, venue, year, folder, record, sources):
    snapshot = folder / "papers.jsonl"
    papers = []
    if snapshot.is_file():
        with snapshot.open() as stream:
            papers = [{"id": paper["id"], "status": paper.get("status"), "program_type": paper.get("program_type"),
                       "doi": paper.get("doi")} for paper in map(json.loads, stream)]
    counts = scope_coverage(review_directory(root, venue, year), review_scope(papers, venue, year, root))
    record.update(counts)
    if not papers:
        record["policy"] = {"code": "no_snapshot", "label": policies(root)["policies"]["no_snapshot"],
                            "url": record["homepage"]}
    dois = {paper["doi"].lower() for paper in papers if paper["doi"]}
    if dois:
        record["publisher_metadata"] = publisher_relations(folder, sources, dois)
    return record


def coverage_fingerprint(root, folder, sources, edition, code):
    venue, year = edition["venue"], edition["year"]
    links = root / "library/paper-links" / f"{venue}-{year}.json"
    inputs = [folder / "papers.jsonl", folder / "manifest.json", links]
    for source in sources:
        inputs.extend(source_candidates(folder / "raw", source))
    values = (code, edition, str(folder), sources, [storage_fingerprint(path) for path in inputs],
              review_storage_version(review_directory(root, venue, year)))
    return hashlib.sha256(json.dumps(values, sort_keys=True).encode()).hexdigest()


def build_report(root=ROOT, *, full=False):
    catalog = json.loads((root / "library/catalog.json").read_text())
    code = hashlib.sha256()
    scripts = Path(__file__).parent
    for name in ("review_coverage.py", "review_text.py", "raw_sources.py", "paper_links.py", "openreview_tracks.py", "paper_venues.py"):
        code.update((scripts / name).read_bytes())
    policy_path = root / "library/review-coverage/policy-sources.json"
    if policy_path.is_file():
        code.update(policy_path.read_bytes())
    code = code.hexdigest()
    checked_at = datetime.now(timezone.utc).date().isoformat()
    rows, totals, by_policy = [], Counter(), {}
    for edition in catalog["datasets"]:
        venue, year = edition["venue"], edition["year"]
        folder = root / "library" / venue / str(year)
        if edition["status"] == "existing":
            folder = root / edition["local_path"]
        policy = review_policy(venue, year, root)
        if not policy["url"]:
            policy["url"] = edition["homepage"]
        record = {"venue": venue, "year": year, "snapshot": edition["status"], "policy": policy,
                  "homepage": edition["homepage"]}
        manifest = folder / "manifest.json"
        sources = [source for source in json.loads(manifest.read_text()).get("sources", [])
                   if source["url"].startswith("https://api.crossref.org/")] if manifest.is_file() else []
        inputs = (root, folder, sources, record, code)
        fingerprint = coverage_fingerprint(*inputs)
        cache = root / ".runtime/review-coverage" / venue / f"{year}.json"
        saved = None
        if not full:
            try:
                saved = json.loads(cache.read_text())
            except (OSError, ValueError):
                pass
        row = saved.get("row") if isinstance(saved, dict) and saved.get("fingerprint") == fingerprint else None
        if not isinstance(row, dict) or not {"policy", "checked_at", *COUNT_FIELDS[:5]} <= row.keys():
            row = edition_coverage(root, venue, year, folder, record.copy(), sources)
            row.pop("homepage")
            row["checked_at"] = checked_at
            if coverage_fingerprint(*inputs) == fingerprint:
                try:
                    save(cache, {"fingerprint": fingerprint, "row": row})
                except OSError:
                    pass  # The report can still run in a read-only checkout.
        rows.append(row)
        counts = {key: row[key] for key in COUNT_FIELDS if key in row}
        totals.update(counts)
        by_policy.setdefault(row["policy"]["code"], Counter()).update(counts)
    return {"checked_at": checked_at, "measure": "按届次及论文 ID 计数。会议审稿覆盖数使用可追溯的公开评审段落。受邀期刊展示、MLRC 复现展示与仅日程收录的演示另计。",
            "totals": totals, "by_policy": by_policy, "editions": rows}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true", help="Update the checked-in per-edition coverage report")
    parser.add_argument("--full", action="store_true", help="Recompute every edition without using cached coverage")
    parser.add_argument("--prepare-index", action="store_true", help="Index coverage counts in existing public review databases")
    args = parser.parse_args()
    if args.prepare_index:
        catalog = json.loads((ROOT / "library/catalog.json").read_text())
        for edition in catalog["datasets"]:
            venue, year = edition["venue"], edition["year"]
            if prepare_review_index(review_directory(ROOT, venue, year)):
                print(f"Indexed {venue} {year} public reviews", file=sys.stderr, flush=True)
    with file_lock(ROOT / ".runtime/catalog.lock"):
        report = build_report(full=args.full)
        if args.write:
            save(ROOT / "library/review-coverage/editions.json", report)
    print(json.dumps(report if not args.write else report["totals"], ensure_ascii=False, indent=2))
