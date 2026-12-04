#!/usr/bin/env python3
"""Collect and replay sourced abstracts for papers already in the local library."""

import argparse
from collections import defaultdict
import hashlib
import html
from http.client import IncompleteRead
import json
from pathlib import Path
import re
import tempfile
import fcntl
import time
import unicodedata
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import ProxyHandler, Request, build_opener

if __package__:
    from .abstract_preprints import collect_linked_api, collect_preprints
    from .abstract_programs import accv_proceedings_pdf, collect_accv_proceedings, collect_ieee_abstracts, collect_programs
    from .abstract_repositories import archive_abstracts, deposit_links, repository_abstracts
    from .metadata_http import can_retry_dns_with_proxy
    from .publication_notices import PUBLICATION_NOTICE_STATUSES
    from .raw_sources import source_bytes
else:
    from abstract_preprints import collect_linked_api, collect_preprints
    from abstract_programs import accv_proceedings_pdf, collect_accv_proceedings, collect_ieee_abstracts, collect_programs
    from abstract_repositories import archive_abstracts, deposit_links, repository_abstracts
    from metadata_http import can_retry_dns_with_proxy
    from publication_notices import PUBLICATION_NOTICE_STATUSES
    from raw_sources import source_bytes

ROOT = Path(__file__).resolve().parents[1]
LIBRARY = ROOT / 'library'
OPENALEX_JOURNAL_ABSTRACT = 'OpenAlex，按已发表 DOI 精确关联'


def title_key(title):
    title = html.unescape(re.sub(r'</?[a-zA-Z][\w:-]*\b[^<>]*>', '', title))
    return ''.join(c for c in unicodedata.normalize('NFKC', title).casefold() if c.isalnum())


def abstract_text(text):
    # Strip publisher HTML/JATS while preserving comparisons and embedded LaTeX.
    text = html.unescape(text or '')
    text = re.sub(r'</(?:jats:)?p\s*>|<br\s*/?>', '\n\n', text, flags=re.I)
    text = re.sub(r'</?(?:(?:jats|mml):[\w-]+|[piubs]|sub|sup|bold|italic|span|div|strong|em|a|section|abstract|ul|li|ol|code)(?:\s+[^<>]*?)?\s*/?>', '', text, flags=re.I)
    return text.strip()


def read_entries(path):
    if not path.is_file():
        return []
    with path.open() as stream:
        return [json.loads(line) for line in stream if line.strip()]


def is_author_preprint(source):
    return (source.startswith(('arXiv 作者预印本', 'arXiv 作者稿', 'SSRN 作者预印本', '作者预印本（arXiv'))
            or bool(re.match(r'arXiv v[1-9]\d* · 作者', source)))


def source_priority(source):
    if is_author_preprint(source):
        return 3
    if source.startswith(('OpenAIRE（', 'Europe PMC（', 'HAL 公开存档（', '大学公开存档（', 'Semantic Scholar（',
                          '作者公开', '作者团队公开', '作者实验室公开', '作者实验室 MacsLAB 公布', '作者项目页')):
        return 2
    if source.startswith('OpenAlex（'):
        return 1
    return 0


