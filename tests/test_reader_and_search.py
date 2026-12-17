import gzip
import json
import os
import shutil
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import patch
from contextlib import closing
from functools import partial
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import ProxyHandler, Request, build_opener

from scripts.serve_paperreading import DashboardHandler
from scripts.search_index import prepare_search_index
from scripts.snapshot_indexes import archive_index, archive_path


class PaperReadingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        root = Path(cls.temp.name)
        cls.revision = "1" * 64
        folder = root / "iclr/2027"
        folder.mkdir(parents=True)
        (root / "_paper-reader.html").write_text("<title>__TITLE__</title><script type='application/json'>__PAPER__</script>")
        (folder / "index.html").write_text("annual dashboard")
        with closing(sqlite3.connect(folder / "_reader.sqlite3")) as db:
            db.execute("CREATE TABLE papers(id TEXT PRIMARY KEY, payload TEXT)")
            db.execute("CREATE TABLE edition(metadata TEXT)")
            data = {"paper": {"title": "A < B __PAPER__"}, "detail": {"id": "xyz", "abstract": "Full abstract."}}
            db.execute("INSERT INTO edition VALUES (?)", (json.dumps({"year": 2027, "revision": cls.revision}),))
            db.execute("INSERT INTO papers VALUES (?,?)", ("xyz", json.dumps(data))); db.commit()
        assets = root / "data/iclr/2027" / cls.revision
        assets.mkdir(parents=True)
        cls.search_database = assets / "_search.sqlite3"
        with closing(sqlite3.connect(cls.search_database)) as db:
            db.execute("CREATE TABLE papers(id TEXT PRIMARY KEY, search TEXT NOT NULL, keyword_search TEXT NOT NULL, "
                       "title_search TEXT NOT NULL, abstract_search TEXT NOT NULL)")
            db.executemany("INSERT INTO papers VALUES (?,?,?,?,?)", [
                ("literal", "", "video restoration", "diffusion", ""),
                ("vsr", "", "", "video super resolution with diffusion", ""),
                ("degraded", "", "", "super resolution for low quality videos", ""),
                ("noise", "", "", "", "video denoising"),
                ("uhd", "", "", "raw to raw denoising for extreme low light ultra hd video", ""),
                ("joint", "", "", "low light video enhancement frame interpolation and deblurring", ""),
                ("upscalers", "", "", "turbovsr fantastic video upscalers and where to find them", ""),
                ("low-light", "", "", "a memory controller dominated network for low light video enhancement", ""),
                ("low-light-reverse", "", "", "", "enhancement of low illumination videos"),
                ("compressed-quality", "", "", "efficient compressed video quality enhancement", ""),
                ("compressed-removal", "", "", "", "reduction of video compression artifacts"),
                ("compressed-reduction", "", "", "video compression artifact reduction", ""),
                ("quality-assessment", "", "", "compressed video quality assessment with fine grained artifact perception", ""),
                ("cn-image", "", "", "", "图像超分辨率"),
                ("cn-literal", "", "图像修复", "", ""),
                ("generation", "", "", "denoising for real world video generation", ""),
                ("enhancement-unrelated", "", "", "video enhancement for 4d avatarization", ""),
                ("interpolation-unrelated", "", "", "video frame interpolation", ""),
                ("unrelated", "", "single image super resolution", "video tracking", "")])
            db.commit()
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), partial(DashboardHandler, directory=str(root)))
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.url = "http://127.0.0.1:" + str(cls.server.server_port)
        cls.client = build_opener(ProxyHandler({}))

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown(); cls.thread.join(); cls.server.server_close(); cls.temp.cleanup()

    def search(self, keywords="video restoration", **filters):
        query = dict(conference="iclr", year="2027", revision=self.revision, q="", keywords=keywords, keyword_scope="all")
        with self.client.open(self.url + "/api/search?" + urlencode({**query, **filters})) as response:
            return json.load(response)

    def test_historical_search_reopens_a_losslessly_archived_index(self):
        revision = "a" * 64
        folder = self.search_database.parent.with_name(revision)
        folder.mkdir()
        path = folder / self.search_database.name
        shutil.copyfile(self.search_database, path)
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("CREATE TABLE metadata(revision TEXT)")
            db.execute("INSERT INTO metadata VALUES (?)", (revision,))
            db.execute("CREATE TABLE payload(data BLOB)")
            db.execute("INSERT INTO payload VALUES (zeroblob(100000))")
        original = path.read_bytes()
        self.assertGreater(archive_index(path), 0)
        self.assertFalse(path.exists())
        self.assertEqual(gzip.decompress(archive_path(path).read_bytes()), original)
        self.assertEqual(self.search(revision=revision)["ids"], ["literal"])
        self.assertEqual(path.read_bytes(), original)
        with self.assertRaises(HTTPError) as error:
            self.client.open(self.url + f"/data/iclr/2027/{revision}/_search.sqlite3.gz")
        self.assertEqual(error.exception.code, 404)
    def test_expansion_extends_literal_results_and_preserves_scope_and_exclusions(self):
        self.assertEqual(self.search()["ids"], ["literal"])
        expanded = self.search(subtopics="1")
        compression = {"compressed-quality", "compressed-removal", "compressed-reduction"}
        self.assertEqual(set(expanded["ids"]), {"literal", "vsr", "degraded", "noise", "uhd", "joint",
                                                "upscalers", "low-light", "low-light-reverse"} | compression)
        self.assertEqual(expanded["matches"], {"vsr": "视频超分辨率", "degraded": "视频超分辨率",
                                              "noise": "视频去噪", "uhd": "视频去噪", "joint": "视频低光增强",
                                              "upscalers": "视频超分辨率", "low-light": "视频低光增强",
                                              "low-light-reverse": "视频低光增强",
                                              **dict.fromkeys(compression, "视频去压缩伪影")})
        for query in ("视频修复", "视频复原"):
            with self.subTest(query=query):
                self.assertEqual(self.search(query)["ids"], ["literal"])
                self.assertEqual(self.search(query, subtopics="1"), expanded)
        self.assertEqual(self.search("diffusion restoration video", subtopics="1")["ids"], ["literal", "vsr"])
        self.assertEqual(self.search(subtopics="1", keyword_scope="keywords")["ids"], ["literal"])
        self.assertIn("compressed-removal", self.search(subtopics="1", keyword_scope="abstract")["ids"])
        self.assertNotIn("compressed-removal", self.search(subtopics="1", keyword_scope="title")["ids"])
        self.assertEqual(set(self.search(subtopics="1", exclude="diffusion")["ids"]),
                         {"degraded", "noise", "uhd", "joint", "upscalers", "low-light", "low-light-reverse"} | compression)

    def test_indexed_expansion_preserves_language_scope_and_exclusions(self):
        if not prepare_search_index(self.search_database):
            self.skipTest("SQLite trigram index unavailable")
        for query in ("图像修复", "图像复原", "image restoration"):
            with self.subTest(query=query):
                for scope, expected in (("abstract", ["cn-image"]), ("keywords", ["cn-literal", "unrelated"])):
                    result = self.search(query, subtopics="1", keyword_scope=scope)
                    self.assertEqual(result["ids"], expected)
                    with patch("scripts.search_index.has_search_index", return_value=False):
                        self.assertEqual(result, self.search(query, subtopics="1", keyword_scope=scope))
        self.assertEqual(self.search("diffusion restoration video", subtopics="1", exclude="super resolution")["ids"], ["literal"])

    def test_exclusion_only_keeps_scope_and_snapshot_order_with_an_index(self):
        if not prepare_search_index(self.search_database):
            self.skipTest("SQLite trigram index unavailable")
        for scope, terms, removed in (
            ("all", "video diffusion", {"literal", "vsr"}),
            ("keywords", "super resolution", {"unrelated"}),
            ("title", "super resolution", {"vsr", "degraded"}),
            ("abstract", "video", {"noise", "low-light-reverse", "compressed-removal"}),
            ("all", "图像", {"cn-image", "cn-literal"}),
        ):
            with self.subTest(scope=scope, terms=terms):
                actual = self.search("", exclude=terms, keyword_scope=scope)
                with patch("scripts.search_index.has_search_index", return_value=False):
                    self.assertEqual(actual, self.search("", exclude=terms, keyword_scope=scope))
                self.assertEqual(actual["ids"], [id for id in self.search("")["ids"] if id not in removed])

    def test_reader_serves_only_the_requested_record_and_preserves_the_old_link(self):
        url = self.url + "/iclr/2027/?paper=xyz"
        with self.client.open(Request(url, headers={"Accept-Encoding":"gzip"})) as response:
            html = gzip.decompress(response.read()).decode()
            self.assertIn("<title>A &lt; B __PAPER__</title>", html)
            data = json.loads(html.split("<script type='application/json'>")[1].split("</script>")[0])
            self.assertEqual(data["paper"]["title"], "A < B __PAPER__")
            self.assertNotIn("annual dashboard", html)
        with self.client.open(Request(url, method="HEAD")) as response:
            self.assertEqual(response.read(), b"")
        for path, code in [("/iclr/2027/?paper=missing", 404), ("/iclr/2027/?paper=x&paper=y", 400), ("/iclr/2027/_reader.sqlite3", 404)]:
            with self.assertRaises(HTTPError) as error:
                self.client.open(self.url + path)
            self.assertEqual(error.exception.code, code)
        with self.client.open(self.url + "/iclr/2027/") as response:
            self.assertEqual(response.read(), b"annual dashboard")

    def test_old_duplicate_bookmark_opens_the_canonical_publication(self):
        with patch("scripts.serve_paperreading.publication_exclusions", return_value={"older": {"canonical_id": "xyz"}}):
            with self.client.open(self.url + "/iclr/2027/?paper=older") as response:
                self.assertEqual(response.url, self.url + "/iclr/2027/?paper=xyz")

    def test_missing_bookmark_shows_edition_and_an_available_source(self):
        venue = Path(self.temp.name) / "cvpr/2027"
        venue.mkdir(parents=True)
        self.addCleanup(shutil.rmtree, venue)
        shutil.copyfile(Path(self.temp.name) / "iclr/2027/_reader.sqlite3", venue / "_reader.sqlite3")
        forum = "abCDe12345"
        official = "https://example.org/paper?id=1&source=proceedings"
        links = {"older": {"paper_url": official}, "unsafe": {"paper_url": "javascript:alert(1)"}}
        for path, source in (
            (f"iclr/2027/?paper={forum}", f"https://openreview.net/forum?id={forum}"),
            ("cvpr/2027/?paper=older", official.replace("&", "&amp;")),
            (f"cvpr/2027/?paper={forum}", ""),
            ("cvpr/2027/?paper=unsafe", ""),
        ):
            with self.subTest(path=path), patch("scripts.serve_paperreading.verified_links", return_value=links):
                with self.assertRaises(HTTPError) as error:
                    self.client.open(Request(f"{self.url}/{path}", headers={"Accept-Encoding": "gzip"}))
                with error.exception as response:
                    self.assertEqual(response.code, 404)
                    self.assertEqual(response.headers["Content-Encoding"], "gzip")
                    body = gzip.decompress(response.read()).decode()
                self.assertIn("当前快照找不到这篇论文", body)
                self.assertIn(f'href="/{path.split("?")[0]}"', body)
                self.assertIn('href="/reading-list/"', body)
                if source:
                    self.assertIn(f'href="{source}"', body)
                else:
                    self.assertNotIn("在原始来源查找", body)
                self.assertNotIn("Full abstract.", body)

    def test_historical_bookmark_links_to_verified_archive_with_a_date(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            report = root / "library/review-coverage/iclr-2027-historical-forums.json"
            report.parent.mkdir(parents=True)
            forum = "abCDe12345"
            report.write_text(json.dumps({"forums": {
                forum: {"archive_submission_id": 12345, "archive_retrieved_at": "2026-11-24T17:24:07Z"},
                "unsafeID01": {"archive_submission_id": "12345", "archive_retrieved_at": "2026-11-24"},
            }}))
            with patch("scripts.serve_paperreading.ROOT", root):
                for paper, archived in ((forum, True), ("unsafeID01", False), ("anotherID1", False)):
                    with self.subTest(paper=paper), self.assertRaises(HTTPError) as error:
                        self.client.open(f"{self.url}/iclr/2027/?paper={paper}")
                    with error.exception as response:
                        self.assertEqual(response.code, 404)
                        text = response.read().decode()
                    self.assertEqual("https://potentialpaper.com/s/12345" in text, archived)
                    self.assertEqual("2026-11-24 的第三方历史归档" in text, archived)
                    self.assertIn(f"https://openreview.net/forum?id={paper}", text)

    def test_paper_detail_is_small_and_scoped_to_edition_and_revision(self):
        path = self.url + "/api/paper-detail?"
        params = dict(conference="iclr", year=2027, revision=self.revision, paper_id="xyz")
        with self.client.open(path + urlencode(params)) as response:
            self.assertEqual(json.load(response), {
                "revision": self.revision, "detail": {"id": "xyz", "abstract": "Full abstract."}})
        for overrides, status in [
            ({"revision": "2" * 64}, 409), ({"paper_id": "unknown"}, 404),
            ({"paper_id": "../xyz"}, 400), ({"conference": "cvpr"}, 503),
        ]:
            with self.assertRaises(HTTPError) as error:
                self.client.open(path + urlencode({**params, **overrides}))
            self.assertEqual(error.exception.code, status)

    def test_journal_bookmark_redirects_after_a_paper_is_assigned_to_the_next_year(self):
        root = Path(self.temp.name)
        earliest = root / "pr/2025"
        old = root / "pr/2026"
        current = root / "pr/2027"
        earliest.mkdir(parents=True)
        old.mkdir(parents=True)
        current.mkdir(parents=True)
        for directory in (earliest, old):
            with closing(sqlite3.connect(directory / "_reader.sqlite3")) as db:
                db.execute("CREATE TABLE papers(id TEXT, payload TEXT)")
        (current / "_reader.sqlite3").write_bytes((root / "iclr/2027/_reader.sqlite3").read_bytes())
        exclusions = {
            2025: {"xyz": {"canonical_id": "xyz", "canonical_year": 2026},
                   "loop": {"canonical_id": "loop", "canonical_year": 2026}},
            2026: {"xyz": {"canonical_id": "xyz", "canonical_year": 2027},
                   "missing": {"canonical_id": "missing", "canonical_year": 2027},
                   "loop": {"canonical_id": "loop", "canonical_year": 2025}},
        }
        with patch("scripts.serve_paperreading.publication_exclusions",
                   side_effect=lambda venue, year: exclusions.get(int(year), {})):
            with self.client.open(self.url + "/pr/2026/?paper=xyz") as response:
                self.assertEqual(response.url, self.url + "/pr/2027/?paper=xyz")
            with self.client.open(self.url + "/pr/2025/?paper=xyz") as response:
                self.assertEqual(response.url, self.url + "/pr/2027/?paper=xyz")
            with self.assertRaises(HTTPError) as error:
                self.client.open(self.url + "/pr/2026/?paper=missing")
            self.assertEqual(error.exception.code, 404)
            with self.assertRaises(HTTPError) as error:
                self.client.open(self.url + "/pr/2025/?paper=loop", timeout=2)
            self.assertEqual(error.exception.code, 404)

    def test_updating_catalog_serves_current_contents_while_gzip_is_rebuilding(self):
        root = Path(self.temp.name)
        source = root / "catalog.json"
        archive = root / "catalog.json.gz"
        archive.write_bytes(gzip.compress(b"old"))
        source.write_bytes(b"current")
        os.utime(archive, (1, 1))
        with self.client.open(Request(self.url + "/catalog.json", headers={"Accept-Encoding": "gzip"})) as response:
            self.assertIsNone(response.headers.get("Content-Encoding"))
            self.assertEqual(response.read(), b"current")
