"""Recover ICML and NeurIPS recommendations from the same public review notes shown in the reader."""
import argparse
from contextlib import closing
import json
from pathlib import Path
import re
import sqlite3
import sys
from tempfile import NamedTemporaryFile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.import_public_review_archive import PRISM_RELEASE, PRISM_SHA256, TWICETOLD_URL, TWICETOLD_SHA256
from scripts.track_sources import ARCHIVES
from scripts.openreview_tracks import paper_review_track
from scripts.review_text import public_notes, review_directory, reviewer_alias, unwrap

RELEASES = {("icml", 2025): (PRISM_RELEASE, PRISM_SHA256["icml"], 5),
            ("icml", 2026): (TWICETOLD_URL, TWICETOLD_SHA256, 6),
            ("neurips", 2025): (PRISM_RELEASE, PRISM_SHA256["neurips"], 6)}
NEURIPS_2026_REVIEW_ARCHIVE = "https://potentialpaper.com/v/neurips/2026"
NEURIPS_2026_ED_TRACK = "Evaluations_and_Datasets_Track"
NEURIPS_2026_ED_SOURCE = f"https://openreview.net/group?id=NeurIPS.cc/2026/{NEURIPS_2026_ED_TRACK}"
NEURIPS_2026_ED_FILE = "neuripsed2026.jsonl"


def score(value, maximum):
    if type(value) is int or isinstance(value, str) and re.fullmatch(r"(?:[1-9]|10)", value):
        value = int(value)
        if 1 <= value <= maximum:
            return value
    return None


def note_scores(year, forum, result, raw, venue="icml", *, track_archive=None):
    if track_archive is not None:
        if (track_archive.venue, track_archive.year) != (venue, year):
            return []
        source, highest = track_archive.url, track_archive.maximum
    else:
        source, _, highest = RELEASES[venue, year]
    if (result.get("status") != "available" or result.get("paper_id") != forum or result.get("year") != year
            or result.get("archive_url") != source or result.get("transport") != "public_archive"):
        return []
    if year == 2025 and track_archive is None:
        if raw.get("source") != source or raw.get("forum") != forum:
            return []
        records = [(note.get("Review ID"), None, {"rating": note.get("Overall Recommendation", note.get("Rating")),
                                                  **{field: note.get(field.title()) for field in ("confidence", "soundness", "presentation", "contribution")}}) for note in raw["reviews"]]
    else:
        records = openreview_records(year, forum, raw, venue, track=track_archive.track if track_archive else None)
    return confirmed_scores(forum, records, result, highest)


def openreview_records(year, forum, raw, venue, *, track):
    notes = [note for page in raw["pages"] for note in page["notes"]]
    records = []
    for note in public_notes(notes, year, forum, venue, track=track):
        fields = {key: unwrap(value) for key, value in note["content"].items()}
        fields["rating"] = fields.get("overall_recommendation", fields.get("rating"))
        records.append((note["id"], reviewer_alias(note.get("signatures", [])), fields))
    return records


def confirmed_scores(forum, records, result, highest):
    imported = {n["id"]: n for n in result["reviews"]}
    seen = {}
    for key, alias, fields in records:
        if not key or key not in imported or imported[key]["url"] != f"https://openreview.net/forum?id={forum}&noteId={key}":
            continue
        rating = score(fields.get("rating"), highest)
        if rating is None or rating != score(imported[key]["rating"], highest):
            continue
        review = {"note_id": key, "reviewer": alias, "rating": rating}
        for field, maximum in (("confidence", 5), ("soundness", 4), ("presentation", 4), ("significance", 4), ("originality", 4), ("contribution", 4)):
            value = score(fields.get(field), maximum)
            if value is not None:
                review[field] = value
        if key in seen and review != seen[key]:
            raise ValueError(f"Conflicting scores for {forum}/{key}")
        seen[key] = review
    return list(seen.values())


