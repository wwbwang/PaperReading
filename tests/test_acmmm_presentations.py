import unittest

from scripts.sync_acmmm_2026_presentations import PROGRAMME, match_presentations


class AcmPresentationTests(unittest.TestCase):
    def test_programme_assigns_both_labels_to_the_same_publication(self):
        abstract = "This scenario uses a reproducible abstract to confirm the identity of the conference record. " * 4
        local = {"id": "doi-based-id", "title": "Final title", "authors": ["Jane Li", "John Xu"], "abstract": abstract}
        submission = {"paper_id": "mfp1000", "title": "Original title", "track": "Main Track",
                      "abstract": abstract, "authors": local["authors"]}
        poster = {"id": 123, "kind": "session", "type": "poster", "start_time": "09:00", "end_time": "09:30",
                  "papers": [dict(submission, poster_id="Poster-Wm-A1")]}
        oral = dict(poster, id=124, type="oral", papers=[dict(submission, title=local["title"],
                                                            oral_id="Oral-WmII-1")])
        evidence, modes = match_presentations([local], {"entries": [poster, oral]})
        self.assertEqual(evidence["Poster"], {local["id"]: f"{PROGRAMME}#entry-session-123"})
        self.assertEqual(evidence["Oral"], {local["id"]: f"{PROGRAMME}#entry-session-124"})
        self.assertEqual(modes, {"title and roster": 1, "corroborated abstract": 1})
        duplicate = dict(local, id="duplicate")
        with self.assertRaisesRegex(ValueError, "Unverified ACM MM presentation"):
            match_presentations([local, duplicate], {"entries": [poster, oral]})
