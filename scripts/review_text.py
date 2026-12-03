#!/usr/bin/env python3
"""Fetch and cache public Official_Review text without changing rating snapshots."""

import argparse
import json
import re
import sqlite3
import sys
import tempfile
import threading
import time
from datetime import datetime, timezone
from contextlib import closing
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import ProxyHandler, Request, build_opener

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.browser_reviews import BrowserReviewError, retrieve_pages
from scripts.openreview_tracks import REVIEW_VENUES, review_tracks


def review_directory(root, venue, year):
    if venue == "iclr" and year in (2026, 2027):
        return root / f"iclr{year}"
    return root / "library" / venue / str(year) / "raw" / "public_reviews"


TEXT_FIELDS = {
    "summary": "论文概述", "strengths": "优点", "weaknesses": "不足", "questions": "问题与建议",
    "limitations": "局限性", "review": "具体评价", "main_review": "具体评价",
    "comments": "补充评价", "justification": "评分理由", "soundness_justification": "可靠性说明",
    "summary_of_the_review": "评价总结", "summary_of_the_paper": "论文概述",
    "paper_summary": "论文概述", "critical_strengths": "主要优点", "critical_weaknesses": "主要不足",
    "questions_for_authors": "作者需回应的问题", "flag_for_ethics_review": "伦理审查标记",
    "code_of_conduct": "行为准则声明",
}
_guard = threading.Lock()
_blocked_until = 0
_rate_limited_until = 0
RATE_LIMIT_MESSAGE = "OpenReview 正在限流，请稍后重试。"
_browser_verification_until = 0
REVIEW_MAX_AGE = 7 * 86400
_refresh_slot = threading.BoundedSemaphore(1)
_refresh_after = {}


class BrowserVerificationRequired(Exception):
    """OpenReview can return its verification HTML with HTTP 200."""


def rate_limit_deadline(error, now):
    value = str((error.headers or {}).get("Retry-After", "")).strip()
    try:
        if re.fullmatch(r"[0-9]+", value):
            return max(now + 60, now + int(value))
        if value:
            retry_at = parsedate_to_datetime(value)
            if retry_at.tzinfo is None:
                retry_at = retry_at.replace(tzinfo=timezone.utc)
            return max(now + 60, retry_at.timestamp())
    except (ValueError, TypeError, OverflowError):
        pass
    return now + 60


def timestamp():
    return datetime.now(timezone.utc).isoformat()


def save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    # The website and background sync can finish the same paper concurrently.
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, prefix=path.name + ".", suffix=".tmp", delete=False) as handle:
        temp = Path(handle.name)
        try:
            handle.write(json.dumps(value, ensure_ascii=False, indent=2) + "\n")
            handle.close()
            temp.replace(path)
        finally:
            temp.unlink(missing_ok=True)


def unwrap(value):
    return value.get("value") if isinstance(value, dict) else value


def is_public_note(note):
    readers = note.get("readers")
    return (isinstance(readers, list) and "everyone" in readers
            and not note.get("nonreaders") and not note.get("ddate"))


def public_note_content(content):
    result = {}
    for key, field in content.items():
        if isinstance(field, dict):
            readers = field.get("readers", ["everyone"])
            if field.get("nonreaders") or not isinstance(readers, list) or "everyone" not in readers:
                continue
        result[key] = field
    return result


def public_notes(notes, year, paper_id, venue="iclr", *, track=None):
    """Strip private notes and private fields before writing any cache."""
    domain = re.escape(REVIEW_VENUES[venue])
    tracks = (track,) if track else review_tracks(venue, year)
    group = "(?:" + "|".join(map(re.escape, tracks)) + ")"
    invitation = re.compile(rf"{domain}/{year}/{group}/(?:Paper|Submission)\d+/-/(?:Official_Review|Review)")
    result = []
    for note in notes:
        if (note.get("forum") != paper_id or not is_public_note(note)
                or not any(invitation.fullmatch(i) for i in note.get("invitations", []))):
            continue
        clean = {k: note[k] for k in ("id", "forum", "readers", "invitations", "signatures", "mdate") if k in note}
        clean["content"] = public_note_content(note.get("content", {}))
        result.append(clean)
    return result


