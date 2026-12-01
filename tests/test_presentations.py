import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts.abstract_preprints import roster_signature
from scripts.build_library import apply_presentations
from scripts.sync_library import base, sync_one


class PresentationTests(unittest.TestCase):
    def test_verified_publication_authors_enable_preprint_on_first_sync(self):
        with tempfile.TemporaryDirectory() as tmp, patch("scripts.sync_library.DATA", Path(tmp)):
            directory = Path(tmp) / "icassp/2026"
            directory.mkdir(parents=True)
            schedule = "https://example.org/schedule"
            paper = base("icassp", 2026, "p1", "Example", schedule)
            paper["authors"] = ["First Author"]
            papers_path = directory / "papers.jsonl"
            papers_path.write_text(json.dumps(paper) + "\n")
            (directory / "manifest.json").write_text(json.dumps({"status": "available", "paper_count": 1}))
            authors = [*paper["authors"], "Second Author"]
            preprints = Path(tmp) / "abstracts/author-preprints"
            preprints.mkdir(parents=True)
            entry = dict(id="p1", title="Example", author_roster_hash=roster_signature(authors),
                         preprint_abstract="An abstract from the verified author preprint.",
                         preprint_source="arXiv 作者预印本", preprint_url="https://arxiv.org/abs/2601.00001")
            (preprints / "icassp-2026.jsonl").write_text(json.dumps(entry) + "\n")
            publication = dict(schedule_url=schedule, publisher_url="https://doi.org/10.1234/example",
                               doi="10.1234/example", pdf_url="", authors=authors)
            with patch("scripts.sync_library.verified_links", return_value={"p1": publication}):
                sync_one("icassp", 2026, {})
            result = json.loads(papers_path.read_text())
            self.assertEqual(result["authors"], authors)
            self.assertEqual(result["preprint_abstract"], entry["preprint_abstract"])

    def test_official_program_can_fill_an_empty_edition_offline_and_be_replayed(self):
        with tempfile.TemporaryDirectory() as tmp, patch("scripts.sync_library.DATA", Path(tmp)):
            directory = Path(tmp) / "wacv/2027"
            directory.mkdir(parents=True)
            manifest = directory / "manifest.json"
            manifest.write_text(json.dumps({"status": "unavailable", "paper_count": 0}))
            program = Path(tmp) / "presentations"
            program.mkdir()
            paper = base("wacv", 2027, "p1", "Example", "https://example.org/paper")
            paper["status"] = "Accepted"
            (program / "wacv-2027-papers.jsonl").write_text(json.dumps(paper) + "\n")
            sync_one("wacv", 2027, {})
            first = manifest.read_bytes()
            sync_one("wacv", 2027, {})
            self.assertEqual(manifest.read_bytes(), first)
            self.assertEqual(json.loads(first)["status"], "available")
            self.assertEqual(json.loads(first)["paper_count"], 1)
            self.assertEqual(json.loads((directory / "papers.jsonl").read_text()), paper)

    def test_complete_program_corrects_conflicting_primary_status(self):
        rows = [{"id": "a", "title": "A case", "status": "Spotlight"},
                {"id": "b", "title": "Another", "status": "Spotlight"},
                {"id": "c", "title": "A case", "status": "Spotlight"},
                {"id": "d", "title": "Scheduled poster", "status": "Poster"},
                {"id": "e", "title": "Poster in the mirror", "status": "Poster"}]
        data = {"iclr": {}, "queries": {"papers": {"rows": rows}}}
        apply_presentations(data, {"groups": {"Spotlight": ["Another"], "Oral": []},
                                   "groupIds": {"Oral": ["a"], "Poster": ["d"]},
                                   "authoritative": ["Spotlight", "Oral", "Poster"]})
        self.assertEqual([row["status"] for row in rows], ["Oral", "Spotlight", "Accepted", "Poster", "Accepted"])

    def test_wacv_proceedings_keep_verified_program_ids_and_presentation_labels(self):
        venue, year = "wacv", 2027
        schedule = "https://wacv.thecvf.com/virtual/2027/poster/2442"
        formal = "https://openaccess.thecvf.com/content/WACV2027/html/Example.html"
        previous = base(venue, year, "saved-id", "An example: paper", schedule)
        previous.update(authors=["First Author", "Second Author"], status="Poster", program_url=schedule,
                        source="WACV 2027 官方录用名单")
        conflicting = dict(previous, id="other-saved-id", title="Some other title")
        paper = base(venue, year, "cvf-id", "An example paper", formal)
        paper.update(authors=previous["authors"], pdf_url=formal.replace(".html", ".pdf"), source="CVF 官方公开论文集",
                     abstract="The full abstract from the official proceedings.")
        different = dict(paper, id="other-cvf-id", title="Some other title", authors=["Different Author"])
        with tempfile.TemporaryDirectory() as folder, patch("scripts.sync_library.DATA", Path(folder)), \
                patch("scripts.sync_library.mirror", return_value=[]), \
                patch("scripts.sync_library.cvf", side_effect=lambda *_: [paper.copy(), different.copy()]), \
                patch("scripts.sync_library.verified_links", return_value={}):
            supplement = Path(folder) / "presentations/wacv-2027-papers.jsonl"
            supplement.parent.mkdir()
            supplement.write_text("".join(json.dumps(row) + "\n" for row in (previous, conflicting)))
            path = Path(folder) / "wacv/2027/papers.jsonl"
            sync_one(venue, year, {}, refresh=True)
            first = path.read_bytes()
            sync_one(venue, year, {}, refresh=True)
            self.assertEqual(path.read_bytes(), first)
        rows = {row["id"]: row for row in map(json.loads, first.splitlines())}
        self.assertEqual(set(rows), {"saved-id", "other-cvf-id"})
        self.assertEqual(rows["saved-id"], {**paper, "id": "saved-id", "status": "Poster", "program_url": schedule,
                                           "previous_paper_url": schedule, "title_aliases": [previous["title"]]})