def apply_abstracts(venue, year, papers, directory=LIBRARY / 'abstracts'):
    entries = {entry['id']: entry for entry in read_entries(Path(directory) / f'{venue}-{year}.jsonl')}
    count = 0
    for paper in papers:
        entry = entries.get(paper['id'])
        if not entry:
            continue
        fields = ('abstract', 'abstract_source', 'abstract_url')
        cvf_accv = venue == 'accv' and entry['abstract_source'] == 'CVF 官方论文集'
        if cvf_accv and accv_proceedings_pdf(year, entry['abstract_url'], entry.get('pdf_url')):
            fields += ('pdf_url',)
        if paper.get('abstract'):
            if all(paper.get(k) == entry[k] for k in fields):
                continue
            if previous_hash := entry.get('previous_abstract_sha256'):
                if hashlib.sha256(paper['abstract'].encode()).hexdigest() != previous_hash:
                    continue
            else:
                old_source = paper.get('abstract_source', '')
                managed = paper.get('abstract_url') and (source_priority(old_source) or old_source == entry['abstract_source'])
                if not managed or source_priority(entry['abstract_source']) > source_priority(old_source):
                    continue
        titles = [paper['title']]
        if cvf_accv or ((venue, year) == ('wacv', 2027) and paper.get('source') == 'CVF 官方公开论文集'):
            titles.extend(paper.get('title_aliases', ()))
        if title_key(entry['title']) not in map(title_key, titles):
            # BMVC's acceptance listing and proceedings use the same submission ID even after a title revision.
            match = re.fullmatch(r'bmvc-2026-(\d+)', paper['id']) if (venue, year) == ('bmvc', 2026) else None
            if not match or entry['abstract_url'] != f'https://bmvc2026.bmva.org/proceedings/papers/paper_{int(match[1]):05d}/':
                continue
        for key in fields:
            paper[key] = entry[key]
        count += 1
    return count


def load_targets(editions=None):
    targets = {}
    for meta in json.loads((LIBRARY / 'catalog.json').read_text())['datasets']:
        if editions is not None and f"{meta['venue']}/{meta['year']}" not in editions:
            continue
        if not meta.get('paper_count') or meta['abstract_count'] == meta['paper_count']:
            continue
        key = (meta['venue'], meta['year'])
        folder = LIBRARY.parent / meta['local_path'] if meta.get('local_path') else LIBRARY / key[0] / str(key[1])
        pending = [row for row in read_entries(folder / 'papers.jsonl')
                   if not row.get('abstract') and row.get('status') not in PUBLICATION_NOTICE_STATUSES]
        if pending:
            targets[key] = pending
    return targets


def ieee_journal_article_numbers(targets, library=LIBRARY):
    numbers = defaultdict(set)
    for (venue, year), rows in targets.items():
        pending = {row['doi'].lower(): title_key(row['title']) for row in rows
                   if re.fullmatch(r'10\.1109/[^/\s.]+\.\d{4}\.\d+', (row.get('doi') or '').lower())}
        if not pending:
            continue
        edition = library / venue / str(year)
        manifest = json.loads((edition / 'manifest.json').read_text())
        for source in manifest['sources']:
            url = source['url']
            if not url.startswith('https://api.crossref.org/journals/'):
                continue
            content = source_bytes(edition / 'raw', source)
            if content is None:
                continue
            for record in json.loads(content)['message']['items']:
                doi = record['DOI'].lower()
                if doi not in pending or title_key((record.get('title') or [''])[0]) != pending[doi]:
                    continue
                primary = (record.get('resource') or {}).get('primary') or {}
                match = re.fullmatch(r'https://ieeexplore\.ieee\.org/document/(\d+)/?', primary.get('URL') or '')
                if match:
                    numbers[doi].add(match[1])
    return {doi: next(iter(ids)) for doi, ids in numbers.items() if len(ids) == 1}


def acquire(url, cache, max_bytes=None, *, refresh=False, opener=None):
    path = cache / hashlib.sha256(url.encode()).hexdigest()
    if path.is_file() and not refresh:
        if max_bytes is not None and path.stat().st_size > max_bytes:
            raise ValueError("Repository landing page exceeds size limit")
        return path.read_bytes()
    request = Request(url, headers={'User-Agent': 'PaperReading/1.0 (public academic metadata)'})
    try:
        client = opener or build_opener(ProxyHandler({}))
        try:
            response = client.open(request, timeout=30)
        except URLError as exc:
            if opener is not None or not can_retry_dns_with_proxy(exc, url):
                raise
            client = build_opener()
            response = client.open(request, timeout=30)
        for attempt in range(2):
            try:
                with response as resp:
                    content = resp.read() if max_bytes is None else resp.read(max_bytes + 1)
                break
            except IncompleteRead as exc:
                if attempt:
                    raise OSError(f'Incomplete response from {url.split("?")[0]}') from exc
                time.sleep(1)
                response = client.open(request, timeout=30)
        if max_bytes is not None and len(content) > max_bytes:
            raise ValueError("Repository landing page exceeds size limit")
    except HTTPError as exc:
        raise RuntimeError(f'HTTP {exc.code} {url.split("?")[0]}') from exc
    if content:
        with tempfile.NamedTemporaryFile(dir=cache, delete=False) as stream:
            tmp = Path(stream.name)
            try:
                stream.write(content)
                stream.close()
                tmp.replace(path)
            finally:
                tmp.unlink(missing_ok=True)
    return content


