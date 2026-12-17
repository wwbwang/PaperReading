import gzip
import hashlib
import json
import tempfile
import unittest
from datetime import date
from pathlib import Path

from scripts.daily_papers import daily_papers, refresh_daily_feed


class DailyPapersTests(unittest.TestCase):
    def test_refresh_updates_standalone_feed_and_preserves_previous_on_bad_input(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            library, dist = root / "library", root / "dist"
            source = library / "pr/2027"
            deployed = dist / "pr/2027"
            source.mkdir(parents=True)
            deployed.mkdir(parents=True)
            paper_file = source / "papers.jsonl"
            paper_file.write_text('{"id":"one","publication_date":[2026,11,30]}\n')
            build = deployed / "data-app-build.json"
            build.write_text('{"snapshot":{"path":"snapshot.json"}}')
            snapshot = deployed / "snapshot.json"
            snapshot.write_text(json.dumps({"iclr": {"label": "Pattern Recognition"}, "queries": {
                "papers": {"rows": [{"id": "one", "title": "First", "status": "Published"},
                                    {"id": "also", "title": "Second", "status": "Published"}]}}}))
            target = dist / "daily-papers/feed.json"
            day = date(2026, 11, 29)
            signature = refresh_daily_feed(library, dist, day)
            self.assertEqual(json.loads(target.read_bytes())["days"], [])
            before = target.stat().st_ino
            self.assertEqual(refresh_daily_feed(library, dist, day, signature), signature)
            self.assertEqual(target.stat().st_ino, before)

            day = date(2026, 11, 30)
            signature = refresh_daily_feed(library, dist, day, signature)
            self.assertEqual(json.loads(target.read_bytes())["days"][0]["papers"][0]["key"], "pr/2027/one")
            paper_file.write_text(paper_file.read_text() + '{"id":"also","publication_date":[2026,11,29]}\n')
            signature = refresh_daily_feed(library, dist, day, signature)
            saved = target.read_bytes()
            self.assertEqual(len(json.loads(saved)["days"]), 2)
            self.assertEqual(gzip.decompress(target.with_suffix(".json.gz").read_bytes()), saved)
            build.write_text("broken")
            with self.assertRaises(ValueError):
                refresh_daily_feed(library, dist, day, signature)
            self.assertEqual(target.read_bytes(), saved)

    def test_exact_dates_use_deployed_papers_and_label_crossref_deposits(self):
        today = date(2026, 11, 29)
        papers = [
            {"id": "online", "publication_date": [2027, 1]},
            {"id": "published", "publication_date": [2026, 11, 21]},
            {"id": "deposit", "publication_date": [2027, 2]},
            {"id": "month", "publication_date": [2026, 11]},
            {"id": "notice", "publication_date": [2026, 11, 28]},
            {"id": "undeployed", "publication_date": [2026, 11, 28]},
            {"id": "future", "publication_date": [2026, 11, 30]},
            {"id": "invalid", "publication_date": [2026, 11, 31]},
        ]
        rows = [{"id": p["id"], "title": p["id"], "status": "Published"}
                for p in papers if p["id"] != "undeployed"]
        next(r for r in rows if r["id"] == "notice")["status"] = "Correction Notice"
        for paper in papers:
            paper["doi"] = "10.1234/" + paper["id"]
        meta = {"venue": "pr", "year": 2027, "label": "Pattern Recognition"}
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            folder = root / "pr/2027"
            (folder / "raw").mkdir(parents=True)
            (folder / "papers.jsonl").write_text("".join(json.dumps(p) + "\n" for p in papers))
            url = "https://api.crossref.org/journals/0031-3203/works"
            work = {"message": {"items": [
                {"DOI": "10.1234/online", "published-online": {"date-parts": [[2026, 11, 23]]},
                 "created": {"date-parts": [[2026, 11, 24]]}},
                {"DOI": "10.1234/published", "created": {"date-parts": [[2026, 11, 27]]}},
                {"DOI": "10.1234/deposit", "created": {"date-parts": [[2026, 11, 25]]}},
            ]}}
            raw = json.dumps(work).encode()
            (folder / "raw" / hashlib.sha256(url.encode()).hexdigest()).write_bytes(raw)
            (folder / "manifest.json").write_text(json.dumps({"sources": [
                {"url": url, "sha256": hashlib.sha256(raw).hexdigest()},
            ]}))
            result = daily_papers(root, [(meta, rows)], today)
            versions = folder / "raw/versions"
            versions.mkdir()
            (versions / hashlib.sha256(raw).hexdigest()).write_bytes(raw)
            current = b'{"message":{"items":[]}}'
            (folder / "raw" / hashlib.sha256(url.encode()).hexdigest()).write_bytes(current)
            self.assertEqual(daily_papers(root, [(meta, rows)], today), result)
            (folder / "manifest.json").write_text(json.dumps({
                "sources": [{"url": url, "sha256": hashlib.sha256(current).hexdigest()}],
                "retained_publication_sources": [{"url": url, "sha256": hashlib.sha256(raw).hexdigest()}],
            }))
            self.assertEqual(daily_papers(root, [(meta, rows)], today), result)
        self.assertEqual(result["through"], "2026-11-29")
        self.assertEqual([(entry["date"], [(p["key"], p["date_type"]) for p in entry["papers"]])
                          for entry in result["days"]], [
            ("2026-11-25", [("pr/2027/deposit", "created")]),
            ("2026-11-23", [("pr/2027/online", "published-online")]),
            ("2026-11-21", [("pr/2027/published", "published")]),
        ])

    def test_new_additions_ignore_baseline_and_reassigned_keys(self):
        with tempfile.TemporaryDirectory() as temp:
            root, seen = Path(temp), {}
            meta = {"venue": "cvpr", "year": 2026}
            rows = [{"id": "old", "title": "Original", "status": "Active"}]
            day = date(2026, 12, 1)
            self.assertEqual(daily_papers(root, [(meta, rows)], day, seen, baseline=True)["added"], [])
            rows[0]["id"] = "new"
            rows.append({"id": "second", "title": "Next", "status": "Active"})
            feed = daily_papers(root, [(meta, rows)], day, seen, aliases={"cvpr/2026/old": "cvpr/2026/new"})
            self.assertEqual([p["key"] for p in feed["added"][0]["papers"]], ["cvpr/2026/second"])
            self.assertEqual(daily_papers(root, [(meta, rows)], date(2026, 12, 2), seen)["added"], feed["added"])