def export_ratings(venue, year, root=ROOT):
    library = root / "library"
    official_ed = (venue, year) == ("neurips", 2026)
    directory = library / "ratings"
    if official_ed:
        directory = directory / "tracks"
        target = directory / NEURIPS_2026_ED_FILE
    else:
        report = json.loads((library / f"review-coverage/{venue}-{year}.json").read_text())
        if (report["archive_url"], report["archive_sha256"]) != RELEASES[venue, year][:2]:
            raise ValueError("Unrecognized source release")
        target = directory / f"{venue}-{year}.jsonl"
    directory.mkdir(parents=True, exist_ok=True)
    source = review_directory(root, venue, year) / "review_text.sqlite3"
    with (library / venue / str(year) / "papers.jsonl").open() as stream:
        eligible = {p["id"] for p in map(json.loads, stream)
                    if (not official_ed or paper_review_track(venue, year, p) == NEURIPS_2026_ED_TRACK)
                    and (p.get("rating_archive") or not (p.get("reviews") or p.get("ratings")))}
    count = papers = 0
    with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as db:
        with NamedTemporaryFile(mode="w", dir=directory, delete=False) as out:
            temp = Path(out.name)
            try:
                for forum, result, raw in db.execute("SELECT paper_id,result,raw FROM reviews ORDER BY paper_id"):
                    if forum not in eligible:
                        continue
                    result, raw = json.loads(result), json.loads(raw)
                    if official_ed:
                        if (result.get("status"), result.get("paper_id"), result.get("year"), result.get("transport"),
                            raw.get("transport")) != ("available", forum, year, "browser", "browser"):
                            continue
                        records = openreview_records(year, forum, raw, venue, track=NEURIPS_2026_ED_TRACK)
                        reviews = confirmed_scores(forum, records, result, 6)
                    else:
                        reviews = note_scores(year, forum, result, raw, venue)
                    if reviews:
                        out.write(json.dumps({"id": forum, "reviews": reviews}, separators=(",", ":")) + "\n")
                        count += len(reviews)
                        papers += 1
                if not papers:
                    raise ValueError("No verified public recommendations")
                out.close()
                temp.chmod(0o644)
                temp.replace(target)
            finally:
                temp.unlink(missing_ok=True)
    return papers, count


def apply_archive_ratings(venue, year, papers, library):
    path = library / "ratings" / f"{venue}-{year}.jsonl"
    if (venue, year) == ("neurips", 2026):
        sources = [(path, NEURIPS_2026_REVIEW_ARCHIVE), (path.parent / "tracks" / NEURIPS_2026_ED_FILE, NEURIPS_2026_ED_SOURCE)]
    elif (venue, year) in RELEASES:
        sources = [(path, RELEASES[venue, year][0])]
    else:
        return 0
    for archive in ARCHIVES.values():
        if (archive.venue, archive.year) == (venue, year):
            sources.append((path.parent / "tracks" / f"{archive.filename}.jsonl", archive.url))
    supplement = {}
    available = set()
    for source_path, url in sources:
        if not source_path.is_file():
            continue
        available.add(url)
        with source_path.open() as stream:
            for row in map(json.loads, stream):
                if row["id"] in supplement:
                    raise ValueError(f"Duplicate rating supplement forum {row['id']}")
                supplement[row["id"]] = (row["reviews"], url)
    changes = 0
    for paper in papers:
        if not paper.get("rating_archive") and (paper.get("reviews") or any(v is not None for v in paper.get("ratings", []))):
            continue
        reviews, url = supplement.get(paper["id"], ([], None))
        if not reviews and paper.get("rating_archive") not in available:
            continue
        ratings = [review["rating"] for review in reviews]
        values = dict(reviews=reviews, ratings=ratings, rating_mean=sum(ratings) / len(ratings) if ratings else None)
        if reviews:
            values["rating_archive"] = url
        if any(paper.get(key) != value for key, value in values.items()) or (not reviews and "rating_archive" in paper):
            if not reviews:
                paper.pop("rating_archive", None)
            paper.update(values)
            changes += 1
    return changes


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--venue", choices=("icml", "neurips"), default="icml")
    parser.add_argument("--year", type=int, required=True)
    args = parser.parse_args()
    if (args.venue, args.year) not in RELEASES and (args.venue, args.year) != ("neurips", 2026):
        parser.error("No pinned release for this edition")
    print(args.venue, args.year, *export_ratings(args.venue, args.year))
