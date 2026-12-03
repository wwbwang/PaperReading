"""Edition-specific official presentation and proceedings abstract sources."""
from collections import Counter, defaultdict
import json
import hashlib
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from html import unescape
import re
import unicodedata
from urllib.parse import urljoin


ICIP_2026_PROGRAM = 'https://2026.ieeeicip.org/ieee-icip-2026-daily-program/'


def icip_2026_program_entries(markup):
    """Read abstracts, official paper numbers, and author rosters from the daily program."""
    from bs4 import BeautifulSoup, NavigableString

    schedule = BeautifulSoup(markup, 'html.parser')
    for item in schedule.select('li[id^="paper-"]'):
        number = re.fullmatch(r'paper-(\d+)', item['id'])
        title = item.select_one('.line b')
        abstract = item.select_one('details.abstract')
        if not (number and title):
            continue
        links = [a['href'].removeprefix('#paper-') for a in item.select('.line a[href^="#paper-"]')]
        for reference in title.select('a[href^="#paper-"]'):
            reference.decompose()
        if abstract and (heading := abstract.find('summary')):
            heading.decompose()
        text = abstract.get_text(' ', strip=True) if abstract else ''
        if len(text.split()) < 25 or text.endswith(('…', '...')):
            text = ''
        source = item.select_one('.authors')
        roster = re.sub(r'\s*\((?:[^()]|\([^()]*\))*\)', '', source.get_text(' ', strip=True)) if source else ''
        authors = [name.strip() for name in roster.split(',')] if roster.strip() and not re.search(r'[()]', roster) else []
        link = item.select_one('a.xplore-link[href]')
        article = re.fullmatch(r'https://ieeexplore\.ieee\.org/document/(\d+)/?', link['href']) if link else None
        session = item.find_parent('details', class_='session')
        header = session.select_one('summary .main strong') if session else None
        label = header.get_text(' ', strip=True) if header else ''
        workshop = label.removeprefix('Satellite Workshop 🛰️').strip() if label.startswith('Satellite Workshop') else ''
        challenge = label.removeprefix('Grand Challenge ⚔️').strip() if label.startswith('Grand Challenge ⚔️') else ''
        line = title.find_parent(class_='line')
        markers = {child.strip() for child in line.children if isinstance(child, NavigableString)}
        markers.update(badge.get_text(' ', strip=True) for badge in line.select('.presentation-badge'))
        yield {'title': title.get_text(' ', strip=True), 'abstract': text, 'authors': authors,
               'number': number[1], 'url': f'{ICIP_2026_PROGRAM}#paper-{number[1]}',
               'doi': '10.1109/icip61757.2026.' + article[1] if article else '',
               'workshop': workshop, 'challenge': challenge, 'demo': label.startswith('Show & Tell Demos '),
               'timed': bool(line.select_one('.presentation-time')),
               'spotlight': '🔦 Spotlight' in markers, 'top_three': '🌟 Top 3%' in markers,
               'links': links}


def collect_icip_2026_abstracts(rows, markup, put, title_key):
    if __package__:
        from .abstract_preprints import public_roster
    else:
        from abstract_preprints import public_roster

    by_doi = {row['doi'].lower(): row for row in rows if row.get('doi')}
    by_workshop_identity = defaultdict(list)
    for row in rows:
        if row.get('status') == 'Satellite Workshop (program only)' and (roster := public_roster(row.get('authors'))):
            for key in {title_key(title) for title in (row['title'], *row.get('title_aliases', ()))} - {''}:
                by_workshop_identity[key, roster].append(row)
    for item in icip_2026_program_entries(markup):
        if not item['abstract']:
            continue
        key = title_key(item['title'])
        published = by_doi.get(item['doi'])
        if published and title_key(published['title']) == key:
            put(published, item['abstract'], 'ICIP 官方日程', item['url'])
        elif not item['doi'] and item['workshop'] and (roster := public_roster(item['authors'])):
            candidates = by_workshop_identity.get((key, roster), ())
            if len(candidates) == 1:
                put(candidates[0], item['abstract'], 'ICIP 官方日程', item['url'])


def plain(markup):
    return unescape(re.sub(r'<[^>]+>', '', markup)).strip()