def reviewer_alias(signatures):
    aliases = set()
    for signature in signatures:
        match = re.search(r"/(?:Anon)?Reviewer_([^/]+)$", signature)
        if match:
            aliases.add(match.group(1))
        elif "/Reviewers/" in signature:
            aliases.add(signature.rsplit("/", 1)[-1])
    return next(iter(aliases)) if len(aliases) == 1 else None


def normalize(notes, year, paper_id, venue="iclr"):
    """Keep only public official reviews for this forum and venue, keyed by alias."""
    reviews = []
    seen = set()
    for note in public_notes(notes, year, paper_id, venue):
        note_id = note.get("id")
        if not note_id or note_id in seen:
            continue
        seen.add(note_id)
        content = note.get("content", {})
        sections = []
        for field, raw_value in content.items():
            if field in {"title", "rating", "confidence", "soundness", "presentation", "informativeness", "contribution",
                         "code_of_conduct", "flag_for_ethics_review", "recommendation", "overall_recommendation",
                         "compliance_with_LLM_reviewing_policy", "code_of_conduct_acknowledgement",
                         "quality", "clarity", "significance", "originality"}:
                continue
            label = TEXT_FIELDS.get(field, field.replace("_", " ").capitalize())
            text = unwrap(raw_value)
            if isinstance(text, str) and text.strip():
                sections.append({"field": field, "label": label, "text": text})
        reviews.append({"id": note_id, "reviewer": reviewer_alias(note.get("signatures", [])),
                        "url": f"https://openreview.net/forum?id={paper_id}&noteId={note_id}",
                        "rating": next((unwrap(content[k]) for k in ("rating", "overall_recommendation", "recommendation")
                                        if unwrap(content.get(k)) is not None), None), "modified_at": note.get("mdate"),
                        "sections": sections})
    return reviews


def review_result(year, paper_id, pages, *, transport, retrieved_at=None, venue="iclr", archive_url=None):
    reviews = normalize([note for page in pages for note in page["notes"]], year, paper_id, venue)
    return {"status": "available" if any(r["sections"] for r in reviews) else "empty",
              "paper_id": paper_id, "year": year, "retrieved_at": retrieved_at or timestamp(),
              "source": "OpenReview 官方公开评审", "source_url": f"https://openreview.net/forum?id={paper_id}",
              "transport": transport, "reviews": reviews, **({"archive_url": archive_url} if archive_url else {})}


def store_reviews(year, paper_id, pages, root=ROOT, *, transport, retrieved_at=None, venue="iclr"):
    """Use the same public-only cache format for on-demand and batch retrieval."""
    pages = [{"notes": public_notes(page["notes"], year, paper_id, venue)} for page in pages]
    result = review_result(year, paper_id, pages, transport=transport, retrieved_at=retrieved_at, venue=venue)
    directory = review_directory(root, venue, year)
    save(directory / "raw/review_text" / f"{paper_id}.json", {
        "retrieved_at": result["retrieved_at"], "transport": transport, "pages": pages,
    })
    save(directory / "review_text" / f"{paper_id}.json", result)
    return result


def store_review_batch(year, papers, root=ROOT, *, retrieved_at, venue="iclr", transport="browser", archive_url=None,
                       track=None):
    """Commit a whole public batch together, avoiding thousands of small files."""
    rows, results = [], []
    for paper in papers:
        notes = public_notes(paper["notes"], year, paper["id"], venue, track=track)
        result = review_result(year, paper["id"], [{"notes": notes}], transport=transport, retrieved_at=retrieved_at, venue=venue, archive_url=archive_url)
        results.append(result)
        rows.append((paper["id"], datetime.fromisoformat(retrieved_at).timestamp(), json.dumps(result, ensure_ascii=False),
                     json.dumps({"retrieved_at": retrieved_at, "transport": transport, "pages": [{"notes": notes}]}, ensure_ascii=False)))
    write_review_rows(root, venue, year, rows)
    return results


