import unittest

from scripts.collect_crossref_details import metadata
from scripts.collect_eccv_publication_details import chapter_details
from scripts.collect_icassp_2026_topics import scheduled_papers, sessions


class SupplementalPublicationSourcesTests(unittest.TestCase):
    def test_crossref_zero_citations_orcid_funding_and_doi(self):
        work = {
            "is-referenced-by-count": 0,
            "author": [{"given": "Ana", "family": "Lee", "ORCID": "https://orcid.org/0000-0002-1694-233X"}],
            "reference": [{"DOI": "10.1109/EXACT", "article-title": "The Work"},
                          {"DOI": "http://example.org/a", "unstructured": "Text entry"}],
            "funder": [{"name": "Research Council", "award": ["AB-42", "AB-42"]}],
        }
        fields = metadata({"authors": ["Ana Lee"]}, work)
        self.assertEqual(fields["citation_count"], 0)
        self.assertEqual(fields["authors"][0]["orcid"], "0000-0002-1694-233X")
        self.assertEqual(fields["references"], [{"doi": "10.1109/exact", "title": "The Work"}, {"text": "Text entry"}])
        self.assertEqual(fields["funders"], [{"name": "Research Council", "awards": ["AB-42"]}])
        self.assertNotIn("authors", metadata({"authors": ["Another Lee"]}, work))

    def test_springer_checks_chapter_and_excludes_editor_affiliations(self):
        doi = "10.1007/978-3-032-37092-1_11"
        raw = f'''
          <meta name="citation_doi" content="{doi}">
          <meta name="citation_title" content="An ECCV Paper">
          <meta name="citation_inbook_title" content="Computer Vision – ECCV 2026">
          <meta name="citation_author" content="Lee, Ana">
          <meta name="citation_author_institution" content="Vision Lab">
          <time datetime="2026-09-11"></time>
          <p data-test="series-link">(LNCS,volume 17060)</p>
          <p>Editor affiliation</p>
        '''.encode()
        paper = dict(doi=doi, title="An ECCV Paper", authors=["Ana Lee"])
        self.assertEqual(chapter_details(paper, raw), {
            "publisher_label": "Springer Nature", "publication_date": "2026-09-11", "volume": "17060",
            "authors": [{"name": "Ana Lee", "affiliations": ["Vision Lab"]}],
        })
        self.assertEqual(chapter_details(dict(paper, doi="10.1007/wrong"), raw), {})

    def test_icassp_uses_the_session_code_and_individual_paper_links(self):
        agenda = b'<a href="view_session.php?SessionID=1423">SS-L1: Vision and Imaging</a>'
        url = "https://www.cmsworkshops.com/ICASSP2026/view_session.php?SessionID=1423"
        self.assertEqual(sessions(agenda), {url: ("SS-L1", "Vision and Imaging")})
        page = b'''
            <a href="view_paper.php?PaperNum=1234"><h4 class="paper-title">SS-L1.2: A Vision Paper</h4></a>
            <a href="view_paper.php?PaperNum=1235"><h4 class="paper-title">SS-L2.1: Another Paper</h4></a>
        '''
        self.assertEqual(list(scheduled_papers(page, "SS-L1")), [("1234", "avisionpaper")])


if __name__ == "__main__":
    unittest.main()
