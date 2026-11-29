#!/usr/bin/env python3
"""Import public ICLR, ICML and NeurIPS reviews from checksum-pinned releases."""

import argparse
import hashlib
import itertools
import re
import unicodedata
import zipfile
from datetime import datetime
import json
import sys
import tarfile
from collections import defaultdict
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.review_text import TEXT_FIELDS, public_notes, save, store_review_batch, unwrap, write_review_rows

ARCHIVE_URL = "https://github.com/qhjqhj00/iclr-openreview-reviews/releases/tag/v1.0"
ARCHIVE_DATE = "2026-05-08T00:00:00+00:00"  # The release gives the capture date, without a time of day.
ARCHIVE_SHA256 = "350071daf25ebf1aef854ee1d5dc3a81834e1c468917c82a4f78af5548de34fc"


def check_archive(path, digest):
    with path.open("rb") as file:
        if hashlib.file_digest(file, "sha256").hexdigest() != digest:
            raise ValueError("Archive differs from the published release checksum")


def import_iclr(path, root=ROOT):
    check_archive(path, ARCHIVE_SHA256)
    with (root / "library/iclr/2025/papers.jsonl").open() as papers:
        targets = {json.loads(line)["id"] for line in papers}
    submissions, notes = set(), defaultdict(list)
    members = set()
    with tarfile.open(path, "r|bz2") as archive:
        for member in archive:
            parent, name = Path(member.name).parent.name, Path(member.name).name
            if not member.isfile() or parent != "iclr_2025" or name not in ("papers.jsonl", "reviews.jsonl"):
                continue
            if name in members:
                raise ValueError(f"Duplicate member {name}")
            members.add(name)
            with archive.extractfile(member) as stream:
                for line in stream:
                    entry = json.loads(line)
                    if name == "papers.jsonl":
                        if not entry.get("ddate") and "everyone" in entry.get("readers", []) and "ICLR.cc/2025/Conference/-/Submission" in entry.get("invitations", []):
                            submissions.add(entry["id"])
                    elif entry.get("forum") in targets:
                        found = public_notes([entry], 2025, entry["forum"])
                        if found:
                            notes[entry["forum"]].extend(found)
            if len(members) == 2:
                break
    if len(members) != 2 or not submissions or not notes:
        raise ValueError("Missing public submissions or reviews in archive")
    # Withdrawal may change the public submission invitation; a public official review is itself evidence of the forum.
    covered = sorted(targets & (submissions | notes.keys()))
    papers_with_text = review_count = 0
    for batch in itertools.batched(covered, 100):
        data = [{"id": forum, "notes": notes.get(forum, [])} for forum in batch]
        results = store_review_batch(2025, data, root, retrieved_at=ARCHIVE_DATE,
                                     transport="public_archive", archive_url=ARCHIVE_URL)
        papers_with_text += sum(r["status"] == "available" for r in results)
        review_count += sum(bool(review["sections"]) for r in results for review in r["reviews"])
    report = {"venue": "iclr", "year": 2025, "source": "OpenReview public notes via third-party archive",
              "archive_url": ARCHIVE_URL, "archive_sha256": ARCHIVE_SHA256, "archive_date": ARCHIVE_DATE[:10],
              "snapshot_papers": len(targets), "covered_papers": len(covered), "papers_with_text": papers_with_text,
              "papers_without_public_text_in_archive": len(covered) - papers_with_text,
              "outside_archive": len(targets) - len(covered), "public_reviews_with_text": review_count}
    save(root / "library/review-coverage/iclr-2025.json", report)
    return report


PRISM_RELEASE = "https://huggingface.co/datasets/thanhkt/prism-data/tree/24418063b8d614a47e0713fffd4edafc2238adad"
PRISM_DATE = "2026-06-29T14:38:02+00:00"
PRISM_SHA256 = {"icml": "f4914c26b2a4c46f1e9d540388c53321a505712eab870d2b2248adcf40d535c5",
                "neurips": "dc0b083fa96a0bcd68284ddbffc3b888b3cdde76bdfb5be4edd72f0939b9ddbc"}
