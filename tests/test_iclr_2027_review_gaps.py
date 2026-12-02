import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from scripts.import_iclr_2027_review_gaps import TRACK, archive_notes, sync
from scripts.review_text import cached_review, write_review_rows

FORUM = "paper12345"
URL = f"https://openreview.net/forum?id={FORUM}"


def response(*reviews, track=TRACK):
    return json.dumps({"submissions": [{
        "externalId": FORUM, "url": URL, "venue": {"id": track},
        "fetchedAt": "2026-11-30T00:00:00Z", "notes": reviews,
    }]}).encode()


def review(note_id, alias, **changes):
    return {"externalId": note_id, "signature": f"Reviewer {alias}", "kind": "review",
            "invitation": "Official_Review", "license": "CC-BY-4.0", "url": f"{URL}&noteId={note_id}",
            "content": {"rating": 4, "paper_summary": "Published review text."}, **changes}


class ICLR2027ReviewGapTests(unittest.TestCase):
    def test_checks_forum_track_license_and_unique_note(self):
        valid = review("newnote123", "ABCD")
        private = review("revnote124", "WXYZ", license=None)
        comment = review("revnote125", "EFGH", invitation="Public_Comment")
        wrong_url = review("revnote126", "IJKL", url="https://openreview.net/forum?id=wrong")
        duplicate_alias = review("revnote127", "ABCD")
        aliases = {"ABCD", "EFGH", "IJKL", "WXYZ"}
        notes = archive_notes(FORUM, response(valid, private, comment, wrong_url), aliases, set())
        self.assertEqual([n["id"] for n in notes], ["newnote123"])
        self.assertEqual(notes[0]["archive_retrieved_at"], "2026-11-30T00:00:00+00:00")
        self.assertEqual(archive_notes(FORUM, response(valid, duplicate_alias), aliases, set()), [])
        self.assertEqual(archive_notes(FORUM, response(valid, track="wrong"), aliases, set()), [])
        self.assertEqual(archive_notes(FORUM, response(valid), aliases, {"newnote123"}), [])

    def test_import_is_additive_and_can_run_twice(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            edition = root / "iclr2027"
            edition.mkdir()
            captures = root / "captures"
            captures.mkdir()
            manifest = {"provenance": {"source": "papercopilot", "commit": "mirror-version"}}
            (edition / "manifest.json").write_text(json.dumps(manifest))
            (edition / "papers.jsonl").write_text(json.dumps({
                "id": FORUM, "reviews": [{"reviewer": alias} for alias in ("OLD", "ABCD", "DUP", "DUP")],
            }) + "\n")
            original = {"id": "oldnote123", "reviewer": "OLD", "sections": [{"text": "Earlier public text."}]}
            cached = {"status": "available", "retrieved_at": "2026-11-15T00:00:00+00:00", "reviews": [original]}
            raw = {"pages": [{"notes": [{"id": original["id"]}]}]}
            write_review_rows(root, "iclr", 2027, [(FORUM, 1794700800, json.dumps(cached), json.dumps(raw))])
            (captures / f"{FORUM}.json").write_bytes(response(
                review("newnote123", "ABCD"), review("dupnote123", "DUP"),
            ))
            report = sync(root, captures)
            self.assertEqual(report["pending_forums_before"], 1)
            self.assertEqual(report["supplements"][0]["note_ids"], ["newnote123"])
            result, _ = cached_review(2027, FORUM, root)
            self.assertEqual(result["reviews"][0], original)
            self.assertEqual([n["id"] for n in result["reviews"]], ["oldnote123", "newnote123"])
            self.assertEqual(result["retrieved_at"], cached["retrieved_at"])
            database = sqlite3.connect(edition / "review_text.sqlite3")
            try:
                saved = json.loads(database.execute("SELECT raw FROM reviews").fetchone()[0])
                self.assertEqual(saved["pages"], raw["pages"])
                self.assertEqual(saved["review_text_supplements"], report["supplements"])
            finally:
                database.close()
            self.assertEqual(sync(root, captures)["pending_forums_before"], 0)


if __name__ == "__main__":
    unittest.main()
