from contextlib import nullcontext
import json
from pathlib import Path
from ssl import SSLEOFError
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError, URLError

from scripts import import_neurips_2026_reviews as archive_sync
from scripts import neurips_review_archive
from scripts.archive_ratings import RELEASES, apply_archive_ratings, note_scores
from scripts.build_library import decision_counts, paper_aliases
from scripts.neurips_review_archive import TRACK, normalize
from scripts.review_coverage import prepare_review_index
from scripts.review_text import cached_review, review_directory, write_review_rows


class ArchiveScoresTest(unittest.TestCase):
    def test_neurips_2026_archive_joins_only_licensed_official_notes(self):
        forum = "R1yfdxLNwr"
        url = f"https://openreview.net/forum?id={forum}"
        note = {"externalId": "5Fhr1b6tF7", "kind": "review", "invitation": "Official_Review",
                "signature": "Reviewer aM2e", "url": url + "&noteId=5Fhr1b6tF7",
                "license": "CC-BY-4.0", "content": {"summary": "Public review", "rating": "5",
                                                    "quality": 3, "confidence": "6", "code_of_conduct_acknowledgement": "Yes"}}
        submission = {"externalId": forum, "venue": {"id": TRACK}, "url": url, "status": "accepted",
                      "fetchedAt": "2026-11-25T03:45:34.000Z",
                      "notes": [dict(note, kind="comment"), dict(note, invitation="Meta_Review"),
                                dict(note, license="unknown"), dict(note, url=url), note]}
        raw = lambda item: json.dumps({"submissions": [item]}).encode()
        row, scores = normalize(forum, raw(submission))
        details = json.loads(row[2])
        self.assertEqual([r["id"] for r in details["reviews"]], [note["externalId"]])
        self.assertEqual([s["field"] for s in details["reviews"][0]["sections"]], ["summary"])
        self.assertEqual(scores, [{"note_id": note["externalId"], "reviewer": "aM2e", "rating": 5, "quality": 3,
                                   "url": note["url"], "license": note["license"]}])
        self.assertEqual(json.loads(row[3])["ratings"], scores)
        self.assertEqual(normalize(forum, raw(dict(submission, venue={"id": "openreview:Other"}))), (None, []))
        self.assertEqual(normalize(forum, raw(dict(submission, externalId="00GgrAB0VK"))), (None, []))

    def test_neurips_2026_sync_checkpoints_before_next_request(self):
        first, second = "R1yfdxLNwr", "00GgrAB0VK"

        def response(forum):
            url = f"https://openreview.net/forum?id={forum}"
            note = {"externalId": "5Fhr1b6tF7", "kind": "review", "invitation": "Official_Review",
                    "url": url + "&noteId=5Fhr1b6tF7", "license": "CC-BY-4.0",
                    "signature": None, "content": {"summary": "Public review", "rating": 5}}
            return json.dumps({"submissions": [{"externalId": forum, "url": url, "venue": {"id": TRACK},
                                                "status": "accepted", "notes": [note],
                                                "fetchedAt": "2026-11-25T03:45:34.000Z"}]}).encode()

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root / "library/neurips/2026"
            folder.mkdir(parents=True)
            (folder / "papers.jsonl").write_text("\n".join(json.dumps({"id": forum, "title": forum, "status": status})
                                                            for forum, status in [(first, "Oral"), (second, "Poster")]))

            def fail_after_checkpoint(forum, _root):
                if forum == first:
                    return response(forum)
                self.assertEqual(cached_review(2026, first, root, "neurips")[0]["status"], "available")
                raise OSError("Request interrupted")

            with patch.object(archive_sync, "CHECKPOINT_SIZE", 1), \
                    patch.object(archive_sync, "download", side_effect=fail_after_checkpoint), \
                    patch("sys.stderr"):
                self.assertEqual(archive_sync.sync(root), (1, 1, 1))
            with patch.object(archive_sync, "download", return_value=response(second)) as fetch:
                self.assertEqual(archive_sync.sync(root), (1, 2, 0))
                fetch.assert_called_once_with(second, root)

    def test_archive_rate_limit_blocks_the_next_paper_until_retry_after(self):
        error = HTTPError("https://potentialpaper.com/", 429, "Rate limit", {"Retry-After": "120"}, None)
        with tempfile.TemporaryDirectory() as tmp, patch.object(neurips_review_archive, "time", return_value=1000), \
                patch.object(neurips_review_archive, "fetch", side_effect=error) as fetch:
            root = Path(tmp)
            with self.assertRaises(HTTPError):
                neurips_review_archive.download("R1yfdxLNwr", root)
            with self.assertRaisesRegex(OSError, "temporarily paused"):
                neurips_review_archive.download("00GgrAB0VK", root)
            fetch.assert_called_once_with("R1yfdxLNwr")

    def test_archive_retries_a_transient_connection_failure(self):
        failure = URLError(SSLEOFError("Connection closed early"))
        with tempfile.TemporaryDirectory() as tmp, patch.object(neurips_review_archive, "sleep") as sleep, \
                patch.object(neurips_review_archive, "fetch", side_effect=[failure, b"response"]) as fetch:
            self.assertEqual(neurips_review_archive.download("R1yfdxLNwr", Path(tmp)), b"response")
            self.assertEqual(fetch.call_count, 2)
            sleep.assert_called_with(2)

    def test_batch_connection_uses_the_shared_archive_cooldown(self):
        forum = "R1yfdxLNwr"
        url = neurips_review_archive.archive_url(forum)
        first = SimpleNamespace(status_code=200, url=url, headers={"Content-Type": "application/json; charset=utf-8"},
                                iter_content=lambda _: [b'{"submissions":[]', b'}'])
        second = SimpleNamespace(status_code=429, reason="Rate limited", headers={"Retry-After": "120"})
        session = Mock()
        session.get.side_effect = [nullcontext(first), nullcontext(second)]
        client = SimpleNamespace(Session=lambda: nullcontext(session), RequestException=RuntimeError)
        with tempfile.TemporaryDirectory() as tmp, patch.dict(sys.modules, {"requests": client}), \
                patch.object(neurips_review_archive, "time", return_value=1000), patch.object(neurips_review_archive, "sleep"):
            with neurips_review_archive.batch_download() as fetch:
                root = Path(tmp)
                self.assertEqual(fetch(forum, root), b'{"submissions":[]}')
                with self.assertRaises(HTTPError):
                    fetch("00GgrAB0VK", root)
                with self.assertRaisesRegex(OSError, "temporarily paused"):
                    fetch(forum, root)
            self.assertEqual(session.get.call_count, 2)
            self.assertFalse(session.get.call_args.kwargs["allow_redirects"])

    def test_batch_continues_after_an_isolated_network_failure(self):
        forums = [f"forum{number:05d}" for number in range(6)]
        failure = URLError(SSLEOFError("Connection closed early"))
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root / "library/neurips/2026"
            folder.mkdir(parents=True)
            (folder / "papers.jsonl").write_text("\n".join(
                json.dumps({"id": forum, "title": forum, "status": "Poster"}) for forum in forums
            ))
            responses = [failure, b'{"submissions":[]}', failure, failure, failure]
            with patch.object(archive_sync, "download", side_effect=responses) as fetch, patch("sys.stderr"):
                self.assertEqual(archive_sync.sync(root), (0, 0, 4))
                self.assertEqual([call.args[0] for call in fetch.call_args_list], forums[:5])

    def test_batch_reuses_ratings_from_an_on_demand_archive_lookup(self):
        forum = "R1yfdxLNwr"
        url = f"https://openreview.net/forum?id={forum}"
        payload = {"submissions": [{"externalId": forum, "venue": {"id": TRACK},
                                    "url": url, "status": "accepted", "fetchedAt": "2026-11-25T03:45:34.000Z",
                                    "notes": [{"externalId": "5Fhr1b6tF7", "kind": "review", "invitation": "Official_Review",
                                               "url": url + "&noteId=5Fhr1b6tF7", "license": "CC-BY-4.0",
                                               "signature": None, "content": {"summary": "Public review", "rating": 5,
                                                                             "confidence": 4, "quality": 3}}]}]}
        row, scores = normalize(forum, json.dumps(payload).encode())
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            folder = root / "library/neurips/2026"
            folder.mkdir(parents=True)
            (folder / "papers.jsonl").write_text(json.dumps({"id": forum, "title": "Example", "status": "Poster"}) + "\n")
            write_review_rows(root, "neurips", 2026, [row])
            expected = ({forum}, {forum: {"id": forum, "reviews": scores}})
            self.assertEqual(archive_sync.cached_reviews(root, {forum}, {}), expected)
            self.assertTrue(prepare_review_index(review_directory(root, "neurips", 2026)))
            self.assertEqual(archive_sync.cached_reviews(root, {forum}, {}), expected)
            self.assertEqual(archive_sync.cached_reviews(root, {forum}, {forum: expected[1][forum]}), ({forum}, {}))
            with patch.object(archive_sync, "download", side_effect=AssertionError("cached paper was downloaded again")):
                self.assertEqual(archive_sync.sync(root), (0, 1, 0))
            self.assertEqual(json.loads((root / "library/ratings/neurips-2026.jsonl").read_text()),
                             {"id": forum, "reviews": scores})

    def test_bulk_ratings_leave_scored_papers_eligible_for_text(self):
        forum, other, note = "R1yfdxLNwr", "00GgrAB0VK", "5Fhr1b6tF7"
        url = f"https://openreview.net/forum?id={forum}"
        review = {"id": note, "signature": "Reviewer aM2e", "url": url + "&noteId=" + note,
                  "license": "CC-BY-4.0", "scores": {"rating": 5, "quality": 3}}
        submission = {"externalId": forum, "venue": {"id": TRACK}, "status": "accepted", "url": url}
        bulk = json.dumps({"submissions": [dict(submission, reviews=[review, dict(review, license="unknown"),
                                         dict(review, url=url)]),
                                         dict(submission, externalId=other, venue={"id": "Other"}, reviews=[review])]}).encode()
        full = dict(submission, fetchedAt="2026-11-25T03:45:34.000Z",
                    notes=[dict(review, externalId=note, kind="review", invitation="Official_Review",
                                content=dict(review["scores"], summary="Public review"))])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root / "library/neurips/2026"
            folder.mkdir(parents=True)
            (folder / "papers.jsonl").write_text(json.dumps({"id": forum, "title": "Poster", "status": "Poster"}) + "\n")
            with patch.object(archive_sync, "download_scores", return_value=bulk):
                self.assertEqual(archive_sync.sync(root, scores_only=True), (0, 1, 0))
            self.assertIsNone(cached_review(2026, forum, root, "neurips")[0])
            with patch.object(archive_sync, "download", return_value=json.dumps({"submissions": [full]}).encode()) as fetch:
                self.assertEqual(archive_sync.sync(root), (1, 1, 0))
                self.assertEqual(archive_sync.sync(root), (0, 1, 0))
                fetch.assert_called_once_with(forum, root)
            self.assertEqual(cached_review(2026, forum, root, "neurips")[0]["reviews"][0]["id"], note)
            scores = json.loads((root / "library/ratings/neurips-2026.jsonl").read_text())["reviews"]
            self.assertEqual([(r["note_id"], r["rating"], r["url"], r["license"]) for r in scores],
                             [(note, 5, review["url"], review["license"])])

    def test_bulk_scores_complete_provenance_for_matching_snapshots(self):
        forum = "R1yfdxLNwr"
        url = f"https://openreview.net/forum?id={forum}"
        same, revised, conflicting = "5Fhr1b6tF7", "L73fCmtXPd", "3pJ7NaVWQq"
        archived = [{"id": note, "signature": None, "url": f"{url}&noteId={note}",
                     "license": "CC-BY-4.0", "scores": {"rating": 5, "quality": 3}}
                    for note in (same, revised, conflicting)]
        existing = [{"note_id": same, "rating": 5, "quality": 3},
                    {"note_id": revised, "rating": 4, "quality": 3},
                    {"note_id": conflicting, "rating": 5, "quality": 3, "license": "CC-BY-SA-4.0"}]
        submission = {"externalId": forum, "venue": {"id": TRACK}, "status": "accepted",
                      "url": url, "reviews": archived}
        bulk = json.dumps({"submissions": [submission]}).encode()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root / "library/neurips/2026"
            folder.mkdir(parents=True)
            (folder / "papers.jsonl").write_text(json.dumps({"id": forum, "status": "Poster"}) + "\n")
            scores = root / "library/ratings/neurips-2026.jsonl"
            scores.parent.mkdir()
            scores.write_text(json.dumps({"id": forum, "reviews": existing}) + "\n")
            with patch.object(archive_sync, "download_scores", return_value=bulk):
                self.assertEqual(archive_sync.sync(root, scores_only=True), (0, 1, 0))
                contents = scores.read_text()
                self.assertEqual(archive_sync.sync(root, scores_only=True), (0, 1, 0))
                self.assertEqual(scores.read_text(), contents)
            self.assertEqual(json.loads(contents)["reviews"], [
                dict(existing[0], url=archived[0]["url"], license="CC-BY-4.0"),
                *existing[1:],
            ])

    def test_no_alias_is_needed_to_join_a_published_note(self):
        forum, note = "theForum001", "theNote0001"
        source = RELEASES["icml", 2025][0]
        result = {"status": "available", "transport": "public_archive", "paper_id": forum, "year": 2025,
                  "archive_url": source, "reviews": [{"id": note, "rating": "3",
                  "url": f"https://openreview.net/forum?id={forum}&noteId={note}"}]}
        raw = {"source": source, "forum": forum, "reviews": [{"Review ID": note, "Overall Recommendation": "3"}]}
        self.assertEqual(note_scores(2025, forum, result, raw), [{"note_id": note, "reviewer": None, "rating": 3}])
        raw["reviews"][0]["Overall Recommendation"] = "4"
        self.assertEqual(note_scores(2025, forum, result, raw), [])
        raw["forum"] = "different"
        self.assertEqual(note_scores(2025, forum, result, raw), [])

    def test_private_fields_and_other_forums_are_excluded(self):
        forum, note = "paper00001", "review0001"
        source = RELEASES["icml", 2026][0]
        result = {"status": "available", "transport": "public_archive", "paper_id": forum, "year": 2026,
                  "archive_url": source, "reviews": [{"id": note, "rating": 6,
                  "url": f"https://openreview.net/forum?id={forum}&noteId={note}"}]}
        submission = {"forum": forum, "id": note, "readers": ["everyone"], "signatures": [],
                      "invitations": ["ICML.cc/2026/Conference/Submission1/-/Official_Review"],
                      "content": {"overall_recommendation": {"value": 6}, "confidence": {"value": 4, "readers": ["chairs"]}}}
        raw = {"pages": [{"notes": [submission, dict(submission, forum="other")]}]}
        self.assertEqual(note_scores(2026, forum, result, raw), [{"note_id": note, "reviewer": None, "rating": 6}])
        submission["readers"] = ["chairs"]
        self.assertEqual(note_scores(2026, forum, result, raw), [])

    def test_supplement_is_idempotent_and_leaves_existing_scores_intact(self):
        with tempfile.TemporaryDirectory() as tmp:
            library = Path(tmp)
            (library / "ratings").mkdir()
            target = library / "ratings/icml-2025.jsonl"
            target.write_text('{"id":"x","reviews":[{"note_id":"a","rating":2},{"note_id":"b","rating":3}]}\n'
                              '{"id":"y","reviews":[{"note_id":"c","rating":5}]}\n')
            papers = [{"id": "x", "reviews": [], "ratings": [], "rating_mean": None},
                      {"id": "y", "reviews": [{"rating": 4}], "ratings": [4], "rating_mean": 4}]
            self.assertEqual(apply_archive_ratings("icml", 2025, papers, library), 1)
            self.assertEqual([p["rating_mean"] for p in papers], [2.5, 4])
            self.assertEqual(apply_archive_ratings("icml", 2025, papers, library), 0)
            target.write_text("")
            self.assertEqual(apply_archive_ratings("icml", 2025, papers, library), 1)
            self.assertIsNone(papers[0]["rating_mean"])
            self.assertNotIn("rating_archive", papers[0])

    def test_official_track_denominator_and_bookmark_aliases(self):
        rows = [{"status": "Poster"}, {"status": "Poster", "program_type": "Position Paper Track"}, {"status": "Mirror only"}]
        counts = decision_counts(rows, {"accepted": 2, "submitted": 7, "sources": ["official"],
                                        "excluded_program_types": ["Position Paper Track"]})
        self.assertEqual((counts["localAcceptedPaperCount"], counts["acceptedPaperCount"], counts["totalPaperCount"]), (1, 2, 7))
        self.assertEqual(counts["pendingDecisionCount"], 0)
        with tempfile.TemporaryDirectory() as tmp:
            library = Path(tmp)
            (library / "presentations").mkdir()
            path = library / "presentations/excluded-publication-records.jsonl"
            rows = [dict(venue="iccv", year=2025, id="old", canonical_id="new"), dict(venue="iccv", year=2025, id="notice")]
            path.write_text("\n".join(map(json.dumps, rows)) + "\n")
            self.assertEqual(paper_aliases(library), {"iccv/2025/old": "iccv/2025/new"})
