import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from scripts.abstract_preprints import roster_signature
from scripts.paper_links import publication_doi_links, valid_forum, verified_links
from scripts.sync_cvf_publication_dois import match_records
from scripts.sync_library import mirror, repair_mirror_links


class PaperLinkTests(unittest.TestCase):
    def test_cvf_doi_match_requires_evidence_for_pagination_differences(self):
        url = "https://openaccess.thecvf.com/example.html"
        paper = {"id": "paper", "paper_url": url, "title": "A paper",
                 "authors": ["Ann Smith", "Bing Chen", "Cara Example"]}
        record = {"title": [paper["title"]],
                  "author": [{"name": n} for n in ("Ann Smith", "Bing Chen", "Cara Updated")]}
        doi = "10.1109/conference.123"
        pages = {url: (100, 109)}
        for registered, offsets, method in [
            ("111-120", (0, 11), "title_and_author_agreement_with_page_offset"),
            ("1-10", (0,), "title_and_author_agreement_with_local_pagination"),
        ]:
            with self.subTest(registered=registered):
                result = match_records([paper], pages, {doi: dict(record, page=registered)}, {}, offsets)
                self.assertEqual(result[doi]["match"], method)
                self.assertEqual(result[doi]["pages"], "100-109")
        with self.assertRaisesRegex(ValueError, "No verified DOI"):
            match_records([paper], pages, {doi: dict(record, page="111-120")}, {})
        with self.assertRaisesRegex(ValueError, "No verified DOI"):
            match_records([paper], pages, {doi: dict(record, page="1-9")}, {})

    def test_publication_doi_is_added_only_when_distinct_from_primary_page(self):
        doi = "10.24963/ijcai.2025/243"
        source = "https://www.ijcai.org/proceedings/2025/243"
        papers = [
            {"id": "additional", "paper_url": source, "doi": doi},
            {"id": "already_linked", "paper_url": f"https://doi.org/{doi}", "doi": doi},
            {"id": "malformed", "paper_url": source, "doi": "10.24963/../document"},
            {"id": "encoded", "paper_url": source, "doi": "10.5555/a#b?c"},
        ]
        self.assertEqual(publication_doi_links("ijcai", 2025, papers), {
            "additional": "https://doi.org/" + doi,
            "encoded": "https://doi.org/10.5555/a%23b%3Fc",
        })

    def test_ledger_doi_applies_to_verified_index_alias_and_rejects_a_conflict(self):
        record = {"paper_url": "https://example.org/published",
                  "indexed_url": "https://example.org/indexed", "doi": "10.1109/conf.2026.12345"}
        paper = {"id": "article", "paper_url": record["indexed_url"]}
        with TemporaryDirectory() as directory:
            path = Path(directory)
            (path / "cvpr-2026-dois.jsonl").write_text(json.dumps(record) + "\n")
            self.assertEqual(publication_doi_links("cvpr", 2026, [paper], path),
                             {"article": "https://doi.org/" + record["doi"]})
            with self.assertRaisesRegex(ValueError, "conflicts"):
                publication_doi_links("cvpr", 2026, [dict(paper, doi="10.1109/other.2026.12345")], path)

    def test_cvf_full_paper_does_not_inherit_the_doi_of_its_supplement(self):
        url = "https://openaccess.thecvf.com/paper.html"
        doi = "10.1109/wacv.2025.00123"
        title = "AnonyNoise: Anonymizing Event Data with Smart Noise to Outsmart Re-Identification and Preserve Privacy"
        paper = {"id": "article", "paper_url": url, "title": title, "authors": ["Ann Smith", "Bing Chen"]}
        record = {"title": ["Supplementary Material " + title], "page": "3159-3161",
                  "author": [{"name": name} for name in paper["authors"]]}
        match = match_records([paper], {url: (3159, 3161)}, {doi: record}, {})[doi]
        self.assertTrue(match["supplemental"])
        with TemporaryDirectory() as directory:
            path = Path(directory)
            (path / "wacv-2025-dois.jsonl").write_text(json.dumps(match) + "\n")
            self.assertEqual(publication_doi_links("wacv", 2025, [paper], path), {})

    def test_schedule_ids_never_generate_openreview_pdfs(self):
        cache = Mock()
        cache.get.return_value = json.dumps([
            {"title": "Poster", "id": "12345", "site": "https://icml.cc/virtual/2025/poster/12345"},
            {"title": "Paper", "id": "abcDef1234"},
            {"title": "Missing", "id": "87654"},
            {"title": "Explicit forum", "id": "456", "openreview": "https://openreview.net/forum?id=cw7MYyDL33"},
        ]).encode()
        rows = mirror(cache, "icml", 2025, {"sha": "test", "paths": {"icml/icml2025.json"}})
        self.assertEqual([(r["id"], r["pdf_url"]) for r in rows], [
            ("12345", ""), ("abcDef1234", "https://openreview.net/pdf?id=abcDef1234"),
            ("456", "https://openreview.net/pdf?id=cw7MYyDL33")])
        self.assertFalse(valid_forum("1234567890"))

    def test_source_verified_corrections_preserve_local_ids(self):
        sources = {key: source for key, source in verified_links("icml", 2025).items()
                   if source.get("schedule_url")}
        schedule_ids = {"40123", *map(str, range(46710, 46718))}
        retracted_ids = {"23iGt7BBtl", "TyArXyYnvz", "WISfJyOA6M"}
        self.assertTrue((schedule_ids | retracted_ids) <= sources.keys())
        rows = [{"id": k, "paper_url": v["schedule_url"], "pdf_url": f"https://openreview.net/pdf?id={k}"}
                for k, v in sources.items()]
        self.assertEqual(repair_mirror_links("icml", 2025, rows), len(sources))
        self.assertEqual(repair_mirror_links("icml", 2025, rows), 0)
        for row in rows:
            self.assertEqual(row["pdf_url"], sources[row["id"]]["pdf_url"])
            if row["id"] in schedule_ids:
                self.assertTrue(row["pdf_url"].endswith(".pdf"))
            if row["id"] in retracted_ids:
                self.assertEqual(row["status"], "Retracted Acceptance")
                self.assertEqual(row["pdf_url"], "https://openreview.net/pdf?id=" + row["id"])
        by_id = {row["id"]: row for row in rows}
        self.assertEqual(set(by_id), set(sources))
        self.assertEqual(by_id["40123"]["paper_url"], "https://openreview.net/forum?id=cw7MYyDL33")

    def test_other_edition_removes_invalid_pdf_without_borrowing_a_paper(self):
        row = {"id": "40123", "paper_url": "https://icml.cc/virtual/2026/poster/40123",
               "pdf_url": "https://openreview.net/pdf?id=40123"}
        repair_mirror_links("icml", 2026, [row])
        self.assertEqual(row["pdf_url"], "")
        self.assertTrue(row["paper_url"].endswith("2026/poster/40123"))

    def test_doi_links_preserve_publisher_page_and_existing_pdf(self):
        doi = "10.1016/j.patcog.2026.115061"
        arxiv = "https://arxiv.org/abs/2601.12345v2"
        pdf = "https://www.sciencedirect.com/science/article/pii/S003132032602025X/pdf"
        source = {"doi": doi, "arxiv_url": arxiv, "pdf_url": pdf}
        paper = {"id": "verified", "doi": doi, "paper_url": "https://doi.org/" + doi, "pdf_url": ""}
        existing = dict(paper, pdf_url="https://example.org/original.pdf")
        mismatch = dict(paper, doi="10.1016/j.patcog.2026.115062")
        with patch("scripts.sync_library.verified_links", return_value={paper["id"]: source}):
            self.assertEqual(repair_mirror_links("pr", 2027, [paper, existing, mismatch]), 2)
            self.assertEqual(repair_mirror_links("pr", 2027, [paper, existing, mismatch]), 0)
        self.assertEqual(paper["paper_url"], "https://doi.org/" + doi)
        self.assertEqual((paper["arxiv_url"], paper["pdf_url"]), (arxiv, pdf))
        self.assertEqual(existing["pdf_url"], "https://example.org/original.pdf")
        self.assertNotIn("arxiv_url", mismatch)

    def test_verified_schedule_publication_attaches_doi_and_keeps_program(self):
        doi = "10.1145/3721238.3730655"
        schedule = "https://s2025.conference-schedule.org/presentation/?id=papers_42"
        publisher = "https://doi.org/" + doi
        pdf = "https://dl.acm.org/doi/pdf/" + doi
        arxiv = "https://arxiv.org/abs/2504.12345v2"
        source = {"doi": doi, "schedule_url": schedule, "publisher_url": publisher, "pdf_url": pdf,
                  "arxiv_url": arxiv, "authors": ["Jane Li", "Jim Lee"], "published_title": "Final title",
                  "published_abstract": "Formal abstract"}
        paper = {"id": "program", "paper_url": schedule, "pdf_url": "", "authors": ["Jane Li, Jim Lee"]}
        other = dict(paper, doi="10.1145/3721238.3730656")
        with patch("scripts.sync_library.verified_links", return_value={paper["id"]: source}):
            self.assertEqual(repair_mirror_links("siggraph", 2025, [paper, other]), 1)
            self.assertEqual(repair_mirror_links("siggraph", 2025, [paper, other]), 0)
        self.assertEqual(paper, {"id": "program", "paper_url": publisher, "pdf_url": pdf,
                                "authors": ["Jane Li", "Jim Lee"], "doi": doi,
                                "program_url": schedule, "arxiv_url": arxiv, "title_aliases": ["Final title"],
                                "abstract": "Formal abstract", "abstract_source": "出版方正式摘要", "abstract_url": publisher})
        self.assertEqual(other["paper_url"], schedule)
        self.assertNotIn("abstract", other)

    def test_arxiv_link_uses_bound_title_and_complete_public_roster(self):
        arxiv = "https://arxiv.org/abs/2602.12345v2"
        pdf = "https://openaccess.thecvf.com/paper.pdf"
        paper = {"id": "paper", "title": "Published Title", "authors": ["Jane Li", "Jim Lee"],
                 "paper_url": "https://openaccess.thecvf.com/paper.html", "pdf_url": pdf, "abstract": "Original"}
        source = {"arxiv_url": arxiv, "arxiv_title": paper["title"],
                  "arxiv_author_roster_hash": roster_signature(paper["authors"])}
        wrong_title = dict(paper, title="Another title")
        wrong_roster = dict(paper, authors=["Jane Li"])
        anonymous = dict(paper, authors=[], arxiv_url=arxiv)
        with patch("scripts.sync_library.verified_links", return_value={paper["id"]: source}):
            rows = [paper, wrong_title, wrong_roster, anonymous]
            self.assertEqual(repair_mirror_links("cvpr", 2026, rows), 2)
            self.assertEqual(repair_mirror_links("cvpr", 2026, rows), 0)
        self.assertEqual((paper["arxiv_url"], paper["pdf_url"], paper["abstract"]), (arxiv, pdf, "Original"))
        self.assertNotIn("arxiv_url", wrong_title)
        self.assertNotIn("arxiv_url", wrong_roster)
        self.assertEqual(anonymous["arxiv_url"], "")

        source.update(doi="10.1007/978-3-032-36984-0_1")
        with_doi = dict(paper, doi=source["doi"], arxiv_url="")
        changed_roster = dict(with_doi, authors=["Other Author"], arxiv_url=arxiv)
        with patch("scripts.sync_library.verified_links", return_value={paper["id"]: source}):
            self.assertEqual(repair_mirror_links("eccv", 2026, [with_doi, changed_roster]), 2)
        self.assertEqual(with_doi["arxiv_url"], arxiv)
        self.assertEqual(changed_roster["arxiv_url"], "")

    def test_verified_author_order_is_applied_only_to_the_linked_paper(self):
        forum = "abcDef1234"
        url = "https://neurips.cc/virtual/2026/poster/12345"
        pdf = f"https://openreview.net/pdf?id={forum}"
        source = {"schedule_url": url, "publisher_url": url, "pdf_url": pdf,
                  "authors": ["Jane Li", "Enzo D&#x27;Amico"]}
        original = {"id": forum, "paper_url": url, "pdf_url": pdf, "authors": ["J. Li", "Enzo D’Amico"]}
        known = dict(original)
        other = {**original, "paper_url": "https://openreview.net/forum?id=other12345"}
        with patch("scripts.sync_library.verified_links", return_value={forum: source}):
            self.assertEqual(repair_mirror_links("neurips", 2026, [known, other]), 1)
            self.assertEqual(repair_mirror_links("neurips", 2026, [known, other]), 0)
        self.assertEqual(known, {**original, "authors": ["Jane Li", "Enzo D'Amico"]})
        self.assertEqual(other["authors"], original["authors"])
