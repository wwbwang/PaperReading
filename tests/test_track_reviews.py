import hashlib
import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from scripts.import_track_reviews import import_track, released_submission
from scripts.review_text import cached_review
from scripts.track_sources import ARCHIVES


class TrackReviewTests(unittest.TestCase):
    def submission(self, group, status=""):
        forum = "paper12345"
        return {"id": forum, "forum": forum, "invitations": [group + "/-/Submission"], "readers": ["everyone"],
                "content": {"title": {"value": "Example paper"}, "venueid": {"value": group + status},
                            "authors": {"value": ["Anonymous"]}, "abstract": {"value": "Hidden", "nonreaders": ["group"]}}}

    def test_public_submission_decision_and_fields(self):
        archive = ARCHIVES["icmlpos2025"]
        group = "ICML.cc/2025/Position_Paper_Track"
        note = self.submission(group, "/Rejected_Submission")
        paper = released_submission(note, archive)
        self.assertEqual((paper["status"], paper["authors"], paper["abstract"]), ("Reject", [], ""))
        for altered in [dict(note, nonreaders=["restricted"]), dict(note, ddate=1),
                        self.submission(group, "/Submission"), self.submission("ICML.cc/2025/Conference")]:
            self.assertIsNone(released_submission(altered, archive))

    def test_archive_matches_forum_alias_and_filters_mixed_private_fields(self):
        archive = ARCHIVES["neuripspos2025"]
        group = "NeurIPS.cc/2025/Position_Paper_Track"
        paper = self.submission(group)
        forum = paper["id"]
        note = {"id": "review1234", "forum": forum, "invitations": [group + "/Submission7/-/Official_Review"],
                "readers": ["everyone"], "content": {"rating": {"value": "10"}, "summary": {"value": "Public review."},
                "strengths": {"value": "Restricted text", "nonreaders": ["restricted"]}}}
        replies = [note, dict(note, id="omitted001", nonreaders=["restricted"]),
                   dict(note, id="omitted002", invitations=["NeurIPS.cc/2025/Conference/Submission7/-/Official_Review"])]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            library = root / "library"
            folder = library / "neurips/2025"
            folder.mkdir(parents=True)
            (folder / "papers.jsonl").write_text('{"id":"40123","status":"Oral"}\n')
            (library / "paper-links").mkdir()
            (library / "paper-links/neurips-2025.json").write_text(json.dumps({"40123": {"forum_id": forum}}))
            source = root / "release.jsonl"
            source.write_text(json.dumps({"note": paper, "replies": replies}) + "\n")
            good = replace(archive, sha256=hashlib.sha256(source.read_bytes()).hexdigest())
            with self.assertRaises(ValueError):
                import_track(archive, source, root)
            report = import_track(good, source, root)
            self.assertEqual(report, import_track(good, source, root))
            record = json.loads((library / "ratings/tracks/neuripspos2025.jsonl").read_text())
            self.assertEqual((record["id"], record["reviews"][0]["rating"]), ("40123", 10))
            result, _ = cached_review(2025, forum, root, "neurips")
            self.assertEqual([(r["id"], [s["text"] for s in r["sections"]]) for r in result["reviews"]],
                             [("review1234", ["Public review."])])
            self.assertEqual(report["scored_notes"], 1)
