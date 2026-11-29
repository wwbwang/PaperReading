import json
import unittest

from scripts.sync_journal_arxiv_links import candidates, verified_version


class JournalArxivLinksTests(unittest.TestCase):
    def test_candidate_requires_the_work_doi_and_a_unique_manuscript(self):
        def work(doi, number, *identifiers):
            return {"id": f"https://openalex.org/W{number}", "doi": f"https://doi.org/{doi}",
                    "locations": [{"landing_page_url": f"https://arxiv.org/abs/{i}"} for i in identifiers]}

        payload = {"results": [
            work("10.1109/one", 101, "2601.00001"),
            work("10.1109/two", 102, "2601.00002", "2601.00003"),
            work("10.1109/three", 103, "2601.00004"),
            work("10.1109/four", 104, "2601.00004"),
            work("10.1109/other", 105, "2601.00005"),
        ]}
        papers = ["10.1109/" + name for name in ["one", "two", "three", "four"]]
        self.assertEqual(candidates(papers, lambda _: json.dumps(payload)), {
            "2601.00001": ("10.1109/one", "https://openalex.org/W101"),
        })

    def test_version_rejects_conflicting_doi_and_partial_identity(self):
        paper = {"venue": "tpami", "year": 2026, "doi": "10.1109/tpami.2026.123",
                 "title": "A paper", "authors": ["Wei Li", "Ana García"]}
        names = ["Ana Garcia", "Wei Li"]
        self.assertTrue(verified_version(paper, "", "A Paper", names, "", ""))
        self.assertFalse(verified_version(paper, "", "A Paper", ["Wei Li"], "", ""))
        self.assertFalse(verified_version(paper, "", "Earlier title", names, "", ""))
        self.assertTrue(verified_version(paper, paper["doi"], "Earlier title", names, "", ""))
        self.assertFalse(verified_version(paper, "10.1109/tpami.2026.456", "A paper", names, "", ""))
        self.assertFalse(verified_version(paper, "", "A paper", names, "CVPR 2025", ""))
