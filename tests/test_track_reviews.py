import hashlib
import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from scripts.import_track_reviews import import_keywords, import_track, released_submission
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
            (folder / "papers.jsonl").write_text('{"id":"40123","status":"Oral","program_type":"Position Paper Track"}\n')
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

    def test_track_archive_without_a_conference_release_and_with_conflicting_local_track(self):
        archive = replace(ARCHIVES["neuripspos2025"], year=2026, filename="test-track-release")
        group = "NeurIPS.cc/2026/Position_Paper_Track"
        paper = self.submission(group)
        forum = paper["id"]
        note = {"id": "review1234", "forum": forum, "invitations": [group + "/Submission7/-/Official_Review"],
                "readers": ["everyone"], "content": {"rating": {"value": 4}, "summary": {"value": "Public review."}}}
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            library = root / "library"
            folder = library / "neurips/2026"
            folder.mkdir(parents=True)
            local = folder / "papers.jsonl"
            source = root / "release.jsonl"
            source.write_text(json.dumps({"note": paper, "replies": [note]}) + "\n")
            archive = replace(archive, sha256=hashlib.sha256(source.read_bytes()).hexdigest())
            indexed = {"id": forum, "status": "Poster", "program_type": "Evaluations and Datasets Track"}
            local.write_text(json.dumps(indexed) + "\n")
            with self.assertRaisesRegex(ValueError, "Conflicting submission track"):
                import_track(archive, source, root)
            self.assertIsNone(cached_review(2026, forum, root, "neurips")[0])
            indexed["program_type"] = "Position Paper Track"
            local.write_text(json.dumps(indexed) + "\n")
            self.assertEqual(import_track(archive, source, root)["scored_notes"], 1)

    def test_keyword_import_preserves_local_records_and_checks_changed_titles(self):
        archive = ARCHIVES["icmlpos2025"]
        group = "ICML.cc/2025/Position_Paper_Track"
        program = "https://icml.cc/virtual/2025/poster/10"
        ids = [f"forum{i:05d}" for i in range(7)]
        notes, papers = [], []
        for index, forum in enumerate(ids):
            note = dict(self.submission(group), id=forum, forum=forum)
            note["content"]["keywords"] = {"value": ["Source term", "second term"]}
            notes.append({"note": note})
            papers.append(dict(id=forum, title="Example paper", status="Poster", keywords="", program_type="Position Paper Track"))
        papers[0].update(title="Published title", program_url=program)
        papers[1].update(title="Unconfirmed title", program_url=program)
        papers[2]["keywords"] = "existing publisher term"
        notes[3]["note"]["content"]["keywords"]["readers"] = [group]
        papers[4].pop("program_type")
        papers[5]["id"] = "40123"
        notes[6]["note"]["readers"] = [group]
        overlay = dict(id="old-id", title="Existing overlay", keywords=["preserve me"], source_url="https://example.com/")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            library = root / "library"
            edition = library / "icml/2025"
            raw = edition / "raw"
            raw.mkdir(parents=True)
            local = edition / "papers.jsonl"
            local.write_text("".join(json.dumps(paper) + "\n" for paper in papers))
            (library / "paper-links").mkdir()
            (library / "paper-links/icml-2025.json").write_text(json.dumps({"40123": {"forum_id": ids[5]}}))
            (library / "keywords").mkdir()
            target = library / "keywords/icml-2025.jsonl"
            target.write_text(json.dumps(overlay) + "\n")
            source = root / "release.jsonl"
            source.write_text("".join(json.dumps(line) + "\n" for line in notes))
            good = replace(archive, sha256=hashlib.sha256(source.read_bytes()).hexdigest())
            with self.assertRaises(ValueError):
                import_keywords(archive, source, root)
            self.assertEqual(import_keywords(good, source, root)["imported"], 1)

            url = "https://icml.cc/static/virtual/data/icml-2025-orals-posters.json"
            cache = raw / hashlib.sha256(url.encode()).hexdigest()
            event = dict(visible=True, virtualsite_url="/virtual/2025/poster/10", name="Example paper",
                         paper_url=f"https://openreview.net/forum?id={ids[0]}", sourceurl=f"https://openreview.net/group?id={group}")
            cache.write_text(json.dumps({"results": [event]}))
            cache.with_suffix(".json").write_text(json.dumps({"url": url, "sha256": hashlib.sha256(cache.read_bytes()).hexdigest()}))
            report = import_keywords(good, source, root)
            self.assertEqual(report["imported"], 1)
            self.assertEqual(report["verified_title_changes"], 1)
            self.assertEqual(report["unverified_forums"], [ids[1], ids[4]])
            result = {row["id"]: row for row in map(json.loads, target.read_text().splitlines())}
            self.assertEqual(set(result), {ids[0], "40123", "old-id"})
            self.assertEqual(result[ids[0]]["title"], "Published title")
            self.assertEqual(result[ids[0]]["archive_title"], "Example paper")
            self.assertEqual(result["40123"]["keywords"], ["Source term", "second term"])
            self.assertEqual(result["old-id"], overlay)
            self.assertEqual(import_keywords(good, source, root)["imported"], 0)
            self.assertEqual([json.loads(line) for line in local.read_text().splitlines()], papers)
