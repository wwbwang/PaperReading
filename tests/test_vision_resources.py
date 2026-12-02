import unittest

from scripts.sync_vision_resources import CVPR_POSTER, CVPR_SLIDES, match_cvpr_media, match_resources


class VisionResourceTests(unittest.TestCase):
    def test_resource_uses_official_title_and_full_roster_without_replacing_curated_links(self):
        paper = {"id": "paper", "title": "Final title", "title_aliases": ["Schedule title"],
                 "authors": ["Ana García", "Pat Lee"], "paper_url": "https://example.org/paper"}
        event = {"id": 42, "name": "Schedule title", "authors": [{"fullname": "Lee Pat"}, {"fullname": "Ana Garcia"}],
                 "sourceurl": "https://openreview.net/group?id=thecvf.com/WACV/2027/Conference_Round_2",
                 "eventtype": "Poster", "visible": True, "virtualsite_url": "/virtual/2027/poster/42",
                 "url": "https://example.org/project"}

        def match(events, papers=(paper,), links=None):
            return match_resources("wacv", 2027, papers, events, links or {})

        expected = {"title": paper["title"], "original_url": paper["paper_url"], "url": event["url"],
                    "label": "官方日程列出的资源", "evidence_url": "https://wacv.thecvf.com/virtual/2027/poster/42"}
        self.assertEqual(match([event]), {"paper": expected})
        for rejected in (dict(event, authors=[event["authors"][0]]), dict(event, sourceurl="workshop"),
                         dict(event, name="Another title"), dict(event, url="https://user@example.org/project")):
            self.assertEqual(match([rejected]), {})
        self.assertEqual(match([event, dict(event, url="https://example.org/other")]), {})
        self.assertEqual(match([event], papers=(paper, dict(paper, id="duplicate"))), {})
        self.assertEqual(match([event], links={"paper": {"related_source": expected}}), {})

    def test_cvpr_media_matches_verified_main_poster_and_prefers_slides(self):
        paper = {"id": "local", "title": "Published title", "title_aliases": ["Schedule title"],
                 "authors": ["Ana García", "Pat Lee"], "paper_url": "https://example.org/paper"}
        card = ('<div class="maincard poster" id="maincard_42">'
                '<div class="maincardBody">Schedule title</div>'
                '<div class="maincardFooter">Ana Garcia ⋅ Pat Lee</div>'
                '<a href="/media/PosterPDFs/CVPR%202026/42.png?t=42.0" title="Poster">Poster</a>'
                '<a href="/media/cvpr-2026/Slides/42.pdf" title="Slides">Slides</a></div>')

        def match(markup, links=None, ids=("local",)):
            return match_cvpr_media([paper], markup, links or {}, set(ids))

        slides = match(card)["local"]
        self.assertEqual(slides["label"], CVPR_SLIDES)
        self.assertEqual(slides["url"], "https://cvpr.thecvf.com/media/cvpr-2026/Slides/42.pdf")
        self.assertTrue(slides["evidence_url"].endswith("#maincard_42"))
        poster_only = card.replace("Slides/42.pdf", "Slides/43.pdf")
        poster = match(poster_only)["local"]
        self.assertEqual(poster["label"], CVPR_POSTER)
        self.assertTrue(poster["url"].endswith("/42.png"))
        self.assertEqual(match(card, {"local": {"related_source": poster}}), {"local": slides})
        self.assertEqual(match(card, {"local": {"related_source": slides}}), {})
        self.assertEqual(match(poster_only, {"local": {"related_source": slides}}), {})
        self.assertEqual(match(card, {"local": {"related_source": {"label": "作者代码"}}}), {})
        self.assertEqual(match(card, ids=()), {})
        self.assertEqual(match(card.replace(" ⋅ Pat Lee", "")), {})
        self.assertEqual(match(card + card.replace("42", "43")), {})