# These public proceedings archives also include decisions and rebuttals. Only import official review prose.
PROSE_FIELDS = {"summary", "strengths", "weaknesses", "questions", "limitations", "ethical_concerns",
               "strengths_and_weaknesses", "justification_for_recommendation", "questions_for_authors",
               "claims_and_evidence", "methods_and_evaluation_criteria", "theoretical_claims",
               "experimental_designs_or_analyses", "supplementary_material", "relation_to_broader_scientific_literature",
               "essential_references_not_discussed", "other_strengths_and_weaknesses", "other_comments_or_suggestions",
               "justification", "key_questions_for_authors", "justification_of_recommendation"}


def proceedings_reviews(entry):
    forum_id = entry["paper_id"]
    reviews = {}
    for raw in entry.get("reviews", []):
        note = raw.get("Review ID", "")
        if not re.fullmatch(r"[a-zA-Z0-9_-]{10}", note):
            continue
        sections = []
        for label, text in raw.items():
            field = "_".join(label.casefold().split())
            if field in PROSE_FIELDS and isinstance(text, str) and text.strip():
                sections.append({"field": field, "label": TEXT_FIELDS.get(field, label), "text": text})
        if sections:
            reviews[note] = {"id": note, "reviewer": None, "rating": raw.get("Rating", raw.get("Overall Recommendation")),
                             "url": f"https://openreview.net/forum?id={forum_id}&noteId={note}", "sections": sections}
    return list(reviews.values())


def import_proceedings(path, venue, root=ROOT):
    check_archive(path, PRISM_SHA256[venue])
    with (root / "library" / venue / "2025/papers.jsonl").open() as papers:
        targets = {}
        for row in map(json.loads, papers):
            links = [urlsplit(row.get(k) or "") for k in ("paper_url", "pdf_url")]
            linked = any(u.hostname == "openreview.net" and u.path in ("/forum", "/pdf")
                         and parse_qs(u.query).get("id") == [row["id"]] for u in links)
            targets[row["id"]] = (row["title"], linked)
    def title_key(value):
        return "".join(c for c in unicodedata.normalize("NFKC", value).casefold() if c.isalnum())

    prefix = ("ICML" if venue == "icml" else "NeurIPS") + "_2025/json/"
    rows, covered, conflicts = [], set(), []
    with_text = note_count = 0
    with zipfile.ZipFile(path) as archive:
        for name in archive.namelist():
            if not name.startswith(prefix) or not name.endswith(".json") or Path(name).stem not in targets:
                continue
            entry = json.loads(archive.read(name))
            forum = entry["paper_id"]
            title, linked_forum = targets[Path(name).stem]
            renamed = title_key(title) != title_key(entry["title"])
            if forum != Path(name).stem or (renamed and not linked_forum):
                conflicts.append(Path(name).stem)
                continue
            reviews = proceedings_reviews(entry)
            covered.add(forum)
            if not reviews:
                continue
            result = {"status": "available", "paper_id": forum, "year": 2025, "transport": "public_archive",
                      "source": "PRISM 公开会议审稿归档", "source_url": f"https://openreview.net/forum?id={forum}",
                      "archive_url": PRISM_RELEASE, "retrieved_at": PRISM_DATE, "reviews": reviews}
            if renamed:
                result["archive_title"] = entry["title"]
            # The archive publishes the note ID but omits the reviewer alias; never pair it using score or order.
            raw = {"source": PRISM_RELEASE, "forum": forum, "reviews": entry["reviews"]}
            rows.append((forum, datetime.fromisoformat(PRISM_DATE).timestamp(), json.dumps(result, ensure_ascii=False),
                         json.dumps(raw, ensure_ascii=False)))
            with_text += 1
            note_count += len(reviews)
            if len(rows) == 100:
                write_review_rows(root, venue, 2025, rows)
                rows.clear()
    if not with_text:
        raise ValueError("No confirmed public reviews for local papers in the archive")
    write_review_rows(root, venue, 2025, rows)
    report = {"venue": venue, "year": 2025, "source": "PRISM public conference review archive", "archive_url": PRISM_RELEASE,
              "archive_sha256": PRISM_SHA256[venue], "archive_date": PRISM_DATE[:10], "snapshot_papers": len(targets),
              "covered_papers": len(covered), "papers_with_text": with_text, "public_reviews_with_text": note_count,
              "papers_without_public_text_in_archive": len(covered) - with_text,
              "outside_archive_or_unconfirmed": len(targets) - len(covered), "title_or_id_conflicts": sorted(conflicts)}
    save(root / f"library/review-coverage/{venue}-2025.json", report)
    return report


