"""Check HTTP caching, year isolation and exact literal abstract search."""
import base64
import gzip
import hashlib
import importlib.util
import json
import os
import sqlite3
import tempfile
import threading
import unittest
from contextlib import closing
from functools import partial
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import ProxyHandler, Request, build_opener

from scripts.review_text import write_review_rows
from scripts.search_index import prepare_search_index
from scripts.build_library import prepare_dashboard_delivery

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("paper_server", ROOT / "scripts/serve_paperreading.py")
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class ServerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temporary = tempfile.TemporaryDirectory()
        cls.directory = Path(cls.temporary.name)
        cls.revision = "a" * 64
        (cls.directory / "index.html").write_text("PaperReading")
        (cls.directory / "index.html.gz").write_bytes(gzip.compress(b"PaperReading"))
        for year in [2026, 2027]:
            folder = cls.directory / "data/iclr" / str(year) / cls.revision
            folder.mkdir(parents=True)
            (folder / "00.json").write_text('{}')
            with closing(sqlite3.connect(folder / "_search.sqlite3")) as database, database:
                database.execute("CREATE TABLE papers (id TEXT, search TEXT, keywords TEXT, keyword_search TEXT, title_search TEXT, abstract_search TEXT)")
                database.executemany("INSERT INTO papers VALUES (?, ?, ?, ?, ?, ?)", [(f"{year}-a", "title-only multi-agent\nabstract only needle%_ 图像", "Image Restoration; Multi-Agent; 图像", "image restoration multi agent 图像", "title only multi agent", "abstract only needle 图像"), (f"{year}-b", "another\nsecond abstract", "Diffusion; Generative Modeling", "diffusion generative modeling", "another", "second abstract")])
                database.execute("CREATE TABLE authors (paper_id TEXT, name TEXT, search TEXT)")
                database.execute("CREATE TABLE abstracts (id TEXT PRIMARY KEY, text TEXT NOT NULL)")
                database.executemany("INSERT INTO abstracts VALUES (?, ?)", [
                    (f"{year}-a", r"Original Abstract: \(X\). 图像"), (f"{year}-b", "")])
                if year == 2026:
                    database.executemany("INSERT INTO authors VALUES (?, ?, ?)", [
                        ("2026-a", "Alice Li", "alice li"), ("2026-a", "Bob Zhang", "bob zhang"),
                        ("2026-a", "李明", "李明"), ("2026-b", "Alice Zhang", "alice zhang"),
                        ("2026-b", "François Martin", "françois martin"),
                        ("2026-a", "Rafał Scherer", "rafał scherer"),
                        ("2026-a", "Chao Dong", "chao dong"),
                        ("2026-b", "Shichao Dong", "shichao dong"),
                        ("2026-b", "Shicháo Dong", "shicháo dong")])
            database.close()
            if year == 2027:
                prepare_search_index(folder / "_search.sqlite3")
            reader = cls.directory / "iclr" / str(year)
            reader.mkdir(parents=True)
            with closing(sqlite3.connect(reader / "_reader.sqlite3")) as database, database:
                database.execute("CREATE TABLE papers (id TEXT PRIMARY KEY, payload TEXT)")
                database.executemany("INSERT INTO papers VALUES (?, '{}')", [(f"{year}-a",), (f"{year}-b",)])
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), partial(module.DashboardHandler, directory=str(cls.directory)))
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f"http://127.0.0.1:{cls.server.server_port}"
        cls.client = build_opener(ProxyHandler({}))

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join()
        cls.temporary.cleanup()

    def search_url(self, year=2027, revision=None, query="NEEDLE%_"):
        return self.base + "/api/search?" + urlencode({"conference": "iclr", "year": year, "revision": revision or self.revision, "q": query})

    def test_literal_abstract_search_and_year_isolation(self):
        for year in [2026, 2027]:
            for query in ["NEEDLE%_", "图像"]:
                with self.client.open(self.search_url(year, query=query)) as response:
                    result = json.load(response)
                self.assertEqual(result, {"revision": self.revision, "ids": [f"{year}-a"]})
        with self.client.open(self.search_url(query="' OR 1=1 --")) as response:
            self.assertEqual(json.load(response)["ids"], [])

    def test_unknown_snapshot_and_invalid_parameters(self):
        for url, status in [(self.search_url(revision="b" * 64), 409), (self.search_url(year=2028), 400), (self.search_url(revision="../../etc"), 400), (self.search_url() + "&year=2026", 400)]:
            with self.assertRaises(HTTPError) as error:
                self.client.open(url)
            self.assertEqual(error.exception.code, status)

    def test_conference_scopes_isolate_search_keywords_cloud_and_reviews(self):
        folder = self.directory / "data/cvpr/2025" / self.revision
        folder.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.directory / "data/iclr/2026" / self.revision / "_search.sqlite3")) as source:
            with closing(sqlite3.connect(folder / "_search.sqlite3")) as target, target:
                source.backup(target)
                target.execute("UPDATE papers SET id = replace(id, '2026-', 'cvpr-'), keywords = '', keyword_search = ''")
                target.execute("UPDATE authors SET paper_id = replace(paper_id, '2026-', 'cvpr-')")
        url = self.base + "/api/search?" + urlencode({"conference": "cvpr", "year": 2025, "revision": self.revision, "q": "needle"})
        with self.client.open(url) as response:
            self.assertEqual(json.load(response)["ids"], ["cvpr-a"])
        with self.client.open(self.base + "/api/keywords?" + urlencode({"conference": "cvpr", "year": 2025, "revision": self.revision, "ids": "cvpr-a"})) as response:
            self.assertEqual(json.load(response)["keywords"], {"cvpr-a": ""})
        body = json.dumps({"conference": "cvpr", "year": 2025, "revision": self.revision, "ids": ["cvpr-a"]}).encode()
        with self.client.open(Request(self.base + "/api/wordcloud", data=body, headers={"Content-Type": "application/json"})) as response:
            cloud = json.load(response)
        self.assertEqual((cloud["paper_count"], cloud["keyword_papers"], cloud["extracted_papers"]), (1, 0, 1))
        self.assertIn("multi agent", {word["key"] for word in cloud["words"]})
        topics = urlencode({"topics": json.dumps(["multi agent"])})
        with self.client.open(f"{url}&{topics}") as response:
            self.assertEqual(json.load(response)["ids"], ["cvpr-a"])
        with self.client.open(self.base + "/api/reviews?" + urlencode({"conference": "cvpr", "year": 2025, "revision": self.revision, "paper_id": "cvpr-a"})) as response:
            self.assertEqual(json.load(response)["status"], "empty")

    def test_review_route_uses_verified_forum_for_proceedings_record(self):
        entries = {
            "0a7420ed5f888b5fe4396289": ({"review_forum_id": "NewForum01"}, "NewForum01"),
            "40123": ({"paper_url": "https://openreview.net/forum?id=cw7MYyDL33"}, "cw7MYyDL33"),
            "LegacyId01": ({"review_forum_id": "NewForum02"}, "NewForum02"),
            "40124": ({"paper_url": "https://example.org/forum?id=NewForum03"}, None),
        }
        folder = self.directory / "data/neurips/2025" / self.revision
        folder.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(folder / "_search.sqlite3")) as database, database:
            database.execute("CREATE TABLE papers (id TEXT PRIMARY KEY)")
            database.executemany("INSERT INTO papers VALUES (?)", [(key,) for key in entries])
        reader = self.directory / "neurips/2025"
        reader.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(reader / "_reader.sqlite3")) as database, database:
            database.execute("CREATE TABLE papers (id TEXT PRIMARY KEY, payload TEXT)")
            database.executemany("INSERT INTO papers VALUES (?, ?)", [
                (key, json.dumps({"detail": detail})) for key, (detail, _) in entries.items()
            ])
        for paper_id, (_, forum_id) in entries.items():
            url = self.base + "/api/reviews?" + urlencode({"conference": "neurips", "year": 2025,
                                                          "revision": self.revision, "paper_id": paper_id})
            result = {"status": "available", "paper_id": forum_id, "reviews": []}
            with self.subTest(paper_id=paper_id), patch.object(module, "retrieve", return_value=(result, 200)) as fetch:
                with self.client.open(url) as response:
                    payload = json.load(response)
                if forum_id:
                    self.assertEqual(payload, {**result, "paper_id": paper_id, "forum_id": forum_id})
                    fetch.assert_called_once_with(2025, forum_id, venue="neurips", refresh=False, revalidate=True)
                else:
                    self.assertEqual(payload["status"], "empty")
                    fetch.assert_not_called()

    def test_keyword_partial_search_and_combined_filters(self):
        for year in [2026, 2027]:
            for keywords, query, expected in [
                ("DIFF", "", [f"{year}-b"]),
                ("ＤＩＦＦ", "", [f"{year}-b"]),
                ("multi-ag", "", [f"{year}-a"]),
                ("AGENT multi", "", [f"{year}-a"]),
                ("图像", "", [f"{year}-a"]),
                ("diff", "another", [f"{year}-b"]),
                ("diff", "needle", []),
                ("diff restoration", "", []),
                ("%_'", "", []),
            ]:
                url = self.search_url(year, query=query) + "&" + urlencode({"keywords": keywords, "keyword_scope": "keywords"})
                with self.subTest(year=year, keywords=keywords, query=query), self.client.open(url) as response:
                    self.assertEqual(json.load(response)["ids"], expected)

    def test_keywords_are_batched_and_year_scoped(self):
        params = {"year": 2027, "revision": self.revision, "ids": "2027-a,2027-b"}
        url = self.base + "/api/keywords?"
        with self.client.open(url + urlencode(params)) as response:
            result = json.load(response)
        self.assertEqual(result["keywords"], {"2027-a": "Image Restoration; Multi-Agent; 图像", "2027-b": "Diffusion; Generative Modeling"})
        params["year"] = 2026
        with self.client.open(url + urlencode(params)) as response:
            self.assertEqual(json.load(response)["keywords"], {})
        for ids in ["../../etc", ",".join(["2026-a"] * 26)]:
            params["ids"] = ids
            with self.assertRaises(HTTPError) as error:
                self.client.open(url + urlencode(params))
            self.assertEqual(error.exception.code, 400)

    def test_paper_previews_preserve_abstract_text_and_year_scope(self):
        url = self.base + "/api/paper-previews?"
        params = {"year": 2027, "revision": self.revision, "ids": "2027-a,2027-b"}
        with self.client.open(url + urlencode(params)) as response:
            self.assertEqual(response.headers["Cache-Control"], "private, max-age=3600")
            result = json.load(response)
        self.assertEqual(result["revision"], self.revision)
        self.assertEqual(set(result["keywords"]), {"2027-a", "2027-b"})
        self.assertEqual(result["abstracts"], {"2027-a": r"Original Abstract: \(X\). 图像", "2027-b": ""})
        params["year"] = 2026
        with self.client.open(url + urlencode(params)) as response:
            self.assertEqual(response.headers["Cache-Control"], "no-store")
            self.assertEqual(json.load(response)["abstracts"], {})

    def test_legacy_preview_search_and_topics_share_the_original_edition(self):
        revision = "7" * 64
        original = r"Video Restoration with Ｍixed-Case and \(x\)."
        for venue, width in (("cvpr", 1), ("iclr", 2)):
            path = self.directory / "data" / venue / "2026" / revision
            path.mkdir(parents=True)
            with closing(sqlite3.connect(path / "_search.sqlite3")) as db:
                db.execute("CREATE TABLE papers (id TEXT, search TEXT, keywords TEXT, keyword_search TEXT, title_search TEXT)")
                db.executemany("INSERT INTO papers VALUES (?, ?, '', '', ?)", (
                    ("A", "video restoration\n", "video restoration"),
                    ("B", "image processing\n" + original.lower(), "image processing"),
                    ("C", "other title", "other title")))
                db.commit()
            for paper_id, abstract in (("A", ""), ("B", original)):
                chunk = hashlib.sha256(paper_id.encode()).hexdigest()[:width]
                (path / f"{chunk}.json").write_text(json.dumps({paper_id: {"abstract": abstract}}))
            params = {"conference": venue, "year": 2026, "revision": revision}
            def fetch(endpoint, **extra):
                with self.client.open(self.base + "/api/" + endpoint + "?" + urlencode({**params, **extra})) as response:
                    return json.load(response)
            with self.subTest(venue=venue):
                self.assertEqual(fetch("paper-previews", ids="B,A,unknown")["abstracts"], {"B": original, "A": ""})
                self.assertEqual(fetch("search", q="", keyword_scope="abstract", keywords="ＭIXED case")["ids"], ["B"])
                self.assertEqual(fetch("search", q="", keyword_scope="abstract", keywords="other title")["ids"], [])
                self.assertEqual(fetch("search", q="", keyword_scope="abstract", exclude="mixed case")["ids"], ["A", "C"])
                self.assertEqual(fetch("search", q="", topics=json.dumps(["video restoration"]))["ids"], ["A", "B"])
                with self.assertRaises(HTTPError) as missing:
                    fetch("paper-previews", ids="C")
                self.assertEqual(missing.exception.code, 409)

    def test_fuzzy_search_scope_defaults_to_both_and_excludes_abstract(self):
        for year in [2026, 2027]:
            for query, scope, expected in [
                ("TITLE-on", None, [f"{year}-a"]),
                ("TITLE-on", "title", [f"{year}-a"]),
                ("TITLE-on", "keywords", []),
                ("restor", "both", [f"{year}-a"]),
                ("restor", "title", []),
                ("restor", "keywords", [f"{year}-a"]),
                ("ＴＩＴＬＥ multi-AG", "title", [f"{year}-a"]),
                ("title restoration", "both", [f"{year}-a"]),
                ("title restoration", "title", []),
                ("title restoration", "keywords", []),
                ("needle", "both", []),
                ("needle", "all", [f"{year}-a"]),
                ("ＮＥＥＤＬＥ", "abstract", [f"{year}-a"]),
                ("restoration title needle", "all", [f"{year}-a"]),
                ("restoration title needle", "both", []),
                ("restoration", "abstract", []),
                ("second abstract", "all", [f"{year}-b"]),
                ("needle second", "all", []),
                ("%_'", "all", []),
                ("needle", "title", []),
                ("%_'", "both", []),
            ]:
                params = {"keywords": query}
                if scope is not None:
                    params["keyword_scope"] = scope
                with self.subTest(year=year, query=query, scope=scope), self.client.open(self.search_url(year, query="") + "&" + urlencode(params)) as response:
                    self.assertEqual(json.load(response)["ids"], expected)
        for suffix in ["&keyword_scope=invalid", "&keyword_scope=title&keyword_scope=both"]:
            with self.assertRaises(HTTPError) as error:
                self.client.open(self.search_url(query="") + suffix)
            self.assertEqual(error.exception.code, 400)

    def test_fuzzy_exclusion_respects_scope_and_combines_with_inclusion(self):
        for exclude, scope, keywords, expected in [
            ("ＮＥＥＤＬＥ", "all", "", ["2027-b"]),
            ("needle", "title", "", ["2027-a", "2027-b"]),
            ("needle", "all", "title", []),
            ("needle", "all", "generative", ["2027-b"]),
            ("restor needle", "all", "", ["2027-b"]),
            ("restor second", "all", "", ["2027-a", "2027-b"]),
            ("%_'", "all", "", ["2027-a", "2027-b"]),
        ]:
            params = urlencode({"exclude": exclude, "keyword_scope": scope, "keywords": keywords})
            with self.subTest(exclude=exclude, scope=scope, keywords=keywords), self.client.open(self.search_url(query="") + "&" + params) as response:
                self.assertEqual(json.load(response)["ids"], expected)
        for suffix in ["&exclude=x&exclude=y", "&exclude=" + "a" * 501]:
            with self.assertRaises(HTTPError) as error:
                self.client.open(self.search_url(query="") + suffix)
            self.assertEqual(error.exception.code, 400)

    def test_gzip_revalidation_and_immutable_assets(self):
        with self.client.open(Request(self.base + "/", headers={"Accept-Encoding": "gzip;q=0.8"})) as response:
            self.assertEqual(gzip.decompress(response.read()), b"PaperReading")
            etag = response.headers["ETag"]
            self.assertEqual(response.headers["Cache-Control"], "no-cache")
        with self.assertRaises(HTTPError) as error:
            self.client.open(Request(self.base + "/", headers={"Accept-Encoding": "gzip", "If-None-Match": etag}))
        self.assertEqual(error.exception.code, 304)
        with self.client.open(Request(self.base + "/", headers={"Accept-Encoding": "gzip;q=0"})) as response:
            self.assertIsNone(response.headers["Content-Encoding"])
            self.assertEqual(response.read(), b"PaperReading")
        with self.client.open(self.base + f"/data/iclr/2027/{self.revision}/00.json") as response:
            self.assertIn("immutable", response.headers["Cache-Control"])

    def test_archived_detail_url_serves_same_bytes_to_gzip_and_identity_clients(self):
        folder = self.directory / "data/iclr/2027" / self.revision
        archived = folder / "f5.json.gz"
        content = '{"paper":{"abstract":"原摘要"}}'.encode()
        archived.write_bytes(gzip.compress(content))
        self.addCleanup(archived.unlink)
        url = self.base + f"/data/iclr/2027/{self.revision}/f5.json"
        for encoding in ("gzip", "identity"):
            headers = {"Accept-Encoding": encoding}
            with self.subTest(encoding=encoding), self.client.open(Request(url, headers=headers)) as response:
                body = response.read()
                self.assertEqual(int(response.headers["Content-Length"]), len(body))
                self.assertEqual(response.headers["Content-Type"], "application/json")
                self.assertIn("immutable", response.headers["Cache-Control"])
                self.assertEqual(response.headers["Vary"], "Accept-Encoding")
                self.assertEqual(response.headers["Content-Encoding"], "gzip" if encoding == "gzip" else None)
                self.assertEqual(gzip.decompress(body) if encoding == "gzip" else body, content)
                headers["If-None-Match"] = response.headers["ETag"]
            with self.assertRaises(HTTPError) as cached:
                self.client.open(Request(url, headers=headers))
            self.assertEqual(cached.exception.code, 304)
        with self.client.open(Request(url, method="HEAD")) as response:
            self.assertEqual(int(response.headers["Content-Length"]), len(content))
            self.assertEqual(response.read(), b"")

    def test_static_brotli_negotiates_and_revalidates_the_selected_encoding(self):
        source = self.directory / "brotli-test.html"
        source.write_bytes(b"PaperReading")
        compressed = source.with_suffix(".html.br")
        brotli = bytes.fromhex("8b0580506170657252656164696e6703")  # "PaperReading" in Brotli
        compressed.write_bytes(brotli)
        source.with_suffix(".html.gz").write_bytes(gzip.compress(b"PaperReading"))
        url = self.base + "/" + source.name
        with self.client.open(Request(url, headers={"Accept-Encoding": "gzip, br"})) as response:
            self.assertEqual(response.headers["Content-Encoding"], "br")
            self.assertEqual(response.headers["Vary"], "Accept-Encoding")
            self.assertEqual(response.read(), brotli)
            etag = response.headers["ETag"]
        with self.assertRaises(HTTPError) as unchanged:
            self.client.open(Request(url, headers={"Accept-Encoding": "br", "If-None-Match": etag}))
        self.assertEqual(unchanged.exception.code, 304)
        for header in ["gzip, br;q=0", "br;q=0.5, gzip;q=0.8"]:
            with self.subTest(header=header), self.client.open(Request(url, headers={
                    "Accept-Encoding": header, "If-None-Match": etag})) as response:
                self.assertEqual(response.headers["Content-Encoding"], "gzip")
                self.assertEqual(gzip.decompress(response.read()), b"PaperReading")
        os.utime(compressed, ns=(0, source.stat().st_mtime_ns - 1))
        with self.client.open(Request(url, headers={"Accept-Encoding": "br"})) as response:
            self.assertIsNone(response.headers["Content-Encoding"])
            self.assertEqual(response.read(), b"PaperReading")

    def test_static_response_headers_follow_the_opened_file_after_a_rebuild(self):
        source = self.directory / "rebuilding.html"
        source.write_bytes(b"old")
        compressed = source.with_suffix(".html.gz")
        compressed.write_bytes(gzip.compress(b"old"))
        replacement = self.directory / "replacement.gz"
        body = b"The rebuilt dashboard is longer than its predecessor."
        updated = gzip.compress(body)
        replacement.write_bytes(updated)
        original_open = Path.open

        def open_during_rebuild(path, *args, **kwargs):
            if path == compressed:
                replacement.replace(compressed)
            return original_open(path, *args, **kwargs)

        with patch.object(Path, "open", open_during_rebuild):
            with self.client.open(Request(self.base + "/rebuilding.html", headers={"Accept-Encoding": "gzip"})) as response:
                self.assertEqual(int(response.headers["Content-Length"]), len(updated))
                self.assertEqual(gzip.decompress(response.read()), body)

    def test_dashboard_preloads_the_current_same_origin_snapshot_only(self):
        edition = self.directory / "wacv/2027"
        edition.mkdir(parents=True, exist_ok=True)
        index = edition / "index.html"
        url = self.base + "/wacv/2027/"
        preserved_timestamp = 1_700_000_000_000_000_000
        for name in ("snapshot." + "a" * 64 + ".json", "snapshot." + "b" * 64 + ".json", "https://example.com/data"):
            contents = f'<meta name="data-app-local-snapshot" content="{name}">'
            index.write_text(contents)
            os.utime(index, ns=(preserved_timestamp, preserved_timestamp))
            index.with_suffix(".html.gz").write_bytes(gzip.compress(contents.encode()))
            with self.client.open(Request(url, headers={"Accept-Encoding": "gzip"})) as response:
                self.assertEqual(gzip.decompress(response.read()).decode(), contents)
                expected = f"</wacv/2027/{name}>; rel=preload; as=fetch; crossorigin=anonymous"
                self.assertEqual(response.headers["Link"], expected if name.startswith("snapshot.") else None)
        with self.client.open(self.base + "/") as response:
            self.assertIsNone(response.headers["Link"])

    def test_dashboard_shares_verified_scripts_and_preserves_original_page(self):
        year = 2025
        folder = self.directory / f"iccv/{year}"
        folder.mkdir(parents=True)
        runtime, content = "globalThis.app = {};", "globalThis.app.started = true;"
        runtime_hash = hashlib.sha256(runtime.encode()).hexdigest()
        snapshot = f"snapshot.{self.revision}.json"
        original = (f'<head><meta name="data-app-runtime-sha256" content="{runtime_hash}">'
                    '<meta name="data-app-bootstrap" content="deferred-content-v1">'
                    f'<meta name="data-app-local-snapshot" content="{snapshot}"></head>'
                    f'<script>{runtime}</script><script>{content}</script>')
        index = folder / "index.html"
        index.write_text(original)
        prepare_dashboard_delivery(folder, self.directory)
        self.assertEqual(index.read_text(), original)
        root = self.base + f"/iccv/{year}/"
        with self.client.open(Request(root, headers={"Accept-Encoding": "gzip"})) as response:
            page = gzip.decompress(response.read()).decode()
            self.assertIn(f"/iccv/{year}/{snapshot}", response.headers["Link"])
        for source in (runtime, content):
            digest = hashlib.sha256(source.encode())
            url = f"/dashboard-assets/{digest.hexdigest()}.js"
            integrity = base64.b64encode(digest.digest()).decode()
            self.assertIn(f'<script defer src="{url}" integrity="sha256-{integrity}">', page)
            with self.client.open(self.base + url) as response:
                self.assertEqual(response.read().decode(), source)
                self.assertIn("immutable", response.headers["Cache-Control"])
        with self.assertRaises(HTTPError) as blocked:
            self.client.open(root + "_dashboard.html")
        self.assertEqual(blocked.exception.code, 404)
        newest = (folder / "_dashboard.html").stat().st_mtime_ns + 1_000_000
        os.utime(index, ns=(newest, newest))
        with self.client.open(root) as response:
            self.assertEqual(response.read().decode(), original)

    def test_author_search_matches_one_author_and_intersects_other_queries(self):
        for authors, query, keywords, expected in [
            ("ALIC", "", "", ["2026-a", "2026-b"]),
            ("ＡＬＩＣＥ", "", "", ["2026-a", "2026-b"]),
            ("zhang alice", "", "", ["2026-b"]),
            ("li alice", "", "", ["2026-a"]),
            ("bob zhang", "", "", ["2026-a"]),
            ("Chao Dong", "", "", ["2026-a"]),
            ("Dong Cha", "", "", ["2026-a"]),
            ("Chao Dong", "second abstract", "", []),
            ("chao", "", "", ["2026-a", "2026-b"]),
            ("François", "", "", ["2026-b"]),
            ("Francois Martin", "", "", ["2026-b"]),
            ("Scherer Rafal", "needle", "", ["2026-a"]),
            ("Scherer Rafał", "", "", ["2026-a"]),
            ("Rafal Zhang", "", "", []),
            ("Francois", "", "image", []),
            ("李", "", "", ["2026-a"]),
            ("alice", "needle", "", ["2026-a"]),
            ("alice", "", "diff", ["2026-b"]),
            ("alice", "needle", "diff", []),
            ("needle", "", "", []),
            ("%_'", "", "", []),
            ("' OR 1=1 --", "", "", []),
        ]:
            url = self.search_url(2026, query=query) + "&" + urlencode({"authors": authors, "keywords": keywords})
            with self.subTest(authors=authors, query=query, keywords=keywords), self.client.open(url) as response:
                self.assertEqual(json.load(response)["ids"], expected)

    def test_missing_author_data_is_reported_separately_from_empty_results(self):
        url = self.search_url(2027, query="") + "&authors=alice"
        with self.assertRaises(HTTPError) as caught:
            self.client.open(url)
        self.assertEqual(caught.exception.code, 422)
        self.assertEqual(json.load(caught.exception)["status"], "unavailable")
        for suffix in ["&authors=a&authors=b", "&authors=" + "a" * 501]:
            with self.assertRaises(HTTPError) as caught:
                self.client.open(self.search_url(2026, query="") + suffix)
            self.assertEqual(caught.exception.code, 400)

    def test_review_endpoint_checks_year_membership_before_fetching(self):
        params = {"year": 2027, "revision": self.revision, "paper_id": "2027-a"}
        result = {"paper_id": "2027-a", "status": "available", "reviews": []}
        with patch.object(module, "retrieve", return_value=(result, 200)) as fetch:
            with self.client.open(self.base + "/api/reviews?" + urlencode(params)) as response:
                self.assertEqual(json.load(response), result)
            fetch.assert_called_once_with(2027, "2027-a", venue="iclr", refresh=False, revalidate=True)
            with self.client.open(self.base + "/api/reviews?" + urlencode({**params, "refresh": "1"})) as response:
                self.assertEqual(json.load(response), result)
            fetch.assert_called_with(2027, "2027-a", venue="iclr", refresh=True, revalidate=True)
            params["year"] = 2026
            with self.assertRaises(HTTPError) as error:
                self.client.open(self.base + "/api/reviews?" + urlencode(params))
            self.assertEqual(error.exception.code, 404)
            self.assertEqual(fetch.call_count, 2)
        params["paper_id"] = "../../etc"
        with self.assertRaises(HTTPError) as error:
            self.client.open(self.base + "/api/reviews?" + urlencode(params))
        self.assertEqual(error.exception.code, 400)

    def test_review_cache_failure_returns_retryable_json(self):
        params = {"year": 2027, "revision": self.revision, "paper_id": "2027-a"}
        with patch.object(module, "retrieve", side_effect=sqlite3.OperationalError("database is locked")):
            with self.assertRaises(HTTPError) as error:
                self.client.open(self.base + "/api/reviews?" + urlencode(params))
            self.assertEqual(error.exception.code, 503)
            self.assertEqual(json.load(error.exception)["status"], "unavailable")

    def test_review_endpoint_rejects_removed_paper_from_retained_revision(self):
        revision = "f" * 64
        folder = self.directory / "data/iclr/2027" / revision
        folder.mkdir()
        with closing(sqlite3.connect(folder / "_search.sqlite3")) as database, database:
            database.execute("CREATE TABLE papers (id TEXT PRIMARY KEY)")
            database.execute("INSERT INTO papers VALUES ('removed-paper')")
        query = urlencode({"year": 2027, "revision": revision, "paper_id": "removed-paper"})
        with patch.object(module, "retrieve") as fetch:
            with self.assertRaises(HTTPError) as error:
                self.client.open(self.base + "/api/reviews?" + query)
            self.assertEqual(error.exception.code, 404)
            fetch.assert_not_called()

    def test_neurips_archive_routing_uses_the_matching_edition_and_track(self):
        folder = self.directory / "neurips/2026"
        folder.mkdir(parents=True, exist_ok=True)
        papers = [
            ("MainPaper1", "Main Conference Track"),
            ("Dataset001", "Evaluations and Datasets Track"),
            ("Position01", "Position Paper Track"),
        ]
        with closing(sqlite3.connect(folder / "_reader.sqlite3")) as db, db:
            db.execute("CREATE TABLE edition (metadata TEXT)")
            db.execute("INSERT INTO edition VALUES (?)", (json.dumps({"revision": self.revision}),))
            db.execute("CREATE TABLE papers (id TEXT PRIMARY KEY, payload TEXT)")
            db.executemany("INSERT INTO papers VALUES (?, ?)", [
                (paper, json.dumps({"paper": {"program_type": track, "status": "Poster"}}))
                for paper, track in papers
            ])
        for revision in (self.revision, "e" * 64):
            search = self.directory / "data/neurips/2026" / revision
            search.mkdir(parents=True)
            with closing(sqlite3.connect(search / "_search.sqlite3")) as db, db:
                db.execute("CREATE TABLE papers (id TEXT PRIMARY KEY)")
                db.executemany("INSERT INTO papers VALUES (?)", [(paper,) for paper, _ in papers])
            for paper, track in papers:
                params = {"year": 2026, "conference": "neurips", "revision": revision, "paper_id": paper}
                with self.subTest(paper=paper, revision=revision), patch.object(
                    module, "retrieve", return_value=({"status": "available", "reviews": []}, 200)
                ) as fetch:
                    with self.client.open(self.base + "/api/reviews?" + urlencode(params)) as response:
                        self.assertEqual(response.status, 200)
                    fetch.assert_called_once_with(
                        2026, paper, venue="neurips", refresh=False, revalidate=True,
                        allow_neurips_archive=track == "Main Conference Track",
                    )

    def test_broken_review_membership_index_returns_json_without_fetching(self):
        revision = "c" * 64
        folder = self.directory / "data/iclr/2027" / revision
        folder.mkdir()
        (folder / "_search.sqlite3").write_text("damaged database")
        params = {"year": 2027, "revision": revision, "paper_id": "2027-a"}
        with patch.object(module, "retrieve") as fetch:
            with self.assertRaises(HTTPError) as error:
                self.client.open(self.base + "/api/reviews?" + urlencode(params))
            self.assertEqual(error.exception.code, 503)
            self.assertEqual(json.load(error.exception)["paper_id"], "2027-a")
            fetch.assert_not_called()

    def test_review_coverage_follows_local_cache_for_this_deployed_revision(self):
        folder = self.directory / "neurips/2026"
        folder.mkdir(parents=True, exist_ok=True)
        path = "snapshot." + "d" * 64 + ".json"
        (folder / "data-app-build.json").write_text(json.dumps({"snapshot": {"path": path}}))
        (folder / path).write_text(json.dumps({
            "iclr": {"revision": self.revision, "reviewCoverage": {"with_text": 0}},
            "queries": {"papers": {"rows": [
                {"id": "main"}, {"id": "position", "program_type": "Position Paper Track"},
                {"id": "journal", "status": "Journal Presentation"},
            ]}},
        }))
        endpoint = self.base + "/api/review-coverage?"
        scope = {"conference": "neurips", "year": 2026, "revision": self.revision}
        url = endpoint + urlencode(scope)
        with patch.object(module, "ROOT", self.directory):
            with self.client.open(url) as response:
                report = json.load(response)
                self.assertEqual(response.headers["Cache-Control"], "no-store")
            self.assertEqual((report["papers"], report["journal_presentations"], report["with_text"]), (3, 1, 0))
            text = json.dumps({"status": "available", "reviews": [{"sections": [{"text": "Public review"}]}]})
            write_review_rows(self.directory, "neurips", 2026, [(key, 1, text, "{}") for key in ("position", "journal", "other")])
            with self.client.open(url) as response:
                report = json.load(response)
            self.assertEqual(report["revision"], self.revision)
            self.assertEqual((report["with_text"], report["without_verified_result"], report["review_notes"]), (1, 1, 1))
            self.assertEqual([track["with_text"] for track in report["tracks"]], [0, 1])
            for options, status in [({"year": 2025}, 409), ({"revision": "e" * 64}, 409), ({"conference": "cvpr"}, 400)]:
                with self.subTest(options=options), self.assertRaises(HTTPError) as failure:
                    self.client.open(endpoint + urlencode({**scope, **options}))
                self.assertEqual(failure.exception.code, status)

    def wordcloud(self, ids, year=2027, revision=None, **page):
        payload = json.dumps({"year": year, "revision": revision or self.revision, "ids": ids, **page}).encode()
        return Request(self.base + "/api/wordcloud", data=payload, headers={"Content-Type": "application/json"})

    def test_wordcloud_counts_the_entire_requested_scope_and_deduplicates_ids(self):
        with self.client.open(self.wordcloud(["2027-a", "2027-b", "2027-a"])) as response:
            result = json.load(response)
        self.assertEqual(result["revision"], self.revision)
        self.assertEqual((result["paper_count"], result["keyword_papers"], result["topic_count"]), (2, 2, 5))
        self.assertTrue(all(word["count"] == 1 and word["percentage"] == 50 for word in result["words"]))
        with self.client.open(self.wordcloud([])) as response:
            self.assertEqual(json.load(response)["words"], [])

    def test_wordcloud_ranking_pages_preserve_counts_and_order(self):
        ids = ["2027-a", "2027-b"]
        with self.client.open(self.wordcloud(ids)) as response:
            full = json.load(response)
        with self.client.open(self.wordcloud(None)) as response:
            self.assertEqual(json.load(response), full)
        with self.client.open(self.wordcloud(["2027-a"], limit=1, offset=1)) as kept:
            with self.client.open(self.wordcloud(["2027-b"], limit=1, offset=1, exclude=True)) as removed:
                self.assertEqual(json.load(removed), json.load(kept))
        for scope in (ids, None):
            with self.client.open(self.wordcloud(scope, offset=2, limit=2)) as response:
                page = json.load(response)
            self.assertEqual(page["offset"], 2)
            self.assertEqual(page["topic_count"], 5)
            self.assertEqual(page["words"], full["words"][2:4])

    def test_wordcloud_validates_snapshot_year_ids_and_payload(self):
        for request, status in [(self.wordcloud(["2027-a"], year=2026), 400),
                                (self.wordcloud(None, exclude=True), 400),
                                (self.wordcloud([], exclude=1), 400),
                                (self.wordcloud(["unknown"], exclude=True), 400),
                                (self.wordcloud(["../../etc"]), 400), (self.wordcloud([12]), 400),
                                (self.wordcloud("2027-a"), 400), (self.wordcloud(None, revision="b" * 64), 409),
                                (self.wordcloud([], year=2028), 400),
                                (self.wordcloud([], offset=-1), 400), (self.wordcloud([], offset=True), 400),
                                (self.wordcloud([], limit=61), 400), (self.wordcloud([], limit=0), 400),
                                (Request(self.base + "/api/wordcloud", data=b"not JSON", headers={"Content-Type": "application/json"}), 400)]:
            with self.subTest(status=status), self.assertRaises(HTTPError) as error:
                self.client.open(request)
            self.assertEqual(error.exception.code, status)

    def test_topic_selection_is_exact_and_combines_with_other_search_filters(self):
        for topics, query, expected in [(["IMAGE—RESTORATION"], "", ["2027-a"]),
                                        (["image"], "", []), (["image restoration", "multi agent"], "", ["2027-a"]),
                                        (["image restoration", "diffusion"], "", []),
                                        (["image restoration"], "another", [])]:
            url = self.search_url(query=query) + "&" + urlencode({"topics": json.dumps(topics)})
            with self.client.open(url) as response:
                self.assertEqual(json.load(response)["ids"], expected)
        for topics in ["bad json", "{}", "[12]", json.dumps(["image"] * 13)]:
            with self.assertRaises(HTTPError) as error:
                self.client.open(self.search_url(query="") + "&" + urlencode({"topics": topics}))
            self.assertEqual(error.exception.code, 400)

    def test_any_topic_combines_disjoint_topics_and_respects_text_search(self):
        params = {"topics": json.dumps(["image restoration", "diffusion"]), "topic_mode": "any"}
        for query, expected in [("", {"2027-a", "2027-b"}), ("another", {"2027-b"}), ("unmatched", set())]:
            with self.subTest(query=query), self.client.open(self.search_url(query=query) + "&" + urlencode(params)) as response:
                self.assertEqual(set(json.load(response)["ids"]), expected)
        params["topic_mode"] = "invalid"
        with self.assertRaises(HTTPError) as error:
            self.client.open(self.search_url(query="") + "&" + urlencode(params))
        self.assertEqual(error.exception.code, 400)

    def test_topic_only_search_keeps_row_order_without_reading_abstracts(self):
        revision = "d" * 64
        path = self.directory / "data/iclr/2027" / revision / "_search.sqlite3"
        path.parent.mkdir(parents=True)
        with closing(sqlite3.connect(path)) as database, database:
            database.execute("CREATE TABLE papers (id TEXT PRIMARY KEY, search TEXT NOT NULL, keywords TEXT NOT NULL)")
            database.executemany("INSERT INTO papers VALUES (?, 'abstract', 'Diffusion')", [("b",), ("a",)])

        def open_without_text(path):
            database = original_open(path)
            database.set_authorizer(lambda action, table, column, *_:
                sqlite3.SQLITE_DENY if (action, table, column) == (sqlite3.SQLITE_READ, "papers", "search")
                else sqlite3.SQLITE_OK)
            return database

        original_open = module.open_search_index
        url = self.search_url(revision=revision, query="") + "&" + urlencode({"topics": json.dumps(["diffusion"])})
        with patch.object(module, "open_search_index", side_effect=open_without_text), self.client.open(url) as response:
            self.assertEqual(json.load(response)["ids"], ["b", "a"])

    def test_topics_restrict_text_checks_before_searching_the_abstract(self):
        checked_abstracts = []
        original_open = module.open_search_index

        def open_with_traced_match(path):
            database = original_open(path)

            def traced_instr(text, term):
                if text is None or term is None:
                    return None
                checked_abstracts.append(text)
                return text.find(term) + 1

            database.create_function("instr", 2, traced_instr)
            return database

        url = self.search_url(query="") + "&" + urlencode({
            "topics": json.dumps(["image restoration"]), "keyword_scope": "abstract",
        })
        with patch.object(module, "open_search_index", side_effect=open_with_traced_match):
            for use_index in (False, True):
                with patch("scripts.search_index.has_search_index", return_value=use_index):
                    for query, expected in [("keywords=abstract", ["2027-a"]), ("exclude=abstract", [])]:
                        checked_abstracts.clear()
                        with self.subTest(index=use_index, query=query), self.client.open(f"{url}&{query}") as response:
                            self.assertEqual(json.load(response)["ids"], expected)
                        self.assertEqual(checked_abstracts, ["abstract only needle 图像"])

    def test_private_search_database_cannot_be_downloaded(self):
        with self.assertRaises(HTTPError) as error:
            self.client.open(self.base + f"/data/iclr/2027/{self.revision}/_search.sqlite3")
        self.assertEqual(error.exception.code, 404)

    def test_search_ignores_index_after_snapshot_changes(self):
        revision = "e" * 64
        folder = self.directory / "data/iclr/2027" / revision
        folder.mkdir()
        path = folder / "_search.sqlite3"
        original = folder.parent / self.revision / path.name
        path.write_bytes(original.read_bytes())
        if not prepare_search_index(path):
            self.skipTest("SQLite trigram tokenizer unavailable")
        with closing(sqlite3.connect(path)) as database, database:
            database.execute("UPDATE papers SET search = ? WHERE id = ?", ('changed "result"', "2027-b"))
        with self.client.open(self.search_url(revision=revision, query='changed "result"')) as response:
            self.assertEqual(json.load(response)["ids"], ["2027-b"])


if __name__ == "__main__":
    unittest.main()
