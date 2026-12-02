import hashlib
import unittest
from unittest.mock import patch

from scripts import sync_icassp_2025_workshops as workshops


class IcasspWorkshopTests(unittest.TestCase):
    def test_only_publisher_workshop_articles_with_official_authors_are_imported(self):
        publisher_work = {
            "DOI": "10.1109/ICASSPW65056.2025.11011042",
            "publisher": "IEEE", "container-title": [workshops.CONTAINER],
            "type": "proceedings-article", "title": ["Sample paper"],
            "author": [{"given": "Ana", "family": "Álvarez"}],
            "resource": {"primary": {"URL": "https://ieeexplore.ieee.org/document/11011042/"}},
        }
        cover = dict(publisher_work, DOI="10.1109/ICASSPW65056.2025.11011043", title=["Front Matter"], author=[])
        main = dict(publisher_work, DOI="10.1109/ICASSP49660.2025.11011042")
        paper, = workshops.workshop_papers([cover, main, publisher_work])
        self.assertEqual(paper["authors"], ["Ana Álvarez"])
        self.assertEqual(paper["paper_url"], "https://doi.org/10.1109/icasspw65056.2025.11011042")
        with self.assertRaisesRegex(ValueError, "Unexpected publication metadata"):
            workshops.workshop_papers([dict(publisher_work, **{"container-title": ["A different volume"]})])

    def test_partial_crossref_response_cannot_replace_the_verified_contents(self):
        contents = b"official contents"
        paper = {"doi": "10.1109/icasspw65056.2025.11011042", "title": "Sample paper"}
        with patch.multiple(workshops, CONTENTS_SHA256=hashlib.sha256(contents).hexdigest(),
                            ARTICLES_SHA256=hashlib.sha256(b"10.1109/icasspw65056.2025.11011042\tsamplepaper").hexdigest()):
            workshops.verify_contents(contents, [paper])
            for incomplete in ([], [paper, paper]):
                with self.assertRaisesRegex(ValueError, "no longer match"):
                    workshops.verify_contents(contents, incomplete)
