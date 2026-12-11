import json
from pathlib import Path
import tempfile
import unittest

from scripts.collect_ieee_details import metadata_fields
from scripts.collect_program_topics import icassp_2025_metadata, topics
from scripts.publication_details import valid_orcid, verified_program_topics, verified_publisher_details


class PublicationDetailsTests(unittest.TestCase):
    def test_ieee_fields_keep_only_the_confirmed_roster_and_open_link(self):
        paper = {"authors": ["Jialei Chen", "Wenbo Chu"]}
        source = {
            "authors": [
                {"name": "Jialei Chen", "orcid": "0009-0005-0654-4281", "affiliation": ["Nagoya University"]},
                {"name": "Wenbo Chu", "orcid": "0009-0005-0654-4282"},
            ],
            "isOpenAccess": True,
            "pdfUrl": "/stamp/stamp.jsp?tp=&arnumber=1234",
            "metrics": {"citationCountPaper": 0, "citationCountPatent": 30},
        }
        self.assertTrue(valid_orcid("0000-0002-1694-233X"))
        self.assertFalse(valid_orcid("0009-0005-0654-4282"))
        self.assertEqual(metadata_fields(paper, source, "1234"), {
            "authors": [{"name": "Jialei Chen", "affiliations": ["Nagoya University"], "orcid": "0009-0005-0654-4281"}],
            "citation_count": 0,
            "open_fulltext_url": "https://ieeexplore.ieee.org/stamp/stamp.jsp?arnumber=1234",
        })
        self.assertNotIn("authors", metadata_fields({"authors": list(reversed(paper["authors"]))}, source, "1234"))
        self.assertNotIn("open_fulltext_url", metadata_fields(paper, {**source, "isOpenAccess": False}, "1234"))
        self.assertNotIn("open_fulltext_url", metadata_fields(paper, source, "5678"))

    def test_build_requires_same_doi_and_title(self):
        with tempfile.TemporaryDirectory() as root:
            d = Path(root)
            (d / "publication-details").mkdir()
            source = {"id": "one", "title": "Verified title", "doi": "10.1109/tmm.2026.1",
                      "source_url": "https://ieeexplore.ieee.org/abstract/document/1234",
                      "source_sha256": "f" * 64, "observed_at": "2026-12-11", "citation_count": 3}
            (d / "publication-details/tmm-2026.jsonl").write_text(json.dumps(source))
            paper = dict(id="one", title="New title", title_aliases=["Verified title"])
            records = verified_publisher_details("tmm", 2026, [paper], {"one": "https://doi.org/10.1109/tmm.2026.1"}, directory=d)
            self.assertEqual(records["one"], {k: source[k] for k in ("source_url", "observed_at", "citation_count")})
            self.assertEqual(verified_publisher_details("tmm", 2026, [paper], {}, directory=d), {})
            self.assertEqual(verified_publisher_details("tmm", 2026, [dict(paper, doi=source["doi"], title_aliases=[])],
                                                        {}, directory=d), {})

    def test_program_topics_do_not_become_keywords_and_conflicting_ids_are_ignored(self):
        paper = {"id": "Abc123defg", "title": "A Vision Paper", "keywords": "Restoration"}
        alternate = {"id": "Zyx123wvuq", "title": "A Vision Paper", "paper_url": "https://neurips.cc/virtual/2026/poster/123"}
        event = {"eventtype": "Poster", "id": 123, "visible": True, "virtualsite_url": "/virtual/2026/poster/123",
                 "name": paper["title"], "paper_url": f"https://openreview.net/forum?id={paper['id']}",
                 "topic": "Applications->Imaging"}
        result = topics("neurips", 2026, [paper], [event])
        self.assertEqual(topics("neurips", 2026, [paper, alternate], [event]), {})
        self.assertEqual(topics("neurips", 2026, [paper], [{**event, "name": "Different Paper"}]), {})
        with tempfile.TemporaryDirectory() as root:
            d = Path(root)
            folder = d / "neurips/2026"
            folder.mkdir(parents=True)
            (folder / "program-topics.jsonl").write_text(json.dumps(result[paper["id"]]))
            self.assertEqual(verified_program_topics("neurips", 2026, [paper], directory=d), {
                paper["id"]: {"program_topics": ["Applications › Imaging"], "program_topics_source": "https://neurips.cc/virtual/2026/poster/123"},
            })
        self.assertEqual(paper["keywords"], "Restoration")

    def test_icassp_topics_use_only_published_matched_sessions(self):
        papers = [dict(id="oral", title="An Oral Paper"), dict(id="poster", title="A Poster Paper")]
        oral = dict(name="Video analysis", status="PUBLISHED", type="SESSION", types=[{"name": "Lecture"}],
                    presentations=[{"id": 12, "name": "An Oral Paper", "links": [],
                                    "abstract": "The study uses motion features.\nIndex Terms—Image motion, Features"}])
        poster = dict(name="Speech enhancement", status="PUBLISHED", type="POSTER SESSION", types=[],
                      presentations=[{"id": 13, "name": "A Poster Paper", "links": []}])
        draft = dict(oral, name="Unpublished title", status="DRAFT")
        page = dict(success=True, itemsRetrieved=3, totalItemsAvailable=3,
                    processedData={"timeblocksByDay": [{"sessions": [oral, poster, draft]}]})
        records, keywords = icassp_2025_metadata(papers, page)
        self.assertEqual({key: row["program_topics"] for key, row in records.items()},
                         {"oral": ["Video analysis"], "poster": ["Speech enhancement"]})
        self.assertEqual({key: row["keywords"] for key, row in keywords.items()}, {"oral": ["Image motion", "Features"]})
        with self.assertRaisesRegex(ValueError, "Incomplete"):
            icassp_2025_metadata(papers, dict(page, totalItemsAvailable=4))
