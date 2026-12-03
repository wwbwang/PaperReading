import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from scripts.abstract_preprints import roster_signature
from scripts.build_library import apply_presentations
from scripts.sync_aaai_posters import match_posters, schedule_rows
from scripts.sync_icassp_2025_posters import presentation_media
from scripts.sync_icassp_2026_presentations import PAPER_PAGE, match_presentation_links
from scripts.sync_iclr_2026_posters import MAIN_TRACK, match_official_schedule
from scripts.sync_library import base, sync_one


class PresentationTests(unittest.TestCase):
    def test_icassp_2025_media_requires_one_official_file_for_the_display_type(self):
        prefix = "https://confcats-event-sessions.s3.amazonaws.com/icassp25/"
        poster = {"name": "Posters 12 (PDF)", "type": "DOCUMENT",
                  "url": prefix + "posters/12_1.pdf?VersionId=abc"}
        slides = {"name": "Slides", "type": "DOCUMENT", "url": prefix + "slides/12.pdf"}
        unrelated = dict(poster, url="https://example.org/icassp25/posters/12_1.pdf")
        links = [poster, slides, unrelated]
        self.assertEqual(presentation_media("Poster", {"links": links}), poster["url"])
        self.assertEqual(presentation_media("Oral", {"links": links}), slides["url"])
        self.assertIsNone(presentation_media("Poster", {"links": [slides, unrelated]}))
        self.assertIsNone(presentation_media("Poster", {"links": [poster, dict(poster, url=poster["url"] + "2")]}))

    def test_icassp_schedule_links_use_the_canonical_poster_slot(self):
        poster = {"id": "poster", "title": "Published title", "status": "Published",
                  "doi": "10.1109/icassp55912.2026.10000000"}
        journal = {"id": "journal", "title": "Journal title", "status": "Journal Presentation",
                   "program_url": PAPER_PAGE + "30&bare=1"}
        memberships = {"Poster": {"poster"}, "Oral": {"journal"}, "Journal Presentation": {"journal"}}

        def listing(paper, label, number, **fields):
            return {"matched_paper_id": paper["id"], "session_type": label, "title": paper["title"],
                    "number": number, "source_url": PAPER_PAGE + number + "&bare=1", **fields}

        canonical = listing(poster, "Poster", "20")
        duplicate = listing(poster, "Poster", "21", canonical_doi=poster["doi"], doi="10.1109/other.1")
        oral = listing(journal, "Oral", "30")
        evidence = match_presentation_links([poster, journal], [duplicate, oral, canonical], memberships)
        self.assertEqual(evidence, {"Poster": {"poster": PAPER_PAGE + "20"},
                                   "Oral": {"journal": PAPER_PAGE + "30"},
                                   "Journal Presentation": {"journal": PAPER_PAGE + "30"}})
        with self.assertRaisesRegex(ValueError, "Unexpected ICASSP presentation"):
            match_presentation_links([poster, journal], [dict(canonical, source_url=PAPER_PAGE + "21"), oral],
                                     memberships)
        with self.assertRaisesRegex(ValueError, "Incomplete ICASSP 2026 Poster"):
            match_presentation_links([poster, journal], [duplicate, oral], memberships)

    def test_iclr_official_schedule_joins_oral_via_poster_even_without_a_board(self):
        papers = {"abcdefghij": {"status": "Oral"}, "lmnopqrst": {"status": "Poster"}}

        def event(number, kind, forum, **fields):
            return {"id": number, "event_type": kind, "sourceurl": MAIN_TRACK, "visible": True,
                    "virtualsite_url": f"/virtual/2026/{kind.lower()}/{number}",
                    "paper_url": f"https://openreview.net/forum?id={forum}", **fields}

        rows = [
            event(1, "Poster", "abcdefghij"),
            event(2, "Oral", "2026-Oral-22526", related_events_ids=[1], starttime="12:00", endtime="12:10"),
            event(3, "Poster", "lmnopqrst", poster_position="P3-#903", starttime="12:00", endtime="14:00"),
            event(4, "Poster", "withdrawn1", poster_position="P3-#904", starttime="12:00", endtime="14:00"),
        ]
        evidence, pages = match_official_schedule({"count": 4, "results": rows}, papers)
        self.assertEqual(evidence, {
            "Oral": {"abcdefghij": "https://iclr.cc/virtual/2026/oral/2"},
            "Poster": {"lmnopqrst": "https://iclr.cc/virtual/2026/poster/3"},
        })
        self.assertEqual(pages, {"abcdefghij": "https://iclr.cc/virtual/2026/poster/1",
                                 "lmnopqrst": "https://iclr.cc/virtual/2026/poster/3"})

    def test_aaai_poster_pdf_continuation_page_keeps_first_row(self):
        page_one = MagicMock()
        table_one = MagicMock()
        page_one.find_tables.return_value.tables = [table_one]
        table_one.extract.return_value = [
            ["Date", "Board", "Paper Title", "Authors"],
            ["Jan 22", "1", "First paper", "Alice A; Bob B"],
        ]
        page_two = MagicMock()
        table_two = MagicMock()
        page_two.find_tables.return_value.tables = [table_two]
        table_two.extract.return_value = [["Jan 23", "2", "Continued paper", "Carol C"]]
        document = MagicMock()
        document.__enter__.return_value = [page_one, page_two]
        with patch.dict("sys.modules", {"pymupdf": SimpleNamespace(open=MagicMock(return_value=document))}):
            rows = [(page, title, [name.strip() for name in authors])
                    for page, title, authors in schedule_rows(b"PDF")]
        self.assertEqual(rows, [(1, "First paper", ["Alice A", "Bob B"]), (2, "Continued paper", ["Carol C"])])

    def test_aaai_borderless_pdf_keeps_wrapped_title_and_authors_with_their_board(self):
        rendered_words = [
            (39, 38, "Date"), (83, 38, "Board"), (128, 38, "Paper"), (154, 38, "Title"), (350, 38, "Authors"),
            (83, 55, "660"), (128, 54, "First"), (153, 54, "paper:"), (128, 64, "continued"),
            (350, 55, "Alice"), (375, 55, "A;"), (350, 64, "Bo"), (364, 64, "B"),
            (83, 80, "661"), (128, 79, "Second"), (159, 79, "paper"), (350, 80, "Carol"), (380, 80, "C"),
        ]
        page = MagicMock()
        page.find_tables.return_value.tables = []
        page.get_text.return_value = [(x, y, x + 8, y + 9, word) for x, y, word in reversed(rendered_words)]
        document = MagicMock()
        document.__enter__.return_value = [page]
        with patch.dict("sys.modules", {"pymupdf": SimpleNamespace(open=MagicMock(return_value=document))}):
            rows = [(n, title, list(map(str.strip, authors))) for n, title, authors in schedule_rows(b"PDF")]
        self.assertEqual(rows, [(1, "First paper: continued", ["Alice A", "Bo B"]),
                                (1, "Second paper", ["Carol C"])])

    def test_aaai_poster_matches_title_and_published_authors(self):
        papers = [
            {"id": "verified", "title": "New Title", "title_aliases": ["Schedule Title"],
             "authors": ["José Díaz", "Yan Li"]},
            {"id": "other", "title": "Schedule Title", "authors": ["José Díaz", "Lee Wang"]},
            {"id": "missing", "title": "No promotion", "authors": ["Yan Li"]},
        ]
        rows = [(4, "Schedule\nTitle", ["Jose Diaz", "YanLi"]), (5, "Schedule Title", ["Jose Diaz", "YanLi"])]
        self.assertEqual(match_posters(papers, rows), {"verified": 4})
        self.assertFalse(match_posters(papers, [(4, "Schedule Title", ["Jose Diaz"]), (4, "Novel title", ["Yan Li"])]))
        self.assertFalse(match_posters(papers, [(4, "Schedule Title", ["Jose Diaz", "YanLi", "Lee Wang"])]))

    def test_aaai_poster_repairs_pdf_text_and_checks_revised_titles(self):
        papers = [
            {"id": "encoding", "title": "Bird’s Eye View", "authors": ["Jia Li", "Ana M. Ruiz"]},
            {"id": "revision", "title": "Scene Reconstruction with Multi-View Features",
             "authors": ["Robin Kent", "Ren Lei"]},
        ]
        self.assertEqual(match_posters(papers, [(5, "Bird‚Äôs Eye View", ["Li Jia", "Ana Ruiz"])]), {"encoding": 5})
        revised = [(15, "Scene Reconstruction with Multi-View Features: A Benchmark", ["Robin Kent", "Ren Lei"])]
        self.assertEqual(match_posters(papers, revised), {"revision": 15})
        self.assertFalse(match_posters(papers, [(15, revised[0][1], ["Robin Kent"])]))
        other_paper = {"id": "other", "title": "Object Matching", "authors": papers[1]["authors"]}
        self.assertFalse(match_posters([*papers, other_paper], revised))

    def test_aaai_confirmed_poster_requires_the_original_schedule_row_and_unique_doi(self):
        papers = [{"id": "p1", "doi": "10.1609/aaai.123", "title": "Final title", "authors": ["Ana Ruiz"]}]
        entries = [{"doi": papers[0]["doi"], "schedule_title": "Early title", "schedule_authors": ["Ana Ruiz"]}]
        schedules = [(12, "Early\ntitle", ["Ana Ruiz"])]
        self.assertEqual(match_posters(papers, schedules, entries), {"p1": 12})
        self.assertFalse(match_posters(papers, [(12, "Early title", ["Ana Lin"])], entries))
        self.assertFalse(match_posters([*papers, {**papers[0], "id": "p2"}], schedules, entries))
        other = {**papers[0], "id": "p2", "doi": "10.1609/aaai.456", "title": "Early title"}
        self.assertEqual(match_posters([*papers, other], schedules, entries), {"p1": 12})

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
