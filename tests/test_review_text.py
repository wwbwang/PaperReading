"""Public review normalization, correct reviewer matching, cache and access limits."""
import io
import json
import os
import tempfile
import threading
import sqlite3
import time
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

from scripts import review_text
from scripts.review_coverage import review_counts
from scripts.import_public_review_archive import proceedings_reviews


def note(**changes):
    value = {"id": "review-note", "forum": "paper-a", "readers": ["everyone"],
             "invitations": ["ICLR.cc/2027/Conference/Submission1/-/Official_Review"],
             "signatures": ["ICLR.cc/2027/Conference/Submission1/Reviewer_4QfN"],
             "content": {"summary": {"value": "TEST ONLY: paper overview"},
                         "strengths": {"value": "TEST ONLY: strengths"},
                         "weaknesses": {"value": "TEST ONLY: limitations"},
                         "questions": {"value": "TEST ONLY: a question"},
                         "additional_comments": {"value": "TEST ONLY: extra comments"},
                         "rating": {"value": "4: Accept"}}}
    value.update(changes)
    return value


def submission(**changes):
    return {"id": "paper-a", "forum": "paper-a", "readers": ["everyone"],
            "invitations": ["ICLR.cc/2027/Conference/-/Submission"], **changes}


class ReviewTextTests(unittest.TestCase):
    def test_neurips_component_scores_do_not_count_as_review_text(self):
        review = note(
            invitations=["NeurIPS.cc/2026/Evaluations_and_Datasets_Track/Submission2/-/Official_Review"],
            content={
                "rating": {"value": "4: Weak accept"},
                "quality": {"value": "3: Good"},
                "clarity": {"value": "4: Excellent"},
                "significance": {"value": "3: Good"},
                "originality": {"value": "3: Good"},
            },
        )
        result = review_text.review_result(2026, "paper-a", [{"notes": [review]}], transport="http", venue="neurips")
        self.assertEqual(result["status"], "empty")
        self.assertEqual(result["reviews"][0]["sections"], [])
        self.assertEqual(result["reviews"][0]["rating"], "4: Weak accept")
        review["content"]["summary"] = {"value": "Public reviewer summary."}
        result = review_text.review_result(2026, "paper-a", [{"notes": [review]}], transport="http", venue="neurips")
        self.assertEqual(result["status"], "available")
        self.assertEqual([section["field"] for section in result["reviews"][0]["sections"]], ["summary"])

    def test_proceedings_archive_uses_real_note_ids_and_preserves_unmatched_reviews(self):
        notes = proceedings_reviews({"paper_id": "forum", "reviews": [
            {"Review ID": "abcdefghij", "Summary": "Public summary", "Overall Recommendation": "3"},
            {"Review ID": "no-id", "Summary": "Cannot trace this review to the source"},
        ], "Meta review": "Not a reviewer response"})
        self.assertEqual(len(notes), 1)
        self.assertIsNone(notes[0]["reviewer"])
        self.assertEqual(notes[0]["sections"][0]["text"], "Public summary")
        self.assertEqual(notes[0]["url"], "https://openreview.net/forum?id=forum&noteId=abcdefghij")

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.root = Path(self.directory.name)
        self.old_blocked = review_text._blocked_until
        self.old_limited = review_text._rate_limited_until
        self.old_verification = review_text._browser_verification_until
        review_text._blocked_until = 0
        review_text._rate_limited_until = 0
        review_text._browser_verification_until = 0
        self.browser = patch.object(review_text, "retrieve_pages", side_effect=review_text.BrowserReviewError(
            "verification_required", "请在当前机器的浏览器中完成验证或登录，再重新获取。"))
        self.browser_mock = self.browser.start()
        self.addCleanup(self.browser.stop)

    def tearDown(self):
        review_text._blocked_until = self.old_blocked
        review_text._rate_limited_until = self.old_limited
        review_text._browser_verification_until = self.old_verification
        self.directory.cleanup()

    def test_position_paper_official_review_uses_the_original_numeric_recommendation(self):
        template = note(invitations=["ICML.cc/2025/Position_Paper_Track/Submission347/-/Official_Review"])
        template["content"].pop("rating")
        template["content"]["overall_recommendation"] = {"value": 0}
        review = review_text.normalize([template], 2025, "paper-a", venue="icml")[0]
        self.assertEqual(review["rating"], 0)
        self.assertNotIn("overall_recommendation", {s["field"] for s in review["sections"]})

    def test_keeps_public_original_sections_and_alias(self):
        result = review_text.normalize([note()], 2027, "paper-a")
        self.assertEqual(result[0]["reviewer"], "4QfN")
        self.assertEqual(len(result[0]["sections"]), 5)
        self.assertEqual(result[0]["sections"][0]["text"], "TEST ONLY: paper overview")
        self.assertEqual(result[0]["rating"], "4: Accept")
        self.assertIn("noteId=review-note", result[0]["url"])

    def test_excludes_other_forums_years_private_notes_comments_and_deleted_reviews(self):
        invalid = [note(forum="other"), note(readers=["ICLR.cc/2027/Conference"]),
                   note(ddate=1), note(invitations=["ICLR.cc/2026/Conference/Submission1/-/Official_Review"]),
                   note(invitations=["ICLR.cc/2027/Conference/Submission1/-/Official_Comment"]),
                   note(invitations=["ICLR.cc/2027/Conference/Submission1/-/Meta_Review"])]
        self.assertEqual(review_text.normalize(invalid, 2027, "paper-a"), [])

    def test_neurips_research_track_reviews_require_the_right_year_and_invitation(self):
        for year, research in ((2025, "Datasets_and_Benchmarks_Track"), (2026, "Evaluations_and_Datasets_Track")):
            def invite(track, form="Official_Review"):
                return note(invitations=[f"NeurIPS.cc/{year}/{track}/Submission17/-/{form}"], id=track + form)
            creative = invite("Creative_AI_Track")
            private = {**creative, "id": "private", "readers": ["NeurIPS.cc/Authors"]}
            rows = review_text.normalize([invite(research), invite("Position_Paper_Track"), creative, private,
                                          invite("Workshop"), invite(research, "Meta_Review"),
                                          invite("Datasets_and_Benchmarks_Track" if year == 2026 else "Evaluations_and_Datasets_Track")],
                                         year, "paper-a", venue="neurips")
            expected = [research + "Official_Review", "Position_Paper_TrackOfficial_Review", "Creative_AI_TrackOfficial_Review"]
            self.assertEqual([r["id"] for r in rows], expected)

    def test_missing_alias_is_not_inferred_from_position_or_rating(self):
        self.assertIsNone(review_text.normalize([note(signatures=[])], 2027, "paper-a")[0]["reviewer"])
        duplicates = review_text.normalize([note(), note()], 2027, "paper-a")
        self.assertEqual(len(duplicates), 1)

    def test_import_and_cached_retrieval_preserve_raw_notes(self):
        path = self.root / "export.json"
        path.write_text(json.dumps({"notes": [note()]}))
        result, status = review_text.retrieve(2027, "paper-a", self.root, input_path=path)
        self.assertEqual(status, 200)
        self.assertEqual(result["status"], "available")
        raw = json.loads((self.root / "iclr2027/raw/review_text/paper-a.json").read_text())
        self.assertEqual(raw["pages"][0]["notes"], [note()])
        with patch.object(review_text, "build_opener", side_effect=AssertionError("must use cache")):
            self.assertEqual(review_text.retrieve(2027, "paper-a", self.root)[0], result)

    def test_batch_cache_serves_without_network_and_excludes_private_fields(self):
        (self.root / "iclr2027").mkdir()
        public = note()
        public["content"]["secret"] = {"value": "PRIVATE", "readers": ["chairs"]}
        results = review_text.store_review_batch(2027, [{"id": "paper-a", "notes": [public]}],
                                                self.root, retrieved_at=review_text.timestamp())
        with patch.object(review_text, "build_opener", side_effect=AssertionError("must use batch cache")):
            self.assertEqual(review_text.retrieve(2027, "paper-a", self.root), (results[0], 200))
        with closing(sqlite3.connect(self.root / "iclr2027/review_text.sqlite3")) as database:
            row = database.execute("SELECT result, raw FROM reviews").fetchone()
        self.assertNotIn("PRIVATE", "".join(row))
        self.assertIn("TEST ONLY: paper overview", row[1])

    def test_cached_reviews_do_not_wait_for_other_paper_network_lock(self):
        path = self.root / "export.json"
        path.write_text(json.dumps({"notes": [note()]}))
        original, _ = review_text.retrieve(2027, "paper-a", self.root, input_path=path)
        class BusyLock:
            def __enter__(self):
                raise AssertionError("Cached reads must bypass network lock")
            def __exit__(self, *args):
                pass
        with patch.object(review_text, "_guard", BusyLock()):
            self.assertEqual(review_text.retrieve(2027, "paper-a", self.root), (original, 200))

    def test_neurips_archive_is_cached_even_when_openreview_requires_verification(self):
        paper_id = "R1yfdxLNwr"
        forum = f"https://openreview.net/forum?id={paper_id}"
        archived = {"submissions": [{"externalId": paper_id, "venue": {"id": "openreview:NeurIPS.cc/2026/Conference"},
                                     "url": forum, "status": "accepted", "fetchedAt": review_text.timestamp(),
                                     "notes": [{"externalId": "5Fhr1b6tF7", "kind": "review", "invitation": "Official_Review",
                                                "url": forum + "&noteId=5Fhr1b6tF7", "license": "CC-BY-4.0",
                                                "signature": None, "content": {"summary": "TEST ONLY: archived", "rating": 5}}]}]}
        review_text._browser_verification_until = time.time() + 900
        with patch("scripts.neurips_review_archive.download", return_value=json.dumps(archived).encode()) as fetch, \
                patch.object(review_text, "build_opener") as openreview:
            first, status = review_text.retrieve(2026, paper_id, self.root, venue="neurips")
            self.assertEqual((status, first["transport"], first["reviews"][0]["rating"]), (200, "public_archive", 5))
            self.assertEqual(review_text.retrieve(2026, paper_id, self.root, venue="neurips"), (first, 200))
            self.assertEqual(review_text.cached_review(2026, paper_id, self.root, "neurips")[0], first)
            fetch.assert_called_once_with(paper_id, self.root)
            openreview.assert_not_called()
        self.browser_mock.assert_not_called()

    def test_archive_miss_does_not_change_the_openreview_verification_state(self):
        review_text._browser_verification_until = time.time() + 900
        with patch("scripts.neurips_review_archive.download", return_value=b'{"submissions": []}'):
            result, status = review_text.retrieve(2026, "R1yfdxLNwr", self.root, venue="neurips")
        self.assertEqual((status, result["browser_status"]), (503, "verification_required"))
        self.assertIsNone(review_text.cached_review(2026, "R1yfdxLNwr", self.root, "neurips")[0])

    def test_neurips_manual_refresh_checks_official_source_and_keeps_archive_on_failure(self):
        paper = "R1yfdxLNwr"
        official = note(forum=paper, invitations=["NeurIPS.cc/2026/Conference/Submission1/-/Official_Review"])
        prior = review_text.store_review_batch(
            2026, [{"id": paper, "notes": [official]}], self.root,
            retrieved_at="2026-10-01T00:00:00+00:00", venue="neurips",
            transport="public_archive", archive_url="https://example.com/archive",
        )[0]
        response = io.BytesIO(json.dumps({"count": 1, "notes": [official]}).encode())
        response.headers = {"Content-Type": "application/json"}
        with patch.object(review_text, "neurips_archive_review") as archive, \
                patch.object(review_text, "build_opener") as openreview:
            openreview.return_value.open.side_effect = HTTPError(
                "https://api2.openreview.net/notes", 403, "Forbidden", {}, io.BytesIO(),
            )
            fallback, status = review_text.retrieve(2026, paper, self.root, venue="neurips", refresh=True)
            self.assertEqual((status, fallback["transport"], fallback["stale"]), (200, "public_archive", True))
            self.assertEqual(fallback["reviews"], prior["reviews"])
            review_text._blocked_until = 0
            review_text._browser_verification_until = 0
            openreview.return_value.open.side_effect = None
            openreview.return_value.open.return_value = response
            current, status = review_text.retrieve(2026, paper, self.root, venue="neurips", refresh=True)
            self.assertEqual((status, current["transport"]), (200, "http"))
            self.assertEqual(review_text.cached_review(2026, paper, self.root, "neurips")[0], current)
            self.assertEqual(openreview.return_value.open.call_count, 2)
            archive.assert_not_called()

    def test_non_main_track_skips_the_archive_and_keeps_verification_cooldown(self):
        review_text._browser_verification_until = time.time() + 900
        with patch.object(review_text, "neurips_archive_review") as archive, \
                patch.object(review_text, "build_opener") as openreview:
            result, status = review_text.retrieve(2026, "R1yfdxLNwr", self.root, venue="neurips",
                                                  allow_neurips_archive=False)
            self.assertEqual((status, result["browser_status"]), (503, "verification_required"))
            archive.assert_not_called()
            openreview.assert_not_called()
        self.browser_mock.assert_not_called()

    def test_future_filesystem_mtime_cannot_hide_newer_batch_reviews(self):
        path = self.root / "export.json"
        path.write_text(json.dumps({"notes": [note()]}))
        review_text.retrieve(2027, "paper-a", self.root, input_path=path)
        cache = self.root / "iclr2027/review_text/paper-a.json"
        future = time.time() + 86400
        os.utime(cache, (future, future))
        updated = note()
        updated["content"]["summary"]["value"] = "TEST ONLY: newer official text"
        results = review_text.store_review_batch(2027, [{"id": "paper-a", "notes": [updated]}], self.root,
                                                retrieved_at=review_text.timestamp())
        self.assertEqual(review_text.retrieve(2027, "paper-a", self.root), (results[0], 200))

    def test_challenge_is_explicit_and_stops_repeated_requests(self):
        error = HTTPError("https://api2.openreview.net/notes", 403, "Forbidden", {}, io.BytesIO(b"challenge"))
        with patch.object(review_text, "build_opener") as opener:
            opener.return_value.open.side_effect = error
            first, status = review_text.retrieve(2027, "paper-a", self.root)
            second, second_status = review_text.retrieve(2027, "paper-b", self.root)
            self.assertEqual(status, 503)
            self.assertEqual(second_status, 503)
            self.assertEqual(first["status"], "blocked")
            self.assertEqual(second["reviews"], [])
            self.assertIn("又回到验证页", second["message"])
            self.assertEqual(opener.return_value.open.call_count, 1)
        self.assertFalse((self.root / "iclr2027/review_text/paper-a.json").exists())

    def test_invalid_identifiers_are_rejected(self):
        for year, paper_id in [(2028, "paper-a"), (2027, "../../etc/passwd")]:
            with self.assertRaises(ValueError):
                review_text.retrieve(year, paper_id, self.root)

    def test_verification_pauses_all_venues_but_manual_refresh_after_verification_works(self):
        error = HTTPError("https://api2.openreview.net/notes", 403, "Forbidden", {}, io.BytesIO())
        with patch.object(review_text, "build_opener") as opener:
            opener.return_value.open.side_effect = error
            first, status = review_text.retrieve(2027, "paper-a", self.root)
            self.assertEqual((first["browser_status"], status), ("verification_required", 503))
            for venue, year in (("icml", 2026), ("neurips", 2025)):
                response, status = review_text.retrieve(year, "paper-b", self.root, venue=venue)
                self.assertEqual((response["browser_status"], status), ("verification_required", 503))
            self.assertEqual(self.browser_mock.call_count, 1)
            self.assertEqual(opener.return_value.open.call_count, 1)
            self.browser_mock.side_effect = None
            self.browser_mock.return_value = [{"notes": [note()]}]
            response, status = review_text.retrieve(2027, "paper-a", self.root, refresh=True)
            self.assertEqual((response["status"], status), ("available", 200))
            self.assertEqual(self.browser_mock.call_count, 2)
            self.assertEqual(review_text._browser_verification_until, 0)

    def test_browser_success_after_http_challenge_and_during_cooldown(self):
        self.browser_mock.side_effect = None
        self.browser_mock.return_value = [{"notes": [note()]}]
        error = HTTPError("https://api2.openreview.net/notes", 403, "Forbidden", {}, io.BytesIO())
        with patch.object(review_text, "build_opener") as opener:
            opener.return_value.open.side_effect = error
            first, status = review_text.retrieve(2027, "paper-a", self.root)
            self.assertEqual((status, first["status"], first["transport"]), (200, "available", "browser"))
            blocked_until = review_text._blocked_until
            # Completing browser verification must work without waiting for HTTP cooldown.
            second, _ = review_text.retrieve(2027, "paper-a", self.root, refresh=True)
            self.assertEqual(second["reviews"], first["reviews"])
            self.assertEqual(opener.return_value.open.call_count, 1)
            self.assertEqual(self.browser_mock.call_count, 2)
            self.assertEqual(review_text._blocked_until, blocked_until)

    def test_http_pagination_requests_total_and_collects_all_pages(self):
        pages = []
        for review_id in ("review-1", "review-2"):
            response = io.BytesIO(json.dumps({"notes": [note(id=review_id)], "count": 2}).encode())
            response.headers = {"Content-Type": "application/json"}
            pages.append(response)
        with patch.object(review_text, "build_opener") as opener:
            opener.return_value.open.side_effect = pages
            result, status = review_text.retrieve(2027, "paper-a", self.root)
            urls = [call.args[0].full_url for call in opener.return_value.open.call_args_list]
        self.assertEqual(status, 200)
        self.assertEqual([r["id"] for r in result["reviews"]], ["review-1", "review-2"])
        self.assertTrue(all("count=true" in url for url in urls))
        self.assertIn("offset=1", urls[1])
        self.browser_mock.assert_not_called()

    def test_private_fields_and_notes_never_enter_raw_or_display_cache(self):
        public = note()
        public["content"]["private_comment"] = {"value": "PRIVATE FIELD", "readers": ["chairs"]}
        path = self.root / "export.json"
        path.write_text(json.dumps({"notes": [public, note(id="private", readers=["chairs"])]}))
        result, _ = review_text.retrieve(2027, "paper-a", self.root, input_path=path)
        self.assertNotIn("PRIVATE FIELD", json.dumps(result))
        raw = (self.root / "iclr2027/raw/review_text/paper-a.json").read_text()
        self.assertNotIn("PRIVATE FIELD", raw)
        self.assertNotIn('"private"', raw)

    def test_rate_limit_does_not_switch_transport_or_retry_until_cooldown(self):
        error = HTTPError("https://api2.openreview.net/notes", 429, "Limited", {"Retry-After": "300"}, io.BytesIO())
        now = time.time()
        cached, = review_text.store_review_batch(
            2027, [{"id": "paper-a", "notes": [note()]}], self.root,
            retrieved_at="2020-01-01T00:00:00+00:00")
        with patch.object(review_text, "build_opener") as opener, patch.object(review_text.time, "time") as clock:
            clock.return_value = now
            opener.return_value.open.side_effect = error
            result, status = review_text.retrieve(2027, "paper-b", self.root)
            self.assertEqual((status, result["browser_status"]), (503, "rate_limited"))
            clock.return_value = now + 61
            result, status = review_text.retrieve(2025, "paper-b", self.root, venue="icml", refresh=True)
            self.assertEqual((status, result["browser_status"]), (503, "rate_limited"))
            result, status = review_text.retrieve(2027, "paper-a", self.root, refresh=True)
            self.assertEqual((status, result["stale"], result["reviews"]), (200, True, cached["reviews"]))
            self.assertEqual(review_text.cached_review(2027, "paper-a", self.root)[0], cached)
            self.assertEqual(opener.return_value.open.call_count, 1)
            self.browser_mock.assert_not_called()
            clock.return_value = now + 301
            self.assertEqual(review_text.retrieve(2027, "paper-b", self.root, refresh=True)[1], 503)
            self.assertEqual(opener.return_value.open.call_count, 2)

    def test_inconsistent_http_pages_keep_cached_reviews(self):
        original = review_text.store_review_batch(
            2027, [{"id": "paper-a", "notes": [note()]}], self.root,
            retrieved_at="2020-01-01T00:00:00+00:00")[0]
        for count, identity in ((1, "second"), (2, "first"), (3, "second")):
            with self.subTest(count=count, identity=identity), patch.object(review_text, "build_opener") as opener:
                pages = [{"count": 2, "notes": [note(id="first")]},
                         {"count": count, "notes": [note(id=identity)]}]
                responses = [io.BytesIO(json.dumps(page).encode()) for page in pages]
                for response in responses:
                    response.headers = {"Content-Type": "application/json"}
                opener.return_value.open.side_effect = responses
                result, status = review_text.retrieve(
                    2027, "paper-a", self.root, refresh=True, public_http_only=True)
                self.assertEqual((status, result["stale"]), (200, True))
                self.assertEqual(result["reviews"], original["reviews"])
                self.assertEqual(review_text.cached_review(2027, "paper-a", self.root)[0], original)

    def test_failed_refresh_keeps_previous_public_text_and_timestamp(self):
        path = self.root / "export.json"
        path.write_text(json.dumps({"notes": [note()]}))
        original, _ = review_text.retrieve(2027, "paper-a", self.root, input_path=path)
        cache = self.root / "iclr2027/review_text/paper-a.json"
        with patch.object(review_text.time, "time", return_value=time.time() + 21601), \
                patch.object(review_text, "build_opener") as opener:
            opener.return_value.open.side_effect = TimeoutError()
            result, status = review_text.retrieve(2027, "paper-a", self.root, refresh=True)
        self.assertEqual(status, 200)
        self.assertTrue(result["stale"])
        self.assertEqual(result["browser_status"], "verification_required")
        self.assertIn("完成验证或登录", result["message"])
        self.assertIn("上次成功获取的公开评价", result["message"])
        self.assertEqual(result["reviews"], original["reviews"])
        self.assertEqual(result["retrieved_at"], original["retrieved_at"])
        self.assertEqual(json.loads(cache.read_text()), original)

    def test_old_local_cache_never_triggers_network_on_read(self):
        (self.root / "iclr2027").mkdir()
        original = review_text.store_review_batch(2027, [{"id": "paper-a", "notes": [note()]}],
            self.root, retrieved_at="2020-01-01T00:00:00+00:00")[0]
        with patch.object(review_text, "build_opener", side_effect=AssertionError("Offline read")), \
                patch.object(review_text, "retrieve_pages", side_effect=AssertionError("Offline read")):
            self.assertEqual(review_text.retrieve(2027, "paper-a", self.root), (original, 200))

    def test_website_serves_stale_while_rechecking_once_and_preserves_text_on_failure(self):
        original = review_text.store_review_batch(2027, [{"id": "paper-a", "notes": [note()]}], self.root,
                                                  retrieved_at="2020-01-01T00:00:00+00:00")[0]
        started, finish = threading.Event(), threading.Event()
        def timeout(*args, **kwargs):
            started.set()
            finish.wait(3)
            raise TimeoutError()
        with patch.object(review_text, "build_opener") as opener:
            opener.return_value.open.side_effect = timeout
            self.assertEqual(review_text.retrieve(2027, "paper-a", self.root, revalidate=True), (original, 200))
            self.assertTrue(started.wait(2))
            self.assertEqual(review_text.retrieve(2027, "paper-a", self.root, revalidate=True), (original, 200))
            finish.set()
            self.assertTrue(review_text._refresh_slot.acquire(timeout=3))
            review_text._refresh_slot.release()
            self.assertEqual(review_text.retrieve(2027, "paper-a", self.root, revalidate=True), (original, 200))
            self.assertEqual(opener.return_value.open.call_count, 1)
            self.browser_mock.assert_not_called()

    def test_website_background_check_installs_updated_public_text(self):
        original = review_text.store_review_batch(2027, [{"id": "paper-a", "notes": [note()]}], self.root,
                                                  retrieved_at="2020-01-01T00:00:00+00:00")[0]
        updated = note()
        updated["content"]["summary"] = {"value": "New public revision"}
        response = io.BytesIO(json.dumps({"notes": [updated], "count": 1}).encode())
        response.headers = {"Content-Type": "application/json"}
        with patch.object(review_text, "build_opener") as opener:
            opener.return_value.open.return_value = response
            self.assertEqual(review_text.retrieve(2027, "paper-a", self.root, revalidate=True), (original, 200))
            self.assertTrue(review_text._refresh_slot.acquire(timeout=3))
            review_text._refresh_slot.release()
            fresh, _ = review_text.retrieve(2027, "paper-a", self.root, revalidate=True)
            self.assertEqual(fresh["reviews"][0]["sections"][0]["text"], "New public revision")
            self.assertEqual(opener.return_value.open.call_count, 1)

    def test_confirmed_forum_with_no_review_does_not_erase_cached_text(self):
        original = review_text.store_review_batch(2027, [{"id": "paper-a", "notes": [note()]}], self.root,
                                                  retrieved_at="2020-01-01T00:00:00+00:00")[0]
        response = io.BytesIO(json.dumps({"notes": [submission()], "count": 1}).encode())
        response.headers = {"Content-Type":"application/json"}
        with patch.object(review_text, "build_opener") as opener:
            opener.return_value.open.return_value = response
            result, _ = review_text.retrieve(2027, "paper-a", self.root, refresh=True)
        self.assertTrue(result["stale"])
        self.assertEqual(review_text.cached_review(2027, "paper-a", self.root)[0], original)
        self.browser_mock.assert_not_called()

    def test_only_public_submission_or_review_can_verify_forum_without_text(self):
        for item in (
            submission(readers=["ICLR.cc/2027/Conference"]),
            submission(nonreaders=["~Author1"]),
            submission(ddate=1),
            submission(invitations=["ICLR.cc/2026/Conference/-/Submission"]),
            note(invitations=["ICLR.cc/2027/Conference/Submission1/-/Official_Comment"]),
            submission(),
        ):
            with self.subTest(item=item):
                response = io.BytesIO(json.dumps({"notes": [item], "count": 1}).encode())
                response.headers = {"Content-Type": "application/json"}
                with patch.object(review_text, "build_opener") as opener:
                    opener.return_value.open.return_value = response
                    result, status = review_text.retrieve(2027, "paper-a", self.root, public_http_only=True)
                if item == submission():
                    self.assertEqual((result["status"], status), ("empty", 200))
                else:
                    self.assertEqual((result["status"], status), ("unavailable", 503))
                    self.assertEqual(review_text.cached_review(2027, "paper-a", self.root), (None, 0))

    def test_older_import_cannot_overwrite_newer_reviews(self):
        old, new = "2025-01-01T00:00:00+00:00", "2025-02-01T00:00:00+00:00"
        official = note(invitations=["ICML.cc/2025/Conference/Submission12/-/Review"])
        other_venue = note(invitations=["ICLR.cc/2025/Conference/Submission12/-/Official_Review"])
        entry = {"id": "paper-a", "notes": [official, other_venue]}
        current = review_text.store_review_batch(2025, [entry], self.root, venue="icml", retrieved_at=new)[0]
        review_text.store_review_batch(2025, [{"id": "paper-a", "notes": []}], self.root, venue="icml", retrieved_at=old)
        self.assertEqual(len(current["reviews"]), 1)
        self.assertEqual(review_text.cached_review(2025, "paper-a", self.root, "icml")[0], current)
        self.assertIsNone(review_text.cached_review(2025, "paper-a", self.root)[0])

    def test_batch_empty_checks_and_archives_in_either_order(self):
        old, new = "2025-01-01T00:00:00+00:00", "2025-02-01T00:00:00+00:00"
        for body_first in (True, False):
            with self.subTest(body_first=body_first):
                root = self.root / str(body_first)
                entries = [(old, [note()]), (new, [])]
                for date, notes in entries if body_first else reversed(entries):
                    review_text.store_review_batch(2027, [{"id": "paper-a", "notes": notes}], root, retrieved_at=date)
                directory = root / "iclr2027"
                cached, _ = review_text.cached_review(2027, "paper-a", root)
                self.assertEqual((cached["status"], cached["retrieved_at"]), ("available", old))
                with closing(sqlite3.connect(directory / "review_text.sqlite3")) as db:
                    raw = json.loads(db.execute("SELECT raw FROM reviews").fetchone()[0])
                self.assertEqual(raw["pages"][0]["notes"], [note()])
                self.assertEqual(review_counts(directory, {"paper-a"})["review_notes"], 1)

    def test_detail_and_coverage_choose_same_copy_across_stores(self):
        old, new = "2025-01-01T00:00:00+00:00", "2025-02-01T00:00:00+00:00"
        for file_has_text in (True, False):
            for empty_date in (old, new):
                with self.subTest(file_has_text=file_has_text, empty_date=empty_date):
                    root = self.root / str(file_has_text) / empty_date[:10]
                    file_notes, db_notes = ([note()], []) if file_has_text else ([], [note()])
                    review_text.store_reviews(2027, "paper-a", [{"notes": file_notes}], root,
                                              transport="http", retrieved_at=old if file_has_text else empty_date)
                    review_text.store_review_batch(2027, [{"id": "paper-a", "notes": db_notes}], root,
                                                   retrieved_at=empty_date if file_has_text else old)
                    cached, _ = review_text.cached_review(2027, "paper-a", root)
                    self.assertEqual((cached["status"], cached["retrieved_at"]), ("available", old))
                    self.assertEqual(review_counts(root / "iclr2027", {"paper-a"}), {
                        "papers": 1, "with_text": 1, "review_notes": 1,
                        "checked_empty": 0, "without_verified_result": 0})

    def test_damaged_legacy_files_preserve_available_database_reviews_and_coverage(self):
        directory = self.root / "iclr2027"
        result, = review_text.store_review_batch(2027, [{"id": "paper-a", "notes": [note()]}],
                                                 self.root, retrieved_at="2025-01-01T00:00:00+00:00")
        legacy = directory / "review_text"
        legacy.mkdir()
        (legacy / "paper-a.json").write_text("{")
        (legacy / "paper-b.json").write_text(json.dumps({**result, "reviews": [None]}))
        self.assertEqual(review_text.retrieve(2027, "paper-a", self.root), (result, 200))
        self.assertEqual(review_counts(directory, {"paper-a", "paper-b"}), {
            "papers": 2, "with_text": 1, "review_notes": 1,
            "checked_empty": 0, "without_verified_result": 1})
        with patch.object(review_text, "build_opener") as opener:
            with self.assertRaisesRegex(OSError, "Cannot read local review cache"):
                review_text.retrieve(2027, "paper-b", self.root)
            opener.assert_not_called()

    def test_damaged_database_preserves_available_legacy_review(self):
        result = review_text.store_reviews(2027, "paper-a", [{"notes": [note()]}], self.root, transport="http")
        directory = self.root / "iclr2027"
        database = directory / "review_text.sqlite3"
        review_text.write_review_rows(self.root, "iclr", 2027, [("paper-a", time.time(), "{", "{}")])
        self.assertEqual(review_text.retrieve(2027, "paper-a", self.root), (result, 200))
        database.write_text("broken database")
        self.assertEqual(review_text.retrieve(2027, "paper-a", self.root), (result, 200))
        with self.assertRaises(sqlite3.DatabaseError):
            review_counts(directory, {"paper-a"})

    def test_yesterdays_empty_result_rechecks_and_missing_forum_is_not_cached(self):
        review_text.store_review_batch(2025, [{"id": "paper-a", "notes": []}], self.root,
                                       retrieved_at="2020-01-01T00:00:00+00:00")
        response = io.BytesIO(b'{"notes":[],"count":0}')
        response.headers = {"Content-Type": "application/json"}
        with patch.object(review_text, "build_opener") as opener:
            opener.return_value.open.return_value = response
            result, status = review_text.retrieve(2025, "paper-a", self.root)
        self.assertEqual(status, 503)
        self.assertNotEqual(result["status"], "empty")
        self.assertEqual(review_text.cached_review(2025, "paper-a", self.root)[0]["retrieved_at"][:4], "2020")

    def test_http_200_verification_html_is_blocked_and_not_cached_as_review_data(self):
        response = io.BytesIO(b'<html><title>Verifying your browser</title><div class="cf-turnstile"></div></html>')
        response.headers = {"Content-Type": "text/html; charset=utf-8"}
        with patch.object(review_text, "build_opener") as opener:
            opener.return_value.open.return_value = response
            result, status = review_text.retrieve(2027, "paper-a", self.root)
            self.assertEqual((result["status"], status), ("blocked", 503))
            self.assertIn("登录", result["message"])
            self.assertEqual(review_text.retrieve(2027, "paper-b", self.root)[1], 503)
            self.assertEqual(opener.return_value.open.call_count, 1)
        self.assertFalse((self.root / "iclr2027/review_text/paper-a.json").exists())
        error = json.loads((self.root / "iclr2027/raw/review_text/last_error.json").read_text())
        self.assertEqual(error["http_status"], 200)
        self.assertEqual(error["error"], "BrowserVerificationRequired")


if __name__ == "__main__":
    unittest.main()
