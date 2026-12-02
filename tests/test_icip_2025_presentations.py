import unittest

from bs4 import BeautifulSoup

from scripts.sync_icip_2025_presentations import CMS, programme_rows, same_authors, session_urls


class IcipScheduleTests(unittest.TestCase):
    def test_sessions_label_spotlight_as_oral_and_exclude_workshop_lectures(self):
        page = BeautifulSoup("""
          <div class="eventcell"><span class="badge">Spotlight</span>
            <a href="view_session.php?SessionID=1">MO1.L1: Oral reports</a>
          </div>
          <div class="eventcell"><a href="view_session.php?SessionID=2">MO1.PA: Posters</a></div>
          <div class="eventcell"><span class="badge">Satellite Workshop</span>
            <a href="view_session.php?SessionID=3">MO2.L1: Workshop</a>
          </div>
        """, "html.parser")
        self.assertEqual(session_urls(page), {
            CMS + "view_session.php?SessionID=1": ("Oral", "Spotlight"),
            CMS + "view_session.php?SessionID=2": ("Poster",),
        })

    def test_paper_links_are_scoped_to_the_schedule_and_keep_paper_numbers(self):
        page = BeautifulSoup("""
          <div class="card-body">
            <a class="stretched-link" href="https://example.com/view_paper.php?PaperNum=12">Fake title</a>
            <a class="stretched-link" href="view_paper.php?PaperNum=42">MO1.L1.1: Paper: Title</a>
            <div class="author-text">Ana Álvarez, abc University; Chao Dong, xyz Institute</div>
          </div>
        """, "html.parser")
        row, = programme_rows(page)
        self.assertEqual(row[:2], ("42", "Paper: Title"))
        self.assertEqual(row[-1], CMS + "view_paper.php?PaperNum=42")
        self.assertTrue(same_authors(["Ana Alvarez", "Chao Dong"], row[2]))
        self.assertFalse(same_authors(["Ana Alvarez", "Unrelated Author"], row[2]))