def ieee_publication_metadata(page, doi, number):
    match = re.search(r'\bxplGlobal\.document\.metadata\s*=\s*(?=\{)', page)
    if match:
        try:
            data, _ = json.JSONDecoder().raw_decode(page, match.end())
        except ValueError:
            return None
        if str(data.get('doi', '')).lower() == doi and str(data.get('articleNumber')) == number:
            return data
    return None


def ieee_document_metadata(page, doi, number, titles, title_key):
    data = ieee_publication_metadata(page, doi, number)
    if data and title_key(data.get('title') or '') in {title_key(title) for title in titles}:
        return data
    return None


def collect_ieee_abstracts(targets, fetch, put, title_key, *, journal_numbers=None):
    journal_numbers = journal_numbers or {}
    for rows in targets.values():
        for row in rows:
            doi = (row.get('doi') or '').lower()
            proceedings_doi = re.fullmatch(r'10\.1109/[^/\s]+\.\d{4}\.(\d{8})', doi)
            number = journal_numbers.get(doi) or (proceedings_doi[1] if proceedings_doi else None)
            if not number:
                continue
            url = f'https://ieeexplore.ieee.org/abstract/document/{number}'
            try:
                page = fetch(url).decode('utf-8', errors='replace')
            except (OSError, RuntimeError) as exc:
                print(f'IEEE Xplore abstract unavailable: {url} ({exc})', flush=True)
                if any(f'HTTP {code}' in str(exc) for code in (403, 418, 429)):
                    return
                continue
            data = ieee_document_metadata(page, doi, number, [row['title']], title_key)
            if not data:
                continue
            text = data.get('abstract')
            if isinstance(text, str) and text.strip() and not text.rstrip().endswith(('…', '...')):
                put(row, text, 'IEEE Xplore 官方摘要', url)


def accv_proceedings_pdf(year, article_url, pdf_url):
    prefix = f'https://openaccess.thecvf.com/content/ACCV{year}/'
    article = re.fullmatch(re.escape(prefix) + r'html/([^/?#]+)\.html', article_url)
    return bool(article and pdf_url == f'{prefix}papers/{article[1]}.pdf')


def collect_accv_proceedings(year, rows, fetch, put, title_key):
    if not rows:
        return
    from bs4 import BeautifulSoup
    if __package__:
        from .abstract_preprints import public_roster
    else:
        from abstract_preprints import public_roster

    def proceedings_roster(names):
        roster = public_roster(names)
        if not roster:
            return ()
        return public_roster([
            ''.join(
                unicodedata.normalize('NFD', char)[0]
                if unicodedata.name(char, '').startswith('LATIN ') else char
                for char in unicodedata.normalize('NFC', name)
            )
            for name in names
        ])

    volume = f'https://openaccess.thecvf.com/ACCV{year}?day=all'
    try:
        index = BeautifulSoup(fetch(volume), 'html.parser')
    except (RuntimeError, OSError) as exc:
        print(f'ACCV {year} proceedings unavailable: {exc}', flush=True)
        return
    links = defaultdict(set)
    article = re.compile(rf'https://openaccess\.thecvf\.com/content/ACCV{year}/html/[^/?#]+\.html')
    for anchor in index.select('dt.ptitle a[href]'):
        url = urljoin(volume, anchor['href'])
        if article.fullmatch(url):
            links[title_key(anchor.get_text())].add(url)
    if not links:
        print(f'ACCV {year}: no main proceedings entries at {volume}', flush=True)
        return

    keyed_rows = [(row, {title_key(title) for title in (row['title'], *row.get('title_aliases', ()))})
                  for row in rows]
    by_title = Counter(key for _, keys in keyed_rows for key in keys)
    for row, keys in keyed_rows:
        listed = keys & links.keys()
        candidates = {url for key in listed for url in links[key]}
        if len(candidates) != 1 or any(by_title[key] != 1 for key in listed):
            continue
        roster = proceedings_roster(row.get('authors'))
        if not roster:
            continue
        url, = candidates
        try:
            page = BeautifulSoup(fetch(url), 'html.parser')
        except (RuntimeError, OSError) as exc:
            print(f'ACCV {year} paper unavailable: {url} ({exc})', flush=True)
            continue
        title = page.select_one('#papertitle')
        authors = [tag['content'] for tag in page.select('meta[name="citation_author"][content]')]
        abstract = page.select_one('#abstract')
        if title and title_key(title.get_text()) in listed and proceedings_roster(authors) == roster and abstract:
            text = abstract.get_text().strip()
            if text and not text.endswith(('…', '...')):
                meta = page.select_one('meta[name="citation_pdf_url"][content]')
                candidates = ([meta['content']] if meta else []) + [a['href'] for a in page.select('a[href$=".pdf"]')]
                for candidate in candidates:
                    try:
                        pdf = urljoin(url, candidate)
                    except ValueError:
                        continue
                    if accv_proceedings_pdf(year, url, pdf):
                        put(row, text, 'CVF 官方论文集', url, pdf_url=pdf)
                        break
                else:
                    put(row, text, 'CVF 官方论文集', url)


