import hashlib
import json
import socket
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.error import HTTPError, URLError

from scripts import sync_library as sync
from scripts import metadata_http
from scripts.backup_papers import backup, restore
from scripts.reconcile_journal_years import ALIAS_FILE, reconcile
from scripts.paper_venues import VENUES, YEARS, not_held, valid_dataset
from scripts.raw_sources import source_bytes
from scripts.sync_library import (
    Cache, backfill_keywords, base, crossref_paper, cvf, fill_springer_keywords, journal,
    matches_container, merge_program_papers, migrate_siggraph_program_topics, mirror, official_list, siggraph_program,
    siggraph_publication_coverage, springer_keywords, sync_one,
)
from scripts.build_library import conference_count_display, decision_counts, snapshot, write_json


class LibraryTests(unittest.TestCase):
    def test_old_year_refresh_retains_moved_papers_and_the_evidence_needed_after_restore(self):
        def article(number, year, stamp, abstract="Publisher abstract"):
            return {"DOI": f"10.1016/j.patcog.{number}", "title": [f"Article {number}"],
                    "author": [{"given": "Example", "family": "Author"}], "abstract": abstract,
                    "published": {"date-parts": [[year]]}, "deposited": {"timestamp": stamp}}

        batches = {2026: [article(1, 2026, 10), article(2, 2026, 10)],
                   2027: [article(1, 2027, 20), article(2, 2027, 20, "")]}

        def journal(cache, venue, year):
            url = f"https://api.crossref.org/journals/0031-3203/works?year={year}"
            raw = json.dumps({"message": {"items": batches[year]}}).encode()
            digest = hashlib.sha256(raw).hexdigest()
            path = cache.directory / hashlib.sha256(url.encode()).hexdigest()
            sync.preserve_previous_source(path, digest)
            path.write_bytes(raw)
            cache.sources.append({"url": url, "sha256": digest})
            return [crossref_paper(row, venue, year) for row in batches[year]
                    if row["published"]["date-parts"][0][0] == year], {}

        def rows(root, year):
            path = root / "library/pr" / str(year) / "papers.jsonl"
            return {row["doi"]: row for row in map(json.loads, path.read_text().splitlines())}

        with tempfile.TemporaryDirectory() as directory, patch.object(sync, "journal", side_effect=journal), \
                patch.object(sync, "build_report", return_value={}):
            root = Path(directory)
            with patch.multiple(sync, ROOT=root, DATA=root / "library"):
                sync_one("pr", 2026, {}, refresh=True)
                batches[2026] = [article(3, 2026, 20), article(1, 2027, 20)]
                for _ in range(2):
                    sync_one("pr", 2026, {}, refresh=True)
                sync.publish_catalog()
            old = rows(root, 2026)
            moved = "10.1016/j.patcog.1"
            pending = "10.1016/j.patcog.2"
            self.assertEqual(set(old), {moved, pending, "10.1016/j.patcog.3"})
            self.assertTrue(old[moved]["retained_publication"])
            self.assertEqual(old[pending]["abstract"], "Publisher abstract")

            archive, recovered = root / "backup.tar.gz", root / "recovered"
            backup(root, archive)
            restore(archive, recovered)
            with patch.multiple(sync, ROOT=recovered, DATA=recovered / "library"):
                sync_one("pr", 2027, {}, refresh=True)
                self.assertEqual(reconcile("pr", 2026, 2027), [moved])
                sync_one("pr", 2026, {}, refresh=True)
            self.assertEqual(rows(recovered, 2027)[moved]["id"], old[moved]["id"])
            self.assertEqual(set(rows(recovered, 2026)), {pending, "10.1016/j.patcog.3"})
            manifest = json.loads((recovered / "library/pr/2026/manifest.json").read_text())
            self.assertEqual(manifest["retained_publication_count"], 1)
            alias = json.loads((recovered / "library" / ALIAS_FILE).read_text())
            self.assertEqual((alias["doi"], alias["canonical_year"], alias["canonical_id"]),
                             (moved, 2027, old[moved]["id"]))

    def test_reconcile_journal_years_uses_newer_verified_deposit_and_preserves_reading_material(self):
        with tempfile.TemporaryDirectory() as directory:
            data = Path(directory) / "library"
            url = "https://api.crossref.org/journals/0031-3203/works?cursor=%2A"
            rows = {
                year: [dict(DOI=f"10.1016/j.patcog.{i}", title=[f"Paper {i}"],
                            published={"date-parts": [[year]]}, deposited={"timestamp": stamp},
                            author=[{"given": "Example", "family": "Researcher"}])
                       for i, stamp in enumerate(stamps, 1)]
                for year, stamps in ((2026, [10, 10, 20, 10]), (2027, [20, 20, 15, 20]))
            }
            link_directory = data / "paper-links"
            link_directory.mkdir(parents=True)
            for year, articles in rows.items():
                folder = data / "pr" / str(year)
                (folder / "raw").mkdir(parents=True)
                papers = [crossref_paper(article, "pr", year) for article in articles]
                if year == 2026:
                    papers[1]["abstract"] = "Abstract only available in the earlier snapshot."
                    paper = papers[3]
                    reading_link = {"related_source": {
                        "original_url": paper["paper_url"], "title": paper["title"],
                        "url": "https://example.org/project", "label": "Author project",
                    }}
                    link_records = {paper["id"]: reading_link}
                    write_json(link_directory / "pr-2026.json", link_records)
                raw = json.dumps({"message": {"items": articles}}).encode()
                (folder / "raw" / hashlib.sha256(url.encode()).hexdigest()).write_bytes(raw)
                sync.write_json(folder / "manifest.json", {
                    "venue": "pr", "year": year, "status": "available", "paper_count": len(articles),
                    "sha256": sync.write_papers(folder / "papers.jsonl", papers),
                    "sources": [{"url": url, "sha256": hashlib.sha256(raw).hexdigest()}],
                })
            with patch.multiple(sync, ROOT=Path(directory), DATA=data), patch.object(sync, "build_report", return_value={}):
                self.assertEqual(reconcile("pr", 2026, 2027), ["10.1016/j.patcog.1"])
                self.assertEqual(reconcile("pr", 2026, 2027), [])
                write_json(link_directory / "pr-2027.json", link_records)
                self.assertEqual(reconcile("pr", 2026, 2027), ["10.1016/j.patcog.4"])
            remaining = {p["doi"] for p in map(json.loads, (data / "pr/2026/papers.jsonl").read_text().splitlines())}
            self.assertEqual(remaining, {"10.1016/j.patcog.2", "10.1016/j.patcog.3"})
            aliases = [json.loads(line) for line in (data / ALIAS_FILE).read_text().splitlines()]
            self.assertEqual({alias["doi"] for alias in aliases}, {"10.1016/j.patcog.1", "10.1016/j.patcog.4"})
            for alias in aliases:
                self.assertEqual((alias["year"], alias["canonical_year"], alias["id"]), (2026, 2027, alias["canonical_id"]))

    def test_publishing_catalog_reconciles_coverage_after_a_journal_changes_year(self):
        policies = (sync.DATA / "review-coverage/policy-sources.json").read_text()
        paper = {"id": "paper", "status": "Published"}
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            data = root / "library"
            coverage = data / "review-coverage"
            coverage.mkdir(parents=True)
            (coverage / "policy-sources.json").write_text(policies)

            def write_year(year, rows):
                folder = data / "pr" / str(year)
                sync.write_json(folder / "manifest.json", {
                    "venue": "pr", "year": year, "status": "available",
                    "homepage": "https://example.org", "paper_count": len(rows),
                })
                (folder / "papers.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows))

            with patch.object(sync, "ROOT", root), patch.object(sync, "DATA", data):
                write_year(2026, [paper])
                write_year(2027, [])
                sync.publish_catalog()
                write_year(2026, [])
                write_year(2027, [paper])
                sync.publish_catalog()
            report = json.loads((coverage / "editions.json").read_text())
            counts = {entry["year"]: entry["papers"] for entry in report["editions"]}
            self.assertEqual(counts, {2026: 0, 2027: 1})
            self.assertEqual(report["totals"]["papers"], 1)

    def test_bmvc_proceedings_reads_authors_after_the_title_link(self):
        index = b'''<tr><td><strong>12</strong><br />
            Example title<br /></td><td><strong><a href="/proceedings/12/">Example title</a></strong><br />
            First Author (University); Second Author (Institute)<br />
            <a href="https://example.org/12/paper.pdf">PDF</a></td></tr>'''
        with tempfile.TemporaryDirectory() as directory, \
                patch.object(Cache, "get", side_effect=[index, b"<h3>Abstract</h3><p>Example abstract.</p>"]):
            paper, = official_list(Cache(Path(directory)), "bmvc", 2025)
        self.assertEqual(paper["authors"], ["First Author", "Second Author"])

    def test_accv_schedule_links_to_its_presentation_session(self):
        index = b'''<li class="paper" data-presentation-id="O2-1">
            <a href="https://openreview.net/forum?id=Abcdef1234">Oral paper</a></li>
            <li class="paper" data-presentation-id="P3-52">
            <a href="https://openreview.net/forum?id=Bcdefg1234">Poster paper</a></li>'''
        with tempfile.TemporaryDirectory() as directory, patch.object(Cache, "get", return_value=index):
            oral, poster = official_list(Cache(Path(directory)), "accv", 2026)
        program = "https://accv2026.org/conference-program/"
        self.assertEqual((oral["status"], oral["program_url"]), ("Oral", program + "#oral-2:~:text=O2-1"))
        self.assertEqual((poster["status"], poster["program_url"]), ("Poster", program + "#poster-3:~:text=P3-52"))

    def test_offline_sync_applies_title_corrections_without_other_supplements(self):
        venue, year, forum = "iclr", 2025, "Abcdef1234"
        url = f"https://openreview.net/forum?id={forum}"
        pdf = "https://proceedings.iclr.cc/paper_files/paper/2025/file/example-Paper-Conference.pdf"
        formula = r"$\begin{aligned}a:\\ b\end{aligned}$"
        publisher_title = rf"Published title:\\ {formula}"
        paper = base(venue, year, forum, "Submission title", url)
        paper.update(status="Poster", ratings=[6], rating_mean=6)
        raw = (json.dumps(paper) + "\n").encode()
        with tempfile.TemporaryDirectory() as folder, patch("scripts.sync_library.DATA", Path(folder)), \
                patch("scripts.sync_library.verified_links", return_value={}):
            directory = Path(folder) / venue / str(year)
            directory.mkdir(parents=True)
            source = directory / "papers.jsonl"
            source.write_bytes(raw)
            (directory / "manifest.json").write_text(json.dumps({
                "status": "available", "paper_count": 1, "sha256": hashlib.sha256(raw).hexdigest(),
            }))
            (directory / "program-titles.jsonl").write_text(json.dumps({
                "id": forum, "title": publisher_title, "aliases": ["Submission title"], "program_url": url, "pdf_url": pdf,
            }) + "\n")
            sync_one(venue, year, {})
            actual = source.read_bytes()
            sync_one(venue, year, {})
            self.assertEqual(source.read_bytes(), actual)
        self.assertEqual(json.loads(actual), {
            **paper, "title": f"Published title: {formula}",
            "title_aliases": ["Submission title", publisher_title], "pdf_url": pdf,
        })

    def test_proceedings_pdf_keeps_review_forum_from_the_previous_pdf(self):
        from scripts.sync_library import apply_program_titles

        forum = "Abcdef1234"
        url = "https://iclr.cc/virtual/2025/poster/42"
        pdf = "https://proceedings.iclr.cc/paper_files/paper/2025/file/example-Paper-Conference.pdf"
        paper = dict(base("iclr", 2025, forum, "Conference paper", url),
                     pdf_url=f"https://openreview.net/pdf?id={forum}")
        foreign = dict(paper, pdf_url="https://openreview.net/pdf?id=OtherTest1")
        correction = dict(id=forum, title=paper["title"], program_url=url, aliases=[], pdf_url=pdf)
        with tempfile.TemporaryDirectory() as folder:
            directory = Path(folder)
            (directory / "program-titles.jsonl").write_text(json.dumps(correction) + "\n")
            apply_program_titles(directory, [paper, foreign])
            self.assertEqual(apply_program_titles(directory, [paper, foreign]), 0)
        self.assertEqual((paper["pdf_url"], paper["review_forum_id"]), (pdf, forum))
        self.assertNotIn("review_forum_id", foreign)

    def test_proceedings_index_uses_the_published_track_for_each_pdf(self):
        from scripts.sync_iclr_proceedings_links import proceedings_entries

        publisher = "https://proceedings.neurips.cc"
        tracks = {"Conference": "a" * 32, "Datasets_and_Benchmarks_Track": "b" * 32,
                  "Position_Paper_Track": "c" * 32}
        cards = [
            f'<div class="paper-content"><a title="paper title" '
            f'href="/paper_files/paper/2025/hash/{identifier}-Abstract-{track}.html">{track}</a>'
            '<p class="paper-authors">Alice Example, Bob Example</p></div>'
            for track, identifier in tracks.items()
        ]
        index = ("3 papers" + "".join(cards)).encode()
        entries = proceedings_entries(index, 2025, publisher, tracks)
        self.assertEqual(set(entries), set(tracks.values()))
        for track, identifier in tracks.items():
            self.assertEqual(entries[identifier][2],
                             f"{publisher}/paper_files/paper/2025/file/{identifier}-Paper-{track}.pdf")
        with self.assertRaisesRegex(ValueError, "Incomplete"):
            proceedings_entries(index.replace(b"3 papers", b"4 papers"), 2025, publisher, tracks)

    def test_proceedings_abstract_requires_agreement_on_article_and_pdf(self):
        from scripts.sync_iclr_proceedings_links import verify_abstract

        page = "https://proceedings.iclr.cc/abstract"
        pdf = "https://proceedings.iclr.cc/file.pdf"
        abstract = ("The proposed model estimates depth from a sequence of images using temporal consistency. "
                    "We compare the estimated depth with calibrated measurements and report the effect of changing "
                    "the sampling interval, the camera trajectory, and the amount of motion blur in each test case. "
                    "The results include a separate evaluation for recordings captured outdoors.")
        paper = {"title": "Depth from video", "abstract": abstract}

        def document(title, text, url=pdf):
            return (f'<meta name="citation_title" content="{title}">'
                    f'<meta name="citation_pdf_url" content="{url}">'
                    f'<p class="paper-abstract">{text}</p>').encode()

        proof = verify_abstract(paper, page, pdf, document(paper["title"], abstract))
        self.assertEqual(proof["abstract_similarity"], 1.0)
        self.assertIsNone(verify_abstract(paper, page, pdf, document("Another title", abstract)))
        self.assertIsNone(verify_abstract(paper, page, pdf, document(paper["title"], abstract, page)))
        self.assertIsNone(verify_abstract(paper, page, pdf, document(paper["title"], "Short abstract")))

    def test_program_author_correction_requires_matching_title_url_and_previous_roster(self):
        url = "https://neurips.cc/virtual/2026/poster/42"
        paper = dict(base("neurips", 2026, "forum-id", "Conference paper", url),
                     authors=["Bo Example", "A. Example"])
        correction = dict(id=paper["id"], title=paper["title"], program_url=url,
                          previous_authors=paper["authors"], authors=["Bo Example", "Alice Example"])
        later = dict(paper, authors=["Bo Example", "Alice M. Example"])
        other_title = dict(paper, title="Unrelated paper")
        other_link = dict(paper, paper_url="https://neurips.cc/virtual/2026/poster/43")
        with tempfile.TemporaryDirectory() as folder:
            directory = Path(folder)
            (directory / "program-authors.jsonl").write_text(json.dumps(correction) + "\n")
            self.assertEqual(sync.apply_program_authors(directory, [paper, later, other_title, other_link]), 1)
            self.assertEqual(sync.apply_program_authors(directory, [paper]), 0)
        self.assertEqual(paper["authors"], correction["authors"])
        self.assertEqual(later["authors"], ["Bo Example", "Alice M. Example"])
        self.assertEqual(other_title["authors"], correction["previous_authors"])
        self.assertEqual(other_link["authors"], correction["previous_authors"])

    def test_program_author_correction_can_match_publisher_doi(self):
        doi = "10.1109/icassp.test"
        program = "https://www.cmsworkshops.com/ICASSP2026/view_paper.php?PaperNum=12708&bare=1"
        paper = dict(base("icassp", 2026, "paper-id", "Conference paper", f"https://doi.org/{doi}"),
                     doi=doi, authors=["å Peizhuang Cong", "Wendong Wang"])
        correction = dict(id=paper["id"], title=paper["title"], doi=doi, program_url=program,
                          previous_authors=paper["authors"], authors=["Peizhuang Cong", "Wendong Wang"])
        other = dict(paper, doi="10.1109/icassp.other")
        with tempfile.TemporaryDirectory() as folder:
            directory = Path(folder)
            (directory / "program-authors.jsonl").write_text(json.dumps(correction) + "\n")
            self.assertEqual(sync.apply_program_authors(directory, [paper, other]), 1)
            self.assertEqual(sync.apply_program_authors(directory, [paper]), 0)
        self.assertEqual(paper["authors"], correction["authors"])
        self.assertEqual(other["authors"], correction["previous_authors"])

    def test_offline_sync_updates_program_scope_without_changing_papers(self):
        venue, year = "acmmm", 2026
        paper = base(venue, year, "record1", "Conference paper", "https://example.org/paper")
        raw = (json.dumps(paper) + "\n").encode()
        with tempfile.TemporaryDirectory() as folder, patch("scripts.sync_library.DATA", Path(folder)), \
                patch("scripts.sync_library.verified_links", return_value={}):
            root = Path(folder)
            directory = root / venue / str(year)
            directory.mkdir(parents=True)
            source = directory / "papers.jsonl"
            source.write_bytes(raw)
            manifest = directory / "manifest.json"
            manifest.write_text(json.dumps({
                "status": "available", "paper_count": 1, "sha256": hashlib.sha256(raw).hexdigest(),
                "coverage_note": "Outdated statistics",
            }))
            supplement = root / "presentations/acmmm-2026-papers.jsonl"
            supplement.parent.mkdir()
            supplement.touch()
            sync_one(venue, year, {})
            self.assertEqual(source.read_bytes(), raw)
            self.assertEqual(json.loads(manifest.read_text())["coverage_note"],
                             sync.program_metadata(venue, year)["coverage_note"])

    def test_accv_official_program_keeps_presentation_status_after_sync(self):
        oral = '''<li class="paper" data-presentation-id="O1-1"><a href="https://openreview.net/forum?id=OralForum1">Oral paper</a>
            <div class="paper-authors">Rafał Scherer; Second Author</div></li>'''
        poster = '''<li class="paper" data-presentation-id="P1-1"><a href="https://openreview.net/forum?id=PosterFor1">Poster paper</a></li>'''
        legacy = '''<li class="paper"><a href="https://openreview.net/forum?id=LegacyFor1">Legacy paper</a></li>'''
        # An oral repeats in the poster session with its original oral identifier.
        schedule = (oral + poster + oral + legacy).encode()
        roster = b'''<table><tr><th>PAPER ID</th><th>PAPER TITLE</th><th>AUTHORS</th></tr>
            <tr><td>1</td><td>Earlier oral title</td><td>Rafal Scherer, Second Author</td></tr>
            <tr><td>2</td><td>Poster paper</td><td>Third Author</td></tr>
            <tr><td>3</td><td>Legacy paper</td><td>Fourth Author</td></tr>
            <tr><td>4</td><td>Unscheduled paper</td><td>Fifth Author</td></tr></table>'''
        rescheduled = (oral + poster + '''<li class="paper" data-presentation-id="P1-2">
            <a href="https://openreview.net/forum?id=NewestFor1">Unscheduled paper</a></li>''').encode()
        conflicting = roster.replace(b"Rafal Scherer", b"Another Author")
        with tempfile.TemporaryDirectory() as temporary, patch("scripts.sync_library.DATA", Path(temporary)), \
                patch("scripts.sync_library.Cache.get",
                      side_effect=[schedule, roster, rescheduled, roster, schedule, b"<table></table>",
                                   rescheduled, conflicting, schedule, roster,
                                   schedule, roster.replace(b"Fifth Author", b"Different Author")]) as get:
            folder = Path(temporary) / "accv/2026"
            folder.mkdir(parents=True)
            (folder / "program-titles.jsonl").write_text(json.dumps({
                "id": "OralForum1", "title": "Oral paper", "aliases": ["Earlier oral title"],
                "program_url": "https://openreview.net/forum?id=OralForum1",
            }) + "\n")
            sync_one("accv", 2026, {"paths": []}, refresh=True)
            raw = (folder / "papers.jsonl").read_bytes()
            self.assertTrue(json.loads((folder / "manifest.json").read_text())["official_coverage_verified"])
            self.assertEqual([call.args[0] for call in get.call_args_list], [
                "https://accv2026.org/conference-program/", "https://accv2026.org/accepted-papers/",
            ])
            sync_one("accv", 2026, {"paths": []}, refresh=True)
            updated = (folder / "papers.jsonl").read_bytes()
            rescheduled_papers = {p["id"]: p for p in map(json.loads, updated.splitlines())}
            self.assertEqual(set(rescheduled_papers), {p["id"] for p in map(json.loads, raw.splitlines())})
            self.assertEqual(rescheduled_papers["accv-2026-accepted-4"]["status"], "Poster")
            self.assertEqual(rescheduled_papers["LegacyFor1"]["status"], "Accepted")
            self.assertEqual(rescheduled_papers["LegacyFor1"]["pdf_url"], "https://openreview.net/pdf?id=LegacyFor1")
            sync_one("accv", 2026, {"paths": []}, refresh=True)
            self.assertEqual((folder / "papers.jsonl").read_bytes(), updated)
            self.assertTrue((folder / "refresh-error.json").is_file())
            sync_one("accv", 2026, {"paths": []}, refresh=True)
            self.assertEqual((folder / "papers.jsonl").read_bytes(), updated)
            self.assertIn("Conflicting ACCV author lists", (folder / "refresh-error.json").read_text())
            sync_one("accv", 2026, {"paths": []}, refresh=True)
            listed = {p["id"]: p for p in map(json.loads, (folder / "papers.jsonl").read_text().splitlines())}
            restored = listed["accv-2026-accepted-4"]
            self.assertEqual(restored["status"], "Accepted")
            self.assertEqual(restored["paper_url"], "https://openreview.net/forum?id=NewestFor1")
            self.assertEqual(restored["pdf_url"], "https://openreview.net/pdf?id=NewestFor1")
            sync_one("accv", 2026, {"paths": []}, refresh=True)
            changed = {p["id"]: p for p in map(json.loads, (folder / "papers.jsonl").read_text().splitlines())}
            self.assertEqual(changed["accv-2026-accepted-4"]["authors"], ["Different Author"])
            self.assertTrue(changed["accv-2026-accepted-4"]["paper_url"].startswith(
                "https://accv2026.org/accepted-papers/"))
            papers = {p["id"]: p for p in map(json.loads, raw.splitlines())}
        self.assertEqual({key: row["status"] for key, row in papers.items()},
                         {"OralForum1": "Oral", "PosterFor1": "Poster", "LegacyFor1": "Accepted",
                          "accv-2026-accepted-4": "Accepted"})
        self.assertEqual(papers["OralForum1"]["authors"], ["Rafał Scherer", "Second Author"])
        self.assertEqual(papers["PosterFor1"]["authors"], ["Third Author"])
        self.assertEqual(papers["accv-2026-accepted-4"]["pdf_url"], "")

    def test_catalog_resolves_existing_iclr_edition_without_reporting_zero(self):
        from scripts import sync_library
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            library = root / "library"
            nested = library / "iclr/2027"
            nested.mkdir(parents=True)
            (nested / "manifest.json").write_text('{"status":"existing","local_path":"iclr2027","paper_count":0}')
            native = root / "iclr2027"
            native.mkdir()
            (native / "manifest.json").write_text(json.dumps({
                "paper_count": 12, "papers_without_abstract": 2, "papers_without_ratings": 3,
                "provenance": {"source": "papercopilot"},
            }))
            with patch.object(sync_library, "ROOT", root), patch.object(sync_library, "DATA", library):
                sync_library.write_catalog()
            entry = json.loads((library / "catalog.json").read_text())["datasets"][0]
            self.assertEqual((entry["paper_count"], entry["abstract_count"], entry["scored_count"]), (12, 10, 9))
            self.assertIsNone(entry["author_count"])
            reference = json.loads((nested / "manifest.json").read_text())
            self.assertEqual(reference["paper_count"], 12)
            self.assertIsNone(reference["keyword_count"])
            self.assertEqual(entry["manifest_sha256"], hashlib.sha256((nested / "manifest.json").read_bytes()).hexdigest())
            raw = json.dumps([{"id": "main", "author": "A", "keywords": "vision"},
                              {"id": "workshop", "author": "B", "keywords": "other"}]).encode()
            (native / "raw").mkdir()
            (native / "raw/papercopilot.json").write_bytes(raw)
            (native / "papers.jsonl").write_text('{"id":"main"}\n')
            manifest = json.loads((native / "manifest.json").read_text())
            manifest.update(paper_count=1, papers_without_abstract=0, papers_without_ratings=0)
            manifest["provenance"]["sha256"] = hashlib.sha256(raw).hexdigest()
            (native / "manifest.json").write_text(json.dumps(manifest))
            with patch.object(sync_library, "ROOT", root), patch.object(sync_library, "DATA", library):
                sync_library.sync_one("iclr", 2027, {})
                sync_library.write_catalog()
            entry = json.loads((library / "catalog.json").read_text())["datasets"][0]
            self.assertEqual((entry["author_count"], entry["keyword_count"]), (1, 1))
            reference = json.loads((nested / "manifest.json").read_text())
            for key in ("paper_count", "abstract_count", "scored_count", "author_count", "keyword_count", "source_manifest"):
                self.assertEqual(reference[key], entry[key])

    def test_official_program_merge_distinguishes_same_title_papers_by_doi(self):
        original = {"id": "original", "title": "Shared title", "doi": "10.1/one"}
        papers = [original.copy()]
        additions = [
            {**original, "id": "separate", "doi": "10.1/two"},
            {**original, "id": "republished", "title": "Alternate spelling"},
            {**original, "id": "ambiguous", "doi": ""},
        ]
        with tempfile.TemporaryDirectory() as folder, patch("scripts.sync_library.DATA", Path(folder)):
            path = Path(folder) / "presentations/icassp-2026-papers.jsonl"
            path.parent.mkdir()
            path.write_text("\n".join(json.dumps(dict(p, venue="icassp", year=2026)) for p in additions))
            self.assertEqual(merge_program_papers("icassp", 2026, papers), 1)
            self.assertEqual(merge_program_papers("icassp", 2026, papers), 0)
        self.assertEqual([p["id"] for p in papers], ["original", "separate"])

    def test_icassp_program_only_poster_keeps_id_and_is_excluded_from_decisions(self):
        poster = {"id": "icassp-2026-program-14249", "title": "Program poster",
                  "status": "Poster", "program_type": "海报 · 仅见于官方日程"}
        published = {**poster, "id": "published", "doi": "10.1/published"}
        papers = [poster.copy(), published.copy()]
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "program.jsonl"
            path.write_text("\n".join(json.dumps(dict(p, venue="icassp", year=2026, status="Poster (program only)"))
                                      for p in papers))
            self.assertEqual(merge_program_papers("icassp", 2026, papers, path), 1)
            self.assertEqual(merge_program_papers("icassp", 2026, papers, path), 0)
        self.assertEqual(papers, [{**poster, "status": "Poster (program only)"}, published])
        self.assertEqual(decision_counts(papers)["acceptedPaperCount"], 1)

    def test_program_abstract_source_applies_only_to_its_existing_record(self):
        url = "https://cvpr.thecvf.com/virtual/2026/poster/36715"
        scheduled = {"id": "scheduled", "title": "Scheduled", "paper_url": url, "abstract": "Same abstract"}
        published = {**scheduled, "id": "published", "title": "Published", "paper_url": "https://openaccess.thecvf.com/paper"}
        papers = [scheduled.copy(), published.copy()]
        provenance = {"abstract_source": "CVPR 官方展示页摘要", "abstract_url": url}
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "program.jsonl"
            path.write_text("\n".join(json.dumps({**p, **provenance, "venue": "cvpr", "year": 2026})
                                      for p in papers))
            self.assertEqual(merge_program_papers("cvpr", 2026, papers, path), 1)
            self.assertEqual(merge_program_papers("cvpr", 2026, papers, path), 0)
        self.assertEqual(papers, [{**scheduled, **provenance}, published])

    def test_wacv_old_roster_entry_keeps_abstract_and_leaves_current_acceptances(self):
        poster = {"id": "poster", "title": "Earlier poster", "status": "Poster", "abstract": "Cached abstract",
                  "source": "WACV 2027 官方录用名单", "program_url": "https://wacv.thecvf.com/virtual/2027/poster/123"}
        published = {**poster, "id": "published", "source": "CVF 官方公开论文集", "status": "Published"}
        papers = [poster.copy(), published.copy()]
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "program.jsonl"
            path.write_text("\n".join(json.dumps(dict(p, venue="wacv", year=2027, status="Unknown", abstract="",
                                                      unavailable_paper_url=p["program_url"])) for p in papers))
            self.assertEqual(merge_program_papers("wacv", 2027, papers, path), 1)
            self.assertEqual(merge_program_papers("wacv", 2027, papers, path), 0)
        self.assertEqual(papers, [{**poster, "status": "Unknown", "unavailable_paper_url": poster["program_url"]}, published])
        self.assertEqual(decision_counts(papers)["acceptedPaperCount"], 1)

    def test_wacv_relisted_poster_restores_the_verified_event_link(self):
        url = "https://wacv.thecvf.com/virtual/2027/poster/123"
        previous = {**base("wacv", 2027, "stable-id", "Earlier poster", url), "status": "Unknown",
                    "source": "WACV 2027 官方录用名单", "program_url": url,
                    "unavailable_paper_url": url, "abstract": "Cached abstract",
                    "program_type": "曾列于官方录取名单 · 原论文页已下线"}
        papers = [previous.copy()]
        current = {k: v for k, v in previous.items() if k not in {"unavailable_paper_url", "program_type"}}
        current.update(status="Poster", abstract="")
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "program.jsonl"
            path.write_text(json.dumps({**current, "program_url": url + "4"}) + "\n")
            self.assertEqual(merge_program_papers("wacv", 2027, papers, path), 1)
            self.assertEqual(papers[0]["status"], "Unknown")
            self.assertEqual(papers[0]["unavailable_paper_url"], url)
            papers[0]["program_url"] = url
            path.write_text(json.dumps(current) + "\n")
            self.assertEqual(merge_program_papers("wacv", 2027, papers, path), 1)
            self.assertEqual(merge_program_papers("wacv", 2027, papers, path), 0)
        self.assertEqual(papers, [{**current, "abstract": previous["abstract"]}])

    def test_wacv_verified_author_roster_corrects_schedule_without_overwriting_proceedings(self):
        url = "https://wacv.thecvf.com/virtual/2027/poster/123"
        scheduled = dict(base("wacv", 2027, "stable-id", "Conference paper", url),
                         authors=["A. Example"], source="WACV 2027 官方录用名单",
                         program_url=url, status="Poster")
        correction = dict(scheduled, authors=["Alice Example"],
                          authors_source="https://wacv.thecvf.com/Conferences/2027/AcceptedPapers")
        published = dict(scheduled, authors=["Alice M. Example"], source="CVF 官方公开论文集")
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "wacv-2027-papers.jsonl"
            path.write_text(json.dumps(correction) + "\n")
            self.assertEqual(merge_program_papers("wacv", 2027, [scheduled], path), 1)
            self.assertEqual(merge_program_papers("wacv", 2027, [scheduled], path), 0)
            self.assertEqual(merge_program_papers("wacv", 2027, [published], path), 0)
        self.assertEqual(scheduled["authors"], ["Alice Example"])
        self.assertEqual(published["authors"], ["Alice M. Example"])

    def test_wacv_proceedings_refresh_retains_ids_and_does_not_relink_retired_posters(self):
        venue, year = "wacv", 2027
        author = ["Example Author"]
        program_url = "https://wacv.thecvf.com/virtual/2027/poster/123"
        cvf_url = "https://openaccess.thecvf.com/content/WACV2027/html/record.html"
        pdf_url = "https://openaccess.thecvf.com/content/WACV2027/papers/record.pdf"
        earlier = dict(base(venue, year, "stable-id", "Updated schedule title", program_url),
                       authors=author, source="WACV 2027 官方录用名单", status="Poster",
                       previous_title="Earlier schedule title", program_url=program_url)
        retired = dict(base(venue, year, "retired-id", "Retired poster", program_url + "4"),
                       authors=author, source=earlier["source"], status="Unknown", program_url=program_url + "4",
                       unavailable_paper_url=program_url + "4", program_type="旧日程")
        published = dict(base(venue, year, "cvf-id", earlier["previous_title"], cvf_url),
                         authors=author, source="CVF 官方公开论文集", pdf_url=pdf_url)
        recovered = dict(base(venue, year, "cvf-retired", retired["title"], cvf_url + "?second"),
                         authors=author, source=published["source"], abstract="Published abstract")
        with tempfile.TemporaryDirectory() as folder, patch.object(sync, "DATA", Path(folder)), \
                patch.object(sync, "cvf", return_value=[published, recovered]), \
                patch.object(sync, "mirror", side_effect=AssertionError("WACV must use the official proceedings")), \
                patch.object(sync, "verified_links", return_value={}):
            data = Path(folder)
            program = data / "presentations/wacv-2027-papers.jsonl"
            program.parent.mkdir()
            program.write_text("\n".join(map(json.dumps, (earlier, retired))))
            abstracts = data / "abstracts/wacv-2027.jsonl"
            abstracts.parent.mkdir()
            abstracts.write_text(json.dumps(dict(id=earlier["id"], title=earlier["title"],
                                                 abstract="Cached schedule abstract", abstract_source="官方日程摘要",
                                                 abstract_url=program_url)) + "\n")
            edition = data / "wacv/2027"
            edition.mkdir(parents=True)
            (edition / "program-titles.jsonl").write_text(json.dumps(dict(id=earlier["id"], title=earlier["title"],
                      aliases=[earlier["previous_title"]], program_url=program_url)) + "\n")

            sync_one(venue, year, {}, refresh=True)
            manifest = json.loads((edition / "manifest.json").read_text())
            self.assertEqual(manifest["paper_count"], 2)
            self.assertEqual(manifest["source_label"], published["source"])
            records = edition / "papers.jsonl"
            original = records.read_bytes()
            rows = {row["id"]: row for row in map(json.loads, original.splitlines())}
            self.assertEqual(set(rows), {"stable-id", "retired-id"})
            first = rows["stable-id"]
            self.assertEqual(first["previous_paper_url"], program_url)
            self.assertEqual(first["title"], earlier["previous_title"])
            self.assertEqual(first["title_aliases"], [earlier["title"]])
            self.assertEqual((first["status"], first["program_url"], first["pdf_url"]), ("Poster", program_url, pdf_url))
            self.assertEqual(first["abstract"], "Cached schedule abstract")
            self.assertEqual(first["abstract_url"], program_url)
            second = rows["retired-id"]
            self.assertEqual(second["previous_paper_url"], retired["paper_url"])
            self.assertEqual(second["status"], "Published")
            self.assertFalse({"program_url", "unavailable_paper_url", "program_type"} & second.keys())
            sync_one(venue, year, {})
            self.assertEqual(records.read_bytes(), original)

    def test_wacv_proceedings_matches_require_a_unique_roster_and_id(self):
        previous = dict(id="stable", title="New title", previous_title="Old title", authors=["Example Author"])
        papers = [dict(id="one", title="Old title", authors=previous["authors"]),
                  dict(id="two", title="New title", authors=previous["authors"]),
                  dict(id="three", title="New title", authors=["Different Author"])]
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "program.jsonl"
            path.write_text(json.dumps(previous) + "\n")
            sync.retain_program_ids(papers, path)
            self.assertEqual([p["id"] for p in papers], ["one", "two", "three"])
            sync.retain_program_ids(papers[1:], path)
            self.assertEqual([p["id"] for p in papers], ["one", "stable", "three"])

    def test_acm_proceedings_refresh_keeps_the_scheduled_paper_and_author_manuscript(self):
        venue, year = "acmmm", 2026
        program_url = "https://2026.acmmm.org/site/technical-programme.html#entry-session-80"
        scheduled = dict(base(venue, year, "acmmm-2026-mfp42", "Scheduled paper", program_url),
                         source="ACM MM 2026 官方 Technical Programme", authors=["Example Author"],
                         program_url=program_url, status="Accepted")
        doi = "10.1145/3767308.3836000"
        published = crossref_paper({"DOI": doi, "title": [scheduled["title"]],
                                    "author": [{"given": "Example", "family": "Author"}]}, venue, year)
        arxiv_url = "https://arxiv.org/abs/2601.00001v1"
        links = {scheduled["id"]: {"arxiv_url": arxiv_url, "arxiv_title": scheduled["title"],
                                   "arxiv_author_roster_hash": sync.roster_signature(scheduled["authors"])}}
        with tempfile.TemporaryDirectory() as folder, patch.object(sync, "DATA", Path(folder)), \
                patch.object(sync, "mirror", return_value=[]), \
                patch.object(sync, "conference_crossref", return_value=([published], {})), \
                patch.object(sync, "verified_links", return_value=links):
            program = Path(folder) / "presentations/acmmm-2026-papers.jsonl"
            program.parent.mkdir()
            program.write_text(json.dumps(scheduled) + "\n")
            sync_one(venue, year, {}, refresh=True)
            paper = json.loads((Path(folder) / "acmmm/2026/papers.jsonl").read_text())
            self.assertEqual(paper["id"], scheduled["id"])
            self.assertEqual((paper["doi"], paper["status"], paper["arxiv_url"]), (doi, "Published", arxiv_url))
            self.assertEqual(paper["paper_url"], "https://doi.org/" + doi)
            self.assertEqual(paper["previous_paper_url"], program_url)
            self.assertEqual(paper["program_url"], program_url)

    def test_publication_merge_keeps_verified_preprint_title_searchable(self):
        paper = dict(base("cvpr", 2025, "stable", "Program title", "https://example.com/paper"),
                     authors=["Example Author"], title_aliases=["Earlier preprint"])
        publication = dict(paper, title="Proceedings title", previous_title=paper["title"], doi="10.1109/example")
        arxiv_url = "https://arxiv.org/abs/2505.01234v1"
        source = {"arxiv_title": paper["title"], "arxiv_url": arxiv_url,
                  "arxiv_author_roster_hash": sync.roster_signature(paper["authors"])}
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "publications.jsonl"
            path.write_text(json.dumps(publication) + "\n")
            self.assertEqual(merge_program_papers("cvpr", 2025, [paper], path), 1)
            self.assertEqual(merge_program_papers("cvpr", 2025, [paper], path), 0)
        with patch.object(sync, "verified_links", return_value={paper["id"]: source}):
            sync.repair_mirror_links("cvpr", 2025, [paper])
        self.assertEqual(paper["title_aliases"], ["Earlier preprint", "Program title"])
        self.assertEqual(paper["arxiv_url"], arxiv_url)

    def test_ijcv_keywords_use_the_visible_list_and_require_exact_doi(self):
        doi = "10.1007/s11263-026-02801-7"
        page = (f'<meta name="citation_doi" content="{doi}"/>'
                '<script type="application/ld+json">{"keywords":["Vision","Computer Imaging"]}</script>'
                '<h3 class="c-article__sub-heading">Keywords</h3>'
                '<ul class="c-article-subject-list"><li><a>Image &amp; Video</a></li>'
                '<li><span>Diffusion Models</span></li></ul>')
        self.assertEqual(springer_keywords(page, doi), "Image & Video;Diffusion Models")
        self.assertEqual(springer_keywords(page, "10.1007/s11263-026-02789-0"), "")
        self.assertEqual(springer_keywords(page.split("<h3")[0], doi), "")

    def test_eccv_keyword_chapter_match_normalizes_spacing_and_requires_unique_title(self):
        book = "https://link.springer.com/book/10.1007/978-3-032-36984-0"
        doi = "10.1007/978-3-032-36984-0_12"
        chapter = "https://link.springer.com/chapter/" + doi
        title = "Image &amp;#xa0; Restoration"
        paper = {"title": title, "authors": ["Test Writer"], "keywords": ""}

        class Cache:
            pages = {
                book: f'<a href="/chapter/{doi}">ImageRestoration</a>',
                chapter: (f'<meta name="citation_doi" content="{doi}">'
                          '<meta name="citation_title" content="Image Restoration">'
                          '<meta name="citation_author" content="Writer, Test">'
                          '<h3>Keywords</h3><ul class="c-article-subject-list"><li>Denoising</li></ul>'),
            }

            def get(self, url):
                return self.pages[url].encode()

        cache = Cache()
        normal = dict(paper)
        self.assertEqual(fill_springer_keywords(cache, [normal], "eccv", 2026), 1)
        self.assertEqual((normal["keywords"], normal["keywords_source"]), ("Denoising", chapter))
        self.assertEqual(fill_springer_keywords(cache, [{**paper, "authors": ["Different Writer"]}], "eccv", 2026), 0)
        abstract = ("We evaluate the same restoration pipeline under four degradation settings. "
                    "Each experiment uses controlled noise and compression across image datasets. "
                    "The results are reported across multiple baselines using reconstruction error. "
                    "Ablations vary the amount of training data and the order of model components. "
                    "The pipeline improves recovery for high-frequency details while retaining stable performance. "
                    "We use the same datasets for all variants.")
        cache.pages[chapter] += '<meta name="citation_author" content="Reader, Example">'
        cache.pages[chapter] += f'<div id="Abs1-content"><p>{abstract}</p></div>'
        variant = {**paper, "authors": ["Test R Writer", "Example Reader"], "abstract": abstract}
        self.assertEqual(fill_springer_keywords(cache, [{**variant, "abstract": "Unrelated work" * 40}], "eccv", 2026), 0)
        self.assertEqual(fill_springer_keywords(cache, [{**variant, "authors": ["Test R Writer", "Another Person"]}], "eccv", 2026), 0)
        self.assertEqual(fill_springer_keywords(cache, [variant], "eccv", 2026), 1)
        cache.pages[book] += '<a href="/chapter/10.1007/978-3-032-36984-0_13">Image Restoration</a>'
        self.assertEqual(fill_springer_keywords(cache, [paper], "eccv", 2026), 0)

    def test_keyword_backfill_accepts_older_manifest_and_preserves_other_fields(self):
        with tempfile.TemporaryDirectory() as folder:
            dataset = Path(folder) / "ijcv/2025"
            dataset.mkdir(parents=True)
            paper = {"id": "a", "title": "Example", "abstract": "Summary", "keywords": ""}
            old = json.dumps(paper).encode() + b"\n"
            (dataset / "papers.jsonl").write_bytes(old)
            (dataset / "manifest.json").write_text(json.dumps(
                {"sha256": hashlib.sha256(old).hexdigest(), "keyword_count": 0, "sources": []}))

            def fill(cache, papers, venue, year):
                url = "https://link.springer.com/article/10.1007/s11263-025-02489-1"
                cache.sources.append({"url": url})
                cache.attempted_sources.append(url)
                papers[0].update(keywords="Example Topic", keywords_source=url)
                return 1

            with patch("scripts.sync_library.DATA", Path(folder)), patch("scripts.sync_library.fill_springer_keywords", side_effect=fill):
                backfill_keywords("ijcv", 2025)
            result = (dataset / "papers.jsonl").read_bytes()
            updated = json.loads(result)
            self.assertEqual({field: updated[field] for field in paper if field != "keywords"},
                             {field: paper[field] for field in paper if field != "keywords"})
            self.assertEqual(updated["keywords"], "Example Topic")
            manifest = json.loads((dataset / "manifest.json").read_text())
            self.assertEqual(manifest["keyword_count"], 1)
            self.assertEqual(manifest["sha256"], hashlib.sha256(result).hexdigest())

    def test_siggraph_mirror_does_not_mix_posters_or_invited_tog_presentations(self):
        class Cache:
            def get(self, url):
                return json.dumps([{"id": status, "title": status, "status": status,
                                    "author": "Alice Li", "url_paper": "https://s2025.conference-schedule.org/presentation/?id=papers_1"}
                                   for status in ["Technical Paper", "Poster", "TOG Paper"]]).encode()
        rows = mirror(Cache(), "siggraph", 2025, {"sha": "commit", "paths": {"siggraph/siggraph2025.json"}})
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["status"], "Accepted")
        self.assertEqual(rows[0]["authors"], ["Alice Li"])
        self.assertEqual(rows[0]["ratings"], [])
        self.assertIn("conference-schedule.org", rows[0]["paper_url"])

    def test_siggraph_official_program_deduplicates_and_uses_public_descriptions(self):
        class Cache:
            def get(self, url):
                if "view_all" in url:
                    row = '<tr ssid="papers_1"><td><a data-link-type="program.papers_1.presentation" href="/presentation/?id=papers_1&amp;sess=sess1">A &amp; B</a><div class="presenter-name"><a>Alice Li</a></div></td></tr>'
                    return (row + row + '<tr ssid="paperstog_2"><td>Invited TOG</td></tr><tr ssid="pos_3"><td>Poster</td></tr>').encode()
                if "presentation" in url:
                    return b'<span class="abstract">Public <b>description</b>.</span></div><div class="keyword tag-group-list tag_group108"><div class="program-track ptrack1">Rendering</div></div></div></span><a href="https://doi.org/10.1145/REAL">Paper</a>'
                return b'<div source="/wp-content/linklings_snippets/wp_program_view_all_2026-07-20.txt?v=1"></div>'
        rows = siggraph_program(Cache(), 2026)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["title"], "A & B")
        self.assertEqual(rows[0]["abstract"], "Public description.")
        self.assertEqual(rows[0]["keywords"], "")
        self.assertEqual(rows[0]["program_topics"], ["Rendering"])
        self.assertEqual(rows[0]["authors"], ["Alice Li"])
        self.assertIn("id=papers_1&sess=sess1", rows[0]["program_url"])
        self.assertEqual(rows[0]["paper_url"], "https://doi.org/10.1145/REAL")
        self.assertEqual(rows[0]["doi"], "10.1145/real")
        self.assertEqual(rows[0]["ratings"], [])
        with self.assertRaisesRegex(ValueError, "No public SIGGRAPH daily program"):
            siggraph_program(Cache(), 2027)

    def test_siggraph_program_topics_migration_keeps_verified_author_keywords(self):
        legacy = dict(keywords="Rendering;Artificial Intelligence/Machine Learning",
                      source="SIGGRAPH 官方 Technical Papers 日程")
        verified = {**legacy, "keywords": "Diffuse shading", "keywords_url": "https://arxiv.org/html/2601.11111v1"}
        papers = [legacy, verified]
        self.assertEqual(migrate_siggraph_program_topics(papers), 1)
        self.assertEqual(legacy["program_topics"], ["Rendering", "Artificial Intelligence/Machine Learning"])
        self.assertEqual(legacy["keywords"], "")
        self.assertEqual(verified["keywords"], "Diffuse shading")
        self.assertEqual(migrate_siggraph_program_topics(papers), 0)

    def test_siggraph_uses_the_matching_acm_publication_author_roster(self):
        doi = "10.1145/1"
        scheduled = dict(base("siggraph", 2026, "papers_1", "Paper", f"https://doi.org/{doi}"),
                         doi=doi, authors=["A. Example", "B. Example"], program_topics=["Rendering"])
        published = dict(scheduled, source="ACM 正式出版记录（Crossref DOI）", authors=["Alice Example"],
                         title="Published Paper", title_aliases=["Paper"])
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "siggraph-2026.jsonl"
            sync.write_papers(path, [published])
            self.assertEqual(merge_program_papers("siggraph", 2026, [scheduled], path), 1)
            self.assertEqual(scheduled["title"], "Published Paper")
            self.assertEqual(scheduled["title_aliases"], ["Paper"])
            self.assertEqual(scheduled["authors"], ["Alice Example"])
            self.assertEqual(scheduled["program_topics"], ["Rendering"])
            self.assertEqual(merge_program_papers("siggraph", 2026, [scheduled], path), 0)
            other = dict(published, doi="10.1145/2")
            sync.write_papers(path, [other])
            with self.assertRaisesRegex(ValueError, "Conflicting publication DOI"):
                merge_program_papers("siggraph", 2026, [scheduled], path)

    def test_siggraph_official_coverage_requires_the_exact_published_dois_per_track(self):
        papers = [dict(program_type=label, doi=doi) for label, doi in
                  (("Conference Papers", "10.1145/1"), ("Journal (ACM TOG)", "10.1145/2"))]
        tracks = {row["program_type"]: {"count": 1, "doi_set_sha256": hashlib.sha256(row["doi"].encode()).hexdigest()}
                  for row in papers}
        with tempfile.TemporaryDirectory() as directory, patch.object(sync, "DATA", Path(directory)):
            sync.write_json(sync.DATA / "presentations/siggraph-publication-coverage.json", {"2026": {"tracks": tracks}})
            self.assertTrue(siggraph_publication_coverage(2026, papers)["official_coverage_verified"])
            papers[0]["doi"] = "10.1145/3"
            self.assertFalse(siggraph_publication_coverage(2026, papers)["official_coverage_verified"])

    def test_missing_mirror_status_requires_publication_evidence(self):
        class Cache:
            def __init__(self, row):
                self.row = row

            def get(self, url):
                return json.dumps([self.row]).encode()

        cases = [("icml", "https://openreview.net/forum?id=p", "Unknown"),
                 ("cvpr", "https://openaccess.thecvf.com/content/CVPR2025/html/paper.html", "Published"),
                 ("cvpr", "https://openaccess.thecvf.com/content/CVPR2024/html/paper.html", "Unknown"),
                 ("cvpr", "https://example.org/content/CVPR2025/html/paper.html", "Unknown")]
        for venue, url, expected in cases:
            with self.subTest(venue=venue, url=url):
                papers = mirror(Cache({"id": "p", "title": "Title", "site": url}), venue, 2025,
                                {"sha": "commit", "paths": {f"{venue}/{venue}2025.json"}})
                self.assertEqual(papers[0]["status"], expected)
                self.assertEqual(decision_counts(papers)["acceptedPaperCount"], int(expected == "Published"))

    def test_local_cvf_audit_repairs_pdf_and_requires_exact_publication_coverage(self):
        from scripts.sync_library import base

        url = "https://openaccess.thecvf.com/WACV2025?day=all"
        page = "/content/WACV2025/html/test.html"
        pdf = "/content/WACV2025/papers/test.pdf"
        entry = (f'<dt class="ptitle"><a href="{page}">Title</a></dt>'
                 '<dd><input name="query_author" value="Public  Author"></dd>'
                 f'<dd><a href="{pdf}">pdf</a></dd>')
        paper = base("wacv", 2025, "mirror-id", "Title", "https://openaccess.thecvf.com" + page)
        paper["abstract"] = "Saved abstract"
        extra = dict(base("wacv", 2025, "mirror-only", "Extra", "https://example.org/extra"), status="Mirror only")
        raw = b"".join(json.dumps(row).encode() + b"\n" for row in (paper, extra))
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            folder = directory / "wacv/2025"
            cached = folder / "raw" / hashlib.sha256(url.encode()).hexdigest()
            cached.parent.mkdir(parents=True)
            manifest_path = folder / "manifest.json"
            manifest_path.write_text(json.dumps({"status": "available", "paper_count": 2,
                                                 "sha256": hashlib.sha256(raw).hexdigest(),
                                                 "source_label": "Paper Copilot 公开镜像"}))
            papers_path = folder / "papers.jsonl"
            papers_path.write_bytes(raw)
            with patch("scripts.sync_library.DATA", directory), patch("scripts.sync_library.build_opener") as network:
                for content, complete in [(entry, True), (entry + entry.replace("test.", "other."), False)]:
                    payload = content.encode()
                    cached.write_bytes(payload)
                    source = {"url": url, "sha256": hashlib.sha256(payload).hexdigest()}
                    cached.with_suffix(".json").write_text(json.dumps(source))
                    sync_one("wacv", 2025, {})
                    manifest = json.loads(manifest_path.read_text())
                    self.assertEqual(manifest["official_coverage_verified"], complete)
                    self.assertEqual(manifest["sources"], [source])
                    self.assertEqual(manifest["sha256"], hashlib.sha256(papers_path.read_bytes()).hexdigest())
                    result = {row["id"]: row for row in map(json.loads, papers_path.read_text().splitlines())}
                    self.assertEqual(result["mirror-id"],
                                     {**paper, "pdf_url": "https://openaccess.thecvf.com" + pdf,
                                      "authors": ["Public Author"]})
                    self.assertEqual(result["mirror-only"], extra)
                correction = {"id": paper["id"], "title": paper["title"], "program_url": paper["paper_url"],
                              "previous_authors": ["Public Author"], "authors": ["Published Author"]}
                (folder / "program-authors.jsonl").write_text(json.dumps(correction) + "\n")
                for _ in range(2):
                    sync_one("wacv", 2025, {})
                    corrected = {row["id"]: row for row in map(json.loads, papers_path.read_text().splitlines())}
                    self.assertEqual(corrected["mirror-id"]["authors"], ["Published Author"])
                network.assert_not_called()

    def test_local_cvpr_findings_preserve_main_decisions_and_saved_abstracts(self):
        origin = "https://openaccess.thecvf.com"
        page = "/content/CVPR2026F/html/example.html"
        entry = (f'<dt class="ptitle"><a href="{page}">Findings paper</a></dt>'
                 '<dd><input name="query_author" value="Public Author"></dd>'
                 '<dd><a href="/content/CVPR2026F/papers/example.pdf">pdf</a></dd>')
        main = base("cvpr", 2026, "main", "Main paper", origin + "/main")
        with tempfile.TemporaryDirectory() as temporary:
            data = Path(temporary)
            folder = data / "cvpr/2026"
            cache = Cache(folder / "raw")
            manifest = folder / "manifest.json"
            snapshot = folder / "papers.jsonl"
            manifest.write_text(json.dumps({"status": "available", **sync.paper_counts([main]),
                                            "sha256": sync.write_papers(snapshot, [main])}))

            def seed(url, payload):
                path = cache.directory / hashlib.sha256(url.encode()).hexdigest()
                path.write_bytes(payload)
                path.with_suffix(".json").write_text(json.dumps({"url": url, "sha256": hashlib.sha256(payload).hexdigest()}))
                return path

            index_url = origin + sync.CVF_FINDINGS["cvpr", 2026][0]
            seed(index_url, entry.encode())
            detail = seed(origin + page, b'<div id="abstract">Official abstract</div>')
            with patch.object(sync, "DATA", data), patch.object(sync, "build_opener") as network:
                sync_one("cvpr", 2026, {})
                rows = list(map(json.loads, snapshot.read_text().splitlines()))
                findings = next(row for row in rows if row["status"] == "Findings")
                self.assertIn(main, rows)
                self.assertEqual(findings["program_type"], "Findings")
                self.assertEqual(findings["authors"], ["Public Author"])
                self.assertEqual(findings["abstract"], "Official abstract")
                self.assertEqual(decision_counts(rows), decision_counts([main]))
                self.assertEqual(json.loads(manifest.read_text())["findings_count"], 1)
                initial = snapshot.read_bytes()
                detail.unlink()
                sync_one("cvpr", 2026, {})
                self.assertEqual(snapshot.read_bytes(), initial)
                seed(index_url, entry.replace("example", "other").encode())
                with self.assertRaisesRegex(ValueError, "incomplete CVF Findings index"):
                    sync_one("cvpr", 2026, {})
                self.assertEqual(snapshot.read_bytes(), initial)
                network.assert_not_called()

    def test_failed_or_empty_refresh_keeps_the_last_usable_snapshot(self):
        for outcome in [TimeoutError("offline"), []]:
            with self.subTest(outcome=outcome), tempfile.TemporaryDirectory() as directory:
                folder = Path(directory) / "icml/2025"
                folder.mkdir(parents=True)
                previous = {"status": "available", "paper_count": 1, "sha256": "previous"}
                (folder / "manifest.json").write_text(json.dumps(previous))
                (folder / "papers.jsonl").write_text("previous paper\n")
                with patch("scripts.sync_library.DATA", Path(directory)), \
                        patch("scripts.sync_library.mirror", side_effect=outcome if isinstance(outcome, Exception) else None, return_value=outcome), \
                        patch("scripts.sync_library.conference_crossref", return_value=([], {})):
                    sync_one("icml", 2025, {}, refresh=True)
                self.assertEqual(json.loads((folder / "manifest.json").read_text()), previous)
                self.assertEqual((folder / "papers.jsonl").read_text(), "previous paper\n")
                self.assertTrue((folder / "refresh-error.json").is_file())

    def test_mirror_outage_does_not_block_independent_syncs_or_replace_mirror_records(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            data = root / "library"
            directory = data / "icml/2026"
            directory.mkdir(parents=True)
            (directory / "manifest.json").write_text(json.dumps({
                "venue": "icml", "year": 2026, "status": "available", "paper_count": 1,
                "source_label": "Paper Copilot 公开镜像",
            }))
            old = directory / "papers.jsonl"
            old.write_text("existing reviewed submission\n")
            cvf_url = "https://openaccess.thecvf.com/content/CVPR2026/html/Example_paper.html"
            proceedings = base("cvpr", 2026, "poster", "Proceedings record", cvf_url)
            article = crossref_paper({"DOI": "10.1109/tip.2026.1", "title": ["Journal article"],
                                      "published": {"date-parts": [[2026]]}}, "tip", 2026)
            args = ["sync_library.py", "--venues", "icml", "cvpr", "tip", "--years", "2026", "--refresh-sources"]
            with patch.multiple(sync, ROOT=root, DATA=data), patch.object(sync.sys, "argv", args), \
                    patch.object(Cache, "json", side_effect=TimeoutError("mirror index unavailable")) as index, \
                    patch.object(sync, "cvf", return_value=[proceedings]), \
                    patch.object(sync, "merge_cvf_findings", side_effect=TimeoutError("Findings unavailable")), \
                    patch.object(sync, "journal", return_value=([article], {})), \
                    patch.object(sync, "build_report", return_value={}), \
                    patch.object(sync, "conference_crossref") as fallback:
                sync.main()
                index.assert_called_once_with(sync.MIRROR_INDEX_URL)
                fallback.assert_not_called()
            self.assertEqual(old.read_text(), "existing reviewed submission\n")
            failure = json.loads((directory / "refresh-error.json").read_text())
            self.assertIn(sync.MIRROR_INDEX_URL, failure["attempted_sources"])
            self.assertIn("mirror index unavailable", failure["errors"][0])
            self.assertEqual(json.loads((data / "cvpr/2026/papers.jsonl").read_text())["title"], "Proceedings record")
            self.assertEqual(json.loads((data / "tip/2026/papers.jsonl").read_text())["title"], "Journal article")

    def test_journal_only_sync_skips_the_mirror_index(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            args = ["sync_library.py", "--venues", "tip", "--years", "2027", "--refresh-sources"]
            with patch.multiple(sync, ROOT=root, DATA=root / "library"), patch.object(sync.sys, "argv", args), \
                    patch.object(sync, "build_report", return_value={}), \
                    patch.object(Cache, "json") as index, patch.object(sync, "journal", return_value=([], {})) as journal:
                sync.main()
            index.assert_not_called()
            journal.assert_called_once()

    def test_journal_refresh_keeps_sourced_abstract_for_same_doi_and_title(self):
        def paper(number, title, abstract=""):
            return crossref_paper({"DOI": f"10.1016/j.patcog.{number}", "title": [title],
                                   "abstract": abstract, "published": {"date-parts": [[2026]]}}, "pr", 2026)

        archived = paper(1, "A spatial–frequency method", "Cached abstract")
        archived.update(abstract_source="OpenAlex", abstract_url="https://openalex.org/W1")
        other = [paper(2, "Available abstract", "Earlier text"), paper(3, "Different work", "Unrelated text")]
        fresh = [paper(1, "A spatial-frequency method"), paper(2, "Available abstract", "Fresh text"),
                 paper(3, "Different article"), paper(4, "Newly indexed article")]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            folder = root / "pr/2026"
            folder.mkdir(parents=True)
            path = folder / "papers.jsonl"
            raw = "".join(json.dumps(row) + "\n" for row in [archived, *other]).encode()
            path.write_bytes(raw)
            (folder / "manifest.json").write_text(json.dumps({
                "status": "available", "paper_count": 3, "sha256": hashlib.sha256(raw).hexdigest(),
            }))
            with patch("scripts.sync_library.DATA", root), patch("scripts.sync_library.journal", return_value=(fresh, {})):
                sync_one("pr", 2026, {}, refresh=True)
            results = {row["doi"]: row for row in map(json.loads, path.read_text().splitlines())}
            retained = results[archived["doi"]]
            for field in ("abstract", "abstract_source", "abstract_url"):
                self.assertEqual(retained[field], archived[field])
            self.assertEqual(results[other[0]["doi"]]["abstract"], "Fresh text")
            self.assertEqual(results[other[1]["doi"]]["abstract"], "")
            self.assertEqual(len(results), 4)

    def test_mirror_numeric_zero_survives_normalization(self):
        class Cache:
            def get(self, url):
                return json.dumps([{"id": "abcDef1234", "title": "Title", "reviewers": "A", "rating": 0}]).encode()
        papers = mirror(Cache(), "icml", 2025, {"sha": "commit", "paths": {"icml/icml2025.json"}})
        self.assertEqual(papers[0]["ratings"], [0])
        self.assertEqual(papers[0]["rating_mean"], 0)

    def test_decision_counts_use_explicit_statuses_not_scores(self):
        rows = [{"status": status, "rating_mean": 10} for status in
                ["Poster", "Oral", "Spotlight", "Highlight", "Award Candidate", "Accepted", "Published", "Journal Presentation", "Reject", "Desk Reject", "Withdraw", "Retracted Acceptance", "Active", "Unknown"]]
        self.assertEqual(decision_counts(rows), {"acceptedPaperCount": 7, "pendingDecisionCount": 2, "totalPaperCount": None})

    def test_icml_2025_retractions_override_the_program_and_keep_saved_ids(self):
        from scripts.paper_links import verified_links
        from scripts.sync_library import repair_mirror_links
        ids = {"WISfJyOA6M", "23iGt7BBtl", "TyArXyYnvz"}
        links = verified_links("icml", 2025)
        rows = [{"id": key, "status": "Spotlight", "paper_url": links[key]["schedule_url"]} for key in ids]
        self.assertEqual(repair_mirror_links("icml", 2025, rows), 3)
        self.assertEqual(repair_mirror_links("icml", 2025, rows), 0)
        self.assertEqual({p["id"] for p in rows if p["status"] == "Retracted Acceptance"}, ids)
        self.assertTrue(all("noteId=" in links[key]["verification_urls"][0] for key in ids))
        audit = json.loads((Path(__file__).resolve().parents[1] / "library/presentations/ml.json").read_text())
        for featured in audit["icml/2025"]["groupIds"].values():
            self.assertTrue(ids.isdisjoint(featured))

    def test_verified_journal_title_alias_restores_author_version_on_first_refresh(self):
        doi = "10.1109/tpami.2025.3600465"
        paper = dict(base("tpami", 2026, "paper", "Toward Dynamic Reconstruction", f"https://doi.org/{doi}"),
                     doi=doi, authors=["First Author", "Second Author"])
        alias = "Towards Dynamic Reconstruction"
        arxiv_url = "https://arxiv.org/abs/2501.00123v1"
        link = {"doi": doi, "published_title": alias, "arxiv_title": "Towards Dynamic-Reconstruction", "arxiv_url": arxiv_url,
                "arxiv_author_roster_hash": sync.roster_signature(paper["authors"])}
        with patch.object(sync, "verified_links", return_value={"paper": link}):
            self.assertEqual(sync.repair_mirror_links("tpami", 2026, [paper]), 1)
            self.assertEqual(sync.repair_mirror_links("tpami", 2026, [paper]), 0)
        self.assertEqual(paper["title_aliases"], [alias])
        self.assertEqual(paper["arxiv_url"], arxiv_url)

    def test_proceedings_only_never_imply_a_submission_total_or_acceptance_rate(self):
        self.assertEqual(decision_counts([{"status": "Published"}, {"status": "Accepted"}]),
                         {"acceptedPaperCount": 2, "pendingDecisionCount": 0, "totalPaperCount": None})
        self.assertIsNone(decision_counts([])["totalPaperCount"])

    def test_pending_and_missing_statuses_are_distinct_from_rejected_decisions(self):
        self.assertEqual(decision_counts([{"status": "Active"}, {}, {"status": "Withdraw"}]),
                         {"acceptedPaperCount": 0, "pendingDecisionCount": 2, "totalPaperCount": None})
        self.assertEqual(decision_counts([{"status": "rejected"}, {"status": "withdrawn"}]),
                         {"acceptedPaperCount": 0, "pendingDecisionCount": 0, "totalPaperCount": None})

    def test_partial_public_rejects_never_establish_a_submission_denominator(self):
        rows = [{"status": "Poster"}] * 3269 + [{"status": "Reject"}] * 162
        self.assertEqual(decision_counts(rows),
                         {"acceptedPaperCount": 3269, "pendingDecisionCount": 0, "totalPaperCount": None})

    def test_verified_partial_statistics_do_not_mix_with_local_counts(self):
        for accepted, submitted in [(12, None), (None, 100)]:
            stats = {"accepted": accepted, "submitted": submitted, "sources": [{"url": "https://example.org"}]}
            counts = decision_counts([{"status": "Accepted"}], stats)
            self.assertEqual((counts["acceptedPaperCount"], counts["totalPaperCount"]), (accepted, submitted))
            self.assertEqual(counts["localAcceptedPaperCount"], 1)

    def test_verified_statistics_keep_both_counts_separate_from_local_records(self):
        statistics = json.loads((Path(__file__).resolve().parents[1] / "library/conference-statistics.json").read_text())["icml/2025"]
        counts = decision_counts([{"status": "Poster"}, {"status": "Reject"}], statistics)
        self.assertEqual((counts["acceptedPaperCount"], counts["totalPaperCount"]), (3260, 12107))
        self.assertEqual(counts["localAcceptedPaperCount"], 1)
        self.assertIs(counts["statistics"], statistics)
        self.assertAlmostEqual(100 * counts["acceptedPaperCount"] / counts["totalPaperCount"], 26.93, places=2)

    def test_homepage_distinguishes_local_collection_from_official_submissions(self):
        partial = {"accepted": 12, "submitted": None, "scope": "主会", "sources": [{"url": "https://example.org"}]}
        cases = [
            (["Active"], None, "待定 · <span>收录</span> 1", "镜像收录 1"),
            (["Published"], None, "1 · <span>收录</span> 1", "录取 1（本地记录）"),
            (["Published"], partial, "12 · <span>收录</span> 1", "录取 12（已核实）"),
            (["Published"], {**partial, "accepted": 1}, "1 · <span>总投稿待核实</span>", "录取 1（已核实）"),
            (["Published"], {**partial, "submitted": 100}, "12 / <span>总投稿</span> 100", "录取率 12.00%"),
            (["Published"], {**partial, "submitted": 100, "submitted_label": "送审"},
             "12 / <span>送审</span> 100", "送审录取率 12.00%"),
        ]
        for statuses, statistic, counts, scope in cases:
            with self.subTest(counts=counts):
                rows = [{"status": status} for status in statuses]
                entry = {"paperCount": len(rows), **decision_counts(rows, statistic)}
                text, tooltip = conference_count_display(entry, "Paper Copilot 公开镜像")
                self.assertIn(counts, text)
                self.assertIn(scope, tooltip)
                if entry["totalPaperCount"] is None:
                    self.assertIn("官方总投稿仍待核实", tooltip)
                    self.assertNotIn("录取率", tooltip)

    def test_iclr_card_keeps_the_dated_public_count_when_the_mirror_changes(self):
        notice_path = Path(__file__).resolve().parents[1] / "library/edition-notices.json"
        observed = json.loads(notice_path.read_text())["iclr/2027"]["public_submissions"]
        entry = {**decision_counts([{"status": "Active"}]), "paperCount": 42789}
        card, tooltip = conference_count_display(entry, "Paper Copilot 公开镜像", public_submissions=observed)
        self.assertEqual(card, "<span>录取</span> 待定 · <span>镜像收录</span> 42,790")
        self.assertIn("镜像收录 42,789", tooltip)
        self.assertIn("官方总投稿仍待核实", tooltip)
        self.assertIn("2026-11-15 核对的镜像收录 42,790", tooltip)
        self.assertIsNone(entry["totalPaperCount"])

    def test_statistics_reject_invalid_counts_or_missing_evidence(self):
        for accepted, submitted, sources in [(3, 2, [{}]), (0, 0, [{}]), (-1, 3, [{}]),
                                             (True, 3, [{}]), (1, 3, [])]:
            with self.subTest(accepted=accepted, submitted=submitted, sources=sources), self.assertRaises(ValueError):
                decision_counts([], {"accepted": accepted, "submitted": submitted, "sources": sources})

    def test_conference_approximations_keep_distinct_scopes_without_computing_a_rate(self):
        statistics = json.loads((Path(__file__).resolve().parents[1] / "library/conference-statistics.json").read_text())["icassp/2026"]
        counts = decision_counts([{"status": "Published"}], statistics)
        self.assertIsNone(counts["totalPaperCount"])
        self.assertIsNone(counts["acceptedPaperCount"])
        self.assertEqual(counts["acceptanceListCount"], 4589)
        text, tooltip = conference_count_display({"paperCount": 1, **counts}, "")
        self.assertEqual(text, "<span>各类录取</span> 约 4,800 · <span>常规投稿</span>约 11,200")
        self.assertIn("各类录取 约 4,800", tooltip)
        self.assertIn("常规投稿约 11,200", tooltip)
        self.assertIn("4,589 个编号，含已发表期刊论文的会议展示", tooltip)
        self.assertNotIn("录取率", tooltip)
        with_exact_admissions = {"paperCount": 1, **decision_counts([], {**statistics, "accepted": 4750})}
        self.assertEqual(conference_count_display(with_exact_admissions, "")[0],
                         "<span>录取</span> 4,750 · <span>常规投稿</span>约 11,200")
        for value in [{}, {"accepted": True, "submitted": 11200}, {"accepted": 4800, "submitted": 0}]:
            with self.subTest(value=value), self.assertRaises(ValueError):
                decision_counts([], {**statistics, "approximate_counts": value})

    def test_reported_acceptance_rate_does_not_imply_exact_counts(self):
        stats = {"accepted": None, "submitted": None, "reported_acceptance_rate": 39.6,
                 "scope": "投稿超过 1,100 篇", "sources": [{"url": "https://example.org"}]}
        counts = decision_counts([{"status": "Poster"}, {"status": "Journal Presentation"}], stats)
        self.assertIsNone(counts["acceptedPaperCount"])
        self.assertIsNone(counts["totalPaperCount"])
        self.assertEqual(counts["localAcceptedPaperCount"], 1)
        text, tooltip = conference_count_display({"paperCount": 2, **counts}, "")
        self.assertIn("39.6% · <span>收录</span> 2", text)
        self.assertIn(stats["scope"], tooltip)
        for rate in [None, -1, 101, True, "39.6"]:
            with self.subTest(rate=rate), self.assertRaises(ValueError):
                decision_counts([], {**stats, "reported_acceptance_rate": rate})

    def test_proceedings_count_does_not_imply_an_acceptance_total(self):
        path = Path(__file__).resolve().parents[1] / "library/conference-statistics.json"
        statistics = json.loads(path.read_text())
        for edition, published, collected in [("aim/2025", 23, 27), ("ntire/2026", 106, 113)]:
            with self.subTest(edition=edition):
                entry = {"paperCount": collected, **decision_counts([], statistics[edition])}
                card, tooltip = conference_count_display(entry, "")
                self.assertEqual(card, f"<span>已刊</span> {published} · <span>总投稿待核实</span>")
                self.assertIn(f"本地收录 {collected}", tooltip)
                self.assertIsNone(entry["acceptedPaperCount"])
                self.assertIsNone(entry["totalPaperCount"])
                self.assertNotIn("录取率", tooltip)

    def test_staging_snapshot_does_not_overwrite_hardlinked_editable_source(self):
        import os
        with tempfile.TemporaryDirectory() as root:
            source, staged = Path(root) / "source.json", Path(root) / "staged.json"
            source.write_text('{"original":true}\n')
            os.link(source, staged)
            write_json(staged, {"different": True})
            self.assertEqual(source.read_text(), '{"original":true}\n')
            self.assertEqual(json.loads(staged.read_text()), {"different": True})

    def test_registry_and_dataset_path_boundary(self):
        self.assertEqual(len(VENUES), 24)
        self.assertTrue(all(valid_dataset(v, y) for v in VENUES for y in YEARS))
        for venue, year in [("../iclr", 2026), ("unknown", 2026), ("iclr", "2026/../"), ("tip", 2024)]:
            self.assertFalse(valid_dataset(venue, year))
        self.assertTrue(not_held("eccv", 2025))
        self.assertFalse(not_held("iccv", 2025))

    def test_conference_identity_does_not_match_unrelated_multimedia_events(self):
        self.assertTrue(matches_container("Proceedings of the 33rd ACM International Conference on Multimedia", "acmmm"))
        self.assertTrue(matches_container("Computer Vision – ECCV 2026", "eccv"))
        for title in ["Proceedings of the 2026 International Conference on Multimedia Retrieval",
                      "Proceedings of the ACM Multimedia Systems Conference 2026", "2025 IEEE International Conference on Multimedia and Expo (ICME)",
                      "Proceedings of the 33rd ACM International Conference on Multimedia Workshops"]:
            self.assertFalse(matches_container(title, "acmmm"))

    def test_publisher_authors_and_missing_reviews(self):
        paper = crossref_paper({"DOI": "10.1/TEST", "title": ["<b>A</b>"], "author": [{"given": "Alice", "family": "Li"}],
                               "published": {"date-parts": [[2025, 2]]}}, "tip", 2025)
        self.assertEqual(paper["authors"], ["Alice Li"])
        self.assertEqual(paper["title"], "A")
        self.assertEqual(paper["ratings"], [])
        self.assertIsNone(paper["rating_mean"])
        self.assertEqual(paper["doi"], "10.1/test")

    def test_mathml_titles_keep_scripts_and_text_only_search_aliases(self):
        from scripts.abstract_backfill import title_key
        from scripts.sync_library import normalize_mathml_title

        math = '<mml:math xmlns:mml="http://www.w3.org/1998/Math/MathML">{}</mml:math>'
        raised = math.format('<mml:msup><mml:mrow/><mml:mn>3</mml:mn></mml:msup>')
        sub = math.format('<mml:msub><mml:mi>L</mml:mi><mml:mi>p</mml:mi></mml:msub><mml:mo>&lt;</mml:mo>')
        title = f'M{raised}ixup with {sub}1 and <SEG>'
        paper = crossref_paper({"DOI": "10.1016/j.patcog.example", "title": [title]}, "pr", 2025)
        self.assertEqual(paper["title"], "M³ixup with Lₚ<1 and <SEG>")
        self.assertEqual(paper["title_aliases"], ["M3ixup with Lp<1 and <SEG>"])
        self.assertFalse(normalize_mathml_title(paper))
        old = {"title": title}
        self.assertTrue(normalize_mathml_title(old))
        self.assertEqual(title_key(old["title"]), title_key(title))

    def test_ieee_titles_rejoin_publisher_markup_and_keep_search_aliases(self):
        cases = (
            ("H\n <sub>2</sub>\n OT: Tokenizer", "H₂OT: Tokenizer", "H2OT: Tokenizer"),
            ("DC\n <sup>2</sup>\n MNet: Restoration", "DC²MNet: Restoration", "DC2MNet: Restoration"),
            ("M\n <sup>2</sup>\n F\n <sup>2</sup>\n Net: Fusion", "M²F²Net: Fusion", "M2F2Net: Fusion"),
            ("Method via\n <u>S</u>\n patial Attention with <SEG>", "Method via Spatial Attention with <SEG>", None),
            ("Improve Customiza\n <b>b</b>\n le Training", "Improve Customizable Training", None),
            ("A 360\n <sup>°</sup>\n 3D View", "A 360° 3D View", None),
        )
        for raw, display, plain in cases:
            with self.subTest(raw=raw):
                paper = crossref_paper({"DOI": "10.1109/TIP.TEST", "title": [raw]}, "tip", 2026)
                self.assertEqual(paper["title"], display)
                self.assertIn(sync.strip_title_markup(raw), paper["title_aliases"])
                if plain:
                    self.assertIn(plain, paper["title_aliases"])

    def test_acm_titles_keep_scripts_layout_and_search_aliases(self):
        cases = (
            ("BLM\n <sub>1</sub>\n : A Boundless Example", "BLM₁: A Boundless Example", "BLM1: A Boundless Example"),
            ("A\n <i>R</i>\n <sup>2</sup>\n O Painter", "AR²O Painter", "AR2O Painter"),
            ("Workshop (LGM\n <sup>3</sup>\n A)", "Workshop (LGM³A)", "Workshop (LGM3A)"),
            ("The 2\n <sup>nd</sup>\n Workshop", "The 2nd Workshop", "The 2 nd Workshop"),
        )
        for raw, display, alias in cases:
            with self.subTest(raw=raw):
                paper = crossref_paper({"DOI": "10.1145/acm.test", "title": [raw]}, "acmmm", 2026)
                self.assertEqual(paper["title"], display)
                self.assertIn(alias, paper["title_aliases"])

    def test_cached_publisher_title_repair_uses_the_manifest_version_and_preserves_curated_titles(self):
        url = "https://api.crossref.org/journals/1057-7149/works?rows=1000"
        doi = "10.1109/tip.test"
        raw = "A\n <sup>2</sup>\n Net: Restoration"
        legacy = sync.strip_title_markup(raw)
        record = {"DOI": doi, "title": [raw]}
        acm_doi = "10.1145/acm.test"
        data = json.dumps({"message": {"items": [{**record, "DOI": acm_doi}, record]}}).encode()
        checksum = hashlib.sha256(data).hexdigest()
        paper = {"doi": doi, "title": legacy, "abstract": "An existing abstract"}
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            (directory / "versions").mkdir()
            (directory / "versions" / checksum).write_bytes(data)
            (directory / hashlib.sha256(url.encode()).hexdigest()).write_bytes(b"new response")
            source = [{"url": url, "sha256": checksum}]
            curated = {**paper, "title": "A2-Net: Restoration"}
            acm = dict(paper, doi=acm_doi)
            self.assertEqual(sync.recover_cached_crossref_styled_titles(directory, [curated], source), 0)
            self.assertEqual(sync.recover_cached_crossref_styled_titles(directory, [paper, acm], source), 2)
            self.assertEqual(sync.recover_cached_crossref_styled_titles(directory, [paper, acm], source), 0)
        self.assertEqual(paper["title"], "A²Net: Restoration")
        self.assertEqual(acm["title"], paper["title"])
        self.assertEqual(paper["abstract"], "An existing abstract")

    def test_acm_registered_pdf_requires_the_exact_publication(self):
        doi = "10.1145/3767308.3834977"
        pdf = f"https://dl.acm.org/doi/pdf/{doi}"
        raw = {"DOI": doi, "title": ["Paper"], "link": [
            {"URL": pdf.replace("dl.acm.org", "example.org"), "content-version": "vor"},
            {"URL": pdf.replace("3834977", "3834978"), "content-version": "vor"},
            {"URL": pdf, "content-version": "am"},
        ]}
        self.assertEqual(crossref_paper(raw, "acmmm", 2026)["pdf_url"], "")
        raw["link"].append({"URL": pdf, "content-type": "unspecified", "content-version": "vor"})
        self.assertEqual(crossref_paper(raw, "acmmm", 2026)["pdf_url"], pdf)

    def test_aim_odd_year_uses_iccv_workshops(self):
        class Cache:
            urls = []

            def get(self, url):
                self.urls.append(url)
                return b"No public proceedings yet"

        cache = Cache()
        with self.assertRaises(ValueError):
            cvf(cache, "aim", 2025)
        self.assertEqual(cache.urls, ["https://openaccess.thecvf.com/ICCV2025_workshops/AIM"])

    def test_unavailable_year_has_no_fake_rows(self):
        with tempfile.TemporaryDirectory() as root:
            root = Path(root)
            folder = root / "library/tip/2027"
            folder.mkdir(parents=True)
            manifest = {"status": "unavailable", "retrieved_at": "2026-11-16T00:00:00Z", "message": "Not retrieved",
                        "author_count": 0, "errors": [], "abstract_count": 0, "keyword_count": 0}
            (folder / "manifest.json").write_text(json.dumps(manifest))
            with patch("scripts.build_library.ROOT", root):
                data = snapshot("tip", 2027, root / "assets")
            self.assertEqual(data["queries"]["papers"]["rows"], [])
            self.assertEqual(data["iclr"]["datasetStatus"], "unavailable")

    def test_snapshot_keeps_source_links_for_keywords_with_verified_urls(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            folder = root / "library/ijcv/2026"
            folder.mkdir(parents=True)
            rows = [
                {**base("ijcv", 2026, identity, identity, "https://example.org/paper"), **fields}
                for identity, fields in (
                    ("manuscript", {"keywords": "vision", "keywords_url": "https://example.org/author.pdf"}),
                    ("publisher", {"keywords": "restoration", "keywords_source": "https://example.org/publisher"}),
                    ("invalid", {"keywords": "example", "keywords_url": "https://trusted.example@untrusted.example/"}),
                    ("empty", {"keywords_source": "https://example.org/no-terms"}),
                )
            ]
            raw = "".join(json.dumps(paper) + "\n" for paper in rows).encode()
            (folder / "papers.jsonl").write_bytes(raw)
            (folder / "manifest.json").write_text(json.dumps({
                "status": "available", "retrieved_at": "2026-12-01T00:00:00Z", "sha256": hashlib.sha256(raw).hexdigest(),
                "abstract_count": 0, "author_count": 0, "keyword_count": 3,
            }))
            assets = root / "assets"
            with patch("scripts.build_library.ROOT", root):
                data = snapshot("ijcv", 2026, assets)
            details = {}
            for row in data["queries"]["papers"]["rows"]:
                details[row["id"]] = json.loads((assets / f"{row['detail_chunk']}.json").read_text())[row["id"]]
            self.assertEqual(details["manuscript"]["keywords_url"], "https://example.org/author.pdf")
            self.assertEqual(details["publisher"]["keywords_url"], "https://example.org/publisher")
            self.assertNotIn("keywords_url", details["invalid"])
            self.assertNotIn("keywords_url", details["empty"])

    def test_abstract_enrichment_paginates_and_joins_only_exact_published_dois(self):
        from urllib.parse import parse_qs, urlsplit

        class Cache:
            pages = []

            def json(self, url):
                if "crossref.org" in url:
                    return {"message": {"total-results": 1, "items": [{"DOI": "10.1/real", "title": ["Paper"],
                        "author": [{"given": "Official", "family": "Author"}], "published": {"date-parts": [[2025]]}}]}}
                params = parse_qs(urlsplit(url).query)
                assert "cursor" not in params
                page = int(params["page"][0]);self.pages.append(page)
                return {"results": [{"doi": "https://doi.org/10.1/unrelated", "abstract_inverted_index": {"wrong": [0]}}] * 200 if page == 1 else [
                    {"doi": "https://doi.org/10.1/real", "abstract_inverted_index": {"abstract": [1], "Correct": [0]}, "primary_location": {"pdf_url": "https://publisher.example/paper.pdf"}}]}

        cache = Cache()
        with patch("scripts.sync_library.time.sleep"):
            papers, metadata = journal(cache, "tip", 2025)
        self.assertEqual(cache.pages, [1, 2])
        self.assertEqual(papers[0]["abstract"], "Correct abstract")
        self.assertEqual(papers[0]["authors"], ["Official Author"])
        self.assertIsNone(metadata["abstract_enrichment_error"])

    def test_versioned_refresh_keeps_previous_response_addressable_by_digest(self):
        from contextlib import nullcontext
        from io import BytesIO

        urls = [("https://api.crossref.org/journals/1057-7149/works", False),
                ("https://neurips.cc/static/virtual/data/neurips-2026-orals-posters.json", True)]
        for url, keep_versions in urls:
            with self.subTest(url=url), tempfile.TemporaryDirectory() as tmp:
                folder = Path(tmp)
                with patch("scripts.sync_library.build_opener") as opener, patch("scripts.sync_library.time.sleep"):
                    opener.return_value.open.side_effect = [
                        nullcontext(BytesIO(b'{"message":"previous"}')),
                        nullcontext(BytesIO(b'{"message":"new"}')),
                    ]
                    cache = Cache(folder)
                    previous = cache.get(url)
                    receipt = cache.sources[0]
                    latest = Cache(folder, refresh=True, keep_versions=keep_versions)
                    self.assertNotEqual(latest.get(url), previous)
                self.assertEqual(source_bytes(folder, receipt), previous)
                self.assertEqual(source_bytes(folder, latest.sources[0]), b'{"message":"new"}')

    def test_metadata_dns_failure_retries_through_configured_proxy(self):
        from io import BytesIO

        url = "https://api.openalex.org/works"
        direct = Mock()
        direct.open.side_effect = URLError(socket.gaierror(socket.EAI_AGAIN, "DNS unavailable"))
        proxy = Mock()
        proxy.open.return_value = BytesIO(b'{"results":[]}')
        with tempfile.TemporaryDirectory() as directory, \
                patch.object(sync, "build_opener", side_effect=[direct, proxy]) as build, \
                patch.object(metadata_http, "getproxies", return_value={"https": "http://proxy.local:8080"}), \
                patch.object(metadata_http, "proxy_bypass", return_value=False) as bypass:
            folder = Path(directory)
            self.assertEqual(Cache(folder).json(url), {"results": []})
            self.assertEqual(Cache(folder).json(url), {"results": []})
            direct.open.assert_called_once()
            proxy.open.assert_called_once()
            bypass.assert_called_once_with("api.openalex.org")
            self.assertEqual(build.call_count, 2)
            self.assertEqual(build.call_args_list[0].args[0].proxies, {})
            build.assert_called_with()

    def test_metadata_http_denials_and_rate_limits_never_switch_proxy(self):
        url = "https://api.openalex.org/works"
        for code, attempts in ((403, 1), (429, 3)):
            with self.subTest(code=code), tempfile.TemporaryDirectory() as directory, \
                    patch.object(sync, "build_opener") as build, patch.object(metadata_http, "getproxies") as proxies, \
                    patch.object(sync.time, "sleep") as sleep:
                build.return_value.open.side_effect = HTTPError(url, code, "Unavailable", {"Retry-After": "12"}, None)
                with self.assertRaises(HTTPError):
                    Cache(Path(directory)).get(url)
                self.assertEqual(build.return_value.open.call_count, attempts)
                self.assertEqual(sleep.call_count, attempts - 1)
                if code == 429:
                    sleep.assert_called_with(12)
                proxies.assert_not_called()

    def test_journal_rejects_incomplete_crossref_result(self):
        class Cache:
            def json(self, url):
                return {"message": {"total-results": 1, "items": []}}

        with self.assertRaisesRegex(ValueError, "returned 0 of 1"):
            journal(Cache(), "tip", 2027)


if __name__ == "__main__":
    unittest.main()
