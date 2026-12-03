from hashlib import sha256
import json
from pathlib import Path
import tempfile
import unittest

from scripts.backup_papers import backup, restore
from scripts.sync_library import publication_supplement_sources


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
            print_url = url + "?filter=from-print-pub-date:2027-01-01"
            print_key = sha256(print_url.encode()).hexdigest()
            issue = b'{"message":{"items":[{"volume":"183"}]}}'
            issue_digest = sha256(issue).hexdigest()
            (raw / print_key).write_bytes(issue)
            row = {"id": "paper", "title": "Example", "publication_source_url": print_url,
                   "publication_source_sha256": issue_digest}
            content = (json.dumps(row) + "\n").encode()
            (edition / "papers.jsonl").write_bytes(content)
            issue_sources = publication_supplement_sources([row, {**row, "publication_source_sha256": "0" * 64}], raw)
            self.assertEqual(issue_sources, [{"url": print_url, "sha256": issue_digest, "bytes": len(issue)}])
            manifest = json.dumps({"status": "available", "sha256": sha256(content).hexdigest(),
                                   "sources": [{"url": url, "sha256": previous_key}, *issue_sources]}).encode()
            (edition / "manifest.json").write_bytes(manifest)
            (root / "library/catalog.json").write_text(json.dumps({"datasets": [{
                "venue": "pr", "year": 2027, "manifest_sha256": sha256(manifest).hexdigest()}]}))
            archive, destination = root / "papers.tar.gz", root / "restore"
            self.assertEqual(backup(root, archive), 5)
            self.assertEqual(restore(archive, destination), 5)
            self.assertEqual((destination / "library/pr/2027/papers.jsonl").read_bytes(), content)
            self.assertEqual((destination / "library/pr/2027/raw" / url_key).read_bytes(), previous)
            self.assertEqual((destination / "library/pr/2027/raw" / print_key).read_bytes(), issue)
            with self.assertRaises(FileExistsError):
                restore(archive, destination)
            (edition / "papers.jsonl").write_bytes(b"truncated")
            with self.assertRaisesRegex(ValueError, "checksum mismatch"):
                backup(root, archive)
            self.assertEqual(restore(archive, root / "second-restore"), 5)