def collect_mm_talks(rows, markup, url, label, put, title_key):
    # Industry pages use WordPress headings and paragraphs. Speaker biographies
    # can run to several paragraphs and must never become part of an abstract.
    markup = re.sub(r'<blockquote\b[^>]*>.*?</blockquote>', '<p>Bio:</p>', markup, flags=re.I | re.S)
    paragraphs = re.findall(r'<(?:p|h2|h3)\b[^>]*>(.*?)</(?:p|h2|h3)>', markup, flags=re.I | re.S)
    blocks = [plain(value) for value in paragraphs]
    blocks = [value for value in blocks if value and 'et_pb_' not in value]
    by_title = {title_key(row['title']): row for row in rows}
    for i, heading in enumerate(blocks):
        row = by_title.get(title_key(re.sub(r'^Title\s*:\s*', '', heading, flags=re.I)))
        if not row or len(row['authors']) != 1:
            continue
        tail = blocks[i + 1:]
        boundary = next((j for j, value in enumerate(tail) if re.match(r'(?:Bio(?:sketch)?\s*:|IET #|Title\s*:)', value, re.I)), len(tail))
        start = next((j for j, value in enumerate(tail[:boundary]) if re.match(r'Abstract\s*:', value, re.I)), None)
        if start is None:
            continue
        # Some schedules abbreviate the speaker name but print it in full in the bio.
        identity = ' '.join([*blocks[max(0, i - 2):i], *tail[:start], *tail[boundary:boundary + 1]])
        if title_key(row['authors'][0]) not in title_key(identity):
            continue
        first = re.sub(r'^Abstract\s*:\s*', '', tail[start], flags=re.I)
        abstract = '\n\n'.join(part for part in (first, *tail[start + 1:boundary]) if part)
        put(row, abstract, label, url)