def write_review_rows(root, venue, year, rows):
    path = review_directory(root, venue, year) / "review_text.sqlite3"
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path, timeout=30)) as database, database:
        database.execute("CREATE TABLE IF NOT EXISTS reviews (paper_id TEXT PRIMARY KEY, cached_at REAL NOT NULL, result TEXT NOT NULL, raw TEXT NOT NULL)")
        database.executemany("INSERT INTO reviews VALUES (?, ?, ?, ?) ON CONFLICT(paper_id) DO UPDATE SET "
                             "cached_at=excluded.cached_at, result=excluded.result, raw=excluded.raw "
                             "WHERE (json_extract(excluded.result, '$.status') = 'available', excluded.cached_at) >= "
                             "(json_extract(reviews.result, '$.status') = 'available', reviews.cached_at)", rows)


def cache_priority(status, cached_at):
    """An empty observation cannot displace public text. Within each class use the latest copy."""
    return status == "available", cached_at


def decode_cached_review(raw):
    record = json.loads(raw)
    if not isinstance(record, dict) or record.get("status") not in ("available", "empty"):
        raise ValueError("Invalid cached review status")
    reviews = record.get("reviews")
    if not isinstance(reviews, list) or any(
        not isinstance(review, dict) or not isinstance(review.get("sections"), list) for review in reviews
    ):
        raise ValueError("Invalid cached reviews")
    return record


def read_review_file(path):
    record = decode_cached_review(path.read_text(encoding="utf-8"))
    retrieved_at = record.get("retrieved_at")
    if not isinstance(retrieved_at, str):
        raise ValueError("Missing cached review timestamp")
    return record, datetime.fromisoformat(retrieved_at).timestamp()


def cached_review(year, paper_id, root=ROOT, venue="iclr"):
    directory = review_directory(root, venue, year)
    path = directory / "review_text" / f"{paper_id}.json"
    cached, cached_at, error = None, 0, None
    try:
        cached, cached_at = read_review_file(path)
    except FileNotFoundError:
        pass
    except (OSError, ValueError) as exc:
        error = exc

    database_path = directory / "review_text.sqlite3"
    try:
        if database_path.is_file():
            with closing(sqlite3.connect(database_path.as_uri() + "?mode=ro", uri=True, timeout=5)) as database:
                row = database.execute("SELECT cached_at, result FROM reviews WHERE paper_id = ?", (paper_id,)).fetchone()
            if row:
                candidate = decode_cached_review(row[1])
                if cached is None or cache_priority(candidate["status"], row[0]) > cache_priority(cached["status"], cached_at):
                    return candidate, row[0]
    except (OSError, sqlite3.Error, ValueError) as exc:
        error = exc
    if cached is None and error is not None:
        raise OSError("Cannot read local review cache") from error
    return cached, cached_at


def schedule_refresh(year, paper_id, root, venue):
    """Serve stale text immediately; at most one public recheck runs in this process."""
    now = time.time()
    if now < max(_blocked_until, _rate_limited_until, _browser_verification_until) or not _refresh_slot.acquire(blocking=False):
        return
    key = (root, venue, year, paper_id)
    if now < _refresh_after.get(key, 0):
        _refresh_slot.release()
        return
    for expired in [k for k, end in _refresh_after.items() if end <= now]:
        del _refresh_after[expired]
    _refresh_after[key] = now + 3600

    def check():
        try:
            retrieve(year, paper_id, root, venue=venue, refresh=True, public_http_only=True)
        except (OSError, sqlite3.Error, ValueError, KeyError, TypeError) as exc:
            print(f"Public review refresh failed for {venue}/{year}/{paper_id}: {exc}", file=sys.stderr)
        finally:
            _refresh_slot.release()
    try:
        threading.Thread(target=check, name="public-review-refresh", daemon=True).start()
    except RuntimeError:
        _refresh_slot.release()