TWICETOLD_REVISION = "ea182f9e6518266b665ee16f9a9da2ba1d8ab41d"
TWICETOLD_URL = f"https://huggingface.co/datasets/IlyaGusev/twicetold/blob/{TWICETOLD_REVISION}/raw/icml2026_raw.jsonl"
TWICETOLD_SHA256 = "b4580467e1404bc5b5e0dca498bf174783da1c793d4f5cf29f2f231b20f06c1a"
TWICETOLD_ARCHIVED = "2026-11-10T20:48:25+00:00"

RESEARCHARCADE_DATASET = "ulab-ai/ResearchArcade-openreview-reviews"
RESEARCHARCADE_URL = f"https://huggingface.co/datasets/{RESEARCHARCADE_DATASET}/tree/179a53618432789fc26d235fa85cd69a889f5934"
RESEARCHARCADE_DATE = "2026-03-11T09:21:43+00:00"
RESEARCHARCADE_EXPORTS = {
    "FSf9h6t152": "e8792c82c3c45d3be28e36117d3a7f4aa24f5b572e2146dc5fd4f1dca17ee205",
    "uih8cWS3JF": "b8af573cdd756c23e931416bcea66db0c2e514b1c1013b00f34cd97a6802e611",
}


def import_researcharcade_neurips(path, root=ROOT):
    """Fill the two uncovered public main-track forums using verified review titles and IDs."""
    local = root / "library/neurips/2025/papers.jsonl"
    with local.open() as stream:
        papers = {p["id"]: p for p in map(json.loads, stream) if p["id"] in RESEARCHARCADE_EXPORTS}
    cache_time = datetime.fromisoformat(RESEARCHARCADE_DATE).timestamp()
    batch, sources = [], []
    prose = PROSE_FIELDS | {"final_justification", "paper_formatting_concerns"}
    for forum, digest in RESEARCHARCADE_EXPORTS.items():
        export = path / f"{forum}.json"
        check_archive(export, digest)
        payload = json.loads(export.read_text())
        if payload["partial"] or len(payload["rows"]) != payload["num_rows_total"]:
            raise ValueError(f"Incomplete ResearchArcade export for {forum}")
        paper = papers[forum]
        forum_url = f"https://openreview.net/forum?id={forum}"
        if paper["paper_url"] != forum_url:
            raise ValueError(f"Local submission URL does not match {forum}")
        by_alias = {review["reviewer"].casefold(): review for review in paper["reviews"]}
        reviews, raw, seen_ids, seen_aliases = [], [], set(), set()
        for item in payload["rows"]:
            row = item["row"]
            if (item["truncated_cells"] or row["venue"] != "NeurIPS.cc/2025/Conference"
                    or row["replyto_openreview_id"] != forum):
                raise ValueError(f"Unverified ResearchArcade row for {forum}")
            match = re.fullmatch(r"Official Review by reviewer_([a-zA-Z0-9]{4})", row["title"], re.I)
            if not match:
                continue
            note_id, alias = row["review_openreview_id"], match[1].casefold()
            content = {key: unwrap(value) for key, value in json.loads(row["content"]).items()
                       if not isinstance(value, dict) or
                       (not value.get("nonreaders") and ("readers" not in value or "everyone" in value["readers"]))}
            score = by_alias.get(alias)
            if (not re.fullmatch(r"[a-zA-Z0-9_-]{10}", note_id) or note_id in seen_ids or alias in seen_aliases
                    or not score or content.get("rating") != score["rating"] or content.get("confidence") != score["confidence"]):
                raise ValueError(f"Review identity or score conflict for {forum}/{note_id}")
            sections = [{"field": key, "label": TEXT_FIELDS.get(key, key.replace("_", " ").capitalize()), "text": value}
                        for key, value in content.items() if key in prose and isinstance(value, str) and value.strip()]
            if not sections:
                raise ValueError(f"Missing public review text for {forum}/{note_id}")
            seen_ids.add(note_id)
            seen_aliases.add(alias)
            reviews.append(dict(id=note_id, reviewer=score["reviewer"], rating=score["rating"],
                                url=f"{forum_url}&noteId={note_id}", sections=sections))
            raw.append(dict(id=note_id, title=row["title"], content=content, time=row["time"]))
        if not reviews or seen_aliases != by_alias.keys():
            raise ValueError(f"Public reviews do not cover the existing score rows for {forum}")
        query = urlencode(dict(dataset=RESEARCHARCADE_DATASET, config="default", split="train",
                               where=f'"replyto_openreview_id"=\'{forum}\'', length=20))
        source_url = f"https://datasets-server.huggingface.co/filter?{query}"
        result = dict(status="available", paper_id=forum, year=2025, transport="public_archive",
                      source="ResearchArcade 公开审稿归档", source_url=forum_url, archive_url=RESEARCHARCADE_URL,
                      retrieved_at=RESEARCHARCADE_DATE, reviews=reviews)
        batch.append((forum, cache_time, json.dumps(result, ensure_ascii=False),
                      json.dumps(dict(source=source_url, forum=forum, reviews=raw), ensure_ascii=False)))
        sources.append(dict(paper_id=forum, export_url=source_url, sha256=digest, review_notes=len(reviews)))
    write_review_rows(root, "neurips", 2025, batch)
    report = dict(venue="neurips", year=2025, archive_url=RESEARCHARCADE_URL,
                  archive_date=RESEARCHARCADE_DATE[:10], sources=sources)
    save(root / "library/review-coverage/neurips-2025-researcharcade.json", report)
    return report


