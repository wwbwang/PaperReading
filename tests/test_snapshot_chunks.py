import gzip
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest

from scripts.snapshot_abstracts import archived_abstracts
from scripts.snapshot_chunks import deduplicate_chunks, reuse_latest_chunks
from scripts.snapshot_indexes import compact_edition


class SnapshotChunkTests(unittest.TestCase):
    def test_compaction_preserves_deployed_and_previous_chunks_and_verifies_the_archive(self):
        with tempfile.TemporaryDirectory() as directory:
            dist = Path(directory)
            edition = dist / "data" / "iclr" / "2027"
            deployed = dist / "iclr" / "2027"
            deployed.mkdir(parents=True)
            current, previous, historical = (edition / (name * 64) for name in "abc")
            stamp = {"requiredFiles": [str((current / "_search.sqlite3").relative_to(dist))]}
            (deployed / "authored-build.json").write_text(json.dumps(stamp))
            (deployed / "snapshot.previous.json").write_text(json.dumps({"iclr": {"revision": previous.name}}))
            paper_id = "prior-paper"
            chunk = hashlib.sha256(paper_id.encode()).hexdigest()[:2] + ".json"
            payload = json.dumps({paper_id: {"abstract": "Original abstract"}})
            for revision in (current, previous, historical):
                revision.mkdir(parents=True)
                (revision / chunk).write_text(payload)
                (revision / (chunk + ".gz")).write_bytes(gzip.compress(payload.encode()))
            mismatched = historical / ("00.json" if chunk != "00.json" else "01.json")
            mismatched.write_text("{}")
            mismatched.with_suffix(".json.gz").write_bytes(gzip.compress(b'{"different":true}'))

            self.assertEqual(compact_edition(dist, edition)[1], 1)
            self.assertTrue((historical / chunk).is_file())
            self.assertEqual(compact_edition(dist, edition, apply=True)[1], 1)
            self.assertFalse((historical / chunk).exists())
            self.assertTrue((current / chunk).is_file())
            self.assertTrue((previous / chunk).is_file())
            self.assertTrue(mismatched.is_file())
            self.assertEqual(archived_abstracts(historical, [paper_id]), {paper_id: "Original abstract"})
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
