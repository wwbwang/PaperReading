"""Shared reader for the public NeurIPS 2026 review archive on potentialpaper."""

from contextlib import contextmanager
from datetime import datetime
from email.utils import parsedate_to_datetime
import fcntl
from functools import partial
from gzip import GzipFile
import hashlib
import json
import re
from ssl import SSLCertVerificationError
from time import sleep, time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from scripts.archive_ratings import score
from scripts.paper_links import valid_forum
from scripts.review_text import TEXT_FIELDS

VENUE = "neurips"
YEAR = 2026
TRACK = "openreview:NeurIPS.cc/2026/Conference"
SCORES_URL = "https://potentialpaper.com/api/v1/pages/venue%3Aneurips%2F2026/papers"
TEXT_HEADERS = {"Accept": "application/json", "User-Agent": "PaperReading/1.0 (public research metadata)"}
TEXT_LIMIT = 2_000_000
SCORE_LIMITS = {"rating": 6, "confidence": 5, "quality": 4, "clarity": 4, "significance": 4, "originality": 4}
PROSE_LABELS = {
    **TEXT_FIELDS,
    "strengths_and_weaknesses": "优点与不足",
    "final_justification": "最终评分理由",
    "paper_formatting_concerns": "排版与格式",
}
PROSE_FIELDS = ("summary", "strengths_and_weaknesses", "questions", "limitations",
                "final_justification", "paper_formatting_concerns")


def archive_url(forum):
    return f"https://potentialpaper.com/api/v1/pages/openreview%3A{forum}/submissions"


def reviewer_alias(signature):
    match = re.fullmatch(r"Reviewer ([A-Za-z0-9_-]+)", signature or "")
    return match[1] if match else None


def score_values(fields):
    return {key: value for key, maximum in SCORE_LIMITS.items()
            if (value := score(fields.get(key), maximum)) is not None}


def bulk_ratings(raw, eligible):
    ratings = {}
    for line in raw.splitlines():
        for submission in json.loads(line)["submissions"]:
            forum = submission["externalId"]
            url = f"https://openreview.net/forum?id={forum}"
            if (forum not in eligible or submission["venue"]["id"] != TRACK
                    or submission["status"] != "accepted" or submission["url"] != url):
                continue
            reviews = []
            seen = set()
            for item in submission["reviews"]:
                note_id = item["id"]
                if (not valid_forum(note_id) or item["url"] != f"{url}&noteId={note_id}"
                        or item["license"] != "CC-BY-4.0"):
                    continue
                values = score_values(item["scores"])
                if "rating" not in values:
                    continue
                if note_id in seen:
                    raise ValueError(f"Duplicate score note for {forum}: {note_id}")
                seen.add(note_id)
                reviews.append({"note_id": note_id, "reviewer": reviewer_alias(item["signature"]),
                                "url": item["url"], "license": item["license"], **values})
            if reviews:
                row = {"id": forum, "reviews": reviews}
                if forum in ratings and ratings[forum] != row:
                    raise ValueError(f"Conflicting bulk ratings for {forum}")
                ratings[forum] = row
    if not ratings:
        raise ValueError("No verifiable NeurIPS 2026 scores in the public archive")
    return ratings


def normalize(forum, raw):
    url = f"https://openreview.net/forum?id={forum}"
    submissions = [item for item in json.loads(raw)["submissions"]
                   if item["externalId"] == forum and item["venue"]["id"] == TRACK
                   and item["url"] == url and item["status"] == "accepted"]
    if not submissions:
        return None, []
    if len(submissions) != 1:
        raise ValueError(f"Multiple matching submissions for {forum}")
    submission = submissions[0]
    notes, scores, seen = [], [], set()
    for item in submission["notes"]:
        note_id = item["externalId"]
        note_url = f"{url}&noteId={note_id}"
        if (not valid_forum(note_id) or item["kind"] != "review" or item["invitation"] != "Official_Review"
                or item["url"] != note_url or item["license"] != "CC-BY-4.0"):
            continue
        if note_id in seen:
            raise ValueError(f"Duplicate note for {forum}: {note_id}")
        seen.add(note_id)
        reviewer = reviewer_alias(item["signature"])
        fields = item["content"]
        values = score_values(fields)
        sections = [{"field": key, "label": PROSE_LABELS[key], "text": value}
                    for key in PROSE_FIELDS if isinstance(value := fields.get(key), str) and value.strip()]
        if sections:
            notes.append({"id": note_id, "reviewer": reviewer, "rating": values.get("rating"),
                          "url": note_url, "license": item["license"], "sections": sections})
        if "rating" in values:
            scores.append({"note_id": note_id, "reviewer": reviewer, "url": note_url, "license": item["license"], **values})
    if not notes:
        return None, scores
    retrieved_at = submission["fetchedAt"]
    at = datetime.fromisoformat(retrieved_at)
    if at.tzinfo is None:
        raise ValueError(f"Missing archive timestamp offset for {forum}")
    result = {"status": "available", "paper_id": forum, "year": YEAR, "retrieved_at": retrieved_at,
              "source": "OpenReview 公开评审，经 potentialpaper 归档", "source_url": url,
              "transport": "public_archive", "archive_url": archive_url(forum), "reviews": notes}
    receipt = {"source": result["archive_url"], "sha256": hashlib.sha256(raw).hexdigest(), "forum": forum,
               "track": TRACK, "ratings": scores}
    return (forum, at.timestamp(), json.dumps(result, ensure_ascii=False), json.dumps(receipt)), scores


