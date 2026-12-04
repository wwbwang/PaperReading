import unittest

from scripts.sync_neurips_arxiv_links import candidates, verified_link


class NeuripsArxivLinksTest(unittest.TestCase):
    def setUp(self):
        self.doi = "10.48550/arxiv.2605.29761"
        self.paper = {"id": "teTTi6AXHC", "title": "A Sample Paper", "authors": ["Núria Example", "Robin Doe"],
                      "venue": "neurips", "year": 2026}
        self.mirror = {"paper_id": self.paper["id"], "title": self.paper["title"],
                       "paper_url": "https://openreview.net/forum?id=teTTi6AXHC", "arxiv_id": "2605.29761"}
        self.record = {"doi": self.doi, "publisher": "arXiv", "isActive": True, "version": 3,
                       "url": "https://arxiv.org/abs/2605.29761",
                       "dates": [{"dateType": "Submitted", "dateInformation": "v3"}],
                       "titles": [{"title": "A Sample Paper"}],
                       "creators": [{"name": "Example, Nuria"}, {"name": "Doe, Robin"}]}

    def test_match_requires_a_unique_forum_and_published_title(self):
        second = {**self.paper, "id": "YBJkwSJVbo"}
        papers = {p["id"]: p for p in (self.paper, second)}
        self.assertEqual(candidates(papers, [self.mirror]), {self.doi: self.paper})
        self.assertFalse(candidates(papers, [{**self.mirror, "title": "Other paper"}]))
        self.assertFalse(candidates(papers, [{**self.mirror, "paper_id": second["id"]}]))
        self.assertFalse(candidates(papers, [self.mirror, {**self.mirror, "paper_id": second["id"],
            "paper_url": "https://openreview.net/forum?id=YBJkwSJVbo"}]))

    def test_missing_author_title_or_version_and_conflicts_are_rejected(self):
        self.assertEqual(verified_link(self.doi, self.paper, self.record)["arxiv_url"],
                         "https://arxiv.org/abs/2605.29761v3")
        for fields in (
            {"creators": self.record["creators"][:1]}, {"titles": [{"title": "Other paper"}]},
            {"version": 4}, {"isActive": False},
            {"relatedIdentifiers": [{"relatedIdentifierType": "DOI", "relationType": "IsPreprintOf",
                                     "relatedIdentifier": "10.1234/other"}]},
            {"descriptions": [{"descriptionType": "Other", "description": "Accepted at ICML 2026."}]},
            {"descriptions": [{"descriptionType": "Other", "description": "Withdrawn by the authors."}]},
        ):
            with self.subTest(fields=fields):
                self.assertIsNone(verified_link(self.doi, self.paper, {**self.record, **fields}))

    def test_venue_year_without_a_space_still_checks_the_edition(self):
        for venue, expected in (("NeurIPS2026", True), ("NeurIPS2025", False), ("ICML2026", False)):
            with self.subTest(venue=venue):
                record = {**self.record, "descriptions": [
                    {"descriptionType": "Other", "description": f"Accepted by {venue}"}
                ]}
                self.assertEqual(bool(verified_link(self.doi, self.paper, record)), expected)
