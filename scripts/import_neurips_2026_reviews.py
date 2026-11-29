"""Import NeurIPS 2026 main-track reviews published by potentialpaper.

Docs: https://potentialpaper.com/openapi.json
Cached notes keep the OpenReview link and CC BY 4.0 attribution.
"""

import argparse
from contextlib import closing, nullcontext
import fcntl
import json
import re
import sqlite3
from ssl import SSLCertVerificationError
import sys
from pathlib import Path
from urllib.error import HTTPError, URLError

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.neurips_review_archive import (
    SCORE_LIMITS, TRACK, VENUE, YEAR, archive_url, batch_download, bulk_ratings,
    download, download_scores, normalize,
)
from scripts.openreview_tracks import paper_review_track
from scripts.paper_links import valid_forum
from scripts.review_coverage import has_review_index
from scripts.review_text import review_directory, write_review_rows
from scripts.sync_library import write_papers

CHECKPOINT_SIZE = 25
MAX_CONSECUTIVE_NETWORK_FAILURES = 3


def eligible(paper):
    return (valid_forum(paper["id"]) and paper["status"] in {"Accepted", "Oral", "Spotlight", "Poster"}
            and paper_review_track(VENUE, YEAR, paper) == "Conference")


def cached_reviews(root, eligible_ids, scored):
    path = review_directory(root, VENUE, YEAR) / "review_text.sqlite3"
    if not path.is_file():
        return set(), {}
    rows = {}
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=30)) as db:
        db.execute("BEGIN")
        query = "SELECT paper_id FROM review_statistics WHERE status = 'available' AND notes > 0" if has_review_index(db) else """
            SELECT paper_id FROM reviews
            WHERE json_extract(result, '$.status') = 'available'
              AND EXISTS (SELECT 1 FROM json_each(reviews.result, '$.reviews')
                          WHERE json_array_length(value, '$.sections') > 0)
        """
        with_text = eligible_ids.intersection(forum for forum, in db.execute(query))
        for forum in sorted(with_text.difference(scored)):
            archive, raw = db.execute(
                "SELECT json_extract(result, '$.archive_url'), raw FROM reviews WHERE paper_id = ?", (forum,)
            ).fetchone()
            if archive == archive_url(forum) and raw:
                receipt = json.loads(raw)
                if (receipt.get("forum") == forum and receipt.get("source") == archive
                        and receipt.get("track") == TRACK and receipt.get("ratings")):
                    rows[forum] = {"id": forum, "reviews": receipt["ratings"]}
    return with_text, rows


def sync(root=ROOT, *, limit=100, captures=None, scores_only=False, download_review=None):
    lock_path = root / ".runtime/review-sync/neurips-2026-archive.lock"
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return sync_papers(root, limit, captures, scores_only, download_review or download)


