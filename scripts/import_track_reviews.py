"""Import publicly released submissions and their public official reviews from a pinned track archive."""
import argparse
from collections import Counter
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.archive_ratings import note_scores
from scripts.import_public_review_archive import check_archive
from scripts.openreview_tracks import NEURIPS_TRACKS, REVIEW_VENUES
from scripts.paper_links import valid_forum, verified_links
from scripts.review_text import public_notes, review_result, store_review_batch, unwrap
from scripts.sync_library import base, write_json, write_papers
from scripts.track_sources import ARCHIVES


def released_submission(note, archive):
    group = f"{REVIEW_VENUES[archive.venue]}/{archive.year}/{archive.track}"
    forum = note.get("id", "")
    if (not valid_forum(forum) or note.get("forum") != forum or note.get("ddate")
            or "everyone" not in note.get("readers", []) or note.get("nonreaders")
            or f"{group}/-/Submission" not in note.get("invitations", [])):
        return None
    fields = {key: unwrap(value) for key, value in note["content"].items()
              if not isinstance(value, dict) or (not value.get("nonreaders") and
                                                ("readers" not in value or "everyone" in value["readers"]))}
    status = {group: "Accepted", group + "/Rejected_Submission": "Reject"}.get(fields.get("venueid"))
    if not status or not fields.get("title"):
        return None
    row = base(archive.venue, archive.year, forum, fields["title"], f"https://openreview.net/forum?id={forum}")
    authors = fields.get("authors") or []
    keywords = fields.get("keywords") or []
    row.update(status=status, abstract=fields.get("abstract") or "",
               authors=[a for a in authors if a and a.strip().lower() not in {"anonymous", "anonymous authors"}],
               keywords=";".join(keywords) if isinstance(keywords, list) else keywords,
               pdf_url=f"https://openreview.net/pdf?id={forum}" if fields.get("pdf") else "",
               source="OpenReview 公开投稿", submission_archive=archive.url)
    if archive.venue == "neurips":
        row["program_type"] = NEURIPS_TRACKS[archive.year][archive.track]
    elif archive.track == "Position_Paper_Track":
        row["program_type"] = "Position Paper"
    return row


def import_track(archive, path, root=ROOT):
    check_archive(path, archive.sha256)
    library = root / "library"
    local_path = library / archive.venue / str(archive.year) / "papers.jsonl"
    local = {p["id"]: p for p in map(json.loads, local_path.read_text().splitlines())}
    aliases = {v["forum_id"]: k for k, v in verified_links(archive.venue, archive.year, library / "paper-links").items()
               if v.get("forum_id")}
    seen, public, scores, batch, statuses = set(), [], [], [], Counter()
    notes_with_text = scored_notes = forums_with_text = 0
    with path.open() as stream:
        for entry in map(json.loads, stream):
            paper = released_submission(entry["note"], archive)
            if paper is None:
                continue
            forum = paper["id"]
            key = aliases.get(forum, forum)
            if forum in seen:
                raise ValueError(f"Duplicate archive forum {forum}")
            seen.add(forum)
            statuses[paper["status"]] += 1
            current = local.get(key)
            # Main-track supplements add the opted-in submissions absent from the primary release.
            if archive.track == "Conference" and (paper["status"] != "Reject" or
                    (current and current.get("submission_archive") != archive.url)):
                continue
            if paper["status"] == "Accepted" and not current:
                raise ValueError(f"Index the published program before importing reviews for {forum}")
            if current and paper["status"] == "Accepted" and current.get("status") in {"Reject", "Rejected"}:
                raise ValueError(f"Conflicting submission decision for {forum}")
            if paper["status"] == "Reject":
                if current and current["status"] not in {"Reject", "Rejected"}:
                    raise ValueError(f"Conflicting submission decision for {forum}")
                public.append(paper)
            group = f"{REVIEW_VENUES[archive.venue]}/{archive.year}/{archive.track}/"
            notes = [n for n in public_notes(entry.get("replies", []), archive.year, forum, archive.venue)
                     if any(i.startswith(group) and i.endswith(("/Official_Review", "/Review")) for i in n["invitations"])]
            result = review_result(archive.year, forum, [{"notes": notes}], venue=archive.venue, transport="public_archive",
                                   retrieved_at=archive.date, archive_url=archive.url)
            count = sum(bool(n["sections"]) for n in result["reviews"])
            if count:
                forums_with_text += 1
                notes_with_text += count
                batch.append({"id": forum, "notes": notes})
                recs = note_scores(archive.year, forum, result, {"pages": [{"notes": notes}]}, archive.venue,
                                   track_archive=archive)
                if recs:
                    scores.append({"id": key, "reviews": recs})
                    scored_notes += len(recs)
    if not notes_with_text:
        raise ValueError("No confirmed public review text in this release")
    for offset in range(0, len(batch), 100):
        store_review_batch(archive.year, batch[offset:offset + 100], root, venue=archive.venue, transport="public_archive",
                           retrieved_at=archive.date, archive_url=archive.url)
    for folder, rows in [(library / "openreview-submissions", public), (library / "ratings/tracks", scores)]:
        folder.mkdir(parents=True, exist_ok=True)
        write_papers(folder / f"{archive.filename}.jsonl", rows)
    report = dict(source=archive.url, archive_sha256=archive.sha256, archive_date=archive.date,
                  venue=archive.venue, year=archive.year, track=archive.track, decisions=statuses,
                  indexed_rejects=len(public), forums_with_text=forums_with_text, review_notes=notes_with_text, scored_forums=len(scores), scored_notes=scored_notes)
    write_json(library / f"review-coverage/{archive.filename}.json", report)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("track", choices=ARCHIVES)
    parser.add_argument("archive", type=Path)
    args = parser.parse_args()
    print(json.dumps(import_track(ARCHIVES[args.track], args.archive), ensure_ascii=False, indent=2))
