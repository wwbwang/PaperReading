from contextlib import closing
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest

from scripts.library_search import INDEX, build_index, search_library


class LibrarySearchTests(unittest.TestCase):
    def test_combined_fields_filters_and_explained_expansion(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            editions = []
            for venue, year, title, abstract in (
                ("iclr", 2027, "Video Super-Resolution", "Experiments with a novel benchmark"),
                ("cvpr", 2026, "A New Benchmark for Video Restoration", "Experiments with noisy video"),
                ("iccv", 2025, "Correction Notice", ""),
            ):
                route = f"/{venue}/{year}/"
                folder = root / route.strip("/")
                folder.mkdir(parents=True)
                editions.append(dict(venue=venue, year=year, url=route, paperCount=1))
                row = {"paper": {"id": venue, "title": title}, "detail": {"abstract": abstract,
                       "authors": ["Jian Sun"], "program_topics": ["Computational Imaging"]}, "keywords": "temporal model"}
                with sqlite3.connect(folder / "_reader.sqlite3") as db:
                    db.execute("CREATE TABLE papers (payload TEXT)")
                    db.execute("INSERT INTO papers VALUES (?)", (json.dumps(row),))
            counts = build_index(root, editions)
            self.assertEqual(counts["cvpr/2026"]["abstract"], 1)
            self.assertEqual(counts["iccv/2025"]["abstract"], 0)
            self.assertEqual(counts["iclr/2027"]["topics"], 1)
            dest = root / INDEX
            self.assertEqual(search_library(dest, "Video Restoration")["total"], 1)
            expanded = search_library(dest, "Video Restoration", expand=True)
            for alias in ("视频修复", "视频复原"):
                self.assertEqual(search_library(dest, alias, expand=True), expanded)
                self.assertEqual(search_library(dest, alias), search_library(dest, "Video Restoration"))
            self.assertEqual(expanded["total"], 2)
            found = next(row for row in expanded["papers"] if row["venue"] == "iclr")
            self.assertEqual(found["direction"], "视频超分辨率")
            self.assertEqual(found["matches"]["标题"][0], "video super resolution")
            query = search_library(dest, "Jian Sun computational temporal experiments", year="2027", venue="iclr")
            self.assertEqual(query["total"], 1)
            self.assertEqual(set(query["papers"][0]["matches"]), {"作者", "日程主题", "关键词", "摘要"})
            self.assertEqual(search_library(dest, "Video Restoration", year="2025")["total"], 0)
            daily = ["iclr/2027/iclr", "iccv/2025/iccv", "cvpr/2026/unknown"]
            self.assertEqual(search_library(dest, "Video Restoration", daily_keys=daily), {"keys": []})
            self.assertEqual(search_library(dest, "Video Restoration", expand=True, daily_keys=daily),
                             {"keys": ["iclr/2027/iclr"]})
            self.assertEqual(search_library(dest, "Jian Sun computational temporal", year="2025", daily_keys=daily),
                             {"keys": ["iccv/2025/iccv"]})
            self.assertEqual(search_library(dest, "Jian Sun", daily_keys=[]), {"keys": []})
            self.assertEqual(build_index(root, editions), counts)

    def test_author_names_and_cached_snapshot_replacement(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            folder = root / "cvpr/2026"
            folder.mkdir(parents=True)
            entries = [dict(venue="cvpr", year=2026, url="/cvpr/2026/", paperCount=3)]
            source = folder / "_reader.sqlite3"
            with closing(sqlite3.connect(source)) as db, db:
                db.execute("CREATE TABLE papers (payload TEXT)")
                for key, authors in [("a", ["Shijie Min", "Pingzhao Hu"]),
                                     ("b", ["Shijie Zhao"]), ("c", ["Shijie Min", "Hui Zhao"])]:
                    payload = {"paper": {"id": key, "title": "Video Super Resolution"},
                               "detail": {"authors": authors}}
                    db.execute("INSERT INTO papers VALUES (?)", (json.dumps(payload),))
            build_index(root, entries)
            path = root / INDEX
            for query in ("Shijie Zhao", "Zhao Shijie", "Shijie Zhao Video"):
                self.assertEqual([p["id"] for p in search_library(path, query)["papers"]], ["b"])
            self.assertEqual(search_library(path, "video restoration Shijie Zhao", expand=True)["total"], 1)
            self.assertEqual(search_library(path, "video", author_only=True)["total"], 0)
            self.assertEqual(search_library(path, "Shijie Zhao", author_only=True,
                             daily_keys=["cvpr/2026/a", "cvpr/2026/b"]), {"keys": ["cvpr/2026/b"]})
            with closing(sqlite3.connect(source)) as db, db:
                db.execute("DELETE FROM papers WHERE rowid=2")
            entries[0]["paperCount"] = 2
            build_index(root, entries)
            self.assertEqual(search_library(path, "Shijie Zhao")["total"], 0)

    def test_inferred_facets_and_read_exclusions_apply_before_pagination(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            folder = root / "cvpr/2026"
            folder.mkdir(parents=True)
            entries = [dict(venue="cvpr", year=2026, url="/cvpr/2026/", paperCount=30)]
            with closing(sqlite3.connect(folder / "_reader.sqlite3")) as db, db:
                db.execute("CREATE TABLE papers (payload TEXT)")
                for i in range(30):
                    row = {"paper": {"id": str(i), "title": f"Video Super-Resolution {i}", "status": "Published"},
                           "detail": {"authors": ["Alice"], "abstract": "Diffusion" if i != 29 else "Other"},
                           "keywords": "reconstruction; benchmarks",
                           "labels": ["Poster" if i == 28 else "Oral" if i % 2 else "Highlight"]}
                    db.execute("INSERT INTO papers VALUES (?)", (json.dumps(row),))
            build_index(root, entries)
            options = dict(area="video-restoration", method="diffusion", presentation="Oral,Highlight",
                           hidden=["cvpr/2026/0", "cvpr/2026/2"])
            result = search_library(root / INDEX, "", **options)
            self.assertEqual(result["total"], 26)
            self.assertEqual(len(result["papers"]), 25)
            self.assertEqual(len(search_library(root / INDEX, "", page=2, **options)["papers"]), 1)
            for paper in result["papers"]:
                self.assertNotIn(paper["id"], {"0", "2", "28", "29"})
                self.assertEqual(paper["keywords"], ["reconstruction", "benchmarks"])
                self.assertIn("视频超分辨率", paper["inferred"])
                self.assertEqual(paper["authors"], ["Alice"])
                self.assertEqual(paper["status"], "Published")
            self.assertEqual(search_library(root / INDEX, "", daily_keys=["cvpr/2026/0", "cvpr/2026/1"], **options),
                             {"keys": ["cvpr/2026/1"]})

    def test_primary_evidence_award_status_and_venue_order(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            entries = []
            for venue, year, status, label, title in (
                ("cvpr", 2025, "Poster", "Best Paper", "Video Super-Resolution"),
                ("iclr", 2027, "Active", "Award Candidate", "Video Super-Resolution"),
                ("icml", 2026, "Reject", "Best Demo Finalist", "Benchmark"),
            ):
                directory = root / venue / str(year)
                directory.mkdir(parents=True)
                entries.append(dict(venue=venue, year=year, url=f"/{venue}/{year}/", paperCount=1))
                row = {"paper": {"id": venue, "title": title, "status": status},
                       "detail": {"abstract": "Video Restoration"}, "labels": [label]}
                with closing(sqlite3.connect(directory / "_reader.sqlite3")) as db, db:
                    db.execute("CREATE TABLE papers (payload TEXT)")
                    db.execute("INSERT INTO papers VALUES (?)", (json.dumps(row),))
            build_index(root, entries)

            def venues(**options):
                response = search_library(root / INDEX, "", area="video-restoration", **options)
                return [p["venue"] for p in response["papers"]]

            self.assertEqual(venues(sort="year"), ["iclr", "icml", "cvpr"])
            self.assertEqual(venues(sort="venue"), ["cvpr", "icml", "iclr"])
            self.assertEqual(venues(award="award"), ["cvpr"])
            self.assertEqual(venues(award="finalist"), ["iclr", "icml"])
            self.assertEqual(venues(decision="rejected"), ["icml"])
            self.assertEqual(venues(evidence="primary"), ["iclr", "cvpr"])
            self.assertEqual(venues(decision="active", award="award"), [])
