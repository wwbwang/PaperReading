import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from scripts.verify_ijcv_notices import collect, notice_type


class IJCVNoticeTests(unittest.TestCase):
    paper = {"id": "published-note", "doi": "10.1007/example", "title": "Correction: Test"}
    page = """<html><meta name="dc.type" content="Erratum"><meta name="citation_article_type" content="Correction">
    <meta name="citation_journal_title" content="International Journal of Computer Vision">
    <meta name="citation_doi" content="10.1007/example"><meta name="citation_title" content="Correction: Test">
    <meta name="dc.description" content=""><meta name="description" content=""><section id="citeas"></section></html>"""

    def test_requires_matching_complete_notice_page_and_no_abstract(self):
        self.assertEqual(notice_type(self.page, self.paper), "Correction")
        for changed in (self.page.replace("Erratum", "OriginalPaper"), self.page.replace("</html>", ""),
                        self.page.replace("10.1007/example", "10.1007/original"),
                        self.page.replace("Correction: Test", "Correction: Other"),
                        self.page.replace('name="dc.description" content=""', 'name="dc.description" content="A summary"'),
                        self.page.replace("</html>", '<h2><span>Abstract</span></h2></html>')):
            with self.subTest(page=changed):
                self.assertIsNone(notice_type(changed, self.paper))

    def test_checks_the_pinned_publisher_response_before_classification(self):
        with tempfile.TemporaryDirectory() as tmp:
            dataset = Path(tmp) / "2025"
            (dataset / "raw").mkdir(parents=True)
            papers = dataset / "papers.jsonl"
            papers.write_text(json.dumps(self.paper) + "\n")
            url = "https://link.springer.com/article/" + self.paper["doi"]
            path = dataset / "raw" / hashlib.sha256(url.encode()).hexdigest()
            path.write_text(self.page)
            path.with_suffix(".json").write_text(json.dumps({
                "url": url, "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                "bytes": path.stat().st_size, "retrieved_at": "2026-11-26",
            }))
            self.assertEqual(list(collect(papers))[0]["publication_type"], "Correction")
            path.write_text(self.page + "unexpected")
            with self.assertRaisesRegex(ValueError, "source mismatch"):
                list(collect(papers))