def openalex_abstract(index):
    if not index:
        return ''
    words = sorted((position, word) for word, positions in index.items() for position in positions)
    if any(position != expected for expected, (position, _) in enumerate(words)):
        return ''
    text = ' '.join(word for _, word in words)
    # Some indexed records start at the acknowledgments section of the paper.
    if re.match(r'^Acknowledg(?:e)?ments?[.:\s–—-]*(?:This (?:work|research|study)\b|The authors\b)', text, re.I):
        return ''
    return text


def openalex_doi_url(doi):
    if isinstance(doi, str) and re.fullmatch(r'10\.\d{4,9}/\S+', doi):
        return 'https://api.openalex.org/works/doi:' + quote(doi, safe='/')
    return ''


def from_openalex(targets, cache, put):
    by_doi = defaultdict(list)
    for rows in targets.values():
        for row in rows:
            doi = row.get('doi', '') or row.get('paper_url', '').removeprefix('https://doi.org/')
            if doi.startswith('10.'):
                by_doi[doi.lower()].append(row)
    keys = sorted(by_doi)
    # The unauthenticated OpenAlex API accepts exact DOI batches. Stay below its URL size limit.
    for start in range(0, len(keys), 65):
        batch = keys[start:start + 65]
        params = {'filter': 'doi:' + '|'.join(batch), 'per_page': 100, 'select': 'id,doi,title,abstract_inverted_index'}
        url = 'https://api.openalex.org/works?' + urlencode(params)
        for work in json.loads(acquire(url, cache))['results']:
            doi = (work.get('doi') or '').lower().removeprefix('https://doi.org/')
            abstract = openalex_abstract(work.get('abstract_inverted_index'))
            for row in by_doi.get(doi, []):
                if abstract and title_key(row['title']) == title_key(work.get('title') or ''):
                    put(row, abstract, 'OpenAlex（按出版 DOI 匹配）', work['id'])
        if start % 650 == 0:
            print(f'OpenAlex DOI {start + len(batch)}/{len(keys)}', flush=True)
        time.sleep(.15)


def author_keys(names):
    return {tuple(sorted(re.findall(r'[^\W_]+', unicodedata.normalize('NFKC', part).casefold())))
            for name in names for part in name.split(',') if len(part.strip().split()) > 1}


# Program IDs whose title or author spelling changed before ACM publication.
# The schedule IDs match the publisher's Technical Papers/TOG records individually.
SIGGRAPH_2025_DOIS = {
    '1bd1b2ba5a': '10.1145/3731207',
    '41da2d899b': '10.1145/3731152',
    'a21551c006': '10.1145/3731423',
    'b26689c447': '10.1145/3721238.3730655',
    'b337570fc5': '10.1145/3721238.3730681',
    'b6127fe2c9': '10.1145/3730943',
    'ba1444a454': '10.1145/3730944',
}


