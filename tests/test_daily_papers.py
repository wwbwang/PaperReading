import hashlib
import json
import tempfile
import unittest
from datetime import date
from pathlib import Path

from scripts.daily_papers import daily_papers


class DailyPapersTests(unittest.TestCase):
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
        self.assertEqual(result["through"], "2026-11-29")
        self.assertEqual([(entry["date"], [(p["key"], p["date_type"]) for p in entry["papers"]])
                          for entry in result["days"]], [
            ("2026-11-25", [("pr/2027/deposit", "created")]),
            ("2026-11-23", [("pr/2027/online", "published-online")]),
            ("2026-11-21", [("pr/2027/published", "published")]),
        ])
