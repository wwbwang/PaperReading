"""Fill missing ICLR 2027 review texts from the public potentialpaper archive."""

import argparse
from collections import Counter
from contextlib import closing, nullcontext
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sqlite3
from urllib.error import HTTPError

from scripts.neurips_review_archive import archive_url, batch_download, reviewer_alias
from scripts.paper_links import valid_forum
from scripts.review_text import ROOT, TEXT_FIELDS, cached_review, decode_cached_review, write_review_rows

TRACK = "openreview:ICLR.cc/2027/Conference"
FIELDS = ("paper_summary", "critical_strengths", "critical_weaknesses", "questions_for_authors")


def missing_aliases(scores, notes):
    counts = Counter(r["reviewer"] for r in scores if r.get("reviewer"))
    covered = {r["reviewer"] for r in notes if r["sections"]}
    return {alias for alias, count in counts.items() if count == 1 and alias not in covered}


def archive_notes(forum, body, aliases, existing_ids):
    forum_url = f"https://openreview.net/forum?id={forum}"
    matches = [s for s in json.loads(body)["submissions"] if s.get("externalId") == forum
               and s.get("url") == forum_url and s.get("venue", {}).get("id") == TRACK]
    if not matches:
        return []
    if len(matches) != 1:
        raise ValueError(f"Multiple archive submissions for {forum}")
    submission = matches[0]
    retrieved_at = datetime.fromisoformat(submission["fetchedAt"])
    if retrieved_at.tzinfo is None:
        raise ValueError(f"Missing archive timestamp offset for {forum}")
    notes = []
    seen = set()
    counts = Counter()
    for item in submission["notes"]:
        alias = reviewer_alias(item.get("signature"))
        note_id = item.get("externalId")
        url = f"{forum_url}&noteId={note_id}"
        if (alias not in aliases or item.get("kind") != "review" or item.get("invitation") != "Official_Review"
                or not valid_forum(note_id) or item.get("url") != url or item.get("license") != "CC-BY-4.0"):
            continue
        if note_id in seen:
            raise ValueError(f"Duplicate archive note for {forum}: {note_id}")
        seen.add(note_id)
        counts[alias] += 1
        fields = item["content"]
        sections = [{"field": key, "label": TEXT_FIELDS[key], "text": text} for key in FIELDS
                    if isinstance(text := fields.get(key), str) and text.strip()]
        if sections:
            notes.append({"id": note_id, "reviewer": alias, "rating": fields.get("rating"), "url": url,
                          "license": item["license"], "sections": sections, "archive_url": archive_url(forum),
                          "archive_retrieved_at": retrieved_at.isoformat()})
    return [n for n in notes if counts[n["reviewer"]] == 1 and n["id"] not in existing_ids]


def supplement(root, database, forum, scores, body):
    cached, cached_at = cached_review(2027, forum, root)
    if not cached or cached["status"] != "available":
        return None
    notes = archive_notes(forum, body, missing_aliases(scores, cached["reviews"]),
                          {n["id"] for n in cached["reviews"]})
    if not notes:
        return None
    source_at = notes[0]["archive_retrieved_at"]
    observed_at = datetime.fromisoformat(source_at).timestamp()
    if observed_at <= cached_at:
        return None
    previous_raw = database.execute("SELECT raw FROM reviews WHERE paper_id = ?", (forum,)).fetchone()
    raw = json.loads(previous_raw[0]) if previous_raw else {}
    receipt = {"forum": forum, "source": archive_url(forum), "sha256": hashlib.sha256(body).hexdigest(),
               "archive_retrieved_at": source_at, "note_ids": [n["id"] for n in notes]}
    raw.setdefault("review_text_supplements", []).append(receipt)
    result = {**cached, "reviews": cached["reviews"] + notes}
    return (forum, observed_at, json.dumps(result, ensure_ascii=False), json.dumps(raw, ensure_ascii=False)), receipt


def sync(root, captures=None, limit=100):
    directory = root / "iclr2027"
    manifest = json.loads((directory / "manifest.json").read_text())
    if manifest["provenance"]["source"] != "papercopilot":
        raise ValueError("Expected an ICLR 2027 Paper Copilot score snapshot")
    scores = {}
    with (directory / "papers.jsonl").open() as stream:
        for paper in map(json.loads, stream):
            if valid_forum(paper["id"]) and paper["reviews"]:
                scores[paper["id"]] = paper["reviews"]
    database_path = directory / "review_text.sqlite3"
    with closing(sqlite3.connect(database_path.as_uri() + "?mode=ro", uri=True, timeout=30)) as database:
        pending = []
        for forum, raw in database.execute("SELECT paper_id, result FROM reviews"):
            if forum not in scores:
                continue
            cached = decode_cached_review(raw)
            legacy = directory / "review_text" / f"{forum}.json"
            if legacy.is_file():
                cached, _ = cached_review(2027, forum, root)
            if cached["status"] == "available" and missing_aliases(scores[forum], cached["reviews"]):
                pending.append(forum)
        failures, updated, checked = [], [], 0
        provider = batch_download() if captures is None else nullcontext(None)
        with provider as download:
            for forum in sorted(pending)[:limit]:
                try:
                    body = download(forum, root) if download else (captures / f"{forum}.json").read_bytes()
                except (HTTPError, FileNotFoundError) as error:
                    if isinstance(error, HTTPError) and error.code != 404:
                        raise
                    failures.append(forum)
                    continue
                checked += 1
                if addition := supplement(root, database, forum, scores[forum], body):
                    row, receipt = addition
                    write_review_rows(root, "iclr", 2027, [row])
                    saved, _ = cached_review(2027, forum, root)
                    if set(receipt["note_ids"]).issubset(n["id"] for n in saved["reviews"]):
                        updated.append(receipt)
    return {"mirror_commit": manifest["provenance"]["commit"], "checked_at": datetime.now(timezone.utc).isoformat(),
            "pending_forums_before": len(pending), "archive_responses_checked": checked,
            "archive_forums_unavailable": failures, "supplements": updated}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--captures", type=Path, help="Read saved public responses named by forum ID")
    parser.add_argument("--limit", type=int, default=100, help="Maximum forums to check in this run")
    args = parser.parse_args()
    if args.limit < 1:
        parser.error("--limit must be positive")
    print(json.dumps(sync(ROOT, args.captures, args.limit), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
