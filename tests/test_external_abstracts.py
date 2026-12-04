import hashlib
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from scripts import build_library
from scripts.abstract_preprints import roster_signature
from scripts.external_abstracts import apply_external_abstracts, apply_publication_notices, valid_reading_url
from scripts.sync_library import crossref_paper, paper_counts, recover_cached_pr_abstract_urls


class ExternalAbstractTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.source = self.root / "pr-external-abstracts.jsonl"
        self.entry = dict(id="record", venue="pr", year=2025, doi="10.1234/example", title="A paper",
                          abstract_source="北京大学机构知识库", abstract_url="https://ir.pku.edu.cn/handle/1/2")
        self.paper = dict(id="record", title="A Paper", doi="10.1234/example", abstract="", authors=[],
                          status="Published", ratings=[], rating_mean=None, reviews=[], keywords="",
                          paper_url="https://doi.org/10.1234/example", pdf_url="")

    def apply(self, **changes):
        self.source.write_text(json.dumps({**self.entry, **changes}) + "\n")
        return apply_external_abstracts("pr", 2025, [self.paper], self.root)

    def test_aaai_links_are_specific_to_individual_poster_abstracts(self):
        for url in ("https://abstracts.societyforscience.org/Home/FullAbstract?ProjectId=25529",
                    "https://pubmed.ncbi.nlm.nih.gov/40056836/",
                    "https://arxiv.org/abs/2407.17347v1",
                    "https://underline.io/events/473/posters/19638/poster/114429-work-title?tab=abstract"):
            self.assertTrue(valid_reading_url(url))
            self.assertFalse(valid_reading_url(url + "#other"))
        self.assertFalse(valid_reading_url("https://underline.io/events/473/posters/19638"))
        self.assertFalse(valid_reading_url("https://abstracts.societyforscience.org/Home/FullAbstract?ProjectId=25529&Other=1"))

    def test_stale_and_untrusted_links_are_removed(self):
        for change in ({"doi": "10.1234/unrelated"}, {"title": "Another title"}, {"year": 2026},
                       {"abstract_url": "javascript:alert(1)"}, {"abstract_url": "https://ir.pku.edu.cn@other.edu/1"},
                       {"abstract_url": "https://ir.pku.edu.cn\\@other.edu/1"}):
            self.assertEqual(self.apply(), 1)
            self.assertEqual(self.apply(), 0)
            self.assertEqual(self.apply(**change), 1)
            self.assertNotIn("external_abstract", self.paper)
        for field in ("abstract", "preprint_abstract"):
            self.apply()
            self.paper[field] = "Now available"
            self.assertEqual(self.apply(), 1)
            self.assertNotIn("external_abstract", self.paper)
            self.paper[field] = ""

    def test_compact_detail_and_search_use_distinct_fields(self):
        self.apply()
        rows = [self.paper]
        counts = paper_counts(rows)
        self.assertEqual((counts["abstract_count"], counts["external_abstract_count"]), (0, 1))
        folder = self.root / "library/pr/2025"
        folder.mkdir(parents=True)
        payload = (json.dumps(self.paper) + "\n").encode()
        (folder / "papers.jsonl").write_bytes(payload)
        manifest = dict(status="available", sha256=hashlib.sha256(payload).hexdigest(), retrieved_at="2026-11-26", **counts)
        (folder / "manifest.json").write_text(json.dumps(manifest))
        assets = self.root / "assets"
        with patch.object(build_library, "ROOT", self.root):
            result = build_library.snapshot("pr", 2025, assets)
        compact = result["queries"]["papers"]["rows"][0]
        detail = json.loads((assets / (compact["detail_chunk"] + ".json")).read_text())["record"]
        self.assertEqual(compact["external_abstract"], detail["external_abstract"])
        self.assertEqual(detail["external_abstract"]["url"], self.entry["abstract_url"])
        self.assertEqual(detail["abstract"], "")
        self.assertIn("站内摘要 0 篇", result["iclr"]["coverageMessage"])
        self.assertIn("另有 1 篇仅提供外部摘要入口。", result["iclr"]["coverageMessage"])
        with closing(sqlite3.connect(assets / "_search.sqlite3")) as db:
            self.assertEqual(db.execute("SELECT text FROM abstracts").fetchone(), ("",))

    def test_workshop_links_require_the_official_record_and_author_roster(self):
        program = "https://workshop.example.org/#paper-42"
        authors = ["Alice Example", "Bo Example"]
        row = dict(self.entry, venue="icip", year=2026, doi="", original_url=program,
                   abstract_url="https://strathprints.strath.ac.uk/97419/",
                   author_roster_hash=roster_signature(authors))
        (self.root / "icip-external-abstracts.jsonl").write_text(json.dumps(row) + "\n")
        official = dict(self.paper, doi="", paper_url=program, authors=authors)
        published = dict(official, doi="10.1234/assigned", paper_url="https://doi.org/10.1234/assigned",
                         program_url=program, authors=list(reversed(authors)))
        for paper in (official, published):
            self.assertEqual(apply_external_abstracts("icip", 2026, [paper], self.root), 1)
            self.assertEqual(paper["external_abstract"]["url"], row["abstract_url"])
        for change in ({"paper_url": "https://workshop.example.org/#paper-43"},
                       {"authors": ["Alice Example"]}, {"title": "Another paper"},
                       {"abstract": "Locally available abstract."}):
            paper = dict(official, **change)
            self.assertEqual(apply_external_abstracts("icip", 2026, [paper], self.root), 1)
            self.assertNotIn("external_abstract", paper)

    def test_conference_abstract_links_land_on_an_individual_item(self):
        for path in ("https://strathprints.strath.ac.uk/97419/",
                     "https://irislab.cau.ac.kr/2026/06/27/workshop-icipw26.html",
                     "https://xzhang9308.github.io/publications/#zhu2026prunewithconfidence",
                     "https://mail-research.com/publications/#yang2026triggercraft",
                     "https://aclanthology.org/2025.findings-acl.1191/",
                     "https://sites.google.com/nitech.jp/tamaki-lab/%E7%99%BA%E8%A1%A8%E8%AB%96%E6%96%87"
                     "#:~:text=Frame%20Selection%20for%20Long%2DVideo%20QA%20Data"):
            self.assertTrue(valid_reading_url(path))
            self.assertFalse(valid_reading_url(path.replace("https://", "https://example.org@")))
        self.assertFalse(valid_reading_url("https://xzhang9308.github.io/publications/"))
        self.assertFalse(valid_reading_url("https://mail-research.com/publications/"))
        self.assertFalse(valid_reading_url("https://strathprints.strath.ac.uk/"))
        self.assertFalse(valid_reading_url("https://aclanthology.org/volumes/2025.findings-acl/"))
        self.assertFalse(valid_reading_url("https://sites.google.com/nitech.jp/tamaki-lab/"))

    def test_publisher_and_institution_links_point_to_specific_articles(self):
        for url in (
            "https://alphaminers.ai/wp-content/uploads/2025/05/Extremely-fast-graph-integration-for-semi-supervised-learning-via-Gaussian-Pattern-Recognition.pdf",
            "https://cetinkayakoc.net/docs/j106.pdf#page=4",
            "https://durham-repository.worktribe.com/output/5079568/uncertainty-aware-calibrated-3d-human-motion-forecasting-with-latent-conformal-prediction",
            "https://ieeexplore.ieee.org/abstract/document/11501792",
            "https://ink.library.smu.edu.sg/sis_research/10236/",
            "https://www.sciencedirect.com/science/article/abs/pii/S0031320326017760",
            "https://www.sciencedirect.com/science/article/abs/pii/S0165168425004517",
            "https://openresearch.surrey.ac.uk/esploro/outputs/journalArticle/Source-Free-Low-Light/991165767502346",
            "https://orca.cardiff.ac.uk/id/eprint/186087/",
            "https://researchconnect.suny.edu/en/publications/mogenvd-a-motion-centered-quality-assessment-benchmark-for-text-t/",
            "https://researchconnect.stonybrook.edu/en/publications/a-novel-6dof-pose-estimation-method-using-transformer-fusion/",
            "https://www.cs.uic.edu/~tangw/files/2025_PR_ZhimingZou.pdf",
            "https://pure.seoultech.ac.kr/en/publications/proactive-communication-computing-and-caching-p3c-a-novel-method-/",
            "https://www.scilit.com/publications/7d91bb84c5b6a32dc7574ec2fde3ece9",
        ):
            with self.subTest(url=url):
                self.assertTrue(valid_reading_url(url))
                self.assertFalse(valid_reading_url(url + "?redirect=https://example.org"))
                self.assertFalse(valid_reading_url(url.replace("https://", "http://")))
        for url in (
            "https://alphaminers.ai/journal-publications/",
            "https://arxiv.org/abs/2407.17347",
            "https://arxiv.org/pdf/2407.17347v1",
            "https://cetinkayakoc.net/docs/j106.pdf#page=0",
            "https://cetinkayakoc.net/docs/j106.pdf?redirect=https://example.org#page=4",
            "https://durham-repository.worktribe.com/output/",
            "https://ieeexplore.ieee.org/search/",
            "https://ink.library.smu.edu.sg/sis_research/",
            "https://www.sciencedirect.com/science/article/pii/S0141938225002604",
            "https://openresearch.surrey.ac.uk/esploro/outputs/dataset/Example/991165767502346",
            "https://orca.cardiff.ac.uk/id/eprint/186087/1/FaceEditor_PR2026.pdf",
            "https://researchconnect.suny.edu/en/persons/example/",
            "https://researchconnect.stonybrook.edu/en/persons/example/",
            "https://www.cs.uic.edu/~tangw/files/../2025_PR_ZhimingZou.pdf",
            "https://pure.seoultech.ac.kr/en/persons/example/",
            "https://www.scilit.com/publications/example/",
            "https://www.scilit.com/scholars/019f26b69857723ba2c36cb46cf68a18",
        ):
            self.assertFalse(valid_reading_url(url))

    def test_sciencedirect_link_requires_consistent_publication_metadata(self):
        pii = "S0031320326017760"
        record = {"DOI": "10.1016/j.patcog.2026.114812", "title": ["Journal paper"],
                  "resource": {"primary": {"URL": f"https://linkinghub.elsevier.com/retrieve/pii/{pii}"}},
                  "alternative-id": [pii]}
        paper = crossref_paper(record, "pr", 2027)
        url = f"https://www.sciencedirect.com/science/article/abs/pii/{pii}"
        self.assertEqual(apply_external_abstracts("pr", 2027, [paper], self.root), 1)
        self.assertEqual(paper["external_abstract"], {"source": "ScienceDirect", "url": url})
        for fields in (
            {"doi": "10.1016/j.sigpro.2025.109999"},
            {"publisher_abstract_url": "https://www.sciencedirect.com/science/article/abs/pii/S0165168425004517"},
            {"publisher_abstract_url": "https://ir.pku.edu.cn/handle/1/2"},
        ):
            stale = {**paper, **fields}
            self.assertEqual(apply_external_abstracts("pr", 2027, [stale], self.root), 1)
            self.assertNotIn("external_abstract", stale)
        for changed in ({"alternative-id": ["S0031320324008069"]}, {"title": ["Corrigendum to Journal paper"]},
                        {"DOI": "10.1016/j.patrec.2026.114812"}, {"update-to": [{"type": "correction"}]}):
            self.assertNotIn("publisher_abstract_url", crossref_paper({**record, **changed}, "pr", 2027))

        source_url = "https://api.crossref.org/journals/0031-3203/works?rows=1000"
        content = json.dumps({"message": {"items": [record]}}).encode()
        sources = [{"url": source_url, "sha256": hashlib.sha256(content).hexdigest()}]
        (self.root / hashlib.sha256(source_url.encode()).hexdigest()).write_bytes(content)
        del paper["publisher_abstract_url"]
        self.assertEqual(recover_cached_pr_abstract_urls(self.root, [{**paper, "title": "Another paper"}], sources), 0)
        self.assertEqual(recover_cached_pr_abstract_urls(self.root, [paper], sources), 1)
        self.assertEqual(paper["publisher_abstract_url"], url)
        paper["abstract"] = "An abstract is now cached."
        self.assertEqual(apply_external_abstracts("pr", 2027, [paper], self.root), 1)
        self.assertNotIn("external_abstract", paper)

    def test_publication_notices_have_separate_statuses_and_no_abstract_links(self):
        publisher = "https://www.sciencedirect.com/science/article/abs/pii/S0031320326017760"
        titles = ["Corrigendum to A Paper", "Removal notice to A Paper", "REMOVED: A Paper", "An Erratum Detection Method"]
        papers = [{**self.paper, "id": str(i), "title": title, "doi": f"10.1016/j.patcog.2026.{i}",
                   "publisher_abstract_url": publisher}
                  for i, title in enumerate(titles)]
        self.assertEqual(apply_publication_notices("pr", papers), 3)
        self.assertEqual(apply_publication_notices("pr", papers), 0)
        self.assertEqual([p["status"] for p in papers],
                         ["Correction Notice", "Removal Notice", "Publication Removed", "Published"])
        self.assertEqual(apply_external_abstracts("pr", 2025, papers, self.root), 1)
        self.assertEqual([p["id"] for p in papers if "external_abstract" in p], ["3"])

    def test_tcsvt_corrections_keep_their_records_and_use_a_notice_status(self):
        correction = {**self.paper, "title": 'Corrections to "A Paper"'}
        research = {**self.paper, "title": "Learning Corrections to Noisy Labels"}
        self.assertEqual(apply_publication_notices("tcsvt", [correction, research]), 1)
        self.assertEqual(correction, {**self.paper, "title": 'Corrections to "A Paper"', "status": "Correction Notice"})
        self.assertEqual(research["status"], "Published")

    def test_tpami_editorials_are_distinguished_from_research_articles(self):
        editorial = {**self.paper, "title": "Editorial: Introduction to the Special Section on 3-D Vision"}
        research = {**self.paper, "title": "An Editorial Style Detection Method"}
        self.assertEqual(apply_publication_notices("tpami", [editorial, research]), 1)
        self.assertEqual(editorial["status"], "Editorial")
        self.assertEqual(research["status"], "Published")

    def test_verified_journal_notices_require_matching_year_id_title_and_doi(self):
        note = {**self.entry, "venue": "ijcv", "title": self.paper["title"], "publication_type": "Guest Editorial"}
        (self.root / "ijcv-publisher-notices.jsonl").write_text(json.dumps(note) + "\n")
        for change in ({"id": "other"}, {"title": "Different title"}, {"doi": "10.1234/other"}):
            paper = {**self.paper, **change}
            self.assertEqual(apply_publication_notices("ijcv", [paper], year=2025, directory=self.root), 0)
        self.assertEqual(apply_publication_notices("ijcv", [self.paper], year=2026, directory=self.root), 0)
        self.assertEqual(apply_publication_notices("ijcv", [self.paper], year=2025, directory=self.root), 1)
        self.assertEqual(self.paper["status"], "Guest Editorial")
        counts = build_library.decision_counts([self.paper])
        self.assertEqual((counts["acceptedPaperCount"], counts["pendingDecisionCount"]), (0, 0))

    def test_verified_retraction_keeps_the_article_separate_from_submission_decisions(self):
        paper = {**self.paper, "title": "RETRACTED: Example", "abstract": "Original abstract"}
        entry = {**self.entry, "venue": "aaai", "year": 2025, "title": paper["title"],
                 "publication_type": "Retracted article"}
        (self.root / "aaai-publisher-notices.jsonl").write_text(json.dumps(entry) + "\n")
        self.assertEqual(apply_publication_notices("aaai", [paper], year=2025, directory=self.root), 1)
        self.assertEqual(paper["status"], "Retracted")
        self.assertEqual(paper["abstract"], "Original abstract")
        counts = build_library.decision_counts([paper])
        self.assertEqual((counts["acceptedPaperCount"], counts["pendingDecisionCount"]), (0, 0))
