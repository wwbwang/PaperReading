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
