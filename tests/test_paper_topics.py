"""Topic document frequency, normalization and exact intersection semantics."""
import sqlite3
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from scripts.paper_topics import TopicIndex, prepare_snapshot_ranking, summarize_topics, topic_index, topic_key


class TopicTests(unittest.TestCase):
    def setUp(self):
        self.index = TopicIndex([
            ("a", "Video Super-Resolution;video super resolution;Image Restoration;C++"),
            ("b", "VIDEO SUPER RESOLUTION;C#"),
            ("c", "Video Restoration;Diffusion"),
            ("d", ""),
        ])

    def test_counts_papers_not_keyword_repetitions_and_preserves_phrases(self):
        result = self.index.summarize(["a", "b", "a", "d"])
        words = {word["key"]: word for word in result["words"]}
        self.assertEqual((result["paper_count"], result["keyword_papers"], result["missing_keywords"]), (3, 2, 1))
        self.assertEqual(words["video super resolution"]["count"], 2)
        self.assertAlmostEqual(words["video super resolution"]["percentage"], 200 / 3)
        self.assertNotIn("video", words)

    def test_topics_do_not_invent_synonyms_or_merge_programming_languages(self):
        self.assertEqual(topic_key("Ｖｉｄｅｏ Super—Resolution"), "video super resolution")
        self.assertNotEqual(topic_key("C++"), topic_key("C#"))
        self.assertFalse(self.index.matches("c", {"video super resolution"}))
        self.assertTrue(self.index.matches("a", {"video super resolution", "image restoration"}))
        self.assertFalse(self.index.matches("b", {"video super resolution", "image restoration"}))

    def test_missing_keywords_use_title_and_abstract_phrases(self):
        documents = {
            "a": "Video Super-Resolution\nVideo super-resolution improves detail.",
            "b": "Temporal Upscaling\nWe use video super-resolution.",
            "c": "Image Restoration\nWe use video, super resolution is unrelated.",
        }
        index = TopicIndex([("a", ""), ("b", "None"), ("c", ""), ("d", "C++")],
                           lambda ids: ((paper, documents[paper]) for paper in ids))
        result = index.summarize(index.papers)
        words = {word["key"]: word["count"] for word in result["words"]}
        self.assertEqual((result["keyword_papers"], result["extracted_papers"], result["missing_keywords"]), (1, 3, 3))
        self.assertEqual(words["video super resolution"], 2)
        self.assertTrue(index.matches("b", {"video super resolution", "temporal upscaling"}))
        self.assertFalse(index.matches("c", {"video super resolution"}))
        self.assertEqual(index.papers["d"], {"c++"})

    def test_legacy_index_without_abstracts_table_uses_display_titles(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "index.sqlite3"
            with closing(sqlite3.connect(path)) as db:
                db.execute("CREATE TABLE papers (id TEXT, search TEXT, keywords TEXT)")
                db.executemany("INSERT INTO papers VALUES (?, ?, '')", [
                    ("a", "Video Restoration"), ("b", "Novel View Synthesis\nHistorical alias")])
                db.commit()
            index = topic_index(path)
            self.assertTrue(index.matches("a", {"video restoration"}))
            self.assertTrue(index.matches("b", {"view synthesis"}))
            self.assertNotIn("historical alias", index.papers["b"])

    def test_empty_and_missing_keywords_are_distinct_from_unknown_papers(self):
        self.assertEqual(self.index.summarize([])["words"], [])
        self.assertEqual(self.index.summarize(["d"])["missing_keywords"], 1)
        with self.assertRaises(ValueError):
            self.index.summarize(["unknown"])

    def test_order_is_deterministic_and_top_words_keep_their_true_counts(self):
        self.assertEqual(self.index.summarize(["a", "b", "c"]), self.index.summarize(["c", "a", "b"]))
        result = self.index.summarize(["a", "b", "c"], limit=1)
        self.assertEqual(len(result["words"]), 1)
        self.assertGreater(result["topic_count"], 1)
        self.assertEqual(result["words"][0]["count"], 2)

    def test_excluded_scope_matches_included_scope_on_every_page(self):
        for removed in ([], ["a", "a"], ["b", "d"], list(self.index.papers)):
            included = self.index.papers.keys() - set(removed)
            for offset in range(6):
                self.assertEqual(self.index.summarize(removed, 1, offset, exclude=True),
                                 self.index.summarize(included, 1, offset))

    def test_prepared_ranking_serves_whole_snapshot_pages_without_reopening_papers(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "_search.sqlite3"
            with closing(sqlite3.connect(path)) as database, database:
                database.execute("CREATE TABLE papers (id TEXT, search TEXT, keywords TEXT)")
                database.executemany("INSERT INTO papers VALUES (?, ?, ?)", [
                    ("a", "Image Restoration", "Image Restoration;Diffusion"), ("b", "Video Restoration", ""),
                ])
            expected = summarize_topics(path, None, limit=2, offset=1)
            self.assertEqual(expected["extracted_papers"], 1)
            expected_subset = summarize_topics(path, ["a", "b"], limit=2, offset=1)
            prepare_snapshot_ranking(path)
            with patch("scripts.paper_topics.topic_index", side_effect=AssertionError("Index rebuilt on request")):
                self.assertEqual(summarize_topics(path, None, limit=2, offset=1), expected)
            topic_index.cache_clear()
            with patch("scripts.paper_topics.build_topic_index", side_effect=AssertionError("Topics recalculated on request")):
                subset = summarize_topics(path, ["a"])
                self.assertEqual((subset["paper_count"], subset["extracted_papers"]), (1, 0))
                self.assertEqual(summarize_topics(path, ["b"], exclude=True), subset)
                self.assertEqual(summarize_topics(path, ["a", "b"], limit=2, offset=1), expected_subset)
                self.assertTrue(topic_index(path).matches("b", {"video restoration"}))


if __name__ == "__main__":
    unittest.main()