def neurips_archive_review(paper_id, root):
    from scripts.neurips_review_archive import download, normalize

    try:
        row, _ = normalize(paper_id, download(paper_id, root))
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if row is None:
        return None
    write_review_rows(root, "neurips", 2026, [row])
    return cached_review(2026, paper_id, root, "neurips")[0]


def retrieve(year, paper_id, root=ROOT, *, refresh=False, input_path=None, venue="iclr", revalidate=False,
             public_http_only=False, allow_neurips_archive=True):
    """One public forum request at a time; do not retry browser challenges in a loop."""
    global _blocked_until, _rate_limited_until, _browser_verification_until
    if year not in (2025, 2026, 2027) or venue not in REVIEW_VENUES or not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", paper_id):
        raise ValueError("Invalid year or forum ID")
    raw_dir = review_directory(root, venue, year) / "raw/review_text"
    # Local cached reviews must not queue behind unrelated network requests.
    cached, cached_at = cached_review(year, paper_id, root, venue)
    def reusable(cached, cached_at):
        return cached and not refresh and input_path is None and (
            cached.get("status") == "available" or time.time() - cached_at < 24 * 3600)

    if reusable(cached, cached_at):
        if revalidate and cached.get("status") == "available" and time.time() - cached_at >= REVIEW_MAX_AGE:
            schedule_refresh(year, paper_id, root, venue)
        return cached, 200
    with _guard:
        cached, cached_at = cached_review(year, paper_id, root, venue)
        if reusable(cached, cached_at):
            return cached, 200
        # Use the archive for missing text. Refreshing a local copy checks OpenReview.
        if (allow_neurips_archive and (venue, year) == ("neurips", 2026)
                and input_path is None and not public_http_only and (not cached or cached["status"] != "available")):
            archived = neurips_archive_review(paper_id, root)
            if archived:
                return archived, 200
        if input_path is None and time.time() < _rate_limited_until:
            if cached and cached.get("status") == "available":
                return {**cached, "stale": True, "message": "OpenReview 正在限流，显示上次成功获取的公开评价。"}, 200
            return {"status": "blocked", "paper_id": paper_id, "reviews": [],
                    "browser_status": "rate_limited", "message": RATE_LIMIT_MESSAGE}, 503
        if input_path is None and time.time() < _browser_verification_until and (not refresh or public_http_only):
            if cached and cached.get("status") == "available":
                return cached, 200
            return {"status": "blocked", "paper_id": paper_id, "reviews": [], "browser_status": "verification_required",
                    "message": "OpenReview 仍要求验证，已暂停自动请求。若点完 Verify 后又回到验证页，可以关闭它，稍后再试。"}, 503
        pages, notes, offset = [], [], 0
        transport = "http"
        try:
            if input_path is not None:
                payload = json.loads(input_path.read_text())
                notes = payload["notes"] if isinstance(payload, dict) else payload
                pages = [payload]
            else:
                if time.time() < _blocked_until:
                    raise BrowserVerificationRequired()
                opener = build_opener(ProxyHandler({}))
                track_prefixes = tuple(f"{REVIEW_VENUES[venue]}/{year}/{track}/" for track in review_tracks(venue, year))
                count, seen = None, set()
                while True:
                    url = "https://api2.openreview.net/notes?" + urlencode({"forum": paper_id, "limit": 1000, "offset": offset, "count": "true"})
                    request = Request(url, headers={"User-Agent": "PaperReading-public-reviews/1.0", "Accept": "application/json"})
                    with opener.open(request, timeout=15) as response:
                        payload = response.read()
                        if "text/html" in response.headers.get("Content-Type", "") and (b"cf-turnstile" in payload or b"Verifying your browser" in payload):
                            raise BrowserVerificationRequired()
                        page = json.loads(payload)
                    reported = page.get("count") if isinstance(page, dict) else None
                    batch = page.get("notes") if isinstance(page, dict) else None
                    if (type(reported) is not int or reported < 0 or not isinstance(batch, list)
                            or (count is not None and reported != count) or offset + len(batch) > reported):
                        raise ValueError("Inconsistent review pagination")
                    ids = {n["id"] for n in batch if isinstance(n, dict) and isinstance(n.get("id"), str) and n["id"]}
                    if len(ids) != len(batch) or seen.intersection(ids):
                        raise ValueError("Missing or duplicate note ID in review pagination")
                    count = reported
                    seen.update(ids)
                    pages.append(page)
                    notes.extend(batch)
                    offset += len(batch)
                    if offset == count:
                        public_submission = any(
                            n.get("id") == n.get("forum") == paper_id and not n.get("ddate")
                            and not n.get("nonreaders") and "everyone" in n.get("readers", [])
                            and any(invitation.startswith(track_prefixes) for invitation in n.get("invitations", []))
                            for n in notes
                        )
                        if not public_submission and not public_notes(notes, year, paper_id, venue):
                            raise ValueError("Public forum not present in response")
                        break
                    if not batch:
                        raise ValueError("Review pagination ended early")
        except (HTTPError, URLError, TimeoutError, BrowserVerificationRequired, ValueError, KeyError) as error:
            if input_path is not None:
                raise
            verification = isinstance(error, BrowserVerificationRequired)
            code = error.code if isinstance(error, HTTPError) else 200 if verification else None
            blocked = verification or code in (403, 429)
            if code == 429:
                _rate_limited_until = rate_limit_deadline(error, time.time())
            elif blocked and time.time() >= _blocked_until:
                _blocked_until = time.time() + 900
            failure = {"source": "openreview", "year": year, "paper_id": paper_id,
                       "retrieved_at": timestamp(), "http_status": code, "error": type(error).__name__}
            save(raw_dir / "last_error.json", failure)
            try:
                if code == 429:
                    raise BrowserReviewError("rate_limited", RATE_LIMIT_MESSAGE)
                if public_http_only:
                    raise BrowserReviewError("unavailable", "OpenReview 暂未返回此会议的公开审稿，请稍后重试。")
                pages = retrieve_pages(year, paper_id) if venue == "iclr" else retrieve_pages(year, paper_id, venue)
                notes = [note for page in pages for note in page["notes"]]
                transport = "browser"
            except BrowserReviewError as browser_error:
                save(raw_dir / "last_error.json", {**failure, "browser_status": browser_error.status})
                if browser_error.status == "rate_limited":
                    _rate_limited_until = max(_rate_limited_until, time.time() + 60)
                elif browser_error.status == "verification_required":
                    _browser_verification_until = time.time() + 900
                message = str(browser_error)
                if cached and cached.get("status") == "available":
                    return {**cached, "stale": True, "browser_status": browser_error.status,
                            "message": f"{message} 正在显示上次成功获取的公开评价。"}, 200
                return {"status": "blocked" if blocked else "unavailable", "paper_id": paper_id,
                        "reviews": [], "browser_status": browser_error.status, "message": message}, 503
        if input_path is None:
            _browser_verification_until = 0
        pages = [{"notes": page["notes"] if isinstance(page, dict) else page} for page in pages]
        if cached and cached.get("status") == "available" and not any(
                r["sections"] for r in normalize(notes, year, paper_id, venue)):
            return {**cached, "stale": True, "message": "此次查询未返回审稿正文，当前展示已有的公开归档。"}, 200
        return store_reviews(year, paper_id, pages, root, transport=transport, venue=venue), 200


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--year", type=int, choices=[2025, 2026, 2027], default=2027)
    parser.add_argument("--venue", choices=REVIEW_VENUES, default="iclr")
    parser.add_argument("--paper-id", required=True)
    parser.add_argument("--refresh", action="store_true")
    parser.add_argument("--input", type=Path, help="Import an exported public OpenReview notes JSON")
    args = parser.parse_args()
    result, status = retrieve(args.year, args.paper_id, refresh=args.refresh, input_path=args.input, venue=args.venue)
    print(json.dumps({k: v for k, v in result.items() if k != "reviews"}, ensure_ascii=False, indent=2))
    raise SystemExit(0 if status == 200 else 1)


if __name__ == "__main__":
    main()