def import_icml_2026(path, root=ROOT):
    """Join accepted forums to their precise local ID and archive only publicly readable reviews."""
    check_archive(path, TWICETOLD_SHA256)
    with (root / "library/icml/2026/papers.jsonl").open() as local:
        targets = {r["id"] for r in map(json.loads, local)}
    seen, covered = set(), set()
    papers_with_text = reviews_with_text = 0
    with path.open() as stream:
        for batch in itertools.batched(stream, 100):
            papers = []
            for row in map(json.loads, batch):
                forum = row["id"]
                if forum in seen:
                    raise ValueError(f"Duplicate ICML 2026 forum {forum}")
                seen.add(forum)
                if forum not in targets or row["content"].get("venueid", {}).get("value") != "ICML.cc/2026/Conference":
                    continue
                covered.add(forum)
                papers.append({"id": forum, "notes": row["replies"]})
            results = store_review_batch(2026, papers, root, venue="icml", transport="public_archive",
                                         retrieved_at=TWICETOLD_ARCHIVED, archive_url=TWICETOLD_URL)
            papers_with_text += sum(r["status"] == "available" for r in results)
            reviews_with_text += sum(bool(n["sections"]) for r in results for n in r["reviews"])
    if not reviews_with_text:
        raise ValueError("No matching public ICML 2026 reviews in archive")
    report = {"venue": "icml", "year": 2026, "source": "Twice-Told Critiques public OpenReview raw notes",
              "archive_url": TWICETOLD_URL, "archive_sha256": TWICETOLD_SHA256, "archive_date": TWICETOLD_ARCHIVED[:10],
              "snapshot_papers": len(targets), "covered_papers": len(covered), "papers_with_text": papers_with_text,
              "public_reviews_with_text": reviews_with_text, "papers_without_public_text_in_archive": len(covered) - papers_with_text,
              "outside_archive_or_unconfirmed": len(targets) - len(covered), "archive_forums_outside_snapshot": len(seen - targets)}
    save(root / "library/review-coverage/icml-2026.json", report)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path, help="Pinned ICLR tarball, PRISM venue ZIP, or Twice-Told ICML 2026 raw JSONL")
    parser.add_argument("--venue", choices=["iclr", "icml", "neurips"], default="iclr")
    parser.add_argument("--year", type=int, choices=[2025, 2026], default=2025)
    parser.add_argument("--researcharcade", action="store_true", help="Read two checksum-pinned NeurIPS 2025 forum exports from a directory")
    args = parser.parse_args()
    if args.researcharcade:
        if (args.venue, args.year) != ("neurips", 2025):
            parser.error("ResearchArcade supplements NeurIPS 2025")
        result = import_researcharcade_neurips(args.archive)
    elif args.year == 2026:
        if args.venue != "icml":
            parser.error("The 2026 raw archive is for ICML")
        result = import_icml_2026(args.archive)
    else:
        result = import_iclr(args.archive) if args.venue == "iclr" else import_proceedings(args.archive, args.venue)
    print(json.dumps(result, indent=2))
