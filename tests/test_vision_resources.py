import unittest

from scripts.sync_vision_resources import match_resources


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