def from_siggraph(targets, cache, put):
    edition = targets.get(('siggraph', 2025), [])
    if not edition:
        return
    by_title = defaultdict(dict)
    by_doi = {}
    for source in ('primary_location.source.issn:0730-0301', 'primary_location.source.id:S7407086393'):
        page = 1
        while True:
            params = {'filter': source + ',from_publication_date:2025-01-01,to_publication_date:2025-12-31',
                      'per_page': 100, 'page': page, 'select': 'id,title,doi,abstract_inverted_index,authorships'}
            works = json.loads(acquire('https://api.openalex.org/works?' + urlencode(params), cache))['results']
            for work in works:
                if work.get('doi') and work.get('title'):
                    by_title[title_key(work['title'])][work['doi']] = work
                    by_doi[work['doi'].removeprefix('https://doi.org/')] = work
            if len(works) < 100:
                break
            page += 1
    for paper in edition:
        verified = by_doi.get(SIGGRAPH_2025_DOIS.get(paper['id']))
        if verified:
            put(paper, openalex_abstract(verified.get('abstract_inverted_index')),
                'OpenAlex（会议记录与出版 DOI 已核对）', verified['id'])
            continue
        authors = author_keys(paper['authors'])
        candidates = [r for r in by_title[title_key(paper['title'])].values()
                      if authors.intersection(author_keys([a['author']['display_name'] for a in r['authorships']]))]
        if len(candidates) == 1:
            work = candidates[0]
            put(paper, openalex_abstract(work.get('abstract_inverted_index')), 'OpenAlex（出版来源、题名及作者匹配）', work['id'])


def from_openaire(targets, cache, put):
    by_doi = {row['doi'].lower(): row for records in targets.values() for row in records if row.get('doi')}
    dois = sorted(by_doi)
    for start in range(0, len(dois), 40):
        params = {'filter': 'ids.doi:' + '|'.join(dois[start:start + 40]), 'page_size': 100,
                  'select': 'id,mainTitle,pids,descriptions'}
        url = 'https://api.openaire.eu/graph/v4/research-products?' + urlencode(params)
        for work in json.loads(acquire(url, cache)).get('results', []):
            ids = {p['value'].lower() for p in work.get('pids', []) if p.get('scheme') == 'doi'}
            for doi in ids & by_doi.keys():
                row = by_doi[doi]
                if title_key(row['title']) != title_key(work.get('mainTitle') or ''):
                    continue
                # This registry can mix author abstracts with short repository comments.
                descriptions = [abstract_text(text) for text in work.get('descriptions') or []]
                descriptions = [text for text in descriptions if len(text.split()) >= 50 and not re.match(
                    r'^(?:supplementary (?:data|material)|dataset (?:for|of)|this (?:dataset|repository) contains)', text, re.I)]
                if descriptions:
                    put(row, max(descriptions, key=len), 'OpenAIRE（按出版 DOI 和题名匹配）',
                        'https://explore.openaire.eu/search/publication?pid=' + doi)
        if start % 400 == 0:
            print(f'OpenAIRE DOI {min(start + 40, len(dois))}/{len(dois)}', flush=True)
        time.sleep(.4)


