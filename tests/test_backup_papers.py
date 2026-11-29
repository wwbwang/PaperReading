from hashlib import sha256
import json
from pathlib import Path
import tempfile
import unittest

from scripts.backup_papers import backup, restore


class PaperSnapshotBackupTests(unittest.TestCase):
    def test_round_trip_recovers_the_version_selected_by_the_manifest(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            edition = root / "library/pr/2027"
            raw = edition / "raw"
            (raw / "versions").mkdir(parents=True)
            url = "https://api.crossref.org/journals/0031-3203/works"
            url_key = sha256(url.encode()).hexdigest()
            previous = b'{"message":{"items":[]}}'
            previous_key = sha256(previous).hexdigest()
            (raw / url_key).write_bytes(b'{"message":"refreshed"}')
            (raw / "versions" / previous_key).write_bytes(previous)
            content = b'{"id":"paper","title":"Example"}\n'
            (edition / "papers.jsonl").write_bytes(content)
            manifest = json.dumps({"status": "available", "sha256": sha256(content).hexdigest(),
                                   "sources": [{"url": url, "sha256": previous_key}]}).encode()
            (edition / "manifest.json").write_bytes(manifest)
            (root / "library/catalog.json").write_text(json.dumps({"datasets": [{
                "venue": "pr", "year": 2027, "manifest_sha256": sha256(manifest).hexdigest()}]}))
            archive, destination = root / "papers.tar.gz", root / "restore"
            self.assertEqual(backup(root, archive), 4)
            self.assertEqual(restore(archive, destination), 4)
            self.assertEqual((destination / "library/pr/2027/papers.jsonl").read_bytes(), content)
            self.assertEqual((destination / "library/pr/2027/raw" / url_key).read_bytes(), previous)
            with self.assertRaises(FileExistsError):
                restore(archive, destination)
            (edition / "papers.jsonl").write_bytes(b"truncated")
            with self.assertRaisesRegex(ValueError, "checksum mismatch"):
                backup(root, archive)
            self.assertEqual(restore(archive, root / "second-restore"), 4)
