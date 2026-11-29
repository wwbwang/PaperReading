import gzip
import os
from pathlib import Path
import tempfile
import unittest

from scripts.snapshot_chunks import deduplicate_chunks, reuse_latest_chunks


class SnapshotChunkTests(unittest.TestCase):
    def test_historical_urls_and_valid_gzip_survive_repeated_deduplication(self):
        with tempfile.TemporaryDirectory() as directory:
            edition = Path(directory)
            old, middle, current = [edition / (name * 64) for name in "abc"]
            for revision, value, modified in ((old, b"one", 10), (middle, b"two", 20), (current, b"one", 30)):
                revision.mkdir()
                for name, data in (("a.json", value), ("a.json.gz", gzip.compress(value, mtime=0)),
                                   ("_search.sqlite3", b"independent")):
                    path = revision / name
                    path.write_bytes(data)
                    os.utime(path, (modified, modified))
            raw, zipped = current / "a.json", current / "a.json.gz"
            revisions = [old, middle, current]
            self.assertEqual(deduplicate_chunks(revisions)[0], 2)
            self.assertFalse(raw.samefile(old / "a.json"))
            self.assertEqual(deduplicate_chunks(revisions, apply=True)[0], 2)
            self.assertTrue(raw.samefile(old / "a.json"))
            self.assertTrue(zipped.samefile(old / "a.json.gz"))
            self.assertGreaterEqual(zipped.stat().st_mtime_ns, raw.stat().st_mtime_ns)
            self.assertEqual(gzip.decompress(zipped.read_bytes()), raw.read_bytes())
            self.assertNotEqual(raw.read_bytes(), (middle / "a.json").read_bytes())
            self.assertFalse((old / "_search.sqlite3").samefile(current / "_search.sqlite3"))
            self.assertEqual(deduplicate_chunks(revisions, apply=True), (0, 0))

    def test_new_build_only_relinks_staged_chunks(self):
        with tempfile.TemporaryDirectory() as directory:
            edition = Path(directory)
            prior, incoming = edition / ("a" * 64), edition / "staging"
            for folder in (prior, incoming):
                folder.mkdir()
                (folder / "8a.json").write_bytes(b"detail")
                (folder / "8a.json.gz").write_bytes(gzip.compress(b"detail", mtime=0))
            before = (prior / "8a.json").stat().st_ino
            reuse_latest_chunks(incoming, edition)
            self.assertEqual((prior / "8a.json").stat().st_ino, before)
            self.assertTrue((incoming / "8a.json").samefile(prior / "8a.json"))
            self.assertTrue((incoming / "8a.json.gz").samefile(prior / "8a.json.gz"))

    def test_stale_variant_remains_stale(self):
        with tempfile.TemporaryDirectory() as directory:
            old, current = [Path(directory) / name for name in ("old", "current")]
            for revision, modified in ((old, 10), (current, 30)):
                revision.mkdir()
                raw = revision / "a.json"
                raw.write_bytes(b"detail")
                os.utime(raw, (modified, modified))
                zipped = revision / "a.json.gz"
                zipped.write_bytes(gzip.compress(b"detail" if revision == old else b"stale!", mtime=0))
                os.utime(zipped, (20, 20))
            self.assertEqual(deduplicate_chunks([old, current], apply=True), (0, 0))
            self.assertLess((current / "a.json.gz").stat().st_mtime_ns, (current / "a.json").stat().st_mtime_ns)
