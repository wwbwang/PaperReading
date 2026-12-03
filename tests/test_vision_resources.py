import unittest

from scripts.sync_vision_presentations import LABELS, match_entries, structured_entries
from scripts.sync_vision_resources import CVPR_POSTER, CVPR_SLIDES, match_cvpr_media, match_presentation_media, match_resources
from scripts.sync_wacv_2025_presentations import programme_links


class VisionResourceTests(unittest.TestCase):
    def test_presentation_links_keep_the_official_poster_identity_after_a_title_change(self):
        paper = {"id": "42", "title": "New proceedings title", "authors": ["Ana Ruiz", "Pat Lee"],
                 "paper_url": "https://openaccess.thecvf.com/content/ICCV2025/html/example.html"}
        event = {"id": 42, "name": "Prior programme title", "authors": [{"fullname": name} for name in paper["authors"]],
                 "sourceurl": "thecvf.com/ICCV/2025/Conference", "eventtype": "Poster", "visible": True,
                 "virtualsite_url": "/virtual/2025/poster/42"}
        ids = {label: set() for label in LABELS}
        ids.update(Poster={"42"}, Highlight={"42"})

        def match(*events):
            rows = structured_entries("iccv", 2025, {"count": len(events), "results": events, "next": None})
            return match_entries([paper], rows, ids)

        url = "https://iccv.thecvf.com/virtual/2025/poster/42"
        self.assertEqual(match(event), {"Poster": {"42": url}, "Highlight": {"42": url}, "Oral": {}, "Spotlight": {}})
        self.assertFalse(match(dict(event, sourceurl="workshop"))["Poster"])
        self.assertFalse(match(dict(event, authors=[{"fullname": "Other author"}]))["Poster"])
        self.assertFalse(match(event, dict(event, id=43, name=paper["title"],
                                           virtualsite_url="/virtual/2025/poster/43"))["Poster"])

    def test_wacv_programme_link_uses_start_page_of_split_entry_with_matching_authors(self):
        paper = {"id": "p", "title": "Split title", "authors": ["Ana Ruiz", "Pat Lee"]}
        url = "https://wacv2025.thecvf.com/programme.pdf"
        pages = {20: "previoustextsplit", 21: "titleanaruizpatlee"}
        self.assertEqual(programme_links([paper], {"p"}, {}, pages, url), {"p": url + "#page=20"})
        self.assertEqual(programme_links([paper], {"p"}, {}, {**pages, 21: "titleanaruizotherauthor"}, url), {})
        self.assertEqual(programme_links([paper], {"p"}, {}, {**pages, 22: "splittitleanaruizpatlee"}, url), {})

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

    def test_structured_schedule_uses_only_visible_media_from_the_matched_event(self):
        paper = {"id": "paper", "title": "Paper", "authors": ["Ana García"], "paper_url": "https://example.org/paper"}
        slides = {"type": "PDF", "name": "Slides", "visible": True, "uri": "/media/iccv-2025/Slides/42_aBc.pdf"}
        poster = {"type": "Poster", "name": "Poster", "visible": True, "file": "/media/PosterPDFs/ICCV%202025/42.png"}
        event = {"id": 42, "name": paper["title"], "authors": [{"fullname": "Ana Garcia"}],
                 "sourceurl": "thecvf.com/ICCV/2025/Conference", "eventtype": "Poster", "visible": True,
                 "virtualsite_url": "/virtual/2025/poster/42", "url": paper["paper_url"]}

        def match(media, **changes):
            return match_resources("iccv", 2025, [paper], [dict(event, eventmedia=media, **changes)], {})

        self.assertEqual(match([slides, poster])["paper"]["url"], "https://iccv.thecvf.com" + slides["uri"])
        self.assertEqual(match([dict(slides, visible=False), poster])["paper"]["label"], "ICCV 官方海报")
        self.assertEqual(match([dict(slides, uri="/media/iccv-2025/Slides/420.pdf")]), {})
        self.assertEqual(match([slides, poster], visible=False), {})
        self.assertEqual(match([slides, poster], url="https://example.org/project")["paper"]["url"],
                         "https://example.org/project")
        project = match([slides, poster], url="https://example.org/project")
        links = {"paper": {"related_source": project["paper"]}}
        official = match_presentation_media("iccv", 2025, [paper], [dict(event, eventmedia=[slides, poster])], links)
        self.assertEqual(official["paper"]["url"], "https://iccv.thecvf.com" + slides["uri"])
        self.assertEqual(links["paper"]["related_source"]["url"], "https://example.org/project")
        links["paper"]["presentation_media"] = official["paper"]
        self.assertFalse(match_presentation_media("iccv", 2025, [paper], [dict(event, eventmedia=[poster])], links))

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
