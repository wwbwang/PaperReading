import hashlib
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from scripts.import_public_review_archive import import_icml_2026
from scripts.review_coverage import build_report, legacy_review_copies, prepare_review_index, publisher_relations, read_review_copies, review_counts, review_policy, scope_coverage
from scripts.review_text import cached_review, read_review_file, review_directory, save, write_review_rows


class ReviewCoverageTests(unittest.TestCase):
    def test_incremental_report_checks_changed_editions_and_reuses_the_rest(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            library = root / "library"
            datasets = []
            for year in (2025, 2026):
                folder = library / "neurips" / str(year)
                folder.mkdir(parents=True)
                (folder / "papers.jsonl").write_text('{"id":"paper"}\n')
                datasets.append({"venue": "neurips", "year": year, "status": "available", "homepage": "https://neurips.cc"})
            (library / "catalog.json").write_text(json.dumps({"datasets": datasets}))
            policy = review_policy("neurips", 2026)
            with patch("scripts.review_coverage.review_policy", return_value=policy), \
                    patch("scripts.review_coverage.scope_coverage", wraps=scope_coverage) as check:
                initial = build_report(root)
                self.assertEqual(check.call_count, 2)
                self.assertEqual(build_report(root), initial)
                self.assertEqual(check.call_count, 2)

                review = {"status": "available", "reviews": [{"sections": [{"text": "Public review"}]}]}
                write_review_rows(root, "neurips", 2026, [("paper", 1, json.dumps(review), "{}")])
                updated = build_report(root)
                self.assertEqual(check.call_count, 3)
                self.assertEqual(updated["totals"]["with_text"], 1)
                self.assertEqual(updated["editions"][0], initial["editions"][0])
                self.assertEqual(build_report(root, full=True), updated)
                self.assertEqual(check.call_count, 5)

                (library / "neurips/2025/papers.jsonl").write_text('{"id":"paper"}\n{"id":"new"}\n')
                self.assertEqual(build_report(root)["totals"]["papers"], 3)
                self.assertEqual(check.call_count, 6)

    def test_index_matches_legacy_counts_and_follows_database_writes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            directory = review_directory(root, "iclr", 2027)

            def row(key, date, notes, status="available"):
                result = {"status": status, "reviews": [{"sections": [{"text": "Public"}]}] * notes + [{"sections": []}]}
                return key, date, json.dumps(result), "{}"

            write_review_rows(root, "iclr", 2027, [row("a", 1, 1), row("b", 1, 0, "empty"), row("legacy", 1, 1)])
            legacy = directory / "review_text"
            legacy.mkdir()
            (legacy / "legacy.json").write_text(json.dumps({
                "status": "available", "retrieved_at": "2026-11-26T09:00:00+00:00",
                "reviews": [{"sections": [{"text": "Later public review"}]}] * 2,
            }))
            ids = {"a", "b", "c", "legacy"}
            before = read_review_copies(directory, ids)
            self.assertTrue(prepare_review_index(directory))
            self.assertFalse(prepare_review_index(directory))
            self.assertEqual(read_review_copies(directory, ids), before)
            write_review_rows(root, "iclr", 2027, [row("a", 3, 2), row("a", 4, 0, "empty"), row("c", 2, 1)])
            with closing(sqlite3.connect(directory / "review_text.sqlite3")) as db, db:
                db.execute("DELETE FROM reviews WHERE paper_id='b'")
            after = read_review_copies(directory, ids)
            self.assertEqual(after, {"a": (3, "available", 2), "c": (2, "available", 1), "legacy": before["legacy"]})

    def test_presentations_are_outside_conference_review_coverage(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root / "library/neurips/2026"
            folder.mkdir(parents=True)
            papers = [{"id": "a"}, {"id": "b", "status": "Journal Presentation"},
                      {"id": "c", "program_type": "Evaluations and Datasets Track"},
                      {"id": "d", "program_type": "Position Paper Track"},
                      {"id": "e", "status": "Journal Presentation", "program_type": "MLRC 复现赛道 · TMLR"},
                      {"id": "f", "status": "Demo (program only)"}]
            (folder / "papers.jsonl").write_text("\n".join(map(json.dumps, papers)))
            edition = {"venue": "neurips", "year": 2026, "status": "available", "homepage": "https://neurips.cc"}
            (root / "library/catalog.json").write_text(json.dumps({"datasets": [edition]}))
            cached = review_directory(root, "neurips", 2026) / "review_text"
            cached.mkdir(parents=True)
            for identifier, status, date, reviews in [
                ("a", "available", "2026-11-25T23:30:00-05:00", [{"sections": [{"text": "Public review"}]}]),
                ("b", "available", "2026-11-27T09:00:00+00:00", [{"sections": [{"text": "Journal review"}]}]),
                ("d", "empty", "2026-11-28T09:00:00+00:00", []),
            ]:
                (cached / f"{identifier}.json").write_text(json.dumps({
                    "status": status, "retrieved_at": date, "reviews": reviews,
                }))
            with patch("scripts.review_coverage.review_policy", return_value=review_policy("neurips", 2026)):
                report = build_report(root)
            for row in (report["editions"][0], report["totals"], report["by_policy"]["accepted_and_opt_in"]):
                self.assertEqual((row["papers"], row["journal_presentations"],
                                  row["reproduction_presentations"], row["demo_presentations"],
                                  row["without_verified_result"]), (6, 1, 1, 1, 1))
            self.assertEqual(report["editions"][0]["latest_text_cache_date"], "2026-11-26")
            self.assertNotIn("latest_text_cache_date", report["totals"])
            keys = ("label", "papers", "with_text", "checked_empty", "without_verified_result", "review_notes")
            rows = report["editions"][0]["tracks"]
            self.assertEqual([tuple(row[k] for k in keys) for row in rows], [
                ("Main Conference Track", 1, 1, 0, 0, 1),
                ("Evaluations and Datasets Track", 1, 0, 0, 1, 0),
                ("Position Paper Track", 1, 0, 1, 0, 0),
            ])

    def test_database_updates_reuse_legacy_counts_until_a_legacy_file_changes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            directory = review_directory(root, "iclr", 2027)
            path = directory / "review_text/a.json"
            review = {"status": "available", "retrieved_at": "2026-11-26T09:00:00+00:00",
                      "reviews": [{"sections": [{"text": "Public review"}]}]}
            save(path, review)
            with patch("scripts.review_coverage.read_review_file", wraps=read_review_file) as read:
                self.assertEqual(review_counts(directory, {"a", "b"})["review_notes"], 1)
                write_review_rows(root, "iclr", 2027, [("b", 1, json.dumps(review), "{}")])
                self.assertEqual(review_counts(directory, {"a", "b"})["review_notes"], 2)
                self.assertEqual(read.call_count, 1)
                legacy_review_copies.cache_clear()
                self.assertEqual(review_counts(directory, {"a", "b"})["review_notes"], 2)
                self.assertEqual(read.call_count, 1)
                save(path, {**review, "reviews": review["reviews"] * 2})
                self.assertEqual(review_counts(directory, {"a", "b"})["review_notes"], 3)
                self.assertEqual(read.call_count, 2)
                (directory / "raw/legacy-review-counts-v1.json").write_text("{damaged")
                legacy_review_copies.cache_clear()
                self.assertEqual(review_counts(directory, {"a", "b"})["review_notes"], 3)
                self.assertEqual(read.call_count, 3)

    def test_policy_distinguishes_confidential_workflow_from_publication(self):
        self.assertEqual(review_policy("accv", 2026)["code"], "confidential_process")
        self.assertEqual(review_policy("cvpr", 2026)["code"], "not_released")
        self.assertEqual(review_policy("neurips", 2026)["code"], "accepted_and_opt_in")
        self.assertTrue(review_policy("icassp", 2025)["url"].startswith("https://"))

    def test_neurips_2026_track_policies_use_their_own_official_sources(self):
        policy = review_policy("neurips", 2026)
        self.assertTrue(policy["url"].endswith("/MainTrackHandbook"))
        datasets = policy["tracks"]["Evaluations and Datasets Track"]
        positions = policy["tracks"]["Position Paper Track"]
        creative = policy["tracks"]["Creative AI Track"]
        self.assertEqual(datasets["code"], "accepted_and_opt_in")
        self.assertTrue(datasets["url"].endswith("/EvaluationsDatasetsReviewerGuidelines"))
        self.assertEqual(positions["code"], "release_unconfirmed")
        self.assertTrue(positions["url"].endswith("/CallForPositionPapers"))
        self.assertEqual(creative["code"], "release_unconfirmed")
        self.assertTrue(creative["url"].endswith("/CallForCreativeAI"))

    def test_publisher_links_are_matched_to_local_dois(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            (directory / "raw").mkdir()
            url = "https://api.crossref.org/works"
            path = directory / "raw" / hashlib.sha256(url.encode()).hexdigest()
            path.write_text(json.dumps({"message": {"items": [
                {"DOI": "10.0/LOCAL", "relation": {"has-review": [{"id": "10.0/review"}]}},
                {"DOI": "10.0/other", "relation": {"has-review": [{"id": "unrelated"}]}},
            ]}}))
            self.assertEqual(publisher_relations(directory, [{"url": url}], {"10.0/local"}),
                             {"examined_local_dois": 1, "article_review_links": {"10.0/local": ["10.0/review"]}})

    def test_icml_raw_import_keeps_only_public_reviews_and_counts_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            local = root / "library/icml/2026"
            local.mkdir(parents=True)
            (local / "papers.jsonl").write_text('{"id":"forum"}\n{"id":"missing"}\n')
            review = {"id": "review", "forum": "forum", "readers": ["everyone"],
                      "invitations": ["ICML.cc/2026/Conference/Submission2/-/Official_Review"],
                      "content": {"summary": {"value": "Public review"}, "originality": {"value": "3: good"},
                                  "strengths": {"value": "private", "readers": ["chairs"]}}}
            archive = root / "raw.jsonl"
            record = {"id": "forum", "content": {"venueid": {"value": "ICML.cc/2026/Conference"}},
                      "replies": [review, {**review, "id": "private", "readers": ["reviewers"]},
                                  {**review, "id": "comment", "invitations": ["ICML.cc/2026/Conference/-/Comment"]}]}
            archive.write_text(json.dumps(record) + "\n")
            with patch("scripts.import_public_review_archive.TWICETOLD_SHA256", hashlib.sha256(archive.read_bytes()).hexdigest()):
                report = import_icml_2026(archive, root)
            self.assertEqual(report["outside_archive_or_unconfirmed"], 1)
            cache, _ = cached_review(2026, "forum", root, "icml")
            self.assertEqual([(n["id"], [s["text"] for s in n["sections"]]) for n in cache["reviews"]],
                             [("review", ["Public review"])])
            directory = review_directory(root, "icml", 2026)
            (directory / "review_text").mkdir()
            (directory / "review_text/forum.json").write_text(json.dumps(cache))
            self.assertEqual(review_counts(directory, {"forum", "missing"}), {
                "papers": 2, "with_text": 1, "checked_empty": 0, "without_verified_result": 1, "review_notes": 1})
