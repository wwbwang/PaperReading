"""Test year separation and reviewer-score normalization."""

import hashlib
import importlib.util
import json
import tempfile
import unittest
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit
from pathlib import Path

spec = importlib.util.spec_from_file_location(
    "sync", Path(__file__).resolve().parents[1] / "scripts" / "sync_iclr.py"
)
sync = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sync)
PROVENANCE = {"source": "papercopilot", "retrieved_at": "2026-11-15T00:00:00+00:00"}


def record(**overrides):
    row = {"id": "abc123", "title": "Paper", "abstract": "Abstract", "track": "main",
           "status": "Reject", "reviewers": "A;B;C", "rating": "0;;6",
           "confidence": "2;3;4", "soundness": "1;2;3", "presentation": "1;2;3",
           "contribution": "1;2;3"}
    row.update(overrides)
    return row


class SnapshotPublicationTest(unittest.TestCase):
    def test_restored_mirror_reuses_verified_provenance_without_network(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            raw = output / "raw"
            raw.mkdir()
            payload = json.dumps([record(rating="1;2;3")]).encode()
            (raw / "papercopilot.json").write_bytes(payload)
            provenance = {**PROVENANCE, "conference": "ICLR 2027", "official_coverage_verified": False,
                          "url": "https://media.githubusercontent.com/iclr/iclr2027.json",
                          "sha256": hashlib.sha256(payload).hexdigest()}
            (output / "manifest.json").write_text(json.dumps({"provenance": provenance}))
            fetcher = Mock()
            manifest = sync.sync_snapshot(fetcher, output, "papercopilot", False, 100, "main", 2027)
            self.assertEqual(fetcher.mock_calls, [])
            self.assertEqual(manifest["provenance"], provenance)
            self.assertEqual(manifest["rating_count"], 3)
            self.assertEqual(json.loads((raw / "papercopilot_source.json").read_text()), provenance)

    def test_official_sync_keeps_private_fields_out_of_cache_and_export(self):
        def official_note():
            restricted = {"readers": ["chairs"]}
            review = {"forum": "abc123", "readers": ["everyone"],
                      "invitations": ["ICLR.cc/2027/Conference/Submission1/-/Official_Review"],
                      "content": {"rating": {"value": 3}, "confidence": {"value": 4, **restricted}}}
            return {"id": "abc123", "readers": ["everyone"], "content": {
                "title": {"value": "Public title"},
                "abstract": {"value": "Restricted abstract", **restricted},
                "authors": {"value": ["Restricted author"], "nonreaders": ["everyone"]},
                "venueid": {"value": "ICLR.cc/2027/Conference", **restricted},
                "keywords": {"value": ["Public keyword"]},
            }, "details": {"directReplies": [
                {**review, "id": "restricted-review", **restricted},
                {**review, "id": "public-review"},
            ]}}

        with tempfile.TemporaryDirectory() as directory, patch.object(sync.time, "sleep"):
            output = Path(directory)
            raw = output / "raw"
            raw.mkdir()
            fetcher = Mock()
            fetcher.json.side_effect = [
                {"count": 1, "notes": [official_note()]},
                {"count": 1, "notes": [{**official_note(), "readers": ["chairs"]}]},
            ]
            sync.sync_snapshot(fetcher, output, "openreview", True, 100, "main", 2027)
            exported = (output / "papers.jsonl").read_bytes()
            page = raw / "openreview/2027-100/00000000.json"
            cached = page.read_bytes()
            saved_note = json.loads(cached)["notes"][0]
            self.assertEqual(set(saved_note["content"]), {"title", "keywords"})
            [reply] = saved_note["details"]["directReplies"]
            self.assertEqual(reply["id"], "public-review")
            self.assertEqual(set(reply["content"]), {"rating"})
            paper = json.loads(exported)
            self.assertIsNone(paper["abstract"])
            self.assertEqual(paper["authors"], [])
            self.assertEqual(paper["status"], "Unknown")
            self.assertEqual(paper["keywords"], "Public keyword")
            self.assertEqual(paper["ratings"], [3])

            with self.assertRaisesRegex(ValueError, "without public access"):
                sync.sync_snapshot(fetcher, output, "openreview", True, 100, "main", 2027)
            self.assertEqual((output / "papers.jsonl").read_bytes(), exported)
            self.assertEqual(page.read_bytes(), cached)

    def test_failed_mirror_refresh_keeps_the_last_validated_snapshot(self):
        def fetcher(row):
            payload = json.dumps([row]).encode()
            pointer = f"oid sha256:{hashlib.sha256(payload).hexdigest()}\nsize {len(payload)}\n".encode()
            fetch = Mock()
            fetch.json.return_value = [{"sha": "abc", "commit": {"committer": {"date": "2026-12-01T00:00:00Z"}}}]
            fetch.get.side_effect = [pointer, payload]
            return fetch

        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            (output / "raw").mkdir()

            def refresh(row):
                return sync.sync_snapshot(fetcher(row), output, "papercopilot", True, 100, "main", 2027)

            baseline = refresh(record(rating="1;2;3"))
            files = (*sync.MIRROR_FILES, *baseline["output_sha256"], "validation.json", "manifest.json")
            original = {name: (output / name).read_bytes() for name in files}
            updated = record(title="Revised title", rating="1;2;4")
            with patch.object(sync, "validate", side_effect=ValueError("validation failed")):
                with self.assertRaisesRegex(ValueError, "validation failed"):
                    refresh(updated)
            self.assertEqual(original, {name: (output / name).read_bytes() for name in files})

            original_replace = Path.replace

            def interrupted_replace(path, destination):
                if destination == output / "reviews.csv" and "previous" not in path.parts:
                    raise OSError("publication interrupted")
                return original_replace(path, destination)

            with patch.object(Path, "replace", interrupted_replace):
                with self.assertRaisesRegex(OSError, "publication interrupted"):
                    refresh(updated)
            self.assertEqual(original, {name: (output / name).read_bytes() for name in files})
            self.assertFalse(list((output / "raw").glob(".snapshot-*")))
            refresh(updated)
            self.assertEqual(json.loads((output / "papers.jsonl").read_text())["title"], "Revised title")
            self.assertTrue(json.loads((output / "validation.json").read_text())["passed"])


class ScoresTest(unittest.TestCase):
    def test_official_venue_ids_preserve_decisions_and_acceptance_counts(self):
        from scripts.build_library import decision_counts
        for year in (2026, 2027):
            venue = f"ICLR.cc/{year}/Conference"
            cases = [(venue, f"ICLR {year} Poster", "Poster"),
                     (venue, f"ICLR {year} Oral", "Oral"),
                     (venue, f"ICLR {year}", "Accepted"),
                     (venue + "/Submission", f"Submitted to ICLR {year}", "Active"),
                     (venue + "/Rejected_Submission", f"Submitted to ICLR {year}", "Reject"),
                     (venue + "/Withdrawn_Submission", "Withdrawn", "Withdraw"),
                     (venue + "/Desk_Rejected_Submission", "Desk Rejected", "Desk Reject")]
            papers = []
            for venue_id, label, expected in cases:
                with self.subTest(year=year, expected=expected):
                    row = {"id": "paper", "readers": ["everyone"], "content": {"title": {"value": "Title"},
                           "venue": {"value": label}, "venueid": {"value": venue_id}}}
                    paper, _ = sync.normalize_official(row, {**PROVENANCE, "conference": f"ICLR {year}"})
                    self.assertEqual(paper["status"], expected)
                    self.assertEqual(paper["venue_raw"], label)
                    self.assertEqual(paper["venue_id"], venue_id)
                    papers.append(paper)
            counts = decision_counts(papers)
            self.assertEqual(counts["acceptedPaperCount"], 3)
            self.assertEqual(counts["pendingDecisionCount"], 1)
            self.assertIsNone(counts["totalPaperCount"])

    def test_ambiguous_official_labels_do_not_imply_acceptance(self):
        self.assertEqual(sync.official_status({"venue": {"value": "Submitted to ICLR 2027"}}, 2027),
                         "Submitted to ICLR 2027")
        self.assertEqual(sync.official_status({"venue": {"value": "ICLR 2026 Poster"}}, 2027),
                         "ICLR 2026 Poster")
        self.assertEqual(sync.official_status({}, 2027), "Unknown")

    def test_public_authors_survive_official_and_mirror_normalization(self):
        row = {"id": "abc123", "readers": ["everyone"], "content": {
            "title": {"value": "Paper"}, "abstract": {"value": "Text"},
            "authors": {"value": [" Alice Li ", "李明", "Alice Li"], "readers": ["everyone"]}}}
        paper, _ = sync.normalize_official(row, PROVENANCE)
        self.assertEqual(paper["authors"], ["Alice Li", "李明", "Alice Li"])
        row["content"]["authors"]["readers"] = ["Conference/Authors"]
        self.assertEqual(sync.normalize_official(row, PROVENANCE)[0]["authors"], [])
        row["content"]["authors"] = {"value": ["Anonymous"]}
        self.assertEqual(sync.normalize_official(row, PROVENANCE)[0]["authors"], [])
        row["content"]["authors"] = {"value": ["Alice Li"]}
        row["readers"] = ["Conference/Authors"]
        with self.assertRaisesRegex(ValueError, "without public access"):
            sync.normalize_official(row, PROVENANCE)
        self.assertEqual(sync.normalize_mirror(record(author="Alice Li;Anonymous; Bob Zhang"), PROVENANCE)[0]["authors"], ["Alice Li", "Bob Zhang"])

    def test_iclr_2027_official_dashboard_keeps_public_authors_and_review_ids(self):
        from scripts import build_iclr_web

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            output = root / "iclr2027"
            (output / "raw").mkdir(parents=True)
            row = record(author="Alice Li", rating="2;3;4")
            raw = json.dumps([row]).encode()
            (output / "raw/papercopilot.json").write_bytes(raw)
            manifest = sync.export([row], {**PROVENANCE, "commit": "test",
                "sha256": hashlib.sha256(raw).hexdigest(), "official_coverage_verified": False}, output, "main")
            papers_file = output / "papers.jsonl"
            paper = json.loads(papers_file.read_text())
            self.assertEqual(paper["authors"], [])
            # An older export can still contain a name from that same mirror.
            content = json.dumps({**paper, "authors": ["Alice Li"]}).encode()
            papers_file.write_bytes(content)
            manifest["output_sha256"]["papers.jsonl"] = hashlib.sha256(content).hexdigest()
            (output / "manifest.json").write_text(json.dumps(manifest))

            with patch.object(build_iclr_web, "ROOT", root):
                self.assertEqual(build_iclr_web.snapshot(2027)["iclr"]["authorPaperCount"], 0)
                official = {"id": paper["id"], "readers": ["everyone"], "content": {
                    "title": {"value": paper["title"]}, "authors": {"value": ["Alice Li"], "readers": ["everyone"]},
                    "venue": {"value": "ICLR 2027 Poster"}, "venueid": {"value": "ICLR.cc/2027/Conference"}}}
                official["details"] = {"directReplies": [
                    {"id": "public-note", "forum": paper["id"], "readers": ["everyone"],
                     "invitations": ["ICLR.cc/2027/Conference/Submission1/-/Official_Review"],
                     "content": {"rating": {"value": 4}}},
                    {"id": "private-note", "forum": paper["id"], "readers": ["chairs"],
                     "invitations": ["ICLR.cc/2027/Conference/Submission1/-/Official_Review"],
                     "content": {"rating": {"value": 2}}},
                ]}
                manifest = sync.export([official], {**PROVENANCE, "source": "openreview", "official_coverage_verified": True},
                                       output, "main")
                assets = root / "assets"
                data = build_iclr_web.snapshot(2027, assets)
                row = data["queries"]["papers"]["rows"][0]
                detail = json.loads((assets / f"{row['detail_chunk']}.json").read_text())[paper["id"]]
                reviews = json.loads(detail["reviews_json"])
                self.assertEqual([(r["note_id"], r["rating"], r["reviewer"]) for r in reviews],
                                 [("public-note", 4, None)])
                self.assertEqual(data["iclr"]["authorPaperCount"], 1)
                self.assertEqual(row["status"], "Poster")
                self.assertNotIn("Mirror reviewer aliases", " ".join(manifest["limitations"]))
                self.assertIn("核对公开接口", data["queries"]["papers"]["source"]["evidenceFlow"][1]["detail"])

    def test_zero_and_missing_remain_distinct_and_aligned(self):
        paper, reviews = sync.normalize_mirror(record(), PROVENANCE)
        self.assertEqual([r["rating"] for r in reviews], [0, None, 6])
        self.assertEqual(reviews[1]["reviewer"], "B")
        with tempfile.TemporaryDirectory() as directory:
            manifest = sync.export([record()], PROVENANCE, Path(directory), "main", year=2026)
            paper = json.loads((Path(directory) / "papers.jsonl").read_text())
            self.assertEqual(paper["rating_mean"], 3)
            self.assertEqual(manifest["rating_count"], 2)

    def test_no_reviews_does_not_create_a_phantom_review(self):
        row = record(**{k: "" for k in ["reviewers", "rating", "confidence", "soundness", "presentation", "contribution"]})
        self.assertEqual(sync.normalize_mirror(row, PROVENANCE)[1], [])

    def test_misalignment_is_rejected(self):
        with self.assertRaises(ValueError):
            sync.normalize_mirror(record(rating="2;4"), PROVENANCE)

    def test_only_official_reviews_are_extracted(self):
        row = {"id": "abc123", "readers": ["everyone"], "content": {"title": {"value": "Paper"}, "abstract": {"value": "Text"}},
               "details": {"directReplies": [
                   {"id": "r1", "forum": "abc123", "readers": ["everyone"],
                    "signatures": ["ICLR.cc/2027/Conference/Submission1/Reviewer_A"],
                    "invitations": ["ICLR.cc/2027/Conference/Submission1/-/Official_Review"],
                    "content": {"rating": {"value": "0: strong reject"}}},
                   {"id": "c1", "invitations": ["venue/Submission1/-/Official_Comment"],
                    "content": {"rating": {"value": "10: strong accept"}}}]}}
        _, reviews = sync.normalize_official(row, PROVENANCE)
        self.assertEqual(len(reviews), 1)
        self.assertEqual(reviews[0]["rating"], 0)
        self.assertEqual(reviews[0]["reviewer"], "A")

    def test_official_keywords_and_public_review_fields_are_preserved(self):
        review = {"id": "r", "forum": "p", "readers": ["everyone"],
                  "invitations": ["ICLR.cc/2027/Conference/Submission1/-/Official_Review"],
                  "content": {"rating": {"value": "4: Accept"}, "confidence": {"value": 5, "readers": ["chairs"]}}}
        row = {"id": "p", "readers": ["everyone"], "content": {"title": {"value": "Title"}, "keywords": {"value": ["Video", "Restoration"]}},
               "details": {"directReplies": [review, {**review, "id": "private", "readers": ["chairs"]},
                                              {**review, "id": "deleted", "ddate": 1}]}}
        paper, reviews = sync.normalize_official(row, PROVENANCE)
        self.assertEqual(paper["keywords"], "Video;Restoration")
        self.assertEqual(len(reviews), 1)
        self.assertIsNone(reviews[0]["confidence"])

    def test_numeric_zero_in_single_reviewer_mirror_is_not_missing(self):
        _, reviews = sync.normalize_mirror(record(reviewers="A", rating=0, confidence=0,
                                                  soundness=0, presentation=0, contribution=0), PROVENANCE)
        self.assertEqual(reviews[0]["rating"], 0)
        self.assertEqual(reviews[0]["confidence"], 0)

    def test_official_pagination_explicitly_requests_count(self):
        class Fetcher:
            def json(self, url):
                params = parse_qs(urlsplit(url).query)
                self_test.assertEqual(params["count"], ["true"])
                return {"count": 1, "notes": [{"id": "paper", "readers": ["everyone"]}]}
        self_test = self
        with tempfile.TemporaryDirectory() as directory, patch.object(sync.time, "sleep"):
            records, provenance = sync.official_records(Fetcher(), Path(directory), False, 100)
        self.assertEqual(len(records), provenance["api_reported_count"])

    def test_interrupted_official_refresh_resumes_without_older_decisions_or_dates(self):
        def page(paper_id, status):
            return {"count": 2, "notes": [{"id": paper_id, "status": status, "readers": ["everyone"]}]}

        old_time = "2026-11-29T00:00:00+00:00"
        refreshed_time = "2026-12-16T00:00:00+00:00"
        finish_time = "2026-12-16T00:01:00+00:00"
        with tempfile.TemporaryDirectory() as directory, patch.object(sync.time, "sleep"):
            raw = Path(directory)
            before = Mock()
            before.json.side_effect = [page("a", "Active"), page("b", "Active")]
            with patch.object(sync, "now", return_value=old_time):
                sync.official_records(before, raw, False, 1)
            interrupted = Mock()
            interrupted.json.side_effect = [page("a", "Poster"), TimeoutError("offline")]
            with patch.object(sync, "now", return_value=refreshed_time), self.assertRaises(TimeoutError):
                sync.official_records(interrupted, raw, True, 1)
            resumed = Mock()
            resumed.json.return_value = page("b", "Reject")
            with patch.object(sync, "now", return_value=finish_time):
                records, source = sync.official_records(resumed, raw, False, 1)
            resumed.json.assert_called_once()
            requested = parse_qs(urlsplit(resumed.json.call_args.args[0]).query)
            self.assertEqual(requested["offset"], ["1"])
            self.assertEqual([row["status"] for row in records], ["Poster", "Reject"])
            self.assertEqual(source["oldest_cached_page_at"], refreshed_time)
            self.assertEqual(source["retrieved_at"], finish_time)
            different_size = Mock()
            different_size.json.return_value = {"count": 2, "notes": records}
            sync.official_records(different_size, raw, False, 2)
            different_size.json.assert_called_once()

    def test_duplicate_ids_are_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(ValueError):
                sync.export([record(), record()], PROVENANCE, Path(directory), "main", year=2026)

    def test_main_scope_excludes_workshops(self):
        with tempfile.TemporaryDirectory() as directory:
            manifest = sync.export([record(), record(id="workshop", track="workshop_x")],
                                   PROVENANCE, Path(directory), "main", year=2026)
            self.assertEqual(manifest["paper_count"], 1)

    def test_2027_preserves_new_fields_and_missing_optional_fields(self):
        row = record(rating="1;;4", informativeness="2;3;4")
        row.pop("contribution")
        _, reviews = sync.normalize_mirror(row, PROVENANCE)
        self.assertEqual([r["rating"] for r in reviews], [1, None, 4])
        self.assertEqual([r["informativeness"] for r in reviews], [2, 3, 4])
        self.assertEqual([r["contribution"] for r in reviews], [None] * 3)
        with tempfile.TemporaryDirectory() as directory:
            manifest = sync.export([row], PROVENANCE, Path(directory), "main", year=2027)
            self.assertEqual(manifest["conference"], "ICLR 2027")
            self.assertEqual(manifest["rating_scale"]["values"], [1, 2, 3, 4])
            self.assertFalse(any("pre-rebuttal" in item for item in manifest["limitations"]))

    def test_2027_rejects_2026_scores_and_mismatched_year(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(ValueError):
                sync.export([record()], PROVENANCE, Path(directory), "main", year=2027)
            with self.assertRaises(ValueError):
                sync.export([record()], {**PROVENANCE, "conference": "ICLR 2026"}, Path(directory), "main", year=2027)


if __name__ == "__main__":
    unittest.main()