def collect_programs(targets, fetch, put, title_key):
    jobs = []
    icip = targets.get(('icip', 2026), [])
    if icip:
        collect_icip_2026_abstracts(icip, fetch(ICIP_2026_PROGRAM), put, title_key)
    wacv = 'https://wacv.thecvf.com'
    rows = targets.get(('wacv', 2027), [])
    if rows:
        index = json.loads(fetch(wacv + '/static/virtual/data/wacv-2027-orals-posters.json'))
        lookup = {title_key(paper['name']): paper['virtualsite_url'] for paper in index['results']}
        for row in rows:
            href = lookup.get(title_key(row['title']))
            if href and href.startswith('/virtual/2027/poster/'):
                jobs.append((row, wacv + href, 'WACV 官方论文页', r'<div class="abstract-text-inner"[^>]*>(.*?)</div>'))
    rows = targets.get(('bmvc', 2026), [])
    if rows:
        base = 'https://bmvc2026.bmva.org/proceedings/'
        listing = fetch(base).decode()
        lookup = {}
        for tr in re.findall(r'<tr[^>]*>(.*?)</tr>', listing, re.S | re.I):
            title = re.search(r'<strong>(.*?)</strong>', tr, re.S)
            href = re.search(r'href="(https://www.bmva.org/bmvc/2026/proceedings/papers/paper_\d+\.html)"', tr)
            if title and href:
                paper_id = href[1].rsplit('/', 1)[1].removesuffix('.html')
                lookup[int(paper_id.removeprefix('paper_'))] = base + 'papers/' + paper_id + '/'
        for row in rows:
            href = lookup.get(int(row['id'].removeprefix('bmvc-2026-')))
            if href:
                jobs.append((row, href, 'BMVC 官方论文集', r'<p[^>]*>\s*<b>Abstract:</b>(.*?)</p>'))
    for edition in (('cvpr', 2025), ('iccv', 2025), ('icml', 2025)):
        for row in targets.get(edition, []):
            url = row['paper_url']
            if url.startswith('https://openaccess.thecvf.com/content/'):
                jobs.append((row, url, 'CVF 官方论文集', r'<div id="abstract"[^>]*>(.*?)</div>'))
            elif '/virtual/2025/' in url:
                jobs.append((row, url, '会议官方论文页', r'<div class="abstract-text-inner"[^>]*>(.*?)</div>'))
    talks = targets.get(('acmmm', 2025), [])
    if talks:
        for slug, label in (('industry-keynotes', 'ACM MM 官方产业主题报告'), ('industry-expert-talks', 'ACM MM 官方产业专家报告')):
            url = f'https://acmmm2025.org/{slug}/'
            pages = json.loads(fetch(f'https://acmmm2025.org/wp-json/wp/v2/pages?slug={slug}'))
            for page in pages:
                if page['link'] == url:
                    collect_mm_talks(talks, page['content']['rendered'], url, label, put, title_key)
    acmmm = targets.get(('acmmm', 2026), [])
    if acmmm:
        program = 'https://2026.acmmm.org/site/'
        keynote_url = program + 'keynotes.html'
        collect_mm_talks(acmmm, fetch(keynote_url).decode(), keynote_url, 'ACM MM 官方主题报告', put, title_key)
        entries = json.loads(fetch(program + 'program-data.json'))['entries']
        by_title = defaultdict(dict)
        for entry in entries:
            for paper in entry.get('papers', []):
                if paper.get('abstract'):
                    by_title[title_key(paper['title'])][paper['paper_id']] = (paper['abstract'], entry['kind'], entry['id'])
                    # The programme renders P⁵ as P? for this grand-challenge submission.
                    if paper['paper_id'] == 'mgc1101' and 'A P? Framework' in paper['title']:
                        official_key = title_key(paper['title'].replace('A P? Framework', 'A P5 Framework'))
                        for row in acmmm:
                            if title_key(row['title']) == official_key and row['authors'] == paper['authors']:
                                by_title[official_key][paper['paper_id']] = by_title[title_key(paper['title'])][paper['paper_id']]
        for row in acmmm:
            candidates = by_title.get(title_key(row['title']), {})
            if len(candidates) == 1:
                abstract, kind, identity = next(iter(candidates.values()))
                put(row, abstract, 'ACM MM 官方日程', f'{program}technical-programme.html#entry-{kind}-{identity}')
    for year in (2025, 2026, 2027):
        for row in targets.get(('ijcv', year), []):
            doi = row.get('doi')
            if not doi:
                continue
            url = 'https://link.springer.com/article/' + doi
            cache = Path(__file__).resolve().parents[1] / 'library/ijcv' / str(year) / 'raw' / hashlib.sha256(url.encode()).hexdigest()
            if cache.is_file():
                page = cache.read_text()
                identity = re.search(r'<meta name="citation_doi" content="([^"]+)"', page)
                abstract = re.search(r'id="Abs1-content"[^>]*>(.*?)</div>', page, re.S)
                if identity and identity[1].lower() == doi.lower() and abstract:
                    put(row, plain(abstract[1]), 'Springer 官方论文页', url)
            else:
                jobs.append((row, url, 'Springer 官方论文页', r'id="Abs1-content"[^>]*>(.*?)</div>'))
    def fetch_paper(job):
        row, url, label, pattern = job
        try:
            page = fetch(url).decode()
            abstract = re.search(pattern, page, re.S | re.I)
            if abstract:
                put(row, plain(abstract[1]), label, url)
        except (RuntimeError, OSError, ValueError) as exc:
            return str(exc)
        return None
    errors = {}
    with ThreadPoolExecutor(6) as pool:
        for i, error in enumerate(pool.map(fetch_paper, jobs), 1):
            if error:
                errors[error] = errors.get(error, 0) + 1
            if i % 150 == 0:
                print(f'Official paper pages {i}/{len(jobs)}', flush=True)
    if errors:
        print('Official paper fetch errors', errors, flush=True)