def retry_delay(error):
    value = error.headers.get("Retry-After")
    if value and value.isdigit():
        return int(value)
    if value:
        try:
            return max(0, parsedate_to_datetime(value).timestamp() - time())
        except (ValueError, TypeError, OverflowError):
            pass
    return {403: 300, 429: 60}.get(error.code, 0)


def download(forum, root, *, fetch_response=None):
    if not valid_forum(forum):
        raise ValueError("Invalid NeurIPS forum ID")
    return request_archive(root, fetch_response or fetch, forum)


@contextmanager
def batch_download():
    try:
        from requests import RequestException, Session
    except ImportError:
        yield download
        return
    with Session() as session:
        # Use the public endpoint without netrc credentials and keep proxy settings.
        session.auth = lambda request: request

        def fetch_response(forum):
            url = archive_url(forum)
            try:
                with session.get(url, headers=TEXT_HEADERS, timeout=20, stream=True, allow_redirects=False) as response:
                    if response.status_code != 200:
                        raise HTTPError(url, response.status_code, response.reason, response.headers, None)
                    if response.url != url or response.headers.get("Content-Type", "").split(";", 1)[0] != "application/json":
                        raise ValueError("Unexpected archive response")
                    body = bytearray()
                    for chunk in response.iter_content(65_536):
                        body.extend(chunk)
                        if len(body) > TEXT_LIMIT:
                            raise ValueError("Archive response exceeds size limit")
                    return bytes(body)
            except RequestException as error:
                raise URLError(error) from error

        yield partial(download, fetch_response=fetch_response)


def download_scores(root):
    return request_archive(root, fetch_scores)


def request_archive(root, fetch_response, *args):
    path = root / ".runtime/review-sync/neurips-2026-archive-requests.lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+") as lock:
        # The live site and the bulk importer share the upstream request budget.
        fcntl.flock(lock, fcntl.LOCK_EX)
        lock.seek(0)
        wait = float(lock.read().strip() or 0) - time()
        if wait > 1:
            raise OSError("Public review archive is temporarily paused")
        sleep(max(0, wait))
        retry_at = 0
        try:
            for delay in (2, 4, None):
                try:
                    return fetch_response(*args)
                except HTTPError as error:
                    retry_at = time() + retry_delay(error)
                    raise
                except (URLError, TimeoutError, ConnectionError) as error:
                    if delay is None or isinstance(getattr(error, "reason", None), SSLCertVerificationError):
                        raise
                    sleep(delay)
        finally:
            lock.seek(0)
            lock.truncate()
            lock.write(f"{max(retry_at, time() + 1)}\n")


def fetch(forum):
    request = Request(archive_url(forum), headers=TEXT_HEADERS)
    with urlopen(request, timeout=20) as response:
        if response.geturl() != request.full_url or response.headers.get_content_type() != "application/json":
            raise ValueError("Unexpected archive response")
        body = response.read(TEXT_LIMIT + 1)
    if len(body) > TEXT_LIMIT:
        raise ValueError("Archive response exceeds size limit")
    return body


def fetch_scores():
    request = Request(SCORES_URL, headers={"Accept": "application/x-ndjson", "Accept-Encoding": "gzip",
                      "User-Agent": "PaperReading/1.0 (public research metadata)"})
    limit = 32 * 1024 * 1024
    with urlopen(request, timeout=120) as response:
        if response.geturl() != SCORES_URL or response.headers.get_content_type() != "application/x-ndjson":
            raise ValueError("Unexpected bulk scores response")
        if response.headers.get("Content-Encoding") == "gzip":
            with GzipFile(fileobj=response) as stream:
                body = stream.read(limit + 1)
        else:
            body = response.read(limit + 1)
    if len(body) > limit:
        raise ValueError("Bulk scores response exceeds size limit")
    return body
