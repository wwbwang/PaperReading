from contextlib import closing
from io import BytesIO
import json
from pathlib import Path
import sqlite3
import tarfile
import tempfile
import unittest

from scripts.backup_reviews import backup, restore
from scripts.review_text import review_directory, write_review_rows


class ReviewBackupTests(unittest.TestCase):
    def test_restores_live_wal_and_legacy_cache(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            root, dest, archive = base / "source", base / "restored", base / "reviews.tar.gz"
            folder = review_directory(root, "iclr", 2027)
            db = folder / "review_text.sqlite3"
            legacy = folder / "review_text/example.json"
            legacy.parent.mkdir(parents=True)
            legacy.write_bytes(b'{"status":"empty"}\n')
            write_review_rows(root, "iclr", 2027, [("first", 1, '{"status":"available"}', "{}")])
            with closing(sqlite3.connect(db)) as live:
                live.execute("PRAGMA journal_mode=WAL")
                live.execute("INSERT INTO reviews VALUES ('second', 2, '{\"status\":\"empty\"}', '{}')")
                live.commit()
                original = backup(root, archive)
                self.assertEqual(restore(archive, dest), original)
            with closing(sqlite3.connect(dest / db.relative_to(root))) as restored:
                self.assertEqual(restored.execute("SELECT paper_id FROM reviews ORDER BY paper_id").fetchall(),
                                 [("first",), ("second",)])
            self.assertEqual((dest / legacy.relative_to(root)).read_bytes(), legacy.read_bytes())
            with self.assertRaises(FileExistsError):
                restore(archive, dest)

    def test_rejects_unsafe_paths_and_checksum_mismatches(self):
        cases = {"../escaped.json": "Unexpected review cache path",
                 "iclr2027/review_text/valid.json": "failed manifest verification"}
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            for name, message in cases.items():
                with self.subTest(name=name):
                    src, dest = base / "backup.tar.gz", base / "restored"
                    with tarfile.open(src, "w:gz") as archive:
                        for path, content in ((name, b"{}"), ("manifest.json", json.dumps({
                            "version": 1, "files": {name: "checksum"}, "sqlite_rows": {}}).encode())):
                            member = tarfile.TarInfo(path)
                            member.size = len(content)
                            archive.addfile(member, BytesIO(content))
                    with self.assertRaisesRegex(ValueError, message):
                        restore(src, dest)
                    self.assertFalse(dest.exists())
                    self.assertFalse((base / "escaped.json").exists())
