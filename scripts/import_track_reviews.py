"""Import public submissions, official reviews, or author keywords from a pinned track archive."""
import argparse
from collections import Counter
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.abstract_backfill import read_entries, title_key
from scripts.archive_ratings import note_scores
from scripts.import_public_review_archive import check_archive
from scripts.openreview_tracks import NEURIPS_TRACKS, REVIEW_VENUES, paper_review_track
from scripts.paper_links import valid_forum, verified_links
from scripts.review_text import public_notes, review_result, store_review_batch, unwrap
from scripts.sync_library import Cache, base, write_json, write_papers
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


def import_keywords(archive, path, root=ROOT):
    check_archive(path, archive.sha256)
    library = root / "library"
    edition = library / archive.venue / str(archive.year)
    local = {row["id"]: row for row in read_entries(edition / "papers.jsonl")}
    if not local:
        raise ValueError(f"No local paper snapshot for {archive.venue} {archive.year}")
    aliases = {link["forum_id"]: key for key, link in verified_links(archive.venue, archive.year, library / "paper-links").items()
               if link.get("forum_id")}
    target = library / "keywords" / f"{archive.venue}-{archive.year}.jsonl"
    previous = {record["id"]: record for record in read_entries(target)}
    site = f"https://{archive.venue}.cc"
    year = archive.year
    group_url = f"https://openreview.net/group?id={REVIEW_VENUES[archive.venue]}/{year}/{archive.track}"
    program_source = f"{site}/static/virtual/data/{archive.venue}-{year}-orals-posters.json"
    cache = Cache(edition / "raw")
    events = {}
    if cache.has(program_source):
        for event in cache.json(program_source)["results"]:
            if event.get("visible") is True and event.get("virtualsite_url"):
                events[site + event["virtualsite_url"]] = event

    new, renamed, unverified = {}, 0, []
    with path.open() as stream:
        for entry in map(json.loads, stream):
            paper = released_submission(entry["note"], archive)
            if not paper or not paper["keywords"]:
                continue
            forum = paper["id"]
            key = aliases.get(forum, forum)
            current = local.get(key)
            if not current or current.get("keywords") or key in previous:
                continue
            rejected = current.get("status") in {"Reject", "Rejected"}
            if rejected != (paper["status"] == "Reject") or paper_review_track(archive.venue, year, current) != archive.track:
                unverified.append(forum)
                continue
            terms = [term.strip() for term in paper["keywords"].split(";") if term.strip()]
            if not terms:
                continue
            record = dict(id=key, title=current["title"], keywords=terms,
                          source_url=paper["paper_url"], archive_url=archive.url)
            archive_title = title_key(paper["title"])
            published_titles = {title_key(title) for title in (current["title"], *current.get("title_aliases", ()))}
            if archive_title not in published_titles:
                program_url = current.get("program_url")
                event = events.get(program_url, {})
                if (event.get("paper_url") != paper["paper_url"] or event.get("sourceurl") != group_url
                        or title_key(event.get("name", "")) not in published_titles | {archive_title}):
                    unverified.append(forum)
                    continue
                record.update(archive_title=paper["title"], program_url=program_url)
                renamed += 1
            if key in new:
                raise ValueError(f"Duplicate keyword record for {key}")
            new[key] = record
    if new:
        target.parent.mkdir(parents=True, exist_ok=True)
        write_papers(target, (previous | new).values())
    return {"archive": archive.filename, "imported": len(new), "verified_title_changes": renamed,
            "unverified_forums": sorted(unverified)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("track", choices=ARCHIVES)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--keywords-only", action="store_true", help="Fill missing author keywords in existing papers")
    args = parser.parse_args()
    importer = import_keywords if args.keywords_only else import_track
    print(json.dumps(importer(ARCHIVES[args.track], args.archive), ensure_ascii=False, indent=2))
