from contextlib import nullcontext
import hashlib
from http.client import IncompleteRead
from io import BytesIO
import json
from pathlib import Path
import socket
import tempfile
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError, URLError

from scripts.abstract_backfill import abstract_text, acquire, apply_abstracts, load_targets, openalex_abstract, title_key
from scripts.abstract_programs import ICIP_2026_PROGRAM, collect_icip_2026_abstracts, icip_2026_program_entries
from scripts.sync_icip_workshops import demo_evidence, new_program_papers, paper_presentation_evidence


class AbstractBackfillTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)

    def sample(self, edition='cvpr-2025', **changes):
        entry = dict(id='a', title='Example', abstract='The public abstract.',
                     abstract_source='CVF 官方论文集', abstract_url='https://openaccess.thecvf.com/paper')
        entry.update(changes)
        (self.directory / (edition + '.jsonl')).write_text(json.dumps(entry) + '\n')
        return entry

    def test_icip_workshop_matches_complete_roster_and_imports_only_new_research(self):
        text = 'The authors evaluate a method for recovering structure from a series of observations. ' * 3
        page = f'''<details class="session violet"><summary><span class="main"><strong>
          Satellite Workshop 🛰️ Computational Imaging</strong></span></summary>
          <li id="paper-10"><div class="line"><b>Workshop paper<a href="#paper-90">🎪 #90</a></b></div>
          <div class="authors">Alice Example (University, City), Bo Example (Institute)</div>
          <details class="abstract"><summary>Abstract</summary><p>{text}</p></details></li>
          <li id="paper-11"><div class="line"><b>Panel Discussion</b></div>
          <div class="authors">Alice Example (University)</div>
          <details class="abstract"><summary>Abstract</summary><p>{text}</p></details></li></details>'''
        row = {'id': 'old', 'title': 'Workshop paper', 'status': 'Satellite Workshop (program only)',
               'authors': ['Bo Example', 'Alice Example']}
        matched = Mock()
        collect_icip_2026_abstracts([row], page, matched, title_key)
        matched.assert_called_once_with(row, text.strip(), 'ICIP 官方日程', ICIP_2026_PROGRAM + '#paper-10')
        matched.reset_mock()
        collect_icip_2026_abstracts([dict(row, authors=['Alice Example'])], page, matched, title_key)
        matched.assert_not_called()
        renamed = dict(row, title='Earlier workshop title', title_aliases=['Workshop paper', 'Workshop paper!'])
        collect_icip_2026_abstracts([renamed], page, matched, title_key)
        matched.assert_called_once_with(renamed, text.strip(), 'ICIP 官方日程', ICIP_2026_PROGRAM + '#paper-10')
        matched.reset_mock()
        collect_icip_2026_abstracts([dict(renamed, title_aliases=[])], page, matched, title_key)
        matched.assert_not_called()
        entries = list(icip_2026_program_entries(page))
        self.assertEqual(list(new_program_papers(entries, [row])), [])
        paper, = new_program_papers(entries, [])
        self.assertEqual((paper['id'], paper['title'], paper['program_type']),
                         ('icip-2026-workshop-10', 'Workshop paper', 'Computational Imaging'))
        self.assertEqual(paper['status'], 'Satellite Workshop (program only)')
        self.assertNotIn('doi', paper)

    def test_icip_demo_uses_the_linked_paper_and_challenges_require_abstracts(self):
        text = 'The authors evaluate a method for recovering structure from a series of observations. ' * 3
        page = f'''<details class="session"><summary><span class="main"><strong>Show &amp; Tell Demos 1</strong>
          </span></summary><li id="paper-30"><div class="line"><b>Different demonstration title
          <a href="#paper-10">🎤 #10</a></b></div></li></details>
          <li id="paper-10"><div class="line"><b>Paper title</b><a class="xplore-link"
          href="https://ieeexplore.ieee.org/document/1234">Published paper</a></div></li>
          <details class="session"><summary><span class="main"><strong>Grand Challenge ⚔️ Imaging</strong>
          </span></summary><li id="paper-21"><div class="line"><b>Technical report</b></div>
          <div class="authors">Alice Example (University, City)</div>
          <details class="abstract"><summary>Abstract</summary><p>{text}</p></details></li>
          <li id="paper-22"><div class="line"><b>Short report</b></div>
          <div class="authors">Alice Example (University, City)</div></li></details>'''
        entries = list(icip_2026_program_entries(page))
        target = {'id': 'published', 'title': 'Paper title', 'doi': '10.1109/icip61757.2026.1234'}
        self.assertEqual(demo_evidence(entries, [target]), {'published': ICIP_2026_PROGRAM + '#paper-30'})
        self.assertEqual(demo_evidence(entries, [dict(target, doi='10.1109/other.1234')]), {})
        report, = new_program_papers(entries, [target], 'challenge')
        self.assertEqual((report['id'], report['status'], report['program_type']),
                         ('icip-2026-challenge-21', 'Grand Challenge (program only)', 'Imaging'))

    def test_icip_presentation_links_keep_verified_overlap_and_workshop_provenance(self):
        page = '''<li id="paper-21"><div class="line"><b>Typo in programme</b>
          <span class="presentation-time">09:00–09:15</span>
          <span class="presentation-badge status-badge">🔦 Spotlight</span>🌟 Top 3%
          <a class="xplore-link" href="https://ieeexplore.ieee.org/document/11630518">IEEE</a>
          </div></li>
          <li id="paper-32"><div class="line"><b>Proceedings poster</b></div></li>'''
        oral_url = ICIP_2026_PROGRAM + '#paper-21'
        poster_url = ICIP_2026_PROGRAM + '#paper-32'
        workshop_url = 'https://example.org/workshops/program#report-61'
        oral = {'id': 'oral', 'title': 'Canonical title', 'program_url': oral_url, 'status': 'Oral',
                'doi': '10.1109/icip61757.2026.11630518'}
        poster = {'id': 'poster', 'title': 'Proceedings poster', 'status': 'Poster', 'program_url': poster_url}
        workshop = {'id': 'workshop', 'status': 'Satellite Workshop (program only)', 'paper_url': workshop_url}
        mismatched = dict(poster, id='unrelated', title='Unrelated article')
        conflicting_doi = dict(oral, id='other', title='Typo in programme', doi='10.1109/icip61757.2026.9999')
        entries = list(icip_2026_program_entries(page))
        self.assertEqual(paper_presentation_evidence(entries, [oral, poster, workshop, mismatched, conflicting_doi]), {
            'Oral': {'oral': oral_url}, 'Spotlight': {'oral': oral_url}, 'Top 3%': {'oral': oral_url},
            'Poster': {'poster': poster_url}, 'Satellite Workshop': {'workshop': workshop_url},
        })

    def test_single_edition_backfill_only_reads_that_editions_papers(self):
        catalog = [dict(venue=v, year=2026, paper_count=2, abstract_count=1) for v in ('accv', 'icip')]
        (self.directory / 'catalog.json').write_text(json.dumps({'datasets': catalog}))
        with patch('scripts.abstract_backfill.LIBRARY', self.directory), patch(
            'scripts.abstract_backfill.read_entries', return_value=[{'id': 'missing'}, {'abstract': 'Available'}]
        ) as read:
            self.assertEqual(load_targets(['accv/2026']), {('accv', 2026): [{'id': 'missing'}]})
            read.assert_called_once_with(self.directory / 'accv/2026/papers.jsonl')

    def test_backfill_uses_snapshot_path_and_skips_verified_publication_notices(self):
        library = self.directory / 'library'
        library.mkdir()
        catalog = [
            dict(venue='iclr', year=2026, local_path='iclr2026', paper_count=2, abstract_count=0),
            dict(venue='ijcv', year=2026, paper_count=1, abstract_count=0),
        ]
        (library / 'catalog.json').write_text(json.dumps({'datasets': catalog}))
        missing = {'id': 'missing', 'status': 'Poster'}
        with patch('scripts.abstract_backfill.LIBRARY', library), patch(
            'scripts.abstract_backfill.read_entries',
            side_effect=[[missing, {'status': 'Correction Notice'}], [{'status': 'Guest Editorial'}]],
        ) as read:
            self.assertEqual(load_targets(), {('iclr', 2026): [missing]})
            self.assertEqual(read.call_args_list[0].args, (self.directory / 'iclr2026/papers.jsonl',))

    def test_abstract_source_recovers_dns_failure_using_the_configured_proxy(self):
        url = 'https://openaccess.thecvf.com/ACCV2026'
        direct, proxy = Mock(), Mock()
        direct.open.side_effect = URLError(socket.gaierror(socket.EAI_AGAIN, 'DNS unavailable'))
        proxy.open.return_value = BytesIO(b'Public proceedings')
        with patch('scripts.abstract_backfill.build_opener', side_effect=[direct, proxy]) as build, \
                patch('scripts.metadata_http.getproxies', return_value={'https': 'http://proxy.local:8080'}), \
                patch('scripts.metadata_http.proxy_bypass', return_value=False):
            self.assertEqual(acquire(url, self.directory, max_bytes=64), b'Public proceedings')
            self.assertEqual(acquire(url, self.directory), b'Public proceedings')
            self.assertEqual(build.call_count, 2)
            build.assert_called_with()

    def test_abstract_source_reports_http_denial_without_switching_proxy(self):
        url = 'https://openaccess.thecvf.com/ACCV2026'
        with patch('scripts.abstract_backfill.build_opener') as build, \
                patch('scripts.metadata_http.getproxies') as proxies:
            build.return_value.open.side_effect = HTTPError(url, 403, 'Denied', {}, None)
            with self.assertRaisesRegex(RuntimeError, 'HTTP 403'):
                acquire(url, self.directory)
            build.assert_called_once()
            proxies.assert_not_called()

    def test_abstract_source_retries_truncated_response_without_caching_it(self):
        url = 'https://ieeexplore.ieee.org/abstract/document/12345678'
        interrupted = Mock()
        interrupted.read.side_effect = IncompleteRead(b'Partial response')
        opener = Mock()
        opener.open.side_effect = [nullcontext(interrupted), BytesIO(b'Complete response'),
                                   nullcontext(interrupted), nullcontext(interrupted)]
        with patch('scripts.abstract_backfill.time.sleep') as sleep:
            self.assertEqual(acquire(url, self.directory, max_bytes=64, opener=opener), b'Complete response')
            with self.assertRaisesRegex(OSError, 'Incomplete response'):
                acquire(url, self.directory, max_bytes=64, refresh=True, opener=opener)
            self.assertEqual(acquire(url, self.directory, max_bytes=64, opener=opener), b'Complete response')
        self.assertEqual(opener.open.call_count, 4)
        self.assertEqual(sleep.call_count, 2)

    def test_fill_only_matching_paper_and_preserve_existing_abstract(self):
        entry = self.sample()
        rows = [dict(id='a', title='Example', abstract=''), dict(id='a', title='Another work', abstract=''),
                dict(id='b', title='Example', abstract='')]
        self.assertEqual(apply_abstracts('cvpr', 2025, rows, self.directory), 1)
        self.assertEqual(rows[0]['abstract_url'], entry['abstract_url'])
        self.assertEqual(apply_abstracts('cvpr', 2025, rows, self.directory), 0)
        self.assertEqual(apply_abstracts('cvpr', 2025, [dict(id='a', title='Example', abstract='Existing')], self.directory), 0)

    def test_official_replaces_previous_preprint(self):
        self.sample()
        row = dict(id='a', title='Example', abstract='Earlier version', abstract_url='https://arxiv.org/abs/1',
                   abstract_source='arXiv 作者预印本（题名及出版 DOI 匹配）')
        self.assertEqual(apply_abstracts('cvpr', 2025, [row], self.directory), 1)
        self.assertEqual(row['abstract_source'], 'CVF 官方论文集')

    def test_verified_abstract_correction_only_replaces_the_expected_source_text(self):
        original = r'An OCR error\textemdashmerged.'
        entry = self.sample(abstract='An OCR error—merged.',
                            previous_abstract_sha256=hashlib.sha256(original.encode()).hexdigest())
        paper = dict(id='a', title='Example', abstract=original)
        self.assertEqual(apply_abstracts('cvpr', 2025, [paper], self.directory), 1)
        self.assertEqual(paper['abstract'], entry['abstract'])
        self.assertEqual(paper['abstract_url'], entry['abstract_url'])
        self.assertEqual(apply_abstracts('cvpr', 2025, [paper], self.directory), 0)
        paper['abstract'] = 'A newer publisher abstract.'
        self.assertEqual(apply_abstracts('cvpr', 2025, [paper], self.directory), 0)
        self.assertEqual(paper['abstract'], 'A newer publisher abstract.')

    def test_hal_conference_deposit_needs_one_main_track_paper_and_full_roster(self):
        from scripts.abstract_backfill import title_key
        from scripts.abstract_repositories import archive_abstracts
        paper = dict(title='Sample title', authors=['Sebastien Valette', 'Yi Zhu'])
        record = dict(docType_s='COMM', conferenceStartDateY_i=2026, title_s=['Sample title'],
                      conferenceTitle_s='ACCV 2026 - 18th Asian Conference on Computer Vision',
                      authFullName_s=['Yi Zhu', 'Sébastien Valette'], en_abstract_s=['Deposited text.'],
                      halId_s='hal-1234', version_i=2)
        for docs, papers, expected in [
            ([record], [paper], 1), ([record], [paper, paper], 0),
            ([record, dict(record, halId_s='hal-5678')], [paper], 0),
            ([dict(record, conferenceTitle_s='Workshop at ACCV')], [paper], 0),
            ([dict(record, conferenceStartDateY_i=2024)], [paper], 0),
            ([dict(record, authFullName_s=['Yi Zhu'])], [paper], 0),
            ([dict(record, en_abstract_s=[])], [paper], 0),
        ]:
            with self.subTest(docs=docs, papers=papers):
                pages = iter(json.dumps({'response': {'docs': [doc], 'numFound': len(docs)}}) for doc in docs)
                matches = []
                archive_abstracts({('accv', 2026): papers}, lambda url: next(pages),
                                  lambda *args: matches.append(args), title_key, abstract_text, 'hal')
                self.assertEqual(len(matches), expected)
                if matches:
                    self.assertEqual(matches[0][-1], 'https://hal.science/hal-1234v2')

    def test_pubmed_abstract_requires_publication_doi_and_title(self):
        from scripts.abstract_backfill import title_key
        from scripts.abstract_repositories import archive_abstracts
        doi = '10.1109/tpami.test'
        paper = {'title': 'Example Model', 'doi': doi}
        text = 'This is the abstract of the indexed article. ' * 5
        article = f"""<PubmedArticleSet><PubmedArticle><MedlineCitation><PMID>789</PMID>
            <Article><ArticleTitle>Example <i>Model</i>.</ArticleTitle>
            <Abstract><AbstractText>{text}</AbstractText></Abstract></Article>
            </MedlineCitation><PubmedData><ArticleIdList>
            <ArticleId IdType="doi">{doi}</ArticleId>
            </ArticleIdList></PubmedData></PubmedArticle></PubmedArticleSet>"""
        for candidate, expected in [(paper, 1), (dict(paper, title='Other model'), 0),
                                    (dict(paper, doi='10.1109/tpami.other'), 0)]:
            responses = iter([json.dumps({'esearchresult': {'idlist': ['789']}}), article])
            matches = []
            archive_abstracts({('tpami', 2026): [candidate]}, lambda url: next(responses),
                              lambda *args: matches.append(args), title_key, abstract_text, 'pubmed')
            self.assertEqual(len(matches), expected)
            if matches:
                self.assertEqual(matches[0][1], text.strip())
                self.assertEqual(matches[0][-1], 'https://pubmed.ncbi.nlm.nih.gov/789/')

    def test_bmvc_review_and_final_titles_share_submission_id(self):
        entry = self.sample('bmvc-2026', id='bmvc-2026-9', title='Original title',
                            abstract_url='https://bmvc2026.bmva.org/proceedings/papers/paper_00009/')
        row = dict(id=entry['id'], title='Published title', abstract='')
        self.assertEqual(apply_abstracts('bmvc', 2026, [row], self.directory), 1)

    def test_accv_author_versions_yield_to_proceedings_in_both_directions(self):
        from scripts.abstract_backfill import save
        official = self.sample('accv-2026')
        for source in ('作者项目页所列 ACCV 2026 论文摘要', '作者实验室公开的 ACCV 2026 会议稿',
                       '作者实验室 MacsLAB 公布的 ACCV 2026 论文摘要',
                       'arXiv 作者稿（论文注明录用于 ACCV 2026）', '作者预印本（arXiv，CC BY 4.0）',
                       'arXiv v2 · 作者曾标注 Spotlight，现行日程待核实'):
            with self.subTest(source=source):
                author = dict(official, abstract='Earlier author version.', abstract_source=source,
                              abstract_url='https://example.org/author-copy')
                with patch('scripts.abstract_backfill.ROOT', self.directory):
                    save(self.directory, {('accv', 2026): {'a': author}})
                self.assertEqual(json.loads((self.directory / 'accv-2026.jsonl').read_text()), official)
                self.assertEqual(apply_abstracts('accv', 2026, [author], self.directory), 1)
                self.assertEqual(author, official)

    def test_accv_proceedings_require_unique_main_track_title_and_full_authors(self):
        from scripts.abstract_backfill import title_key
        from scripts.abstract_programs import collect_accv_proceedings
        try:
            import bs4
        except ImportError:
            self.skipTest('CVF proceedings require beautifulsoup4')
        row = dict(title='Example', authors=['Li Zhang', 'Jo Park'])
        volume = 'https://openaccess.thecvf.com/ACCV2026?day=all'
        href = '/content/ACCV2026/html/Park_Example.html'
        pdf = 'https://openaccess.thecvf.com/content/ACCV2026/papers/Park_Example.pdf'
        listing = f'<dt class="ptitle"><a href="{href}">Example</a></dt>'
        page = ('<div id="papertitle">Example</div><meta name="citation_author" content="Park, Jo">'
                '<meta name="citation_author" content="Zhang, Li"><div id="abstract">Full abstract.</div>'
                f'<meta name="citation_pdf_url" content="{pdf}">')
        without_meta = page[:page.index('<meta name="citation_pdf_url"')]
        relative_pdf = '<a href="../papers/Park_Example.pdf">pdf</a>'
        renamed = dict(row, title='Final title', title_aliases=['Example'])
        for index, detail, rows, expected in (
            (listing, page, [row], 1), (listing + listing, page, [row], 1),
            (listing, page, [renamed], 1),
            (listing, page, [row, renamed], 0),
            (listing, page.replace('>Example<', '>Final title<'), [renamed], 0),
            (listing + listing.replace('>Example<', '>Final title<').replace('Park_', 'Zhang_'),
             page, [renamed], 0),
            (listing, page.replace(pdf, pdf.replace('Park_', 'Another_')), [row], 1),
            (listing, without_meta + relative_pdf, [row], 1),
            (listing, page.replace(pdf, pdf.replace('Park_', 'Another_')) + relative_pdf, [row], 1),
            (listing, without_meta + '<a href="https://[broken/file.pdf">pdf</a>' + relative_pdf, [row], 1),
            (listing, without_meta + relative_pdf.replace('Park_', 'Another_'), [row], 1),
            (listing, without_meta + relative_pdf.replace('../', 'https://example.org/content/ACCV2026/'), [row], 1),
            (listing, page, [row, row], 0), (listing, page.replace('Park, Jo', 'Park, Jean'), [row], 0),
            (listing, page.replace('Park, Jo', 'Park, Jó'), [row], 1),
            (listing, page.replace('Park, Jo', 'Park, Éric'), [row], 0),
            (listing, page.replace('>Example<', '>Something else<'), [row], 0),
            (listing, page.replace('Full abstract.', 'Partial…'), [row], 0),
            (listing + listing.replace('Park_', 'Zhang_'), page, [row], 0),
            (listing.replace('ACCV2026/', 'ACCV2026W/'), page, [row], 0),
            (listing.replace(href, 'https://example.org' + href), page, [row], 0),
        ):
            with self.subTest(index=index, detail=detail, rows=rows):
                pages = {volume: index, 'https://openaccess.thecvf.com' + href: detail}
                matches = []
                collect_accv_proceedings(2026, rows, pages.__getitem__,
                                         lambda *args, **kwargs: matches.append((args, kwargs)), title_key)
                self.assertEqual(len(matches), expected)
                if expected:
                    fields, links = matches[0]
                    self.assertEqual(fields, (rows[0], 'Full abstract.', 'CVF 官方论文集',
                                              'https://openaccess.thecvf.com' + href))
                    self.assertEqual(links, {'pdf_url': pdf} if pdf in detail or relative_pdf in detail else {})

    def test_accv_applies_publisher_pdf_to_existing_official_abstract(self):
        from scripts.abstract_backfill import apply_abstracts

        root = 'https://openaccess.thecvf.com/content/ACCV2026/'
        forum = 'https://openreview.net/forum?id=paper'
        abstract = dict(self.sample('accv-2026'), abstract_url=root + 'html/test_paper.html')
        article = dict(abstract, paper_url=forum, pdf_url='https://openreview.net/pdf?id=paper')
        path = self.directory / 'accv-2026.jsonl'
        path.write_text(json.dumps(dict(abstract, pdf_url=root + 'papers/unrelated_paper.pdf')))
        self.assertEqual(apply_abstracts('accv', 2026, [article], self.directory), 0)
        official_pdf = root + 'papers/test_paper.pdf'
        path.write_text(json.dumps(dict(abstract, pdf_url=official_pdf)))
        self.assertEqual(apply_abstracts('accv', 2026, [article], self.directory), 1)
        self.assertEqual(article, dict(abstract, paper_url=forum, pdf_url=official_pdf))
        self.assertEqual(apply_abstracts('accv', 2026, [article], self.directory), 0)

    def test_accv_publisher_abstract_survives_verified_schedule_title_change(self):
        from scripts.abstract_backfill import apply_abstracts

        root = 'https://openaccess.thecvf.com/content/ACCV2026/'
        entry = dict(self.sample('accv-2026'), abstract_url=root + 'html/test_paper.html',
                     pdf_url=root + 'papers/test_paper.pdf')
        (self.directory / 'accv-2026.jsonl').write_text(json.dumps(entry))
        article = {'id': entry['id'], 'title': 'Updated schedule title'}
        self.assertEqual(apply_abstracts('accv', 2026, [article], self.directory), 0)
        article['title_aliases'] = [entry['title']]
        self.assertEqual(apply_abstracts('accv', 2026, [article], self.directory), 1)
        self.assertEqual(article['abstract'], entry['abstract'])
        self.assertEqual(article['pdf_url'], entry['pdf_url'])

    def test_ieee_abstract_requires_matching_doi_article_number_and_title(self):
        from scripts.abstract_backfill import title_key
        from scripts.abstract_programs import collect_ieee_abstracts

        number = '11464512'
        row = {'doi': f'10.1109/ICASSP55912.2026.{number}', 'title': 'Example Paper'}
        data = {'doi': row['doi'].lower(), 'articleNumber': number,
                'title': 'Example Paper', 'abstract': 'Complete abstract.'}
        url = f'https://ieeexplore.ieee.org/abstract/document/{number}'
        for changes, expected in (
            ({}, [(row, 'Complete abstract.', 'IEEE Xplore 官方摘要', url)]),
            ({'doi': '10.1109/ICASSP55912.2026.11464513'}, []),
            ({'articleNumber': '11464513'}, []),
            ({'title': 'Another paper'}, []),
            ({'abstract': 'Truncated…'}, []),
        ):
            with self.subTest(changes=changes):
                page = f'<script>xplGlobal.document.metadata={json.dumps(data | changes)};</script>'.encode()
                matches = []
                collect_ieee_abstracts({('icassp', 2026): [row]}, {url: page}.__getitem__,
                                       lambda *args: matches.append(args), title_key)
                self.assertEqual(matches, expected)

    def test_ieee_journal_article_number_requires_matching_crossref_identity(self):
        from scripts.abstract_backfill import ieee_journal_article_numbers, title_key
        from scripts.abstract_programs import collect_ieee_abstracts

        edition = self.directory / 'tmm/2026'
        (edition / 'raw').mkdir(parents=True)
        source = 'https://api.crossref.org/journals/1520-9210/works?rows=1000'
        (edition / 'manifest.json').write_text(json.dumps({'sources': [{'url': source}]}))
        path = edition / 'raw' / hashlib.sha256(source.encode()).hexdigest()
        row = {'doi': '10.1109/tmm.2026.3689446', 'title': 'Example Paper'}
        targets = {('tmm', 2026): [row]}

        def record(title, url):
            return {'DOI': row['doi'].upper(), 'title': [title], 'resource': {'primary': {'URL': url}}}

        canonical = record(row['title'], 'https://ieeexplore.ieee.org/document/11501792/')
        for records, expected in (
            ([canonical], {row['doi']: '11501792'}),
            ([record('Wrong title', canonical['resource']['primary']['URL'])], {}),
            ([record(row['title'], 'https://example.org/document/11501792')], {}),
            ([canonical, record(row['title'], 'https://ieeexplore.ieee.org/document/11501800')], {}),
        ):
            with self.subTest(records=records):
                path.write_text(json.dumps({'message': {'items': records}}))
                self.assertEqual(ieee_journal_article_numbers(targets, self.directory), expected)

        url = 'https://ieeexplore.ieee.org/abstract/document/11501792'
        metadata = row | {'articleNumber': '11501792', 'abstract': 'Complete abstract.'}
        page = f'xplGlobal.document.metadata={json.dumps(metadata)};'.encode()
        matches = []
        collect_ieee_abstracts(targets, {url: page}.__getitem__, lambda *args: matches.append(args),
                               title_key, journal_numbers={row['doi']: '11501792'})
        self.assertEqual(matches, [(row, 'Complete abstract.', 'IEEE Xplore 官方摘要', url)])

    def test_icip_schedule_requires_article_number_and_title_and_keeps_all_paragraphs(self):
        from scripts.abstract_backfill import title_key
        from scripts.abstract_programs import collect_programs
        try:
            import bs4
        except ImportError:
            self.skipTest('ICIP schedule requires beautifulsoup4')
        row = {'doi': '10.1109/icip61757.2026.1234', 'title': 'Example'}
        first = 'Study. ' * 35
        markup = f'''<li id="paper-12"><div class="line"><b>Example</b>
                     <a class="xplore-link" href="https://ieeexplore.ieee.org/document/1234"></a></div>
                     <details class="abstract"><summary>Abstract</summary><p>{first}</p>
                     <p>Last paragraph.</p></details></li>'''
        page = markup + markup.replace('1234', '5678') + markup.replace('Example', 'Other')
        matched = []
        collect_programs({('icip', 2026): [row]}, lambda _: page, lambda *fields: matched.append(fields), title_key)
        self.assertEqual(len(matched), 1)
        self.assertEqual(matched[0][1], first + 'Last paragraph.')
        self.assertTrue(matched[0][-1].endswith('#paper-12'))

    def test_clean_jats_and_decode_positions_without_truncating(self):
        self.assertEqual(abstract_text('<jats:p>a &lt; b</jats:p><p>c &gt; d</p>'), 'a < b\n\nc > d')
        self.assertEqual(openalex_abstract({'a': [0, 2], 'b': [1]}), 'a b a')
        self.assertEqual(openalex_abstract({'a': [0, 2]}), '')

    def test_openalex_ignores_misfiled_acknowledgments(self):
        for text in ('AcknowledgmentThis work has received funding.',
                     'Acknowledgements: The authors thank the reviewers.'):
            self.assertEqual(openalex_abstract({word: [i] for i, word in enumerate(text.split())}), '')
        text = 'Acknowledgment of reviewer feedback improves reproducibility.'
        self.assertEqual(openalex_abstract({word: [i] for i, word in enumerate(text.split())}), text)

    def test_openalex_backfill_checks_both_doi_and_title(self):
        from scripts.abstract_backfill import from_openalex, openalex_doi_url

        paper = dict(id='a', title='An example, revisited', doi='10.1000/ex')
        work = dict(title='An example revisited', doi='https://doi.org/10.1000/ex',
                    id='https://openalex.org/W1234', abstract_inverted_index={'Sample': [0], 'abstract.': [1]})
        with patch('scripts.abstract_backfill.time.sleep'):
            for candidate, expected in [(work, 1), (dict(work, title='Another paper'), 0),
                                        (dict(work, doi='https://doi.org/10.1000/other'), 0)]:
                matches = []
                with patch('scripts.abstract_backfill.acquire', return_value=json.dumps({'results': [candidate]})):
                    from_openalex({('pr', 2026): [paper]}, self.directory, lambda *args: matches.append(args))
                self.assertEqual(len(matches), expected)
                if matches:
                    self.assertEqual(matches[0][1:], ('Sample abstract.', 'OpenAlex（按出版 DOI 匹配）', work['id']))
        self.assertEqual(openalex_doi_url('10.1000/a?b'), 'https://api.openalex.org/works/doi:10.1000/a%3Fb')
        self.assertEqual(openalex_doi_url('https://example.com/a'), '')

    def test_linked_preprint_requires_both_registry_id_and_confirming_metadata(self):
        from scripts.abstract_backfill import author_keys, title_key
        from scripts.abstract_preprints import collect_linked_api
        entry = '''<feed xmlns="http://www.w3.org/2005/Atom" xmlns:x="http://arxiv.org/schemas/atom">
                 <entry><id>http://arxiv.org/abs/2601.00001v2</id><title>Earlier title</title>
                 <author><name>Li Huang</name></author><summary>''' + ('word ' * 40) + '</summary></entry></feed>'
        row = dict(id='a', doi='10.1000/ex', title='Final title', authors=['Li Huang'])
        result = []
        read = lambda body: collect_linked_api({('pr',2025):[row]}, {'10.1000/ex':'2601.00001'}, lambda _:body,
                                                lambda *values:result.append(values), title_key,author_keys)
        read(entry)
        self.assertEqual(result[0][-1],'https://arxiv.org/abs/2601.00001v2')
        read(entry.replace('<name>Li Huang','<name>Another Author'))
        read(entry.replace('<title>','<x:doi>10.1000/other</x:doi><title>'))
        self.assertEqual(len(result),1)

    def test_institutional_repository_rejects_preview_and_conflicting_doi(self):
        from scripts.abstract_backfill import title_key
        from scripts.abstract_repositories import deposit_abstract
        try:
            import bs4
        except ImportError:
            self.skipTest('University source requires beautifulsoup4')
        row = {'title':'Formal Title','doi':'10.1000/x'}
        prefix = '<meta name="citation_title" content="Formal Title"><meta name="citation_doi" content="10.1000/x">'
        text = 'Study. ' * 45
        data = prefix + '<h2>Abstract</h2><div><p>' + text + '</p></div><h2>Other sections</h2>'
        self.assertEqual(deposit_abstract(data,row,title_key,abstract_text),text.strip())
        self.assertFalse(deposit_abstract(data.replace('10.1000/x','10.1000/y'),row,title_key,abstract_text))
        self.assertFalse(deposit_abstract(prefix + '<meta name="description" content="' + text + '">',row,title_key,abstract_text))