def save(directory, collected):
    directory.mkdir(parents=True, exist_ok=True)
    lock_dir = ROOT / '.runtime/abstract-locks'
    lock_dir.mkdir(parents=True, exist_ok=True)
    for (venue, year), records in collected.items():
        path = directory / f'{venue}-{year}.jsonl'
        lock_name = hashlib.sha256(str(path.resolve()).encode()).hexdigest()
        with (lock_dir / lock_name).open('a') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            previous = {row['id']: row for row in read_entries(path)}
            updated = dict(previous)
            for identity, row in records.items():
                old = previous.get(identity)
                if not old or source_priority(row['abstract_source']) <= source_priority(old['abstract_source']):
                    updated[identity] = row
            if previous == updated:
                continue
            with tempfile.NamedTemporaryFile(mode='w', dir=directory, delete=False) as stream:
                tmp = Path(stream.name)
                try:
                    for key in sorted(updated):
                        stream.write(json.dumps(updated[key], ensure_ascii=False, separators=(',', ':')) + '\n')
                    stream.close()
                    tmp.chmod(0o644)
                    tmp.replace(path)
                finally:
                    tmp.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    defaults = ['programs', 'siggraph', 'openalex', 'openaire', 'hal', 'europepmc', 'repositories', 'linked-arxiv']
    parser.add_argument('--sources', nargs='+', choices=[*defaults, 'pubmed', 'ieee'], default=defaults,
                        help='The repositories source requires beautifulsoup4')
    parser.add_argument('--arxiv-directory', type=Path, help='Optional local arXiv metadata parquet snapshot (see scripts/abstract_preprints.py); requires pyarrow')
    parser.add_argument('--cache', type=Path, default=ROOT / '.runtime/abstract-sources')
    parser.add_argument('--output', type=Path, default=LIBRARY / 'abstracts')
    parser.add_argument('--editions', nargs='+', help='Restrict to venue/year pairs')
    args = parser.parse_args()
    args.cache.mkdir(parents=True, exist_ok=True)
    targets = load_targets(args.editions)
    collected = defaultdict(dict)
    def put(row, text, source, url, *, pdf_url=None):
        text = abstract_text(text)
        if len(text) < 50 or not url.startswith('https://'):
            return
        edition = collected[row['venue'], row['year']]
        old = edition.get(row['id'])
        if old and source_priority(old['abstract_source']) < source_priority(source):
            return
        entry = dict(id=row['id'], title=row['title'], abstract=text, abstract_source=source, abstract_url=url)
        if pdf_url:
            entry['pdf_url'] = pdf_url
        edition[row['id']] = entry
    try:
        for source in args.sources:
            targets = {key: [r for r in rows if r['id'] not in collected.get(key, {})] for key,rows in targets.items()}
            if source == 'openaire':
                from_openaire(targets, args.cache, put)
            elif source == 'ieee':
                collect_ieee_abstracts(targets, lambda url: acquire(url, args.cache), put, title_key,
                                       journal_numbers=ieee_journal_article_numbers(targets))
            elif source == 'linked-arxiv':
                fetch = lambda url: acquire(url, args.cache)
                links = deposit_links(targets, fetch, title_key)
                collect_linked_api(targets, links, fetch, put, title_key, author_keys)
            elif source == 'repositories':
                repository_abstracts(targets, lambda url: acquire(url, args.cache), lambda url: acquire(url, args.cache, 3_000_000),
                                     put, title_key, abstract_text)
            elif source in ('hal', 'europepmc', 'pubmed'):
                archive_abstracts(targets, lambda url: acquire(url, args.cache, refresh=source == 'pubmed'),
                                  put, title_key, abstract_text, source)
            elif source == 'openalex':
                from_openalex(targets, args.cache, put)
            elif source == 'siggraph':
                from_siggraph(targets, args.cache, put)
            elif source == 'programs':
                if not args.editions or 'accv/2026' in args.editions:
                    rows = read_entries(LIBRARY / 'accv/2026/papers.jsonl')
                    pending = [r for r in rows if not r.get('abstract') or
                               (r.get('abstract_url') and source_priority(r.get('abstract_source', '')) > 0) or
                               (r.get('abstract_source') == 'CVF 官方论文集' and
                                not accv_proceedings_pdf(2026, r.get('abstract_url', ''), r.get('pdf_url')))]
                    collect_accv_proceedings(2026, pending, lambda url: acquire(url, args.cache, refresh=True),
                                             put, title_key)
                collect_programs(targets, lambda url: acquire(url, args.cache), put, title_key)
        if args.arxiv_directory:
            pending = {key: [r for r in rows if r['id'] not in collected.get(key, {})] for key, rows in targets.items()}
            links = deposit_links(pending, lambda url: acquire(url, args.cache), title_key)
            collect_preprints(pending, args.arxiv_directory, put, title_key, author_keys, links)
    finally:
        save(args.output, collected)
        print({f'{v}/{y}':len(rows) for (v,y),rows in collected.items()},flush=True)

if __name__ == '__main__':
    main()
