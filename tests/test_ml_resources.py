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
        self.assertEqual(result[self.paper["id"]]["url"], "https://iclr.cc/media/iclr-2026/Slides/456.pdf")
        self.assertEqual(result[self.paper["id"]]["evidence_url"], "https://iclr.cc/virtual/2026/oral/456")
        existing = {paper_id: {"related_source": record} for paper_id, record in result.items()}
        self.assertEqual(match_resources("iclr", 2026, [self.paper], [self.oral, self.poster], existing), {})

    def test_conflicting_forums_and_prior_curated_resources_are_not_reassigned(self):
        oral = dict(self.oral, paper_url="https://openreview.net/forum?id=another123")
        result = match_resources("iclr", 2026, [self.paper], [self.poster, oral], {})
        self.assertEqual(result[self.paper["id"]]["url"], "https://iclr.cc/media/PosterPDFs/ICLR%202026/123.png")
        existing = {self.paper["id"]: {"related_source": {"label": "作者项目页", "url": "https://example.org"}}}
        self.assertEqual(match_resources("iclr", 2026, [self.paper], [self.poster], existing), {})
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
        self.assertEqual(sources[paper["id"]]["original_url"], paper["paper_url"])
        record["status"] = "Retracted Acceptance"
        self.assertEqual(match_resources("icml", 2025, [paper], [event], {paper["id"]: record}), {})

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
