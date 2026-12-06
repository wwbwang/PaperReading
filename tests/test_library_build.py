"""Build from current sources without taking other delivered years offline."""
import errno
import gzip
import hashlib
import json
import os
import sqlite3
import subprocess
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from scripts import build_library as build
from scripts import build_iclr_web as iclr
from scripts.paper_topics import read_snapshot_ranking


class LibraryBuildTests(unittest.TestCase):
    def test_builder_discovers_versioned_plugin_hotfixes(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {"CODEX_HOME": directory}):
            cache = Path(directory) / "plugins/cache/openai-curated-remote/data-analytics"

            def install(version):
                path = cache / version / "output_formats/html/scripts/data-app.mjs"
                path.parent.mkdir(parents=True)
                path.touch()
                return path

            for version in ("1.2.2", "1.2.3-winfix.1", "1.2.3-winfix.9", "latest"):
                install(version)
            latest_hotfix = install("1.2.3-winfix.10")
            self.assertEqual(iclr.installed_builder(), latest_hotfix)
            stable = install("1.2.3")
            self.assertEqual(iclr.installed_builder(), stable)

    def test_archived_program_page_has_precise_safe_paper_targets(self):
        edition = "icassp/2025"
        data = {"source": "https://icassp25.conflux.events/program",
                "archive": {"retrieved_at": "2026-11-28T07:47:00+00:00"},
                "sessions": [{"label": "Poster", "code": "SLP-P2", "title": "Session & Topics",
                              "start": "2025-04-08T14:00+05:30", "end": "2025-04-08T15:30+05:30",
                              "rooms": ["Poster 2D"],
                              "papers": [{"id": "local-paper", "event": 51309, "title": "<script>Example</script>"}]}]}
        links = {("Poster", "local-paper"): "/icassp/2025/program.html#event-51309"}
        page = build.render_program_archive(edition, "ICASSP 2025", data, links)
        self.assertIn('id="event-51309"></span><a href="/icassp/2025/?paper=local-paper"', page)
        self.assertIn("14:00–15:30 (UTC+05:30) · Poster 2D", page)
        self.assertIn("&lt;script&gt;Example&lt;/script&gt;", page)
        self.assertNotIn("<script>", page)
        with self.assertRaisesRegex(ValueError, "does not match"):
            build.render_program_archive(edition, "ICASSP 2025", data, {})

    def test_iclr_media_updates_the_detail_revision_and_uses_verified_titles(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            edition = root / "iclr2026"
            edition.mkdir()
            paper_url = "https://openreview.net/forum?id=abcdef0123"
            paper = {"id": "abcdef0123", "title": "Submission title", "status": "Poster", "rating_mean": 6,
                     "ratings": [6], "reviews": [{"rating": 6}], "abstract": "Abstract",
                     "paper_url": paper_url, "pdf_url": "https://openreview.net/pdf?id=abcdef0123"}
            raw = (json.dumps(paper) + "\n").encode()
            (edition / "papers.jsonl").write_bytes(raw)
            (edition / "manifest.json").write_text(json.dumps({
                "conference": "ICLR 2026", "output_sha256": {"papers.jsonl": hashlib.sha256(raw).hexdigest()},
                "generated_at": "2026-12-02T00:00:00Z", "limitations": [],
                "provenance": {"source": "openreview", "retrieved_at": "2026-12-02T00:00:00Z",
                               "official_coverage_verified": True},
            }))
            titles = root / "library/iclr/2026/program-titles.jsonl"
            titles.parent.mkdir(parents=True)
            titles.write_text(json.dumps({"id": paper["id"], "title": "Published title", "aliases": [],
                                         "program_url": paper_url}) + "\n")
            links = root / "library/paper-links/iclr-2026.json"
            links.parent.mkdir()
            source = {"url": "https://github.com/author/project", "label": "作者代码"}
            media = {"url": "https://iclr.cc/media/iclr-2026/Slides/123.pdf", "label": "ICLR 官方幻灯片"}
            identity = {"title": "Submission title", "original_url": paper_url}
            with patch.object(iclr, "ROOT", root):
                initial_revision = iclr.snapshot(2026)["iclr"]["revision"]
                fields = {"related_source": {**source, **identity}}
                links.write_text(json.dumps({paper["id"]: fields}))
                project_revision = iclr.snapshot(2026)["iclr"]["revision"]
                fields["presentation_media"] = {**media, **identity}
                links.write_text(json.dumps({paper["id"]: fields}))
                data = iclr.snapshot(2026, root / "assets")
            self.assertNotEqual(project_revision, initial_revision)
            self.assertNotEqual(data["iclr"]["revision"], project_revision)
            row, = data["queries"]["papers"]["rows"]
            self.assertEqual(row["title"], "Published title")
            detail = json.loads((root / "assets" / f"{row['detail_chunk']}.json").read_text())[row["id"]]
            self.assertEqual(detail["related_source"], source)
            self.assertEqual(detail["presentation_media"], media)
            self.assertEqual(detail["paper_url"], paper_url)

    def test_dashboard_delivery_repairs_missing_and_empty_shared_scripts(self):
        with tempfile.TemporaryDirectory() as directory:
            dist = Path(directory)
            folder = dist / "edition"
            folder.mkdir()
            runtime = b"window.runtime = true;"
            content = b"window.content = true;"
            runtime_hash = hashlib.sha256(runtime).hexdigest()
            (folder / "index.html").write_bytes(
                b'<html><head><meta name="data-app-runtime-sha256" content="' + runtime_hash.encode() +
                b'"><meta name="data-app-content" content="deferred-content-v1"></head><body>'
                b'<script>' + runtime + b'</script><script>' + content + b'</script></body></html>'
            )
            scripts = dist / "dashboard-assets"
            build.prepare_dashboard_delivery(folder, dist)
            runtime_path = scripts / f"{runtime_hash}.js"
            content_path = scripts / f"{hashlib.sha256(content).hexdigest()}.js"
            page = folder / "_dashboard.html"
            original = page.read_bytes()
            self.assertIn(runtime_path.name.encode(), original)
            runtime_path.unlink()
            content_path.write_bytes(b"")
            build.prepare_dashboard_delivery(folder, dist)
            self.assertEqual(runtime_path.read_bytes(), runtime)
            self.assertEqual(content_path.read_bytes(), content)
            self.assertEqual(page.read_bytes(), original)

    def test_dashboard_delivery_shows_large_snapshot_preview_without_changing_canonical_html(self):
        with tempfile.TemporaryDirectory() as directory:
            dist = Path(directory)
            folder = dist / "edition"
            folder.mkdir()
            snapshot = f"snapshot.{'0' * 64}.json"
            (folder / snapshot).write_text(json.dumps({
                "iclr": {"conference": "ICLR 2027"}, "queries": {"papers": {"rows": [
                    {"id": "lower", "title": "Second", "rating_mean": 2},
                    {"id": "highest", "title": "<Scored>", "rating_mean": 3.75},
                    {"id": "missing", "title": "Missing", "rating_mean": None},
                ]}},
            }))
            runtime = "window.app = true;"
            runtime_hash = hashlib.sha256(runtime.encode()).hexdigest()
            original = (f'<head><meta name="data-app-runtime-sha256" content="{runtime_hash}">'
                        '<meta name="data-app-bootstrap" content="deferred-content-v1">'
                        f'<meta name="data-app-local-snapshot" content="{snapshot}"></head>'
                        '<div data-data-status role="status">Loading dashboard…</div>'
                        f'<script>{runtime}</script><script>window.ready = true;</script>')
            index = folder / "index.html"
            index.write_text(original)
            build.prepare_dashboard_delivery(folder, dist)
            page = folder / "_dashboard.html"
            self.assertNotIn('id="paperreading-preview"', page.read_text())
            with patch.object(build, "LARGE_SNAPSHOT_BYTES", 1):
                build.prepare_dashboard_delivery(folder, dist)
            delivered = page.read_text()
            self.assertIn('3 篇论文 · 2 篇有评分', delivered)
            self.assertIn('href="?paper=highest">&lt;Scored&gt;</a><span>3.75</span>', delivered)
            self.assertLess(delivered.index('?paper=highest'), delivered.index('?paper=lower'))
            self.assertNotIn('?paper=missing', delivered)
            self.assertIn('aria-labelledby="paperreading-preview-title" hidden', delivered)
            self.assertEqual(index.read_text(), original)

    def test_portal_html_refresh_preserves_an_open_response(self):
        with tempfile.TemporaryDirectory() as directory:
            page = Path(directory) / "index.html"
            old = "旧版首页".encode()
            new = "更新后的首页和统计"
            page.write_bytes(old)
            with page.open("rb") as response:
                build.publish_html(page, new)
                self.assertEqual(response.read(), old)
                self.assertEqual(page.read_text(encoding="utf-8"), new)
            self.assertEqual(list(page.parent.iterdir()), [page])

    def test_portal_pages_only_uses_the_published_counts_and_preserves_unchanged_files(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            web, dist = root / "web", root / "web/dist"
            dist.mkdir(parents=True)
            (web / "portal").symlink_to(build.WEB / "portal", target_is_directory=True)
            (root / "library").mkdir()
            (root / "library/edition-notices.json").write_text("{}")
            counts = build.decision_counts([], {"accepted": 8, "submitted": 32, "scope": "主会",
                                                "sources": [{"url": "https://example.com/stats"}]})
            entries = [{"venue": "cvpr", "year": 2027, "conference": "CVPR", "kind": "conference",
                        "paperCount": 0, "status": "unavailable", **counts},
                       {"venue": "tpami", "year": 2026, "conference": "TPAMI", "kind": "journal", "paperCount": 17}]
            (dist / "catalog.json").write_text(json.dumps({"datasets": entries}))
            (dist / "paper-aliases.json").write_text("{}")
            # No paper snapshots or edition indexes exist in this fixture.
            with patch.object(build, "ROOT", root), patch.object(build, "WEB", web), patch.object(build, "compress"):
                build.build(SimpleNamespace(portal_pages_only=True))
                page = (dist / "index.html").read_text()
                self.assertIn('data-year="2026" data-readable><a class="edition-link" href="/tpami/2026/"', page)
                self.assertIn('data-year="2027"><a class="edition-link" href="/cvpr/2027/"', page)
                self.assertIn("暂无逐篇记录", page)
                self.assertNotIn('href="/cvpr/2026/"', page)
                files = {path: path.stat().st_mtime_ns for path in dist.rglob("*") if path.is_file()}
                build.build(SimpleNamespace(portal_pages_only=True))
                self.assertEqual(files, {path: path.stat().st_mtime_ns for path in files})

    def test_portal_asset_refresh_preserves_open_response_and_invalidates_old_gzip(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "source.js"
            asset = Path(directory) / "portal.js"
            compressed = asset.with_suffix(".js.gz")
            source.write_bytes(b"// restored source")
            asset.write_bytes(b"// previous version")
            compressed.write_bytes(gzip.compress(asset.read_bytes()))
            os.utime(source, (10, 10))
            os.utime(compressed, (20, 20))
            with asset.open("rb") as response:
                build.publish_asset(source, asset)
                self.assertEqual(response.read(), b"// previous version")
                self.assertGreater(asset.stat().st_mtime_ns, compressed.stat().st_mtime_ns)
            iclr.compress(asset)
            self.assertEqual(gzip.decompress(compressed.read_bytes()), source.read_bytes())

    def test_late_compression_keeps_the_timestamp_of_its_original_input(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "index.html"
            replacement = source.with_suffix(".next")
            compressed = source.with_suffix(".html.gz")
            source.write_bytes(b"old page")
            replacement.write_bytes(b"new page")
            os.utime(source, ns=(0, 1_000_000_000))
            os.utime(replacement, ns=(0, 2_000_000_000))
            replace = Path.replace

            def publish_during_compression(path, target):
                replace(replacement, source)
                return replace(path, target)

            with patch.object(Path, "replace", publish_during_compression):
                iclr.compress(source)
            self.assertLess(compressed.stat().st_mtime_ns, source.stat().st_mtime_ns)
            self.assertEqual(gzip.decompress(compressed.read_bytes()), b"old page")
            iclr.compress(source)
            self.assertEqual(gzip.decompress(compressed.read_bytes()), b"new page")

    def test_legacy_openalex_abstract_has_an_exact_doi_source_in_the_detail(self):
        from scripts.abstract_backfill import OPENALEX_JOURNAL_ABSTRACT
        from scripts.sync_library import base

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            folder = root / 'library/pr/2026'
            folder.mkdir(parents=True)
            paper = base('pr', 2026, 'sample', 'Example title', 'https://doi.org/10.1000/example')
            paper.update(doi='10.1000/example', abstract='Existing abstract.',
                         abstract_source=OPENALEX_JOURNAL_ABSTRACT, status='Published')
            raw = (json.dumps(paper) + '\n').encode()
            (folder / 'papers.jsonl').write_bytes(raw)
            (folder / 'manifest.json').write_text(json.dumps({
                'status': 'available', 'sha256': hashlib.sha256(raw).hexdigest(),
                'abstract_count': 1, 'author_count': 0, 'keyword_count': 0, 'retrieved_at': '2026-11-27T00:00:00Z',
            }))
            assets = root / 'assets'
            with patch.object(build, 'ROOT', root):
                snapshot = build.snapshot('pr', 2026, assets)
            chunk = snapshot['queries']['papers']['rows'][0]['detail_chunk']
            detail = json.loads((assets / f'{chunk}.json').read_text())['sample']
            self.assertEqual(detail['abstract_url'], 'https://api.openalex.org/works/doi:10.1000/example')
            self.assertEqual(detail['abstract_source'], OPENALEX_JOURNAL_ABSTRACT)
            self.assertEqual(detail['abstract'], paper['abstract'])

    def test_publication_notices_are_excluded_from_paper_decisions(self):
        statuses = ["Published", "Correction Notice", "Removal Notice", "Publication Removed"]
        counts = build.decision_counts([{"status": value} for value in statuses])
        self.assertEqual(counts["acceptedPaperCount"], 1)
        self.assertEqual(counts["pendingDecisionCount"], 0)

    def test_invalid_rating_rolls_back_and_closes_snapshot_index(self):
        from scripts.sync_library import base

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            folder = root / "library/neurips/2026"
            folder.mkdir(parents=True)
            good = base("neurips", 2026, "good", "First paper", "https://example.org/good")
            bad = base("neurips", 2026, "bad", "Second paper", "https://example.org/bad")
            bad["ratings"] = ["bad rating"]
            raw = "".join(json.dumps(paper) + "\n" for paper in (good, bad)).encode()
            (folder / "papers.jsonl").write_bytes(raw)
            (folder / "manifest.json").write_text(json.dumps({
                "status": "available", "sha256": hashlib.sha256(raw).hexdigest(),
            }))
            assets = root / "assets"
            connect = sqlite3.connect
            connections = []

            def track_connection(path):
                database = connect(path)
                connections.append(database)
                self.addCleanup(database.close)
                return database

            with patch.object(build, "ROOT", root), patch.object(build.sqlite3, "connect", track_connection):
                with self.assertRaisesRegex(ValueError, "Non-numeric review rating"):
                    build.snapshot("neurips", 2026, assets)
            self.assertEqual(len(connections), 1)
            with self.assertRaises(sqlite3.ProgrammingError):
                connections[0].execute("SELECT 1")
            with closing(connect(assets / "_search.sqlite3")) as database:
                self.assertEqual(database.execute("SELECT COUNT(*) FROM papers").fetchone(), (0,))

    def test_unavailable_paper_url_leaves_cached_abstract_and_alternate_link(self):
        from scripts.sync_library import base

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            folder = root / "library/wacv/2027"
            folder.mkdir(parents=True)
            url = "https://wacv.thecvf.com/virtual/2027/poster/123"
            paper = base("wacv", 2027, "archived", "Earlier poster", url)
            paper.update(abstract="Cached text.", abstract_source="Official snapshot", abstract_url=url,
                         unavailable_paper_url=url, program_url=url, arxiv_url="https://arxiv.org/abs/2602.15819v2")
            raw = (json.dumps(paper) + "\n").encode()
            (folder / "papers.jsonl").write_bytes(raw)
            (folder / "manifest.json").write_text(json.dumps({
                "status": "available", "sha256": hashlib.sha256(raw).hexdigest(), "abstract_count": 1,
                "author_count": 0, "keyword_count": 0, "retrieved_at": "2026-11-28T00:00:00Z",
            }))
            assets = root / "assets"
            with patch.object(build, "ROOT", root):
                snapshot = build.snapshot("wacv", 2027, assets)
            chunk = snapshot["queries"]["papers"]["rows"][0]["detail_chunk"]
            detail = json.loads((assets / f"{chunk}.json").read_text())["archived"]
            self.assertEqual(detail["paper_url"], "")
            self.assertNotIn("program_url", detail)
            self.assertNotIn("abstract_url", detail)
            for field in ("abstract", "abstract_source", "arxiv_url"):
                self.assertEqual(detail[field], paper[field])

    def test_related_link_requires_the_verified_previous_url_and_title(self):
        from scripts.sync_library import base

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            folder = root / "library/wacv/2027"
            folder.mkdir(parents=True)
            program = "https://wacv.thecvf.com/virtual/2027/poster/123"
            publisher = "https://openaccess.thecvf.com/content/WACV2027/html/paper.html"
            template = base("wacv", 2027, "verified", "Published title", publisher)
            template.update(previous_paper_url=program, title_aliases=["Program title"])
            papers = [template, dict(template, id="wrong-url", previous_paper_url=program + "4"),
                      dict(template, id="wrong-title", title_aliases=["Unrelated title"])]
            raw = "".join(json.dumps(paper) + "\n" for paper in papers).encode()
            (folder / "papers.jsonl").write_bytes(raw)
            (folder / "manifest.json").write_text(json.dumps({
                "status": "available", "sha256": hashlib.sha256(raw).hexdigest(),
                "abstract_count": 0, "author_count": 0, "keyword_count": 0, "retrieved_at": "2026-12-01T00:00:00Z",
            }))
            link = {"title": "Program title", "original_url": program,
                    "url": "https://example.org/project", "label": "作者项目页"}
            media = {**link, "url": "https://wacv.thecvf.com/media/PosterPDFs/WACV%202027/123.png",
                     "label": "WACV 官方海报"}
            assets = root / "assets"
            with patch.object(build, "ROOT", root), patch.object(build, "verified_links",
                    return_value={paper["id"]: {"related_source": link, "presentation_media": media} for paper in papers}):
                snapshot = build.snapshot("wacv", 2027, assets)
            for row in snapshot["queries"]["papers"]["rows"]:
                chunk = json.loads((assets / f"{row['detail_chunk']}.json").read_text())
                detail = chunk[row["id"]]
                self.assertEqual(detail["paper_url"], publisher)
                self.assertNotIn("previous_paper_url", detail)
                if row["id"] == "verified":
                    self.assertEqual(detail["related_source"], {"url": link["url"], "label": link["label"]})
                    self.assertEqual(detail["presentation_media"], {"url": media["url"], "label": media["label"]})
                else:
                    self.assertNotIn("related_source", detail)
                    self.assertNotIn("presentation_media", detail)

    def test_author_abstracts_keep_full_text_and_are_labelled_as_preprints(self):
        from scripts.sync_library import base

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            folder = root / "library/accv/2026"
            folder.mkdir(parents=True)
            author = base("accv", 2026, "author", "Example", "https://example.org/paper")
            author.update(abstract="Public abstract.", abstract_source="arXiv 作者稿（已核对署名）",
                          abstract_url="https://arxiv.org/abs/2601.00001")
            licensed = dict(author, id="licensed", abstract_source="作者预印本（arXiv，CC BY-SA 4.0）")
            earlier = dict(author, id="earlier", abstract_source="arXiv v2 · 作者曾标注 Spotlight，现行日程待核实")
            official = dict(author, id="official", abstract_source="CVF 官方论文集",
                            abstract_url="https://openaccess.thecvf.com/content/ACCV2026/html/Example.html")
            raw = "".join(json.dumps(paper) + "\n" for paper in (author, licensed, earlier, official)).encode()
            (folder / "papers.jsonl").write_bytes(raw)
            (folder / "manifest.json").write_text(json.dumps({
                "status": "available", "sha256": hashlib.sha256(raw).hexdigest(), "abstract_count": 4,
                "author_count": 0, "keyword_count": 0, "retrieved_at": "2026-11-28T00:00:00Z",
            }))
            assets = root / "assets"
            with patch.object(build, "ROOT", root):
                snapshot = build.snapshot("accv", 2026, assets)
            preview, licensed_preview, earlier_preview, formal = snapshot["queries"]["papers"]["rows"]
            self.assertTrue(preview["preprint_preview"])
            self.assertTrue(licensed_preview["preprint_preview"])
            self.assertTrue(earlier_preview["preprint_preview"])
            self.assertNotIn("preprint_preview", formal)
            self.assertIn("上述摘要中有 3 篇源自作者预印本", snapshot["iclr"]["coverageMessage"])
            detail = json.loads((assets / f"{preview['detail_chunk']}.json").read_text())["author"]
            self.assertEqual((detail["abstract"], detail["abstract_url"]), (author["abstract"], author["abstract_url"]))
            self.assertEqual(detail["arxiv_url"], author["abstract_url"])
            self.assertEqual(detail["paper_url"], author["paper_url"])

    def test_arxiv_shortcut_uses_only_valid_landing_pages_of_existing_abstracts(self):
        url = "https://arxiv.org/abs/2601.00001v2"
        rows = [
            {"id": "preprint", "preprint_abstract": "Author text.", "preprint_url": url},
            {"id": "existing", "abstract": "Existing text.", "abstract_url": url,
             "arxiv_url": "https://arxiv.org/abs/2601.00001v3"},
            {"id": "different-host", "abstract": "Public text.", "abstract_url": url.replace(".org/", ".org.example.com/")},
            {"id": "missing-text", "abstract_url": url},
            {"id": "missing-page", "abstract": "Cached text.", "abstract_url": url, "unavailable_paper_url": url},
        ]
        self.assertEqual(build.arxiv_source_links(rows), {"preprint": url})

    def test_icip_journal_and_one_page_appearances_are_excluded_from_paper_decisions(self):
        statuses = ["Oral", "Journal Presentation", "Work-in-Progress"]
        counts = build.decision_counts([{"status": value} for value in statuses])
        self.assertEqual(counts["acceptedPaperCount"], 1)
        self.assertEqual(counts["pendingDecisionCount"], 0)

    def test_program_only_presentations_are_excluded_from_paper_decisions(self):
        statuses = ["Published", "Oral (program only)", "Poster (program only)", "Demo (program only)",
                    "Satellite Workshop (program only)"]
        counts = build.decision_counts([{"status": value} for value in statuses])
        self.assertEqual(counts["acceptedPaperCount"], 1)
        self.assertEqual(counts["pendingDecisionCount"], 0)

    def test_acceptance_list_with_journal_presentations_has_separate_scope(self):
        statistics = {"accepted": 4589, "submitted": None, "includes_journal_presentations": True,
                      "scope": "公开名单含期刊展示", "sources": [{"url": "https://example.com/list"}]}
        for submitted in (None, 11200):
            entry = {"paperCount": 4581, **build.decision_counts([], dict(statistics, submitted=submitted))}
            self.assertIsNone(entry["acceptedPaperCount"])
            self.assertEqual(entry["acceptanceListCount"], 4589)
            overview, details = build.conference_count_display(entry, "出版记录")
            self.assertIn("<span>录取名单</span> 4,589", overview)
            if submitted is not None:
                self.assertIn(" · <span>总投稿</span> 11,200", overview)
            self.assertIn("公开名单含期刊展示", details)
            self.assertNotIn("录取率", details)

    def test_confirmed_totals_take_precedence_over_a_supplementary_roster(self):
        statistics = {"accepted": 20, "submitted": 100, "acceptance_list_count": 18,
                      "scope": "主赛道", "sources": [{"url": "https://example.com/stats"}]}
        entry = {"paperCount": 18, **build.decision_counts([], statistics)}
        overview, details = build.conference_count_display(entry, "出版记录")
        self.assertEqual(overview, "<span>录取</span> 20 / <span>总投稿</span> 100")
        self.assertIn("录取率 20.00%", details)

    def test_author_reported_review_counts_are_visible_before_paper_list(self):
        statistics = {"accepted": 55, "submitted": 420, "submitted_label": "送审",
                      "author_reported_statistics": True, "scope": "主技术赛道作者披露",
                      "sources": [{"url": "https://example.com/decisions"}]}
        entry = {"paperCount": 0, **build.decision_counts([], statistics)}
        overview, details = build.conference_count_display(entry, "")
        self.assertIn("<span>录取</span> 55 / <span>送审</span> 420", overview)
        self.assertIn("作者披露", overview)
        self.assertIn("主技术赛道作者披露", details)
        self.assertIn("送审录取率 13.10%", details)

    def test_prepare_only_preserves_existing_export_preferences(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            web = root / "web"
            (web / "src").mkdir(parents=True)
            preferences = {"selected": "markdown", "destinations": ["local"]}
            (web / "src/data.json").write_text(json.dumps({"exportPreferences": preferences}))
            with patch.object(iclr, "ROOT", root), patch.object(iclr, "WEB", web), \
                    patch.object(iclr, "snapshot", return_value={}), \
                    patch.object(iclr.sys, "argv", ["build_iclr_web.py", "--prepare-only", "--year", "2027"]):
                iclr.main()
            self.assertEqual(json.loads((web / "src/data.json").read_text())["exportPreferences"], preferences)

    def exercise_build(self, fail=False, corrupt=False, stale_coverage=False, participant_stats=False,
                       compression_failure=False, open_reader=False, reviewed_stats=False, repair=False):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            web = root / "web"
            (root / ".runtime").mkdir()
            (root / "library").mkdir()
            stats = {"accepted": 7, "submitted": 21, "participant_reported_submissions": True,
                     "scope": "参会机构公告", "sources": [{"url": "https://example.com/stats"}]}
            if reviewed_stats:
                stats.update(submitted_label="送审", participant_reported_submissions=False)
            (root / "library/conference-statistics.json").write_text(json.dumps(
                {"iclr/2027": stats} if participant_stats or reviewed_stats else {}))
            notice = {"label": "Post count", "description": "Historical public snapshot had 3 records.",
                      "url": "https://example.com/public-snapshot", "show_when_available": True}
            (root / "library/edition-notices.json").write_text(json.dumps({"iclr/2027": notice}))
            report = root / "library/review-coverage/editions.json"
            report.parent.mkdir()
            counts = {"papers": 3 if stale_coverage else 2, "journal_presentations": 1, "with_text": 0,
                      "checked_empty": 0, "without_verified_result": 2 if stale_coverage else 1, "review_notes": 0}
            report.write_text(json.dumps({"checked_at": "2026-11-26", "editions": [
                {"venue": "iclr", "year": 2026, **counts, "review_notes": 7},
                {"venue": "iclr", "year": 2027, **counts},
            ]}))
            (web / "src/content").mkdir(parents=True)
            (web / "src/data.json").write_text('{"original":true}')
            source = root / "iclr2027"
            source.mkdir()
            (source / "papers.jsonl").write_text("current source")
            manifest = {"output_sha256": {"papers.jsonl": hashlib.sha256(b"current source").hexdigest()}}
            (source / "manifest.json").write_text(json.dumps(manifest))
            if corrupt:
                (source / "papers.jsonl").write_text("damaged source")
            old = web / "dist/iclr/2027/index.html"
            other = web / "dist/cvpr/2025/index.html"
            for file in (old, other):
                file.parent.mkdir(parents=True, exist_ok=True)
                file.write_text("old site")
            revision = "a" * 64
            old_bootstrap = f"snapshot.{'b' * 64}.json"
            bootstrap = f"snapshot.{'c' * 64}.json"
            if repair:
                old.write_text(f'<meta name="data-app-local-snapshot" content="{old_bootstrap}">old site')
                old.with_name(old_bootstrap).write_text('{"previous":true}')
            original_html = old.read_text()
            runtime = "window.runtime = true;"
            content = "window.content = true;"
            runtime_hash = hashlib.sha256(runtime.encode()).hexdigest()
            content_hash = hashlib.sha256(content.encode()).hexdigest()
            new_html = ('<html><head><meta name="data-app-content" content="deferred-content-v1">'
                        f'<meta name="data-app-local-snapshot" content="{bootstrap}">'
                        f'<meta name="data-app-runtime-sha256" content="{runtime_hash}">'
                        f'</head><body><script>{runtime}</script><script>{content}</script></body></html>')
            expected_html = original_html

            def snapshot(year, assets):
                self.assertEqual(year, 2027)
                assets.mkdir()
                (assets / "00.json").write_text('{"current":"details"}')
                with closing(sqlite3.connect(assets / "_search.sqlite3")) as database, database:
                    database.execute("CREATE TABLE papers (id TEXT PRIMARY KEY, search TEXT, keywords TEXT)")
                    database.executemany("INSERT INTO papers VALUES (?, ?, ?)", [
                        ("p1", "First paper\n", "Image restoration"),
                        ("p2", "Second paper\n", "Image restoration;Denoising"),
                    ])
                return {"iclr": {"revision": revision}, "fresh": True,
                        "queries": {"papers": {"rows": [{}, {}]}}}

            def compile_site(command, **kwargs):
                # The old site must stay served throughout compilation.
                self.assertEqual(other.read_text(), "old site")
                self.assertEqual(old.read_text(), expected_html)
                self.assertEqual((web / "src/data.json").read_text(), '{"original":true}')
                if "--project-dir" not in command:
                    self.assertEqual(Path(command[2]).name, "index.mjs")
                    Path(command[-1]).write_bytes(b"test reader index")
                    return
                project = Path(command[command.index("--project-dir") + 1])
                fresh = json.loads((project / "src/data.json").read_text())
                self.assertTrue(fresh["fresh"])
                self.assertIsNone(fresh["iclr"]["officialSubmissionCount"])
                if participant_stats:
                    self.assertEqual(fresh["iclr"]["reportedSubmissionCount"], 21)
                    self.assertEqual(fresh["iclr"]["statisticsSources"], stats["sources"])
                    entry = {"paperCount": 2, **build.decision_counts([], stats)}
                    label, scope = build.conference_count_display(entry, "")
                    self.assertIn("<span>录取</span> 7 / <span>总投稿</span> 21", label)
                    self.assertIn("参会机构披露", label)
                    self.assertIn("投稿据参会机构", scope)
                    self.assertEqual(fresh["iclr"]["coverageMessage"], f"{scope}。 {notice['description']}")
                elif reviewed_stats:
                    self.assertNotIn("reportedSubmissionCount", fresh["iclr"])
                    self.assertIn("录取 7 / 送审 21", fresh["iclr"]["coverageMessage"])
                else:
                    self.assertNotIn("reportedSubmissionCount", fresh["iclr"])
                    self.assertNotIn("statisticsSources", fresh["iclr"])
                    self.assertEqual(fresh["iclr"]["coverageMessage"], notice["description"])
                self.assertEqual(fresh["iclr"]["coverageNoticeSource"],
                                 {"label": notice["label"], "url": notice["url"]})
                self.assertNotIn("availabilityNotice", fresh["iclr"])
                expected = None if stale_coverage else {"checked_at": "2026-11-26", **counts}
                self.assertEqual(fresh["iclr"].get("reviewCoverage"), expected)
                if fail:
                    raise subprocess.CalledProcessError(1, command)
                (project / "dist").mkdir()
                (project / "dist/index.html").write_text(new_html)
                (project / "dist" / bootstrap).write_text('{"current":true}')

            compress = build.compress
            rmtree = build.shutil.rmtree

            def cleanup(path, *args, **kwargs):
                if open_reader and Path(path).parent.name == "retired-editions":
                    (Path(path) / ".nfs-reader").touch()
                    raise OSError(errno.ENOTEMPTY, "Old index still open")
                return rmtree(path, *args, **kwargs)

            def compress_before_publication(path, **_):
                self.assertEqual(old.read_text(), expected_html)
                if compression_failure:
                    raise OSError("Compression failed")
                compress(path)

            with patch.object(build, "ROOT", root), patch.object(build, "WEB", web), \
                    patch.object(build, "__file__", str(root / "scripts/build_library.py")), \
                    patch.object(build, "iclr_snapshot", side_effect=snapshot) as read_snapshot, \
                    patch.object(build, "compress", side_effect=compress_before_publication), \
                    patch.object(build.shutil, "rmtree", side_effect=cleanup), \
                    patch.object(build.subprocess, "run", side_effect=compile_site) as compiler:
                if compression_failure:
                    with self.assertRaisesRegex(OSError, "Compression failed"):
                        build.build_one("iclr", 2027)
                elif fail or corrupt:
                    with self.assertRaises(ValueError if corrupt else subprocess.CalledProcessError):
                        build.build_one("iclr", 2027)
                else:
                    build.build_one("iclr", 2027)
                self.assertEqual(read_snapshot.call_count, 0 if corrupt else 1)
                self.assertEqual(compiler.call_count, 0 if corrupt else 1 if fail else 2)
                if repair:
                    previous = old.with_name(old_bootstrap)
                    self.assertEqual(previous.read_text(), '{"previous":true}')
                    expected_html = new_html
                    build.build_one("iclr", 2027)
                    self.assertEqual(compiler.call_count, 2)
                    assets = web / "dist/data/iclr/2027" / revision
                    (assets / "00.json").unlink()
                    (assets / "_search.sqlite3").unlink()
                    build.build_one("iclr", 2027)
                    self.assertEqual(compiler.call_count, 4)
                    self.assertEqual((assets / "00.json").read_text(), '{"current":"details"}')
                    self.assertEqual(previous.read_text(), '{"previous":true}')
            self.assertEqual(old.read_text(), original_html if fail or corrupt or compression_failure else new_html)
            self.assertEqual(old.with_suffix(".html.gz").is_file(), not (fail or corrupt or compression_failure))
            if not fail and not corrupt and not compression_failure:
                # The fast page is available before the portal is rebuilt.
                served_html = old.with_name("_dashboard.html").read_text()
                for digest, script in ((runtime_hash, runtime), (content_hash, content)):
                    name = f"{digest}.js"
                    self.assertIn(f'src="/dashboard-assets/{name}"', served_html)
                    self.assertEqual((web / "dist/dashboard-assets" / name).read_text(), script)
                database = web / "dist/data/iclr/2027" / revision / "_search.sqlite3"
                stats, ranking = read_snapshot_ranking(database)
                self.assertEqual(stats["paper_count"], 2)
                self.assertEqual(ranking[0], ["image restoration", "Image restoration", 2])
            self.assertEqual(other.read_text(), "old site")
            self.assertEqual((web / "src/data.json").read_text(), '{"original":true}')
            if open_reader:
                runtime = root / ".runtime"
                self.assertEqual(list(runtime.glob("library-build-*")), [])
                retired, = (runtime / "retired-editions").iterdir()
                (retired / ".nfs-reader").unlink()
                build.clear_retired_edition(retired)
                self.assertFalse(retired.exists())

    def test_build_reads_fresh_source_without_reusing_deployed_snapshot(self):
        self.exercise_build()

    def test_keeps_previous_bootstrap_and_recovers_missing_snapshot_assets(self):
        self.exercise_build(repair=True)

    def test_publish_completes_while_an_old_reader_holds_the_retired_index(self):
        self.exercise_build(open_reader=True)

    def test_participant_submission_counts_keep_their_source_on_both_pages(self):
        self.exercise_build(participant_stats=True)

    def test_reviewed_counts_are_not_reported_as_total_submissions(self):
        self.exercise_build(reviewed_stats=True)

    def test_compiler_failure_preserves_all_delivered_pages_and_source(self):
        self.exercise_build(fail=True)

    def test_compression_failure_preserves_all_delivered_pages_and_source(self):
        self.exercise_build(compression_failure=True)

    def test_outdated_review_coverage_does_not_disagree_with_snapshot(self):
        self.exercise_build(stale_coverage=True)

    def test_modified_source_is_rejected_before_compilation(self):
        self.exercise_build(corrupt=True)


if __name__ == "__main__":
    unittest.main()
