import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from scripts.abstract_pr import abstract_from_pdf, datacite, main, semantic_page, slug, ssrn_archive_page


class JournalAbstractSourceTests(unittest.TestCase):
    def setUp(self):
        self.paper = dict(title="A validated title", authors=["Jane Smith"], doi="10.1000/x")
        self.body = "We confirmed the authors' findings using multiple experiments. " * 9

    def test_datacite_rejects_citations_and_research_data(self):
        record = {
            "id": "10.1000/deposit",
            "attributes": {
                "types": {"resourceTypeGeneral": "JournalArticle"},
                "titles": [{"title": self.paper["title"]}],
                "relatedIdentifiers": [
                    {
                        "relatedIdentifierType": "DOI",
                        "relationType": "IsVersionOf",
                        "relatedIdentifier": self.paper["doi"],
                    }
                ],
                "descriptions": [{"descriptionType": "Abstract", "description": self.body}],
            },
        }
        results = []
        for kind, relation in (
            ("Dataset", "IsVersionOf"),
            ("JournalArticle", "IsCitedBy"),
            ("JournalArticle", "IsVersionOf"),
        ):
            record["attributes"]["types"]["resourceTypeGeneral"] = kind
            record["attributes"]["relatedIdentifiers"][0]["relationType"] = relation
            datacite(
                {self.paper["doi"]: self.paper},
                lambda _: json.dumps({"data": [record]}),
                lambda *args: results.append(args),
            )
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0][1], self.body.strip())

    def test_pdf_requires_complete_section_and_excludes_contact_footer(self):
        data = (
            "Graphical Abstract\n\fHighlights\n\f"
            + self.paper["title"] + "\nAbstract\n" + self.body + "\n∗Corresponding author.\n"
            "Email: study@example.org\n\fFull continuation.\nKeywords: Learning."
        )

        def extract(text):
            def read_pages(args, **_):
                pages = int(args[args.index("-l") + 1])
                return SimpleNamespace(returncode=0, stdout="\f".join(text.split("\f")[:pages]).encode())

            with patch("subprocess.run", side_effect=read_pages):
                return abstract_from_pdf(b"%PDF-1.7", self.paper)

        self.assertEqual(extract(data), self.body.strip() + " Full continuation.")
        self.assertFalse(extract(data.replace("Keywords:", "Hidden:")))
        self.assertFalse(extract(data.replace(self.paper["title"], "Different paper")))

    def test_missing_pdf_tool_keeps_other_requested_sources(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            args = ["abstract_pr.py", "--editions", "pr/2026", "--sources", "pdf", "datacite",
                    "--cache", str(root / "cache"), "--output", str(root / "output")]
            with (
                patch("sys.argv", args),
                patch("scripts.abstract_pr.shutil.which", return_value=None),
                patch("scripts.abstract_pr.read_entries", return_value=[]),
                patch("scripts.abstract_pr.metadata") as metadata,
                patch("scripts.abstract_pr.public_pdfs") as pdfs,
                patch("scripts.abstract_pr.datacite") as deposits,
                patch("sys.stderr"),
            ):
                main()
            deposits.assert_called_once()
            metadata.assert_not_called()
            pdfs.assert_not_called()

    def test_semantic_scholar_matches_publication_and_title(self):
        work = {
            "title": self.paper["title"],
            "abstract": self.body,
            "externalIds": {"DOI": "10.1000/x"},
            "paperId": "abc",
        }
        matches = []
        semantic_page(
            {self.paper["doi"]: self.paper},
            {"data": [dict(work, title="Other"), work]},
            lambda *args: matches.append(args),
        )
        self.assertEqual(len(matches), 1)

    def test_portal_slug_matches_public_url(self):
        title = "Multimodal emotion recognition via large model guided dialogue state tracking with dynamic graph refinement"
        self.assertEqual(slug(title), "multimodal-emotion-recognition-via-large-model-guided-dialogue-st")
        title = "HAViG: Hierarchical adaptive visual grounding framework for video question answering"
        self.assertEqual(slug(title), "havig-hierarchical-adaptive-visual-grounding-framework-for-video-")

    def test_ssrn_revised_title_checks_full_ordered_author_roster(self):
        paper = {
            **self.paper,
            "title": "Prompt learning for universal image restoration",
            "authors": ["Ji Li", "An Wang"],
        }
        work = {
            "mainTitle": "Prompt learning for all-in-one image restoration",
            "pids": [{"scheme": "doi", "value": "10.2139/ssrn.7"}],
            "authors": [{"fullName": "Ji Li 0001"}, {"fullName": "An Wang"}],
            "descriptions": [self.body],
        }
        found = []
        for fields in (work, {**work, "authors": work["authors"][:1]}):
            ssrn_archive_page(
                {paper["doi"]: paper},
                {"10.2139/ssrn.7": {paper["doi"]}},
                {"results": [fields]},
                lambda *v: found.append(v),
            )
        self.assertEqual(len(found), 1)
