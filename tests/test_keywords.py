"""Verify source keywords and authors survive the build without inflating bootstrap rows."""
from contextlib import nullcontext
import json
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from ssl import SSLEOFError
from unittest.mock import Mock, patch
from urllib.error import HTTPError, URLError

from scripts import collect_arxiv_keywords, collect_ieee_keywords, collect_jmlr_keywords
from scripts.collect_accv_keywords import classify as accv_keywords, restore_keyword_block
from scripts.abstract_programs import ieee_document_metadata
from scripts.collect_eccv_keywords import PDFSizeLimit, fetch_manuscript, fetch_prefix, manuscript_keywords
from scripts.paper_keywords import apply_manuscript_keywords, keyword_search_text, public_author_names

from scripts.sync_library import fill_ijcai_keywords, ijcai_details

ROOT = Path(__file__).resolve().parents[1]


class KeywordTests(unittest.TestCase):
    def test_accv_uses_original_keyword_separators_and_requires_matching_paper(self):
        paper = {"title": "Lightweight Sparse Matching", "authors": ["Ana Lee"], "abstract": "Sparse matching."}
        header = "Lightweight Sparse Matching\nAna Lee\n\n  Abstract. We study sparse matching.\n"
        layout = header + "  Keywords: Local feature matching Match reliability Sparse match-\n  ing\n\n  1 Introduction\n"
        blocks = ["Keywords: Local feature matching · Match reliability · Sparse match-\ning", "Main text"]
        text = restore_keyword_block(layout, blocks)
        self.assertEqual(accv_keywords(paper, text),
                         ("matched", ["Local feature matching", "Match reliability", "Sparse matching"]))
        self.assertEqual(accv_keywords({**paper, "authors": ["Other Author"]}, text), ("unconfirmed", []))
        self.assertEqual(accv_keywords({**paper, "authors": ["Other Author"]}, text, canonical_pdf=True),
                         ("matched", ["Local feature matching", "Match reliability", "Sparse matching"]))
        self.assertEqual(accv_keywords({**paper, "title": "Different Paper"}, text, canonical_pdf=True),
                         ("unconfirmed", []))
    def test_ieee_keywords_require_the_publication_and_author_group(self):
        module = collect_ieee_keywords
        data = {"articleNumber": 12345, "doi": "10.1109/Test.2026.100", "title": "Image &amp; Video Restoration",
                "keywords": [{"type": "IEEE Keywords", "kwd": ["Training"]},
                             {"type": "Index Terms", "kwd": ["Image processing"]},
                             {"type": "Author Keywords", "kwd": ["Video restoration", "Noise &amp; blur"]}]}
        page = "xplGlobal.document.metadata = " + json.dumps(data) + ";"
        doi, title = data["doi"].lower(), "Image & Video Restoration"
        metadata = ieee_document_metadata(page, doi, "12345", [title], module.title_key)
        self.assertEqual(module.author_keywords(metadata), ["Video restoration", "Noise & blur"])
        for expected in ((doi + "0", "12345", title), (doi, "12346", title), (doi, "12345", "Another paper")):
            candidate_doi, number, candidate_title = expected
            self.assertIsNone(ieee_document_metadata(page, candidate_doi, number, [candidate_title], module.title_key))
        self.assertEqual(module.author_keywords({"keywords": data["keywords"][:2]}), [])

    def test_ieee_keyword_group_splits_semicolons_after_decoding_html(self):
        groups = [{"type": "Author Keywords", "kwd": ["Event cameras; human pose estimation;", "Noise &amp; blur;", "n/a"]}]
        self.assertEqual(collect_ieee_keywords.author_keywords({"keywords": groups}),
                         ["Event cameras", "human pose estimation", "Noise & blur"])

    def test_keyword_replay_clears_a_placeholder_but_keeps_valid_terms(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "keywords.jsonl"
            rows = [{"id": "a", "title": "First", "keywords": "n/a", "keywords_url": "https://example.org/a"},
                    {"id": "b", "title": "Second", "keywords": ""}]
            entries = [{**rows[0], "keywords": ["n/a"], "source_url": "https://example.org/a"},
                       {**rows[1], "keywords": ["n/a", "image restoration"], "source_url": "https://example.org/b"}]
            path.write_text("\n".join(map(json.dumps, entries)))
            self.assertEqual(apply_manuscript_keywords(rows, path), 2)
            self.assertEqual([row["keywords"] for row in rows], ["", "image restoration"])
            self.assertNotIn("keywords_url", rows[0])
            self.assertEqual(apply_manuscript_keywords(rows, path), 0)

    def test_ieee_journal_presentation_resolves_direct_links_and_verified_deposits(self):
        module = collect_ieee_keywords
        direct = {"doi": "10.1109/tip.2026.3653202", "title": "Direct paper",
                  "paper_url": "https://ieeexplore.ieee.org/document/11369868"}
        other = {"doi": "10.1109/tci.2026.3673616", "title": "Local title",
                 "title_aliases": ["Publisher title"]}
        deposit = {"DOI": other["doi"].upper(), "title": ["Publisher title"],
                   "resource": {"primary": {"URL": "https://ieeexplore.ieee.org/document/11492626/"}}}
        with patch.object(module, "ieee_journal_article_numbers", return_value={}):
            self.assertEqual(module.article_numbers(("icip", 2026), [direct, other]), {direct["doi"]: "11369868"})

        cache = Mock()
        unresolved = {other["doi"]}
        cache.has.return_value = False
        self.assertEqual(module.presentation_article_numbers([direct, other], unresolved, cache, cached_only=True), {})
        cache.json.assert_not_called()
        url = cache.has.call_args.args[0]
        cache.json.return_value = {"message": {"items": [deposit]}}
        self.assertEqual(module.presentation_article_numbers([direct, other], unresolved, cache, cached_only=False),
                         {other["doi"]: "11492626"})
        cache.json.assert_called_once_with(url)
        self.assertIn("doi%3A10.1109%2Ftip.2026.3653202", url)
        self.assertIn("doi%3A10.1109%2Ftci.2026.3673616", url)
        cache.json.return_value = {"message": {"items": [{**deposit, "title": ["Different work"]}]}}
        self.assertEqual(module.presentation_article_numbers([direct, other], unresolved, cache, cached_only=False), {})

    def test_ieee_keywords_reconcile_a_title_variant_only_with_the_full_ordered_roster(self):
        module = collect_ieee_keywords
        authors = [{"firstName": "Zoë", "lastName": "Nguyen"}, {"firstName": "Alice", "lastName": "Wang"}]
        with tempfile.TemporaryDirectory() as temp:
            library = Path(temp)
            edition = library / "iccv/2025"
            edition.mkdir(parents=True)
            papers = [{"id": str(i), "title": f"Conference title {i}", "doi": f"10.1109/iccv.2025.{i}",
                       "paper_url": f"https://cvf.example/{i}", "authors": ["Zoë Nguyen", "Alice Wang"]}
                      for i in range(1, 3)]
            module.write_papers(edition / "papers.jsonl", papers)
            existing = {"id": "1", "title": papers[0]["title"], "aliases": ["Earlier name"],
                        "program_url": papers[0]["paper_url"], "title_source_url": papers[0]["paper_url"]}
            module.write_papers(edition / "program-titles.jsonl", [existing])
            sources = [dict(articleNumber=str(i), doi=paper["doi"], title=f"Publisher title {i}",
                            authors=authors if i == 1 else authors[::-1],
                            keywords=[{"type": "Author Keywords", "kwd": ["Video restoration"]}])
                       for i, paper in enumerate(papers, 1)]
            pages = [("xplGlobal.document.metadata = " + json.dumps(source) + ";").encode() for source in sources]
            with patch.object(module, "LIBRARY", library), patch.object(module, "sleep"), \
                    patch.object(module, "article_numbers", return_value={p["doi"]: p["id"] for p in papers}), \
                    patch.object(module, "acquire", side_effect=pages):
                self.assertTrue(module.collect_edition(("iccv", 2025), library, 2))
            corrections = module.read_entries(edition / "program-titles.jsonl")
            self.assertEqual(len(corrections), 1)
            self.assertEqual(corrections[0]["title"], existing["title"])
            self.assertEqual(corrections[0]["title_source_url"], existing["title_source_url"])
            self.assertEqual(corrections[0]["aliases"], ["Earlier name", "Publisher title 1"])
            self.assertEqual(corrections[0]["title_alias_sources"]["Publisher title 1"]["sha256"],
                             module.sha256(pages[0]).hexdigest())
            records = module.read_entries(library / "keywords/iccv-2025.jsonl")
            self.assertEqual([(r["id"], r["keywords"]) for r in records], [("1", ["Video restoration"])])

    def test_arxiv_request_pacing_caps_a_future_lock_timestamp(self):
        module = collect_arxiv_keywords
        with tempfile.TemporaryFile() as lock:
            os.utime(lock.fileno(), (1_000_000_000, 1_000_000_000))
            with patch.object(module, "time", side_effect=[999_900_000, 999_900_015]), patch.object(module, "sleep") as wait:
                module.pace_requests(lock)
            wait.assert_called_once_with(module.REQUEST_INTERVAL)
            self.assertEqual(os.fstat(lock.fileno()).st_mtime, 999_900_015)

    def test_arxiv_keywords_require_front_matter_for_the_matching_paper(self):
        front = '<h1 class="ltx_title_document">Image Restoration</h1>'
        terms = ('<div class="ltx_keywords"><h6>Index Terms:</h6>'
                 '<p>Low-light restoration, RGB (red, green, blue), image denoising.</p></div>')
        body = '<section class="ltx_section"><div class="ltx_keywords">Other work</div></section>'
        paper = {"title": "General Image Restoration", "title_aliases": ["Image Restoration"]}
        collect = collect_arxiv_keywords.author_keywords
        self.assertEqual(collect(f"<article>{front}{terms}{body}</article>", paper),
                         ["Low-light restoration", "RGB (red, green, blue)", "image denoising"])
        self.assertEqual(collect(f"<article>{front}{body}</article>", paper), [])
        self.assertEqual(collect(f"<article>{front}{terms}</article>", {"title": "Another paper"}), [])

    def test_jmlr_keywords_require_matching_pdf_and_front_matter(self):
        pdf = "https://www.jmlr.org/papers/volume26/24-9999/24-9999.pdf"
        paper = {"title": "Distributional Learning", "authors": ["Zoë Nguyen"], "status": "Journal Presentation",
                 "paper_url": "https://jmlr.org/papers/v26/24-9999.html", "pdf_url": pdf}
        collect = collect_jmlr_keywords
        self.assertEqual(collect.journal_pdf(paper), pdf)
        self.assertEqual(collect.journal_pdf({**paper, "pdf_url": pdf.replace("24-9999", "24-9998")}), "")
        front = "Journal of Machine Learning Research 26\nDistributional\nLearning\nZo¨ e Nguyen\nAbstract\nA summary.\n"
        terms = "Keywords: Rein-\nforcement learning, risk-\nsensitive learning, RGB (red, green, blue).\n"
        footer = "c⃝2025 Zoë Nguyen.\nLicense: CC-BY 4.0.\n"
        body = "1. Introduction\nWe study reinforcement learning and risk-sensitive learning.\nKeywords: Not front matter.\n"
        self.assertEqual(collect.manuscript_keywords(front + terms + footer + body, paper),
                         ["Reinforcement learning", "risk-sensitive learning", "RGB (red, green, blue)"])
        self.assertEqual(collect.manuscript_keywords(front + body, paper), [])
        self.assertEqual(collect.manuscript_keywords(front + terms + body, {**paper, "authors": ["Other Author"]}), [])

    def test_arxiv_pdf_keywords_handle_a_first_page_journal_footnote(self):
        paper = {"title": "Distributional Learning"}
        front = "Distributional Learning\nZoe Nguyen\nAbstract\nWe study policy learning.\n"
        body = "1. Introduction\nThis section discusses reinforcement learning.\n"
        note = "MSC2020 subject classifications: 68T05.\nKey words and phrases.Rein-\nforcement learning, policy learning.\nThe research of Z. Nguyen is supported by a grant.\n1\narXiv:2604.12345v1\n"
        collect = collect_arxiv_keywords.author_pdf_keywords
        self.assertEqual(collect([front + body + note, "Keywords: later-page text."], paper),
                         ["Reinforcement learning", "policy learning"])
        self.assertEqual(collect([front + "Keywords: Online learning.\n∗Department of Statistics.\n" + body], paper),
                         ["Online learning"])
        self.assertEqual(collect([front + "Keywords: Source adaptation · Generalization ·\nMulti-view learning\n" + body], paper),
                         ["Source adaptation", "Generalization", "Multi-view learning"])
        self.assertEqual(collect([front + body + "Keywords: cited examples.\n", note], paper), [])
        self.assertEqual(collect([front + body + note], {"title": "Different paper"}), [])

    def test_arxiv_keyword_collection_keeps_progress_and_stops_at_rate_limit(self):
        entry = {"id": "first", "title": "One", "keywords": ["Image restoration"],
                 "source_url": "https://arxiv.org/html/2611.11111v1"}
        with tempfile.TemporaryDirectory() as directory:
            library = Path(directory) / "library"
            edition = library / "icip/2026"
            edition.mkdir(parents=True)
            papers = [{"id": "first", "title": "One", "preprint_url": "https://arxiv.org/abs/2611.11111v1"},
                      {"id": "second", "title": "Two", "arxiv_url": "https://arxiv.org/abs/2610.11111v1"},
                      {"id": "third", "title": "Three", "arxiv_url": "https://arxiv.org/abs/2609.11111v1"}]
            collect_arxiv_keywords.write_papers(edition / "papers.jsonl", papers)
            module = collect_arxiv_keywords
            with patch.object(module, "LIBRARY", library), \
                    patch("sys.argv", ["collect_arxiv_keywords", "--editions", "icip/2026"]), \
                    patch.object(module, "sleep") as sleep, \
                    patch.object(module, "collect", side_effect=[("matched", entry), ("http_429", None)]) as scrape:
                module.main()
            self.assertEqual(scrape.call_count, 2)
            self.assertEqual(scrape.call_args_list[0].args[0]["arxiv_url"], papers[0]["preprint_url"])
            self.assertEqual(sleep.call_count, 2)
            self.assertEqual(module.read_entries(library / "keywords/icip-2026.jsonl"), [entry])

    def test_eccv_manuscript_keywords_require_matching_front_matter(self):
        paper = {"title": "Learning and Inference for Trajectory Forecasting", "authors": ["Qiyuan Wu"]}
        header = ("Learning & Inference for\n"
                  "Trajectory Forecasting\n\n"
                  "  Qiyuan Wu1, Katie Luo2\n\n"
                  "  Abstract. We study trajectory forecasting.\n\n")
        terms = "  Keywords: Motion Forecasting · Winner-\n  Take-All Training\n\n"
        body = "1  Introduction\n  Keywords: These belong to the main text.\n"
        text = header + terms + body
        self.assertEqual(manuscript_keywords(text, paper), ["Motion Forecasting", "Winner-Take-All Training"])
        self.assertEqual(manuscript_keywords(header + body, paper), [])
        self.assertIsNone(manuscript_keywords(header + "  Keywords: Winner-", paper))
        self.assertIsNone(manuscript_keywords(text, {**paper, "title": "Unrelated architecture"}))
        self.assertIsNone(manuscript_keywords(text, {**paper, "authors": ["Other Author"]}))
        comma_list = "  Keywords: Geolocalization, remote sens-\n  ing, Cross-view\n\n"
        self.assertEqual(manuscript_keywords(header + comma_list + body, {**paper, "abstract": "Remote sensing"}),
                         ["Geolocalization", "remote sensing", "Cross-view"])
        signed = "  Keywords: Motion Forecasting · View Synthesis\n  ∗ † Equal contribution. Corresponding author.\n"
        self.assertEqual(manuscript_keywords(header + signed + body, paper), ["Motion Forecasting", "View Synthesis"])
        wrapped = "  Keywords: Gaussian Splat-\n  ting · Winner-\n  Take-All Training\n"
        later_pages = "\f\fWe use Gaussian Splatting.\nKeywords: Unrelated later-page label.\n"
        self.assertEqual(manuscript_keywords(header + wrapped + later_pages, paper),
                         ["Gaussian Splatting", "Winner-Take-All Training"])

    def test_eccv_complete_pdf_rejects_truncated_and_oversized_ranges(self):
        url = "https://media.eventhosts.cc/Conferences/ECCV2026/pdfs/123.pdf"
        pdf = b"%PDF-1.7\n%%EOF\n"
        response = Mock(url=url, status=206, headers={"Content-Range": f"bytes 0-{len(pdf) - 1}/{len(pdf)}"})
        response.read.return_value = pdf
        with patch("scripts.collect_eccv_keywords.build_opener") as opener:
            opener.return_value.open.return_value = nullcontext(response)
            self.assertEqual(fetch_prefix(url, 30, complete=True), pdf)
            response.read.assert_called_once_with(31)
            response.headers["Content-Range"] = f"bytes 0-{len(pdf) - 1}/31"
            response.read.reset_mock()
            with self.assertRaises(PDFSizeLimit):
                fetch_prefix(url, 30, complete=True)
            response.read.assert_not_called()
            response.headers["Content-Range"] = f"bytes 0-{len(pdf) - 1}/{len(pdf) + 1}"
            with self.assertRaisesRegex(ValueError, "Incomplete manuscript"):
                fetch_prefix(url, 30, complete=True)
            self.assertEqual(fetch_prefix(url, len(pdf)), pdf)

    def test_eccv_retries_disconnect_once_without_retrying_http_limits(self):
        url = "https://media.eventhosts.cc/Conferences/ECCV2026/pdfs/123.pdf"
        disconnect = URLError(SSLEOFError("Connection closed during TLS"))
        with patch("scripts.collect_eccv_keywords.fetch_prefix", side_effect=[disconnect, b"pdf"]) as fetch, \
                patch("scripts.collect_eccv_keywords.sleep") as sleep:
            self.assertEqual(fetch_manuscript(url, 30, complete=True), b"pdf")
            self.assertEqual(fetch.call_count, 2)
            sleep.assert_called_once_with(2)
        limit = HTTPError(url, 429, "Rate limited", {}, None)
        with patch("scripts.collect_eccv_keywords.fetch_prefix", side_effect=limit) as fetch:
            with self.assertRaises(HTTPError):
                fetch_manuscript(url, 30, complete=True)
            fetch.assert_called_once_with(url, 30, complete=True)

    def test_ijcai_keywords_follow_the_proceedings_record(self):
        paper = dict(year=2025, title="Image Denoising", paper_url="https://www.ijcai.org/proceedings/2025/100",
                     abstract="Existing abstract", keywords="")
        raw = dict(doi="10.24963/ijcai.2025/100", title="Image Denoising",
                   url="https://ijcai.org/proceedings/2025/100", keywords=["Computer Vision: CV: 3D computer vision"])
        cache = Mock()
        cache.json.return_value = raw
        self.assertEqual(fill_ijcai_keywords(cache, [paper]), 1)
        self.assertEqual(paper["keywords"], raw["keywords"][0])
        self.assertEqual(paper["abstract"], "Existing abstract")
        self.assertEqual(paper["doi"], raw["doi"])
        self.assertEqual(fill_ijcai_keywords(cache, [paper]), 0)
        cache.json.assert_called_once_with(paper["paper_url"] + ".json")
        cache.json.return_value = {**raw, "doi": None}
        self.assertNotIn("doi", ijcai_details(cache, paper))
        for field in ("url", "title", "doi"):
            with self.subTest(field=field), self.assertRaises(ValueError):
                cache.json.return_value = {**raw, field: "other work"}
                ijcai_details(cache, paper)

    def test_manuscript_keywords_require_matching_paper_and_preserve_native_terms(self):
        row = {"id": "p1", "title": "Paper One", "keywords": ""}
        entry = dict(row, keywords=["Object detection", "Low-light vision"], source_url="https://example.org/paper.pdf")
        native = dict(row, keywords="native terms")
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "keywords.jsonl"
            source.write_text(json.dumps(entry) + "\n")
            self.assertEqual(apply_manuscript_keywords([row, native], source), 1)
            self.assertEqual(row["keywords"], "Object detection;Low-light vision")
            self.assertEqual(row["keywords_url"], entry["source_url"])
            self.assertEqual(apply_manuscript_keywords([row, native], source), 0)
            row.update(title="Paper One Revised", title_aliases=["Paper One"])
            self.assertEqual(apply_manuscript_keywords([row, native], source), 0)
            self.assertEqual(row["keywords"], "Object detection;Low-light vision")
            row.pop("title_aliases")
            row["title"] = "Another paper"
            self.assertEqual(apply_manuscript_keywords([row, native], source), 1)
            self.assertEqual(row["keywords"], "")
            self.assertNotIn("keywords_url", row)
            self.assertEqual(native["keywords"], "native terms")

    def test_normalization_preserves_partial_search_terms(self):
        self.assertEqual(keyword_search_text(" ＤＩＦＦＵＳＩＯＮ; Multi-Agent_learning "), "diffusion multi agent learning")
        self.assertEqual(keyword_search_text("Straße; 图像恢复"), "strasse 图像恢复")
        self.assertEqual(keyword_search_text("%_'"), "")
        self.assertEqual(keyword_search_text(None), "")
        self.assertEqual(public_author_names("Anonymous;Alice Li;unknown; Alice Li ;Bob Zhang"), ["Alice Li", "Alice Li", "Bob Zhang"])
        self.assertEqual(public_author_names(["ANONYMOUS AUTHORS", "李明", None]), ["李明"])

    def test_escaped_public_author_names_keep_complete_names(self):
        field = "Loris D&#x27;Antoni;Zhangyang &amp;quot;Atlas&amp;quot; Wang;Jos&eacute; Li;&amp;Candidate;Unknown"
        self.assertEqual(public_author_names(field), ["Loris D'Antoni", 'Zhangyang "Atlas" Wang', "José Li", "&Candidate"])
        self.assertEqual(public_author_names(["Ryan D&amp;amp;#39;Orazio", "A&#59; B", "&#65;nonymous"]),
                         ["Ryan D'Orazio", "A; B"])

    def test_every_paper_retains_source_keywords_and_normalized_search(self):
        for year in [2026, 2027]:
            with self.subTest(year=year):
                folder = ROOT / f"web/dist/iclr/{year}"
                build = json.loads((folder / "data-app-build.json").read_text())
                snapshot = json.loads((folder / build["snapshot"]["path"]).read_text())
                manifest = json.loads((ROOT / f"iclr{year}/manifest.json").read_text())
                self.assertNotEqual(snapshot["iclr"]["revision"], manifest["output_sha256"]["papers.jsonl"], "Web detail schemas require a separate cache revision")
                rows = snapshot["queries"]["papers"]["rows"]
                raw = json.loads((ROOT / f"iclr{year}/raw/papercopilot.json").read_bytes())
                keywords = {row.get("openreview_forum") or row["id"]: row.get("keywords") or "" for row in raw}
                authors = {row.get("openreview_forum") or row["id"]: [name.strip() for name in (row.get("author") or "").split(";") if name.strip()] for row in raw}
                del raw
                database = sqlite3.connect(ROOT / "web/dist" / snapshot["iclr"]["detailBase"].lstrip("/") / "_search.sqlite3")
                try:
                    self.assertEqual(database.execute("SELECT revision FROM metadata").fetchone()[0], snapshot["iclr"]["revision"])
                    indexed = {row[0]: row[1:] for row in database.execute("SELECT id, keywords, keyword_search, title_search, abstract_search FROM papers")}
                    indexed_authors = {}
                    for paper_id, name, search in database.execute("SELECT paper_id, name, search FROM authors ORDER BY rowid"):
                        indexed_authors.setdefault(paper_id, []).append((name, search))
                finally:
                    database.close()
                self.assertEqual(len(indexed), len(rows))
                self.assertEqual(snapshot["iclr"]["authorPaperCount"], len(indexed_authors))
                self.assertEqual(snapshot["iclr"]["keywordPaperCount"], sum(bool(keywords[row["id"]]) for row in rows))
                self.assertLessEqual(indexed_authors.keys(), indexed.keys())
                with (ROOT / f"iclr{year}/papers.jsonl").open() as source:
                    abstracts = {paper["id"]: paper["abstract"] for paper in map(json.loads, source)}
                programs = ROOT / f"library/iclr/{year}/program-titles.jsonl"
                aliases = {row["id"]: row["aliases"] for row in map(json.loads, programs.read_text().splitlines())} if programs.is_file() else {}
                for row in rows:
                    self.assertNotIn("keywords", row, "Keywords must stay out of the initial payload")
                    self.assertNotIn("authors", row, "Authors must stay out of the initial payload")
                    original = keywords[row["id"]]
                    self.assertTrue(original, row["id"])
                    titles = "\n".join([row["title"], *aliases.get(row["id"], ())])
                    self.assertEqual(indexed[row["id"]], (original, keyword_search_text(original), keyword_search_text(titles), keyword_search_text(abstracts[row["id"]])), row["id"])
                    self.assertEqual(indexed_authors.get(row["id"], []), [(name, keyword_search_text(name)) for name in authors[row["id"]]], row["id"])


if __name__ == "__main__":
    unittest.main()
