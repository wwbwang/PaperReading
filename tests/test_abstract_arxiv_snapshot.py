import json
from pathlib import Path
import tempfile
import unittest
from zipfile import ZipFile

from scripts.abstract_arxiv_snapshot import discard_other_publications, include_recent_records, records, save_independent, scan
from scripts.abstract_preprints import apply_author_preprints, collect_preprints, public_roster

TEXT = ' '.join(f'word{i}' for i in range(30))


def paper(**changes):
    return {
        'id': 'p',
        'venue': 'accv',
        'year': 2026,
        'doi': '',
        'title': 'A Paper About Visual Tracking',
        'authors': ['Jane Lee', 'Jim Chao'],
        'abstract': '',
        **changes,
    }


def submission(**changes):
    return {
        'id': '2601.00001',
        'title': 'A Paper About Visual Tracking',
        'doi': None,
        'journal-ref': None,
        'comments': None,
        'abstract': TEXT,
        'versions': [{'version': 'v2'}],
        'authors_parsed': [['Chao', 'Jim', ''], ['Lee', 'Jane', '']],
        **changes,
    }


class ArxivSnapshotTests(unittest.TestCase):
    def test_parenthesized_acronym_and_year_first_journal_reference(self):
        for metadata in [
            {'comments': 'Accepted at the 18th Asian Conference on Computer Vision (ACCV) 2026'},
            {'journal-ref': '2026 Asian Conference on Computer Vision (ACCV)'},
        ]:
            with self.subTest(metadata=metadata):
                strong, weak, _ = self.run_scan([paper()], [submission(**metadata)])
                self.assertIn('p', strong['accv', 2026])
                self.assertFalse(weak)
        for declaration in ['Accepted at a workshop at (ACCV) 2026.',
                            'Accepted at (ACCV) 2024. Code updated in 2026.',
                            'Accepted at 2024 Asian Conference on Computer Vision. Code updated in 2026.']:
            strong, weak, _ = self.run_scan([paper()], [submission(comments=declaration)])
            self.assertFalse(strong or weak)

    def test_updates_fill_archive_gaps_and_never_roll_back_a_newer_record(self):
        old = submission(versions=[{'version': 'v9'}])
        newer = submission(versions=[{'version': 'v10'}])
        added = submission(id='2611.00002')
        self.assertEqual(list(include_recent_records([old], [added, newer, old])), [newer, added])
        self.assertEqual(list(include_recent_records([newer], [old])), [newer])

    def test_tpami_abbreviations_are_not_different_publications(self):
        edition = ('tpami', 2026)
        targets = {edition: [paper(venue='tpami')]}
        for name in ('IEEE TPAMI', 'TPAMI', 'T-PAMI'):
            with self.subTest(name=name):
                _, versions, _ = scan(targets, [submission(comments=f'Accepted by {name}')])
                self.assertIn('p', versions[edition])
        _, versions, _ = scan(targets, [submission(comments='Accepted by IEEE Transactions on Image Processing')])
        self.assertFalse(versions)

    def test_accent_variant_with_exact_title_and_corresponding_coauthor(self):
        local = paper(authors=['Jane Duran', 'Jim Chao'])
        record = submission(authors_parsed=[['Durán', 'Jane', ''], ['Chao', 'Jim', '']])
        _, hits, _ = self.run_scan([local], [record])
        self.assertIn('p', hits['accv', 2026])
        for authors in (['J. Duran', 'Jim Chao'], ['Jane Duran'], ['Jane Duran', 'Other Chao']):
            with self.subTest(authors=authors):
                strong, weak, _ = self.run_scan([paper(authors=authors)], [record])
                self.assertFalse(strong or weak)

    def test_official_title_alias_matches_without_replacing_the_display_title(self):
        local = paper(title='Visual Tracking', title_aliases=['A Paper About Visual Tracking'])
        record = submission(comments='Accepted at ACCV 2026.')
        strong, weak, _ = self.run_scan([local], [record])
        self.assertEqual(strong['accv', 2026]['p']['title'], local['title'])
        self.assertFalse(weak)

        strong, weak, _ = self.run_scan([dict(local, authors=['Jim Chao'])], [record])
        self.assertFalse(strong or weak)

    def run_scan(self, papers, versions, **kwargs):
        return scan({('accv', 2026): papers}, versions, **kwargs)

    def test_conference_and_year_without_a_space(self):
        for name in ('ACCV2026', 'ACCV26'):
            linked, weak, _ = self.run_scan([paper()], [submission(comments=f'Accepted at {name}')])
            self.assertIn('p', linked['accv', 2026])
            self.assertFalse(weak)
        for label in ('ACCV2025', 'CVPR2026'):
            linked, weak, _ = self.run_scan([paper()], [submission(comments=f'Accepted at {label}')])
            self.assertFalse(linked or weak)

    def test_no_venue_declaration_is_separate_even_if_authors_reordered(self):
        linked, others, _ = self.run_scan([paper()], [submission()])
        self.assertFalse(linked)
        self.assertEqual(others['accv', 2026]['p']['preprint_url'], 'https://arxiv.org/abs/2601.00001v2')
        self.assertNotIn('abstract', others['accv', 2026]['p'])
        self.assertTrue(others['accv', 2026]['p']['author_roster_hash'])

    def test_submitted_version_with_named_event_is_not_an_acceptance(self):
        linked, others, _ = self.run_scan([paper()], [submission(comments='Submitted to ACCV 2026.')])
        self.assertFalse(linked)
        self.assertIn('p', others['accv', 2026])
        linked, others, _ = self.run_scan([paper()], [submission(comments='Accepted at ACCV 2026.')])
        self.assertIn('p', linked['accv', 2026])
        self.assertFalse(others)

    def test_tmm_abbreviation_identifies_an_independent_author_version(self):
        edition = ('tmm', 2026)
        target = paper(venue='tmm', doi='10.1109/tmm.2026.1234567')
        version = submission(comments='Submitted to TMM')
        published, independent, _ = scan({edition: [target]}, [version])
        self.assertFalse(published)
        self.assertIn('p', independent[edition])
        published, independent, _ = scan({edition: [target]}, [submission(comments='Submitted to TPAMI')])
        self.assertFalse(published or independent)

    def test_explicit_conflicts_or_incomplete_authors_are_not_available(self):
        candidates = [
            submission(comments='Accepted at ICCV 2025'),
            submission(comments="Accepted at ACCV ’25"),
            submission(comments='Published in some other conference'),
            submission(**{'journal-ref': 'An unrelated journal'}),
            submission(doi='10.1111/another.version'),
            submission(authors_parsed=[['Lee', 'Jane', ''], ['et', 'al', '']]),
            submission(authors_parsed=[['Lee', 'Jane', '']]),
            submission(comments='This manuscript has been withdrawn.'),
        ]
        for row in candidates:
            with self.subTest(row=row):
                strong, weak, _ = self.run_scan([paper()], [row])
                self.assertFalse(strong)
                self.assertFalse(weak)
        for authors in ([], [], ['Anonymous'], ['Jane Lee', '…']):
            self.assertFalse(public_roster(authors))

    def test_ambiguous_preprint_or_locally_ambiguous_identity_is_left_unmatched(self):
        for papers, rows in (
            ([paper()], [submission(), submission(id='2601.00002', doi='10.1111/other')]),
            ([paper(), paper(id='different')], [submission()]),
        ):
            linked, weak, _ = self.run_scan(papers, rows)
            self.assertFalse(linked)
            self.assertFalse(weak)

    def test_doi_from_arxiv_or_deposit_match_can_verify_a_revised_title(self):
        official = paper(doi='10.1111/visual')
        revised = submission(title='A materially revised title')
        for row, extra in (
            (dict(revised, doi='10.1111/visual'), {}),
            (dict(revised, doi='10.48550/arXiv.2601.00001'), {'links': {'10.1111/visual': '2601.00001'}}),
        ):
            strong, weak, _ = self.run_scan([official], [row], **extra)
            self.assertIn('p', strong['accv', 2026])
            self.assertFalse(weak)
        strong, weak, _ = self.run_scan(
            [official], [dict(revised, doi='10.1111/conflict')], links={'10.1111/visual': '2601.00001'}
        )
        self.assertFalse(strong or weak)

    def test_middle_name_omission_requires_direct_publisher_doi_and_all_full_first_names(self):
        p = paper(doi='10.1111/visual', authors=['Jane Marie Lee', 'Jim Chao'])
        row = submission(
            title='An updated title', doi=p['doi'], authors_parsed=[['Lee', 'Jane M.', ''], ['Chao', 'Jim', '']]
        )
        linked, weak, _ = self.run_scan([p], [row])
        self.assertIn('p', linked['accv', 2026])
        for changes in (
            {'doi': None},
            {'authors_parsed': [['Lee', 'J. M.', ''], ['Chao', 'Jim', '']]},
            {'authors_parsed': [['Lee', 'Jane Alice', ''], ['Chao', 'Jim', '']]},
        ):
            linked, weak, _ = self.run_scan([p], [dict(row, **changes)])
            self.assertFalse(linked or weak)

    def test_complete_with_primary_abstract_and_revised_authors_clear_old_independent_fields(self):
        p = paper()
        _, weak, _ = self.run_scan([p], [submission()])
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            target = {('accv', 2026): [p]}
            save_independent(directory, target, weak)
            self.assertEqual(apply_author_preprints('accv', 2026, [p], directory), 1)
            self.assertEqual(apply_author_preprints('accv', 2026, [p], directory), 0)
            self.assertEqual(p['abstract'], '')
            self.assertEqual(p['authors'], ['Jane Lee', 'Jim Chao'])
            for change in ({'abstract': 'Official abstract'}, {'authors': ['Jane Lee']}, {'title': 'Revised title'}):
                copy = dict(p, **change)
                self.assertEqual(apply_author_preprints('accv', 2026, [copy], directory), 1)
                self.assertNotIn('preprint_abstract', copy)
            save_independent(directory, target, {})
            self.assertEqual(apply_author_preprints('accv', 2026, [p], directory), 1)
            self.assertNotIn('preprint_url', p)

    def test_snapshot_refresh_preserves_independently_verified_versions(self):
        edition = ('accv', 2026)
        p = paper()
        _, scanned, _ = self.run_scan([p], [submission()])
        verified = dict(scanned[edition]['p'], preprint_url='https://arxiv.org/abs/2601.00002v1',
                        preprint_source='作者预印本摘要（按出版 DOI 及公开方法核对）')
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            path = directory / 'accv-2026.jsonl'
            path.write_text(json.dumps(verified) + '\n')
            for matches in ({}, scanned):
                with self.subTest(matches=bool(matches)):
                    save_independent(directory, {edition: [p]}, matches)
                    self.assertEqual(json.loads(path.read_text()), verified)
                    apply_author_preprints(*edition, [p], directory)
                    self.assertEqual(p['preprint_url'], verified['preprint_url'])

    def test_verified_author_manuscripts_keep_formal_author_list(self):
        p = paper()
        entry = {'id': p['id'], 'title': p['title'],
                 'preprint_abstract': 'Earlier submission abstract', 'preprint_source': '作者稿'}
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            path = directory / 'accv-2026.jsonl'
            for url in ('https://openreview.net/forum?id=Abcdef1234', 'https://zenodo.org/records/20679827'):
                with self.subTest(url=url):
                    path.write_text(json.dumps(dict(entry, preprint_url=url)) + '\n')
                    self.assertEqual(apply_author_preprints('accv', 2026, [p], directory), 1)
                    self.assertEqual(p['authors'], ['Jane Lee', 'Jim Chao'])
                    self.assertEqual(p['preprint_url'], url)
                    path.write_text(json.dumps(dict(entry, preprint_url=url + '#other')) + '\n')
                    self.assertEqual(apply_author_preprints('accv', 2026, [p], directory), 1)
                    self.assertNotIn('preprint_url', p)

    def test_cornell_zip_and_legacy_collector_share_one_matcher(self):
        with tempfile.TemporaryDirectory() as temp:
            archive = Path(temp) / 'sample.zip'
            row = submission(comments='Accepted at ACCV 2026.')
            with ZipFile(archive, 'w') as zipfile:
                zipfile.writestr('arxiv-metadata-oai-snapshot.json', json.dumps(row) + '\n')
            self.assertEqual(list(records(archive)), [row])
            results = []
            collect_preprints({('accv', 2026): [paper()]}, archive, lambda *args: results.append(args), None, None)
            self.assertEqual(results[0][-1], 'https://arxiv.org/abs/2601.00001v2')

    def test_duplicate_in_other_published_catalog_suppresses_unbound_preprint(self):
        p = paper()
        targets = {('accv', 2026): [p]}
        _, weak, _ = self.run_scan([p], [submission()])
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            path = root / 'other' / '2025'
            path.mkdir(parents=True)
            (root / 'catalog.json').write_text(
                json.dumps({'datasets': [{'venue': 'other', 'year': 2025, 'author_count': 1}]})
            )
            publication = path / 'papers.jsonl'
            publication.write_text(json.dumps(dict(p, id='different', status='Reject')))
            discard_other_publications(weak, targets, root)
            self.assertIn('p', weak['accv', 2026])
            publication.write_text(json.dumps(dict(p, id='different', status='Accepted', abstract='Full abstract')))
            discard_other_publications(weak, targets, root)
            self.assertNotIn('p', weak['accv', 2026])
