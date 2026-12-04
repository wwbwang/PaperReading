import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.error import HTTPError, URLError

from scripts.build_library import apply_presentations
from scripts.sync_neurips_program import (
    creative_publications, journal_paper_links, neurips_research_links, presenting_journal, reconcile_titles, recover_poster_pages,
    record_program_resources, record_research_pdf_links, supplement, sync_presentation_ids,
)
from scripts.sync_library import apply_program_titles, merge_program_papers, repair_mirror_links


class NeurIPSProgramTests(unittest.TestCase):
    def test_oral_links_follow_related_events_and_keep_the_primary_venue(self):
        track = "https://openreview.net/group?id=NeurIPS.cc/2025/Conference"
        common = {"name": "Research paper", "sourceurl": track, "visible": True,
                  "session": "Scheduled", "starttime": "10:00"}
        poster = dict(common, id=10, eventtype="Poster", virtualsite_url="/virtual/2025/poster/10",
                      paper_url="https://openreview.net/forum?id=abcDef1234", poster_position="12")
        primary = dict(common, id=11, eventtype="Oral", virtualsite_url="/virtual/2025/oral/11",
                       related_events_ids=[10])
        duplicate = dict(primary, id=12, sourceurl=f"cdmx-{track}-cdmx",
                         virtualsite_url="/virtual/2025/oral/12", related_events_ids=[11])
        tracks = {track: "Main Conference Track"}
        links = neurips_research_links([duplicate, poster, primary], tracks, 2025)
        self.assertEqual(links["Oral"], {"abcDef1234": "https://neurips.cc/virtual/2025/oral/11"})
        self.assertEqual(links["Poster"], {"abcDef1234": "https://neurips.cc/virtual/2025/poster/10"})
        with self.assertRaisesRegex(ValueError, "Unverified NeurIPS"):
            neurips_research_links([poster, dict(primary, name="Different paper")], tracks, 2025)

    def test_resources_require_unambiguous_official_forum_and_preserve_curated_links(self):
        forum = "abcDef1234"
        url = f"https://openreview.net/forum?id={forum}"
        paper = {"id": forum, "title": "Current title", "title_aliases": ["Submitted title"], "paper_url": url}
        event = {"id": 10, "visible": True, "eventtype": "Poster", "name": "Submitted title",
                 "sourceurl": "main", "virtualsite_url": "/virtual/2026/poster/10",
                 "paper_url": url, "url": "https://github.com/author/project"}
        with tempfile.TemporaryDirectory() as folder:
            directory = Path(folder)
            for events in [[dict(event, name="Different title")], [dict(event, sourceurl="workshop")],
                           [dict(event, url="https://user@example.org")],
                           [event, dict(event, url="https://example.org/different-project")]]:
                self.assertEqual(record_program_resources(2026, [paper], events, {"main"}, directory), 0)
            self.assertEqual(record_program_resources(2026, [paper], [event], {"main"}, directory), 1)
            path = directory / "neurips-2026.json"
            payload = json.loads(path.read_text())
            self.assertEqual(payload[forum]["related_source"]["url"], event["url"])
            self.assertEqual(payload[forum]["related_source"]["evidence_url"],
                             "https://neurips.cc/virtual/2026/poster/10")
            self.assertEqual(record_program_resources(2026, [paper], [dict(event, url="https://example.org/new")],
                                                      {"main"}, directory), 0)
            self.assertEqual(json.loads(path.read_text()), payload)

    def test_program_links_identify_specific_journal_articles(self):
        jmlr = "https://jmlr.org/papers/v27/25-0639.html"
        self.assertEqual(journal_paper_links("JMLR", jmlr), {"paper_url": jmlr})
        doi = "10.1214/26-aos2624"
        article = "https://projecteuclid.org/journals/annals-of-statistics/volume-54/issue-4/paper/10.1214/26-AOS2624.short"
        self.assertEqual(journal_paper_links("AoS", article), {"paper_url": "https://doi.org/" + doi, "doi": doi})
        self.assertEqual(journal_paper_links("AoS", article.rsplit("/", 1)[0]), {})
        self.assertEqual(journal_paper_links("TMLR", "https://github.com/author/project"), {})

    def test_program_media_requires_visible_same_event_and_prefers_slides(self):
        forum = "abcDef1234"
        url = f"https://openreview.net/forum?id={forum}"
        paper = {"id": forum, "title": "Paper", "paper_url": url}
        event = {"id": 123, "visible": True, "eventtype": "Poster", "name": "Paper",
                 "sourceurl": "main", "virtualsite_url": "/virtual/2026/poster/123", "paper_url": url, "url": url}
        poster = {"visible": True, "type": "Poster", "name": "Poster",
                  "file": "/media/PosterPDFs/NeurIPS%202026/123.png"}
        slides = {"visible": True, "type": "PDF", "name": "Slides", "uri": "/media/neurips-2026/Slides/123_aBc.pdf"}
        with tempfile.TemporaryDirectory() as folder:
            directory = Path(folder)
            hidden = [dict(poster, visible=False), dict(slides, uri=slides["uri"].replace("123", "456"))]
            self.assertEqual(record_program_resources(2026, [paper], [dict(event, eventmedia=hidden)], {"main"}, directory), 0)
            public = dict(event, eventmedia=[poster, slides])
            self.assertEqual(record_program_resources(2026, [paper], [public], {"main"}, directory), 1)
            path = directory / "neurips-2026.json"
            source = json.loads(path.read_text())[forum]["related_source"]
            self.assertEqual(source["url"], "https://neurips.cc" + slides["uri"])
            self.assertEqual(source["label"], "NeurIPS 官方幻灯片")
            path.unlink()
            project = dict(public, url="https://github.com/author/project")
            self.assertEqual(record_program_resources(2026, [paper], [project], {"main"}, directory), 1)
            sources = json.loads(path.read_text())[forum]
            self.assertEqual(sources["related_source"]["url"], project["url"])
            self.assertEqual(sources["presentation_media"], source)
            self.assertEqual(record_program_resources(2026, [paper], [project], {"main"}, directory), 0)
            path.unlink()
            self.assertEqual(record_program_resources(2026, [paper], [dict(public, eventmedia=[poster])],
                                                      {"main"}, directory), 1)
            self.assertEqual(json.loads(path.read_text())[forum]["related_source"]["url"],
                             "https://neurips.cc" + poster["file"])

    def test_publisher_feeds_identify_journal_posters_only_for_the_expected_edition(self):
        for url, expected in [
            ("https://api.github.com/repos/JmlrOrg/v25", "JMLR"),
            ("https://projecteuclid.org/journals/annals-of-statistics/volume-52/issue-6", "AoS"),
            ("https://imstat.org/journals-and-publications/annals-of-statistics/annals-of-statistics-future-papers/", "AoS"),
            ("https://api.github.com/repos/OtherOrg/v25", None),
        ]:
            with self.subTest(url=url):
                self.assertEqual(presenting_journal(2025, url), expected)
                self.assertIsNone(presenting_journal(2026, url))

    def test_recognition_joins_all_official_tracks_by_forum(self):
        event = {"eventtype": "Poster", "sourceurl": "main", "decision": "Accept (oral)", "name": "Renamed",
                 "paper_url": "https://openreview.net/forum?id=abcdefghij", "visible": True,
                 "session": "Poster Session 1", "poster_position": "#1"}
        spotlight = dict(event, decision="Accept (Spotlight)", name="Spotlight paper",
                         paper_url="https://openreview.net/forum?id=01234abcde")
        poster = dict(event, decision="Accept (Poster)", name="Poster paper",
                      paper_url="https://openreview.net/forum?id=a09876bcde")
        extra = dict(event, sourceurl="position", name="Position paper", poster_position=None,
                     paper_url="https://openreview.net/forum?id=klmnopqrst")
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "ml.json"
            note = "期刊邀请展示按邀请公告核对。"
            path.write_text(json.dumps({"neurips/2026": {"groups": {"Oral": ["Old title"]},
                                                        "groupIds": {}, "note": note}}))
            sync_presentation_ids([event, event, spotlight, poster, extra, dict(extra, sourceurl="workshop")],
                                  {"main": "Main Conference Track", "position": "Position Paper Track"}, path)
            data = json.loads(path.read_text())["neurips/2026"]
            self.assertEqual(data["groups"], {"Oral": ["Renamed"], "Spotlight": ["Spotlight paper"]})
            self.assertEqual(data["groupIds"], {
                "Oral": ["abcdefghij", "klmnopqrst"], "Spotlight": ["01234abcde"],
                "Poster": ["01234abcde", "a09876bcde", "abcdefghij"],
            })
            self.assertEqual(data["officialCounts"], {"Poster": 3})
            self.assertIn("主赛道日程共 3 篇，含 1 篇 Oral、1 篇 Spotlight", data["scheduleNote"])
            self.assertIn("Evaluations and Datasets 日程共 0 篇，含 0 篇 Oral、0 篇 Spotlight", data["scheduleNote"])
            self.assertIn("Position 日程共 1 篇，含 1 篇 Oral、0 篇 Spotlight", data["scheduleNote"])
            self.assertEqual(data["note"], note)
            built = {"iclr": {}}
            apply_presentations(built, data)
            self.assertEqual(built["iclr"]["presentations"]["note"], data["scheduleNote"] + note)
            sync_presentation_ids([event, spotlight], {"main": "Main Conference Track"}, path,
                                  creative_posters={"creative01"})
            refreshed = json.loads(path.read_text())["neurips/2026"]
            self.assertEqual(refreshed["note"], note)
            self.assertIn("主赛道日程共 2 篇", refreshed["scheduleNote"])
            self.assertEqual(refreshed["groupIds"]["Poster"], ["01234abcde", "abcdefghij", "creative01"])
            self.assertEqual(refreshed["officialCounts"]["Poster"], 3)
            refreshed["mainPosterPages"] = {
                "a09876bcde": "https://neurips.cc/virtual/2026/poster/100",
                "01234abcde": "https://neurips.cc/virtual/2026/poster/101",
            }
            refreshed["mainOralPages"] = {"a09876bcde": "https://neurips.cc/virtual/2026/oral/100"}
            refreshed["datasetPosterPages"] = {"dataset001": "https://neurips.cc/virtual/2026/poster/200"}
            path.write_text(json.dumps({"neurips/2026": refreshed}))
            sync_presentation_ids([event, dict(spotlight, poster_position=None)],
                                  {"main": "Main Conference Track"}, path, creative_posters={"creative01"})
            refreshed = json.loads(path.read_text())["neurips/2026"]
            self.assertEqual(refreshed["groupIds"]["Poster"], ["a09876bcde", "abcdefghij", "creative01", "dataset001"])
            self.assertEqual(refreshed["groupIds"]["Oral"], ["a09876bcde", "abcdefghij"])
            self.assertEqual(refreshed["groupEvidence"]["Oral"], refreshed["mainOralPages"])
            self.assertEqual(refreshed["groupEvidence"]["Poster"]["dataset001"],
                             refreshed["datasetPosterPages"]["dataset001"])
            self.assertIn("另有 1 篇主赛道海报已通过官方单篇页面核对", refreshed["scheduleNote"])
            self.assertIn("另有 1 篇 Evaluations and Datasets 海报已通过官方单篇页面核对", refreshed["scheduleNote"])
            dataset = dict(poster, sourceurl="dataset", decision="Accept (poster)", poster_position=None,
                           paper_url="https://openreview.net/forum?id=dataset001")
            sync_presentation_ids([event, spotlight, poster, dataset],
                                  {"main": "Main Conference Track", "dataset": "Evaluations and Datasets Track"}, path)
            refreshed = json.loads(path.read_text())["neurips/2026"]
            self.assertEqual(refreshed["groupIds"]["Oral"], ["abcdefghij"])
            self.assertEqual(refreshed["groupEvidence"]["Oral"], {})
            self.assertNotIn("dataset001", refreshed["groupIds"]["Poster"])

    def test_poster_refresh_checks_former_slots_on_the_individual_pages(self):
        tracks = {"main": "Main Conference Track", "datasets": "Evaluations and Datasets Track"}
        main = {"eventtype": "Poster", "sourceurl": "main", "decision": "Accept (Oral)", "name": "Main oral",
                "paper_url": "https://openreview.net/forum?id=abcdefghij", "visible": True,
                "session": "Poster Session 1", "poster_position": "#1"}
        spotlight = dict(main, decision="Accept (Spotlight)", name="Main spotlight",
                         paper_url="https://openreview.net/forum?id=01234abcde")
        dataset = dict(main, sourceurl="datasets", decision="Accept (Poster)", poster_position=None,
                       paper_url="https://openreview.net/forum?id=dataset001")
        pages = {forum: f"https://neurips.cc/virtual/2026/poster/{event}"
                 for event, forum in enumerate(("mainlost01", "dataset001", "mainlost02", "mainlost03"), 100)}
        valid = ('<h1 class="event-title">TITLE</h1><div class="meta-row">'
                 '<span class="event-type-badge">Poster</span>'
                 '<span class="meta-pill"><i class="far fa-calendar-alt"></i> Thu, Dec 10 • 5:00 PM</span>'
                 '<span class="meta-pill"><i class="fas fa-map-marker-alt"></i> Hall 1 #S1720</span></div>')
        papers = [
            {"id": "mainlost01", "title": "Title from a different version"},
            {"id": "mainlost01", "title": "Updated title", "title_aliases": ["Earlier title"]},
            {"id": "dataset001", "title": "Dataset", "program_type": tracks["datasets"]},
            {"id": "mainlost02", "title": "Withdrawn poster"},
            {"id": "mainlost03", "title": "Unscheduled poster"},
        ]
        documents = {
            pages["mainlost01"]: valid.replace("TITLE", "Earlier title").encode(),
            pages["dataset001"]: valid.replace("TITLE", "Dataset").encode(),
            pages["mainlost02"]: valid.replace("TITLE", "Unrelated title").encode(),
            pages["mainlost03"]: valid.replace("TITLE", "Unscheduled poster").replace("#S1720", "").encode(),
        }
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "ml.json"
            path.write_text(json.dumps({"neurips/2026": {"groups": {}, "groupIds": {},
                                                        "groupEvidence": {"Poster": pages}}}))

            def fetch_document(url):
                audit = json.loads(path.read_text())
                audit["iclr/2026"] = {"note": "Other edition updated during the network check"}
                path.write_text(json.dumps(audit))
                return documents[url]

            fetch = Mock(side_effect=fetch_document)
            spotlight_list = "https://neurips.cc/virtual/2026/loc/sydney/events/spotlights-2026"
            listing = (b'<h1>Sydney Spotlights</h1>'
                       b'<h3 class="event-title"><a href="/virtual/2026/poster/100">Earlier title</a></h3>'
                       b'<h3 class="event-title"><a href="/virtual/2026/poster/101">Wrong title</a></h3>'
                       b'<h3 class="event-title"><a href="/virtual/2026/poster/102">Withdrawn poster</a></h3>')
            sync_presentation_ids([main, spotlight, dataset], tracks, path, papers=papers, fetch_poster=fetch,
                                  fetch_spotlight=lambda url: listing if url == spotlight_list else b"")
            audit = json.loads(path.read_text())
            self.assertEqual(audit["iclr/2026"]["note"], "Other edition updated during the network check")
            edition = audit["neurips/2026"]
            self.assertEqual(edition["mainPosterPages"], {"mainlost01": pages["mainlost01"]})
            self.assertEqual(edition["datasetPosterPages"], {"dataset001": pages["dataset001"]})
            self.assertEqual(edition["groupIds"]["Poster"], ["01234abcde", "abcdefghij", "dataset001", "mainlost01"])
            self.assertEqual(edition["groupIds"]["Spotlight"], ["01234abcde", "mainlost01"])
            self.assertEqual(edition["groupEvidence"]["Spotlight"]["mainlost01"], spotlight_list + "#:~:text=Earlier%20title")
            self.assertEqual(edition["officialCounts"]["Poster"], 4)
            self.assertEqual(fetch.call_count, len(documents))

    def test_unavailable_poster_pages_keep_only_previously_confirmed_slots(self):
        forums = ("network001", "unproven01", "htmlpage01", "removed001", "ratelimit1", "afterlimit")
        pages = {forum: f"https://neurips.cc/virtual/2026/poster/{number}"
                 for number, forum in enumerate(forums, 100)}
        previous = {"mainPosterPages": {forum: pages[forum] for forum in forums if forum != "unproven01"},
                    "groupEvidence": {"Poster": pages}}
        papers = [{"id": forum, "title": forum} for forum in forums]
        papers.insert(1, papers[0].copy())
        papers.insert(5, papers[4].copy())
        fetch = Mock(side_effect=[
            URLError("TLS EOF"),
            URLError("TLS EOF"),
            b"<title>Service unavailable</title>",
            HTTPError(pages["removed001"], 404, "Not found", None, None),
            HTTPError(pages["ratelimit1"], 429, "Too many requests", None, None),
        ])
        with patch("sys.stderr"):
            kept, pending = recover_poster_pages(previous, set(), papers, fetch)
        expected = {forum: pages[forum] for forum in ("network001", "htmlpage01", "ratelimit1", "afterlimit")}
        self.assertEqual(kept["mainPosterPages"], expected)
        self.assertEqual(pending, {"unproven01": pages["unproven01"]})
        self.assertEqual(fetch.call_count, 5)
        recovered, pending = recover_poster_pages({"pendingPosterPages": pending}, set(), papers, lambda _: b'''
            <h1 class="event-title">unproven01</h1><div class="meta-row">
            <span class="event-type-badge">Poster</span>
            <i class="far fa-calendar-alt"></i> 5:00 PM <i class="fas fa-map-marker-alt"></i> #S120
            </div>''')
        self.assertEqual(recovered["mainPosterPages"], {"unproven01": pages["unproven01"]})
        self.assertEqual(pending, {})

    def test_renamed_paper_requires_matching_forum_and_program(self):
        track = "https://openreview.net/group?id=NeurIPS.cc/2026/Conference"
        event = {"eventtype": "Poster", "name": "Official title", "sourceurl": track,
                 "paper_url": "https://openreview.net/forum?id=abcDef1234", "virtualsite_url": "/virtual/2026/poster/10"}
        paper = {"id": "abcDef1234", "title": "Submission title", "paper_url": "https://neurips.cc" + event["virtualsite_url"]}
        with tempfile.TemporaryDirectory() as folder:
            directory = Path(folder)
            reconcile_titles(directory, [paper], [dict(event, virtualsite_url="/virtual/2026/poster/11")], {track})
            self.assertFalse((directory / "program-titles.jsonl").exists())
            reconcile_titles(directory, [paper], [event], {track})
            self.assertEqual(apply_program_titles(directory, [paper]), 1)
            self.assertEqual(paper["title"], "Official title")
            self.assertEqual(paper["title_aliases"], ["Submission title"])
            reconcile_titles(directory, [paper], [event], {track})
            self.assertEqual(apply_program_titles(directory, [paper]), 0)
            reconcile_titles(directory, [paper], [dict(event, name="Camera-ready title")], {track})
            apply_program_titles(directory, [paper])
            self.assertEqual(paper["title_aliases"], ["Submission title", "Official title"])
            raw_title = r"Final title:\\ Attention with $k$ heads"
            reconcile_titles(directory, [paper], [dict(event, name=raw_title)], {track})
            apply_program_titles(directory, [paper])
            self.assertEqual(paper["title"], "Final title: Attention with $k$ heads")
            self.assertIn(raw_title, paper["title_aliases"])

    def test_schedule_only_paper_pdf_requires_matching_public_forum_title_and_event(self):
        forum = "abcDef1234"
        track = "https://openreview.net/group?id=NeurIPS.cc/2026/Conference"
        path = "/virtual/2026/poster/10"
        page = "https://neurips.cc" + path
        source = "https://neurips.cc/static/virtual/data/neurips-2026-orals-posters.json"
        paper = {"id": forum, "title": "Public paper", "paper_url": page, "status": "Oral", "pdf_url": ""}
        event = {"id": 10, "eventtype": "Poster", "name": paper["title"], "sourceurl": track,
                 "virtualsite_url": path, "paper_url": f"https://openreview.net/forum?id={forum}"}
        with tempfile.TemporaryDirectory() as folder:
            directory = Path(folder)
            invalid = [dict(event, virtualsite_url=path + "1"), dict(event, sourceurl="workshop"),
                       dict(event, name="Different title"), dict(event, paper_url="https://example.org/forum?id=" + forum)]
            self.assertEqual(record_research_pdf_links(2026, [paper], invalid, {track}, source, directory), 0)
            self.assertEqual(record_research_pdf_links(2026, [paper], [event], {track}, source, directory), 1)
            self.assertEqual(record_research_pdf_links(2026, [paper], [event], {track}, source, directory), 0)
            links = json.loads((directory / "neurips-2026.json").read_text())
            self.assertEqual(links[forum]["verification_urls"], [source, event["paper_url"]])
            with patch("scripts.sync_library.verified_links", return_value=links):
                self.assertEqual(repair_mirror_links("neurips", 2026, [paper]), 1)
            self.assertEqual(paper["paper_url"], page)
            self.assertEqual(paper["pdf_url"], f"https://openreview.net/pdf?id={forum}")

    def test_creative_volume_uses_only_published_entries(self):
        article = "/paper_files/paper/2025/hash/abc-Abstract-Creative_AI_Track.html"
        listing = f'<a href="{article}">Published</a><a href="/artwork/17">Exhibition</a>'
        page = ('<meta name="citation_title" content="Drawing &amp; Context">'
                '<meta name="citation_author" content="Writer, A. B.">'
                '<meta name="citation_pdf_url" content="https://example.org/paper.pdf">'
                '<section><p class="paper-abstract"><p>Full text.</p></p></section>')
        cache = Mock()
        cache.get.side_effect = [listing.encode(), page.encode(), listing.encode()]
        paper, = creative_publications(cache, set())
        self.assertEqual((paper["title"], paper["authors"], paper["abstract"], paper["status"]),
                         ("Drawing & Context", ["A. B. Writer"], "Full text.", "Published"))
        self.assertEqual(paper["program_type"], "Creative AI Track")
        self.assertEqual(list(creative_publications(cache, {paper["id"]})), [])

    def test_2025_sync_keeps_project_and_official_poster_together(self):
        paper = {"id": "abcDef1234", "title": "Published paper", "status": "Poster",
                 "paper_url": "https://openreview.net/forum?id=abcDef1234"}
        project = "https://github.com/author/project"
        poster = "/media/PosterPDFs/NeurIPS%202025/123.png"
        event = {"id": 123, "name": paper["title"], "paper_url": paper["paper_url"], "url": project,
                 "eventtype": "Poster", "decision": "Accept (Poster)", "visible": True,
                 "virtualsite_url": "/virtual/2025/poster/123",
                 "sourceurl": "https://openreview.net/group?id=NeurIPS.cc/2025/Conference",
                 "eventmedia": [{"visible": True, "type": "Poster", "name": "Poster", "file": poster}]}
        cache = Mock()
        cache.json.return_value = {"count": 1, "results": [event]}
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            snapshot = root / "neurips/2025/papers.jsonl"
            snapshot.parent.mkdir(parents=True)
            snapshot.write_text(json.dumps(paper) + "\n")
            with patch("scripts.sync_neurips_program.DATA", root), patch(
                "scripts.sync_neurips_program.creative_publications", return_value=()
            ):
                supplement(2025, cache)
            links = json.loads((root / "paper-links/neurips-2025.json").read_text())[paper["id"]]
            self.assertEqual(links["related_source"]["url"], project)
            self.assertEqual(links["presentation_media"]["url"], "https://neurips.cc" + poster)

    def test_2026_schedule_joins_abstracts_and_omits_invited_talks(self):
        venue = "https://openreview.net/group?id=NeurIPS.cc/2026/"
        event = {"eventtype": "Poster", "sourceurl": venue + "Evaluations_and_Datasets_Track",
                 "paper_url": "https://openreview.net/forum?id=0123456789", "id": 1234,
                 "name": "Formal paper", "authors": [{"fullname": "Public Author"}],
                 "keywords": ["Vision"], "decision": "Accept (Oral)", "virtualsite_url": "/virtual/2026/poster/1234"}
        rows = [event, dict(event, eventtype="Oral"), dict(event, sourceurl=venue + "Journal_Track", name="Invited")]
        rows.append(dict(event, id=9876, name="Journal paper", sourceurl="journal-track/NeurIPS_2026-Posters_TMLR.xlsx",
                         virtualsite_url="/virtual/2026/poster/9876", abstract="Journal abstract",
                         url="https://openreview.net/pdf?id=JrnlEF1234"))
        rows.append(dict(event, id=4567, name="Reproducibility paper", sourceurl="mlrc-2026",
                         virtualsite_url="/virtual/2026/poster/4567", abstract="Study abstract"))
        rows.append(dict(event, id=8888, name="Education grant", sourceurl="bridging-the-future"))
        cache = Mock()
        cache.get.return_value = (b'<li><strong>Reproducibility paper</strong></li>'
                                  b'<p><a href="https://openreview.net/forum?id=AbcdEF1234">TMLR</a></p>')
        cache.json.side_effect = lambda url: ({"count": len(rows), "results": rows} if "orals-posters" in url
                                               else {"1234": "Official separate abstract"})
        with tempfile.TemporaryDirectory() as directory, patch("scripts.sync_neurips_program.DATA", Path(directory)):
            target = Path(directory) / "neurips" / "2026" / "papers.jsonl"
            target.parent.mkdir(parents=True)
            target.write_text("")
            supplement(2026, cache)
            supplement(2026, cache)
            output = Path(directory) / "presentations" / "neurips-2026-papers.jsonl"
            paper, mlrc, journal = [json.loads(line) for line in output.read_text().splitlines()]
            self.assertEqual((journal["id"], journal["status"], journal["abstract"]),
                             ("journal-9876", "Journal Presentation", "Journal abstract"))
            self.assertEqual(journal["paper_url"], "https://openreview.net/forum?id=JrnlEF1234")
            self.assertEqual((mlrc["id"], mlrc["status"], mlrc["program_type"]),
                             ("journal-4567", "Journal Presentation", "MLRC 复现赛道 · TMLR"))
            self.assertEqual(mlrc["pdf_url"], "https://openreview.net/pdf?id=AbcdEF1234")
            self.assertEqual(mlrc["program_url"], "https://neurips.cc/virtual/2026/poster/4567")
            cache.get.assert_called_once()
        self.assertEqual((paper["status"], paper["program_type"], paper["abstract"]),
                         ("Oral", "Evaluations and Datasets Track", "Official separate abstract"))

    def test_historical_forum_is_restored_only_by_matching_official_acceptance(self):
        forum = "https://openreview.net/forum?id=cbbBD5fxYU"
        group = "https://openreview.net/group?id=NeurIPS.cc/2026/"
        archived = dict(id="cbbBD5fxYU", venue="neurips", year=2026, title="Historical paper",
                        paper_url=forum, status="Mirror only", program_type="Evaluations and Datasets Track",
                        abstract="Mirror abstract", source="Mirror", authors=[], ratings=[3])
        event = dict(id=23, name=archived["title"], sourceurl=group + "Evaluations_and_Datasets_Track",
                     eventtype="Poster", virtualsite_url="/virtual/2026/poster/23", paper_url=forum,
                     authors=[{"fullname": "Official Author"}], keywords=[], decision="Accept (Spotlight)",
                     abstract="Official abstract")
        cache = Mock()
        with tempfile.TemporaryDirectory() as folder, patch("scripts.sync_neurips_program.DATA", Path(folder)):
            snapshot = Path(folder) / "neurips/2026/papers.jsonl"
            output = Path(folder) / "presentations/neurips-2026-papers.jsonl"
            for path in (snapshot, output):
                path.parent.mkdir(parents=True)
                path.write_text(json.dumps(archived) + "\n")
            for candidate in (dict(event, name="Different paper"), dict(event, sourceurl=group + "Conference"),
                              dict(event, decision="Reject"), dict(event, virtualsite_url="/virtual/2026/poster/24"),
                              event, event):
                cache.json.side_effect = [{"count": 1, "results": [candidate]}, {}]
                supplement(2026, cache)
                if candidate is not event:
                    self.assertEqual(json.loads(output.read_text()), archived)
            rows = [archived.copy()]
            self.assertEqual(merge_program_papers("neurips", 2026, rows, output), 1)
            self.assertEqual(merge_program_papers("neurips", 2026, rows, output), 0)
            restored, = rows
            self.assertEqual((restored["id"], restored["ratings"], restored["status"], restored["authors"]),
                             (archived["id"], [3], "Spotlight", ["Official Author"]))
            self.assertEqual(restored["abstract"], "Official abstract")
            self.assertEqual(restored["abstract_url"], "https://neurips.cc" + event["virtualsite_url"])
            self.assertEqual(restored["pdf_url"], "https://openreview.net/pdf?id=cbbBD5fxYU")

    def test_scheduled_journal_invite_keeps_its_original_reading_id(self):
        forum = "https://openreview.net/forum?id=JrnlEF1234"
        announced = dict(id="journal-JrnlEF1234", title="Invited article", paper_url=forum,
                         status="Journal Presentation", program_type="TMLR · 受邀期刊展示（场次待核实）",
                         source="NeurIPS 官方期刊邀请名单", program_url="https://blog.neurips.cc/announcement/")
        event = dict(id=55, name=announced["title"], sourceurl="journal-track/NeurIPS_2026-Posters_TMLR.xlsx",
                     eventtype="Poster", virtualsite_url="/virtual/2026/poster/55", url=forum)
        cache = Mock()
        cache.json.side_effect = lambda url: {"count": 1, "results": [event]} if "orals-posters" in url else {}
        with tempfile.TemporaryDirectory() as folder, patch("scripts.sync_neurips_program.DATA", Path(folder)):
            snapshot = Path(folder) / "neurips/2026/papers.jsonl"
            program = Path(folder) / "presentations/neurips-2026-papers.jsonl"
            for path in (snapshot, program):
                path.parent.mkdir(parents=True)
                path.write_text(json.dumps(announced) + "\n")
            supplement(2026, cache)
            first = program.read_text()
            supplement(2026, cache)
            self.assertEqual(program.read_text(), first)
            saved, = map(json.loads, first.splitlines())
            self.assertEqual(saved["id"], announced["id"])
            self.assertEqual(saved["program_type"], "TMLR · 受邀期刊展示")
            self.assertEqual(saved["program_url"], "https://neurips.cc/virtual/2026/poster/55")

    def test_verified_published_title_preserves_forum_and_review_state(self):
        original = {"id": "a-forum", "title": "Submitted title", "abstract": "Draft.",
                    "authors": ["A"], "reviews": [{"id": "existing"}]}
        published = {**original, "previous_title": original["title"], "title": "Published title", "venue": "neurips",
                     "year": 2025, "abstract": "Final.", "authors": ["B", "A"], "doi": "10.1/example",
                     "abstract_url": "https://proceedings.neurips.cc/paper_files/paper/2025/hash/example",
                     "abstract_source": "NeurIPS 正式论文集", "program_type": "Main Conference Track"}
        rows = [original.copy()]
        with tempfile.TemporaryDirectory() as folder, patch("scripts.sync_library.DATA", Path(folder)):
            path = Path(folder) / "presentations/neurips-2025-papers.jsonl"
            path.parent.mkdir()
            path.write_text(json.dumps(published))
            self.assertEqual(merge_program_papers("neurips", 2025, rows), 1)
            self.assertEqual(merge_program_papers("neurips", 2025, rows), 0)
        paper, = rows
        self.assertEqual((paper["id"], paper["reviews"]), ("a-forum", [{"id": "existing"}]))
        self.assertEqual((paper["title"], paper["abstract"], paper["authors"]), ("Published title", "Final.", ["B", "A"]))
