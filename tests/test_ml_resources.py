import unittest

from scripts.sync_iclr_2025_posters import MAIN_TRACK, match_schedule
from scripts.sync_ml_resources import match_resources


class OfficialMLResourcesTests(unittest.TestCase):
    def setUp(self):
        self.group = "https://openreview.net/group?id=ICLR.cc/2026/Conference"
        self.poster = {"id": 123, "name": "Draft title", "event_type": "Poster", "visible": True,
                       "virtualsite_url": "/virtual/2026/poster/123", "sourceurl": self.group,
                       "paper_url": "https://openreview.net/forum?id=abcdef0123",
                       "eventmedia": [{"type": "Poster", "name": "Poster", "visible": True,
                                       "file": "/media/PosterPDFs/ICLR%202026/123.png"}]}
        self.oral = dict(self.poster, id=456, event_type="Oral", virtualsite_url="/virtual/2026/oral/456",
                         paper_url="https://openreview.net/forum?id=2026-Oral-synthetic", related_events_ids=[123],
                         eventmedia=[{"type": "PDF", "name": "Slides", "visible": True,
                                      "uri": "/media/iclr-2026/Slides/456.pdf"}])
        self.paper = {"id": "abcdef0123", "title": "Final title", "title_aliases": ["Draft title"],
                      "status": "Oral", "paper_url": self.poster["paper_url"]}

    def test_oral_material_uses_associated_forum_and_verified_title(self):
        result = match_resources("iclr", 2026, [self.paper], [self.poster, self.oral], {})
        source = result[self.paper["id"]]["related_source"]
        self.assertEqual(source["url"], "https://iclr.cc/media/iclr-2026/Slides/456.pdf")
        self.assertEqual(source["evidence_url"], "https://iclr.cc/virtual/2026/oral/456")
        self.assertEqual(match_resources("iclr", 2026, [self.paper], [self.oral, self.poster], result), {})

    def test_conflicting_forums_and_prior_curated_resources_are_not_reassigned(self):
        oral = dict(self.oral, paper_url="https://openreview.net/forum?id=another123")
        result = match_resources("iclr", 2026, [self.paper], [self.poster, oral], {})
        source = result[self.paper["id"]]["related_source"]
        self.assertEqual(source["url"], "https://iclr.cc/media/PosterPDFs/ICLR%202026/123.png")
        existing = {self.paper["id"]: {"related_source": {"label": "作者项目页", "url": "https://example.org"}}}
        self.assertEqual(match_resources("iclr", 2026, [self.paper], [self.poster], existing),
                         {self.paper["id"]: {"presentation_media": source}})
        unrelated = dict(self.paper, title_aliases=[])
        self.assertEqual(match_resources("iclr", 2026, [unrelated], [self.poster], {}), {})

    def test_icml_legacy_publisher_url_keeps_its_local_id(self):
        forum = "abcdef0123"
        paper = dict(self.paper, id="legacy-123", paper_url="https://proceedings.mlr.press/v267/paper.html")
        event = dict(self.poster, virtualsite_url="/virtual/2025/poster/123",
                     sourceurl="https://openreview.net/group?id=ICML.cc/2025/Position_Paper_Track",
                     eventmedia=[{"type": "PDF", "name": "Slides", "visible": True,
                                  "uri": "/media/icml-2025/Slides/123.pdf"}])
        record = {"forum_id": forum, "publisher_url": paper["paper_url"]}
        sources = match_resources("icml", 2025, [paper], [event], {paper["id"]: record})
        self.assertEqual(sources[paper["id"]]["related_source"]["original_url"], paper["paper_url"])
        record["status"] = "Retracted Acceptance"
        self.assertEqual(match_resources("icml", 2025, [paper], [event], {paper["id"]: record}), {})

    def test_poster_project_is_saved_alongside_the_best_official_media(self):
        project = "https://github.com/author/project"
        poster = dict(self.poster, url=project)
        oral = dict(self.oral, url="https://example.org/alternate")
        links = match_resources("iclr", 2026, [self.paper], [oral, poster], {})
        record = links[self.paper["id"]]
        self.assertEqual(record["related_source"]["url"], project)
        self.assertEqual(record["presentation_media"]["url"], "https://iclr.cc/media/iclr-2026/Slides/456.pdf")
        self.assertEqual(match_resources("iclr", 2026, [self.paper], [poster, oral], links), {})
        publisher = dict(poster, url="https://arxiv.org/abs/2601.12345")
        media = match_resources("iclr", 2026, [self.paper], [publisher], {})[self.paper["id"]]
        self.assertEqual(media["related_source"]["label"], "ICLR 官方海报")

    def test_published_poster_page_still_matches_after_forum_link_is_replaced(self):
        page = "https://iclr.cc/virtual/2026/poster/123"
        event = dict(self.poster, url="https://github.com/author/project")
        paper = dict(self.paper, paper_url=page, pdf_url="https://proceedings.iclr.cc/paper.pdf")
        for forum in (None, self.paper["id"]):
            paper["review_forum_id"] = forum
            record = match_resources("iclr", 2026, [paper], [event, self.oral], {})[paper["id"]]
            self.assertEqual(record["related_source"]["original_url"], page)
            self.assertEqual(record["presentation_media"]["url"], "https://iclr.cc/media/iclr-2026/Slides/456.pdf")
        paper["review_forum_id"] = "wrong01234"
        self.assertEqual(match_resources("iclr", 2026, [paper], [event], {}), {})

    def test_iclr_2025_attaches_oral_and_poster_evidence_for_the_same_forum(self):
        poster = dict(self.poster, sourceurl=MAIN_TRACK, virtualsite_url="/virtual/2025/poster/123",
                      session="Poster Session 4", starttime="09:00", endtime="11:30", poster_position="#123")
        oral = dict(self.oral, name="Earlier title in the oral schedule", sourceurl=MAIN_TRACK,
                    virtualsite_url="/virtual/2025/oral/456", starttime="10:00", endtime="10:12")
        withdrawn = "abcdef0124"
        events = [poster, oral, dict(poster, id=789, paper_url=f"https://openreview.net/forum?id={withdrawn}",
                                     virtualsite_url="/virtual/2025/poster/789")]
        papers = [self.paper, dict(self.paper, id=withdrawn, status="Withdraw")]
        evidence, assigned = match_schedule(papers, {"count": 3, "results": events, "next": None})
        self.assertEqual(assigned, {self.paper["id"]})
        self.assertEqual(evidence["Poster"], {self.paper["id"]: "https://iclr.cc/virtual/2025/poster/123"})
        self.assertEqual(evidence["Oral"], {self.paper["id"]: "https://iclr.cc/virtual/2025/oral/456"})
