import fcntl
import json
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from scripts import author_tracking
from scripts.author_tracking import build_tracking, classify, parse_profile_publications, parse_publications, refresh_profiles, title_key


class AuthorTrackingTests(unittest.TestCase):
    profile = {"id": "dong", "aliases": ["Chao Dong", "董超"]}
    publication = {"title": "A Verified Paper", "url": "https://example.org/paper"}

    def test_cli_holds_catalog_lock_during_refresh_and_publish(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            lock = root / ".runtime/catalog.lock"
            calls = []

            def assert_locked(step):
                with lock.open("a+b") as handle, self.assertRaises(BlockingIOError):
                    fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                calls.append(step)

            with patch.object(author_tracking, "ROOT", root), \
                    patch.object(sys, "argv", ["author_tracking.py", "--refresh-profiles"]), \
                    patch.object(author_tracking, "refresh_profiles", side_effect=lambda _: assert_locked("refresh")), \
                    patch("scripts.build_library.portal", side_effect=lambda: assert_locked("publish")):
                author_tracking.main()

            self.assertEqual(calls, ["refresh", "publish"])
            with lock.open("a+b") as handle:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)

    def test_public_identity_requires_both_name_and_explicit_publication_evidence(self):
        evidence = {title_key(self.publication["title"]): self.publication}
        for names in [[], ["Anonymous"], ["Alice Dong"], ["Chaochao Dong"]]:
            self.assertEqual(classify({"title": "A Verified Paper", "authors": names}, self.profile, evidence), (None, None))
        self.assertEqual(classify({"title": "A Verified Paper", "authors": ["Dong Chao"]}, self.profile, evidence),
                         ("verified", "https://example.org/paper"))
        self.assertEqual(classify({"title": "Different Work", "authors": ["Chao Dong"]}, self.profile, evidence), ("candidate", None))

    def test_publication_parser_excludes_preprints_and_other_group_members(self):
        page = '<h4><a href="/paper">A Verified Paper</a></h4><h5>Alice Li, Chao Dong</h5><h5>CVPR, 2025</h5>'
        page += '<h4>Anonymous Submission</h4><h5>Chao Dong</h5><h5>ArXiv, 2027</h5>'
        page += '<h4>Other Team Work</h4><h5>Alice Li, Bob Zhang</h5><h5>ICLR, 2027</h5>'
        papers = parse_publications(page, "https://example.org/publications", self.profile["aliases"])
        self.assertEqual(papers, [{"title": "A Verified Paper", "url": "https://example.org/paper", "venue": "CVPR, 2025"}])

    def test_title_matching_tolerates_punctuation_but_never_partial_titles(self):
        self.assertEqual(title_key("HAT: Hybrid Attention Transformer"), title_key("HAT — Hybrid attention transformer."))
        self.assertNotEqual(title_key("A Paper"), title_key("A Paper With More Words"))
        self.assertEqual(title_key(r"Attention with $\mathcal{O}(T)$ Complexity"), title_key("Attention with O(T) Complexity"))

    def test_refresh_preserves_a_manually_verified_bibliography(self):
        with tempfile.TemporaryDirectory() as root:
            directory = Path(root)
            profile = {**self.profile, "publication_sources": {}, "publications_url": "https://example.org/publications"}
            (directory / "watchlist.json").write_text(json.dumps({"authors": [profile]}))
            bibliography = directory / "dong.json"
            records = json.dumps({"publications": [self.publication]})
            bibliography.write_text(records)
            refresh_profiles(directory)
            self.assertEqual(bibliography.read_text(), records)

    def test_refresh_keeps_manual_identity_evidence_and_exclusions(self):
        manual = {**self.publication, "verification_urls": ["https://publisher.org/paper"]}
        excluded = [{"key": "cvpr/2025/namesake", "title": "Other Title"}]
        with tempfile.TemporaryDirectory() as root:
            directory = Path(root)
            profile = {**self.profile, "publications_url": "https://example.org/publications"}
            (directory / "watchlist.json").write_text(json.dumps({"authors": [profile]}))
            bibliography = directory / "dong.json"
            bibliography.write_text(json.dumps({"publications": [manual], "excluded_records": excluded}))
            with patch("scripts.author_tracking.Cache") as cache:
                cache.return_value.get.return_value = b"<h4>New Work</h4><h5>Chao Dong</h5><h5>CVPR 2026</h5>"
                cache.return_value.sources = [{"url": profile["publications_url"]}]
                refresh_profiles(directory)
            updated = json.loads(bibliography.read_text())
            self.assertEqual(updated["publications"][1], manual)
            self.assertEqual(updated["excluded_records"], excluded)

    def test_insait_catalog_requires_a_named_author_and_published_venue(self):
        def row(venue, authors):
            return f'<div><span class="pub-row-compact__meta">{venue}</span></div><h3>\n  <a href="/publications/p/">A Verified Paper</a>\n</h3><p>{authors}</p>'
        page = row("2026 · ICML", "Alice Li, Chao Dong") + row("2026 · arXiv", "Chao Dong") + row("2026 · CVPR", "Chaochao Dong")
        papers = parse_profile_publications(page, "https://vision.insait.ai/publications/", self.profile["aliases"], "insait")
        self.assertEqual(papers, [{"title": "A Verified Paper", "venue": "2026 · ICML", "url": "https://vision.insait.ai/publications/p/"}])

    def test_numbered_catalog_reads_split_author_lists_and_ignores_preprints(self):
        page = ("<p>3. <span>A Verified Paper,</span></p><p>Alice Li,</p>"
                "<p>and <b>Lei Zhu*</b>,</p><p>To appear in CVPR, 2026.</p>"
                "<p>2. Other work,</p><p>Alice Li</p><p>In ICCV, 2025.</p>"
                "<p>1. Unpublished work,</p><p>Lei Zhu</p><p>arXiv, 2026.</p>")
        url = "https://example.org/publications"
        self.assertEqual(parse_profile_publications(page, url, ["Lei Zhu"], "numbered"),
                         [{"title": "A Verified Paper", "venue": "To appear in CVPR, 2026.", "url": url}])

    def test_tian_ye_catalog_links_to_entries_and_skips_open_source_research(self):
        def row(venue):
            return ("<h2><a href=/paper/>A Verified Paper</a></h2></header>"
                    "<div class=entry-content><div class=pub-authors><strong>Tian Ye*</strong>, Lei Zhu</div>"
                    f"<div class=pub-meta-row><span class=pub-venue>{venue}</span>")
        papers = parse_profile_publications(row("ICLR 2026") + row("Open-source research · 2026"),
                                            "https://example.org/pubs/", ["Tian Ye"], "tian-ye")
        self.assertEqual(papers, [{"title": "A Verified Paper", "venue": "ICLR 2026", "url": "https://example.org/paper/"}])

    def test_local_index_preserves_first_seen_and_never_backfills_anonymous_authors(self):
        with tempfile.TemporaryDirectory() as root:
            root = Path(root);dist = root / "dist";directory = root / "authors"
            folder = dist / "data/cvpr/2025/revision";folder.mkdir(parents=True);directory.mkdir()
            (directory / "watchlist.json").write_text(json.dumps({"authors": [self.profile]}))
            (directory / "dong.json").write_text(json.dumps({"retrieved_at": "2026-11-17", "publications": [self.publication]}))
            with closing(sqlite3.connect(folder / "_search.sqlite3")) as db, db:
                db.execute("CREATE TABLE papers (id TEXT PRIMARY KEY, keywords TEXT NOT NULL)")
                db.executemany("INSERT INTO papers VALUES (?, ?)", [
                    ("public", " image restoration; diffusion models ;;image restoration "), ("namesake", ""),
                    ("partial", "irrelevant"), ("anonymous", "not indexed"),
                ])
                db.execute("CREATE TABLE authors (paper_id TEXT, name TEXT, search TEXT)")
                db.executemany("INSERT INTO authors VALUES (?, ?, ?)", [("public", "Chao Dong", "chao dong"), ("namesake", "Chao Dong", "chao dong"), ("partial", "Chaochao Dong", "chaochao dong")])
            details = {"public": {"authors": ["Chao Dong"], "paper_url": "https://publisher.org/p", "pdf_url": "javascript:alert(1)"},
                       "namesake": {"authors": ["Chao Dong"], "arxiv_url": "javascript:void(0)"}, "anonymous": {"authors": []}, "partial": {"authors": ["Chaochao Dong"]}}
            details["public"]["arxiv_url"] = "https://arxiv.org/abs/2510.12345"
            details["namesake"]["program_topics"] = ["Representation Learning"]
            details["namesake"]["program_topics_source"] = "https://neurips.cc/virtual/2026/poster/123"
            (folder / "a.json").write_text(json.dumps(details))
            rows = [{"id": key, "title": "Other Title" if key == "namesake" else "A Verified Paper", "detail_chunk": "a", "status": "Published", "rating_mean": None, "rating_count": 0} for key in details]
            meta = {"venue": "cvpr", "year": 2025, "detailBase": "/data/cvpr/2025/revision/", "authorPaperCount": 3}
            reader = dist / "cvpr/2025/_reader.sqlite3"
            reader.parent.mkdir(parents=True)
            with closing(sqlite3.connect(reader)) as db, db:
                db.execute("CREATE TABLE papers (id TEXT PRIMARY KEY, payload TEXT)")
                db.execute("INSERT INTO papers VALUES (?, ?)", ("public", json.dumps({"labels": ["Oral", "Poster"]})))
            payload = build_tracking(dist, [(meta, rows)], directory)
            author = payload["authors"][0]
            self.assertEqual((author["verifiedCount"], author["candidateCount"]), (1, 1))
            self.assertEqual({p["id"] for p in author["papers"]}, {"public", "namesake"})
            self.assertEqual(next(p for p in author["papers"] if p["id"] == "public")["labels"], ["Oral", "Poster"])
            self.assertEqual(next(p for p in author["papers"] if p["id"] == "public")["pdf_url"], "")
            self.assertEqual(next(p for p in author["papers"] if p["id"] == "public")["arxiv_url"], details["public"]["arxiv_url"])
            self.assertNotIn("arxiv_url", next(p for p in author["papers"] if p["id"] == "namesake"))
            self.assertEqual(next(p for p in author["papers"] if p["id"] == "public")["keywords"],
                             ["image restoration", "diffusion models"])
            self.assertNotIn("keywords", next(p for p in author["papers"] if p["id"] == "namesake"))
            topic_paper = next(p for p in author["papers"] if p["id"] == "namesake")
            self.assertEqual(topic_paper["program_topics"], details["namesake"]["program_topics"])
            self.assertEqual(topic_paper["program_topics_source"], details["namesake"]["program_topics_source"])
            first_seen = {p["key"]: p["first_seen"] for p in author["papers"]}
            again = build_tracking(dist, [(meta, rows)], directory)
            self.assertEqual({p["key"]: p["first_seen"] for p in again["authors"][0]["papers"]}, first_seen)
            self.assertEqual(json.loads((dist / "authors.json").read_text()), again)
            (directory / "dong.json").unlink()
            unverified = build_tracking(dist, [(meta, rows)], directory)["authors"][0]
            self.assertIsNone(unverified["evidence_retrieved_at"])
            self.assertEqual((unverified["verifiedCount"], unverified["candidateCount"]), (0, 2))
            self.assertEqual({p["key"]: p["first_seen"] for p in unverified["papers"]}, first_seen)
            (directory / "dong.json").write_text(json.dumps({
                "retrieved_at": "2026-11-17", "publications": [self.publication],
                "excluded_records": [{"key": "cvpr/2025/namesake", "title": "Other Title"},
                                     {"key": "cvpr/2025/public", "title": "An Old Title"}],
            }))
            corrected = build_tracking(dist, [(meta, rows)], directory)["authors"][0]
            self.assertEqual((corrected["verifiedCount"], corrected["candidateCount"]), (1, 0))
            self.assertEqual(corrected["papers"][0]["id"], "public")
            moved = build_tracking(dist, [(dict(meta, year=2026), [rows[0]])], directory,
                                   paper_aliases={"cvpr/2025/public": "cvpr/2026/public"})
            paper, = moved["authors"][0]["papers"]
            self.assertEqual(paper["key"], "cvpr/2026/public")
            self.assertEqual(paper["first_seen"], first_seen["cvpr/2025/public"])


if __name__ == "__main__":
    unittest.main()