def sync_papers(root, limit, captures, scores_only, download_review):
    library = root / "library"
    path = library / "ratings/neurips-2026.jsonl"
    with (library / "neurips/2026/papers.jsonl").open() as snapshot:
        papers = [paper for paper in map(json.loads, snapshot) if eligible(paper)]
    prior = {r["id"]: r for r in map(json.loads, path.read_text().splitlines())} if path.exists() else {}
    ids = {p["id"] for p in papers}
    if scores_only:
        published = bulk_ratings(download_scores(root), ids)
        new = {forum: row for forum, row in published.items() if forum not in prior}
        provenance_fields = ("url", "license")
        enriched = 0
        for forum in prior.keys() & published.keys():
            archived = {r["note_id"]: r for r in published[forum]["reviews"]}
            for review in prior[forum]["reviews"]:
                source = archived.get(review.get("note_id"))
                if not source or any(review.get(key) != source.get(key) for key in SCORE_LIMITS):
                    continue
                if any(review.get(key) and review[key] != source[key] for key in provenance_fields):
                    continue
                missing = {key: source[key] for key in provenance_fields if not review.get(key)}
                if missing:
                    review.update(missing)
                    enriched += 1
        if new or enriched:
            path.parent.mkdir(parents=True, exist_ok=True)
            prior.update(new)
            write_papers(path, prior.values())
        print(f"Verified bulk scores for {len(published)} papers. Added {len(new)}. "
              f"Completed provenance for {enriched} reviews.", flush=True)
        return 0, len(prior), 0
    focus = re.compile(r"image|video|vision|restoration|super-resolution|visual|diffusion", re.I)
    papers.sort(key=lambda p: (p["status"] != "Oral", p["status"] != "Spotlight",
                               not focus.search(p["title"]), p["title"].casefold(), p["id"]))
    reused = {}
    if captures is not None:
        papers = [p for p in papers if (captures / (p["id"] + ".json")).is_file()]
    else:
        with_text, reused = cached_reviews(root, ids, prior)
        prior.update(reused)
        papers = [p for p in papers if p["id"] not in with_text][:limit]
    batch, failures, imported = [], 0, 0
    consecutive_network_failures = 0
    scores_changed = bool(reused)

    def checkpoint():
        nonlocal scores_changed
        if batch:
            write_review_rows(root, VENUE, YEAR, batch)
            batch.clear()
        if scores_changed:
            path.parent.mkdir(parents=True, exist_ok=True)
            write_papers(path, prior.values())
            scores_changed = False

    if reused:
        checkpoint()
        print(f"Reused cached ratings for {len(reused)} papers.", flush=True)

    for index, paper in enumerate(papers, 1):
        forum = paper["id"]
        row, scores = None, []
        try:
            raw = (captures / (forum + ".json")).read_bytes() if captures is not None else download_review(forum, root)
            row, scores = normalize(forum, raw)
            consecutive_network_failures = 0
        except HTTPError as error:
            print(f"{forum}: HTTP {error.code}, Retry-After={error.headers.get('Retry-After')}", file=sys.stderr)
            if error.code != 404:
                failures += 1
                break
            consecutive_network_failures = 0
        except (URLError, ConnectionError, TimeoutError) as error:
            print(f"{forum}: {error}", file=sys.stderr)
            failures += 1
            consecutive_network_failures += 1
            if (isinstance(getattr(error, "reason", None), SSLCertVerificationError)
                    or consecutive_network_failures == MAX_CONSECUTIVE_NETWORK_FAILURES):
                break
        except (OSError, ValueError, KeyError, TypeError) as error:
            print(f"{forum}: {error}", file=sys.stderr)
            failures += 1
            break
        if row:
            batch.append(row)
            imported += 1
        if scores:
            rating = {"id": forum, "reviews": scores}
            if prior.get(forum) != rating:
                prior[forum] = rating
                scores_changed = True
        if index % CHECKPOINT_SIZE == 0:
            checkpoint()
            print(f"{index}/{len(papers)} checked. {imported} with text, {len(prior)} total scored papers.", flush=True)
    checkpoint()
    return imported, len(prior), failures


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, default=100, help="Maximum public requests in one run")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--captures", type=Path, help="Import saved public responses named by forum ID")
    mode.add_argument("--scores-only", action="store_true", help="Import all public main-track scores from the bulk feed")
    args = parser.parse_args()
    if args.limit < 1:
        parser.error("--limit must be positive")
    try:
        with (nullcontext(download) if args.captures or args.scores_only else batch_download()) as download_review:
            texts, scores, failures = sync(limit=args.limit, captures=args.captures, scores_only=args.scores_only,
                                           download_review=download_review)
    except BlockingIOError:
        parser.exit(1, "Another NeurIPS 2026 archive sync is running.\n")
    except (OSError, ValueError, KeyError, TypeError) as error:
        parser.exit(1, f"Public review archive: {error}\n")
    if not args.scores_only:
        print(f"Imported review text for {texts} papers. Total scored papers: {scores}.")
    sys.exit(bool(failures))
