#!/usr/bin/env python3
"""Match local paper records to the public, versioned Cornell arXiv metadata download.

For example, --snapshot /var/tmp/paperreading-public/arxiv/cornell-arxiv-v313.zip scans the
2026-11-21 release at https://www.kaggle.com/datasets/Cornell-University/arxiv/versions/313.
A JSONL metadata file or the parquet snapshot directory accepted by abstract_preprints is also supported.
"""

import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
import re
import tempfile
import unicodedata
from zipfile import ZipFile

if __package__:
    from .abstract_backfill import LIBRARY, load_targets, read_entries, save, title_key
    from .abstract_preprints import public_roster, roster_signature
else:
    from abstract_backfill import LIBRARY, load_targets, read_entries, save, title_key
    from abstract_preprints import public_roster, roster_signature


PUBLISHED = re.compile(r"10\.\d{4,9}/[-._;()/:a-z0-9]+", re.I)
ARXIV = re.compile(r"(?:\d{4}\.\d{4,5}|[a-z-]+(?:\.[A-Z]{2})?/\d{7})", re.I)
TITLE_CLEAN = re.compile(r"[^a-z0-9]+")
SNAPSHOT_PREPRINT_SOURCE = '作者预印本摘要（同题、全体作者）'
VENUES = {
    "accv": r"accv|asian conference on computer vision",
    "acmmm": r"acm\s*(?:mm|multimedia)|acm international conference on multimedia",
    "cvpr": r"cvpr|conference on computer vision and pattern recognition",
    "iccv": r"iccv|international conference on computer vision",
    "eccv": r"eccv|european conference on computer vision",
    "icml": r"icml|international conference on machine learning",
    "iclr": r"iclr|international conference on learning representations",
    "neurips": r"neurips|nips|neural information processing systems",
    "aaai": r"aaai|aaai conference on artificial intelligence",
    "ijcai": r"ijcai|international joint conference on artificial intelligence",
    "icassp": r"icassp|international conference on acoustics,? speech,? and signal processing",
    "icip": r"icip|international conference on image processing",
    "wacv": r"wacv|winter conference on applications of computer vision",
    "ntire": r"ntire|new trends in image restoration and enhancement",
    "bmvc": r"bmvc|british machine vision conference",
    "siggraph": r"siggraph",
    "pr": r"pattern recogni(?:tion|t)\b(?!\s+letters)",
    "ijcv": r"ijcv|international journal of computer vision",
    "tip": r"transactions on image processing",
    "tmm": r"tmm|transactions on multimedia",
    "tcsvt": r"transactions on circuits and systems for video technology",
    "tpami": r"t[ -]?pami|transactions on pattern analysis and machine intelligence",
    "tci": r"transactions on computational imaging",
}
CONFERENCE = tuple(v for v in VENUES if v not in {"pr", "ijcv", "tip", "tmm", "tcsvt", "tpami", "tci"})
KNOWN_EVENT = re.compile(r"\b(?:" + "|".join(VENUES[v] for v in CONFERENCE) + r")\b", re.I)
JOINED_EDITION = re.compile(r"\b(?:" + "|".join(VENUES[v] for v in CONFERENCE) + r")(?=(?:20)?\d{2}\b)", re.I)
DECLARATION = re.compile(
    r"\b(?:accepted|submitted|published|presented|appearing|to appear|in press)\s+(?:as\s+(?:an?\s+)?\w+\s+)?(?:at|in|to|by|for|by the)\s+\S|\b(?:journal|conference|proceedings|workshop) version\b",
    re.I,
)
NUMBER = re.compile(r"(?<!\d)1\d{5}(?!\d)")


def of_title(value):
    if value and value.isascii() and "&" not in value and "<" not in value:
        return TITLE_CLEAN.sub("", value.lower())
    return title_key(value or "")


def published_dois(value):
    found = set()
    for d in PUBLISHED.findall(value or ""):
        d = d.lower().rstrip(".,;")
        while d.endswith(")") and d.count(")") > d.count("("):
            d = d[:-1]
        if not d.startswith("10.48550/arxiv."):
            found.add(d)
    return found


def latin_roster(roster):
    """Compare accent variants without dropping words, initials or non-Latin marks."""
    def token_key(token):
        if not all('LATIN' in unicodedata.name(c, '') for c in token):
            return token
        return ''.join(c for c in unicodedata.normalize('NFD', token) if not unicodedata.combining(c))
    names = [tuple(sorted(token_key(t) for t in name)) for name in roster]
    return tuple(sorted(names)) if len(set(names)) == len(names) else ()


def same_doi_authors(official, parsed):
    """Confirm every family and full first name; a DOI permits an omitted or initialed middle name."""
    if not public_roster(official) or len(official) != len(parsed):
        return False

    def tokens(value):
        return tuple(re.findall(r"[^\W_]+", value.casefold()))

    def compatible(reference, parts):
        if len(parts) < 2 or not parts[0] or not parts[1] or any(parts[2:]):
            return False
        family, given = tokens(parts[0]), tokens(parts[1])
        if not family or not given or len(given[0]) < 2:
            return False
        if reference[-len(family) :] != family or reference[0] != given[0]:
            return False
        middle = reference[1 : -len(family)]
        rest = given[1:]
        if middle and rest and len(middle) != len(rest):
            return False
        return all(a == b or (a[0] == b[0] and min(len(a), len(b)) == 1) for a, b in zip(middle, rest))

    # Each person must have exactly one counterpart, and every counterpart must be used once.
    matches = [[i for i, author in enumerate(official) if compatible(tokens(author), parts)] for parts in parsed]
    return all(len(row) == 1 for row in matches) and len({row[0] for row in matches}) == len(official)


def records(path):
    if path.is_dir():
        import pyarrow.parquet as pq

        fields = ['id', 'title', 'doi', 'journal-ref', 'comments', 'versions', 'authors_parsed', 'abstract']
        for shard in sorted(path.glob('*.parquet')):
            for batch in pq.ParquetFile(shard).iter_batches(columns=fields, batch_size=4096):
                yield from batch.to_pylist()
    elif path.suffix.lower() == '.zip':
        with ZipFile(path) as archive:
            entries = [e for e in archive.namelist() if Path(e).name == 'arxiv-metadata-oai-snapshot.json']
            if len(entries) != 1:
                raise ValueError('Expected one arxiv-metadata-oai-snapshot.json in the Cornell archive')
            with archive.open(entries[0]) as source:
                for line in source:
                    yield json.loads(line)
    else:
        with path.open('rb') as source:
            for line in source:
                yield json.loads(line)


def include_recent_records(stream, updates):
    """Replay newer public arXiv metadata between bulk releases; a later archive version wins."""
    def version(row):
        history = row.get('versions') or []
        value = history[-1].get('version', '') if history else ''
        return int(value[1:]) if re.fullmatch(r'v[1-9]\d*', value) else 0

    pending = {row['id']: row for row in sorted(updates, key=version)}
    for row in stream:
        recent = pending.pop(row.get('id'), None)
        if recent and version(recent) > version(row):
            row = recent
        yield row
    yield from pending.values()


def conference_years(event, text):
    """Years attached to the venue in forms such as 'ACCV ’26', '(ACCV) 2026' or '2026 ACCV'."""
    following = re.findall(event.pattern + r"[\s,)('’\-]{0,4}((?:20)?\d{2})\b", text, re.I)
    preceding = re.findall(r"\b(20\d{2})\s+" + event.pattern, text, re.I)
    return {int(year[-2:]) for year in following + preceding}


def has_conflict(paper, ref, comments):
    ref = JOINED_EDITION.sub(r'\g<0> ', ref)
    comments = JOINED_EDITION.sub(r'\g<0> ', comments)
    venue = paper['venue']
    target = re.compile(r"\b(?:" + VENUES.get(venue, re.escape(venue)) + r")\b", re.I)
    current = target.search(ref or comments)
    if ref.strip() and not target.search(ref):
        return True
    if venue in {'accv', 'cvpr'} and re.search(r'\bworkshops?\b', ref + ' ' + comments, re.I):
        return True
    if venue == 'cvpr' and re.search(r'\b(?:ntire|cvprw)\b', ref + ' ' + comments, re.I):
        return True
    events = list(KNOWN_EVENT.finditer(comments))
    if any(not target.fullmatch(m.group()) for m in events):
        return True
    if DECLARATION.search(comments) and not current:
        return True
    if current and venue in CONFERENCE:
        text = ref + ' ' + comments
        target_year = int(paper['year'])
        # Year markers right next to the identified conference have priority over
        # incidental years in comments (e.g. a subsequently added benchmark).
        adjacent = conference_years(target, ref) | conference_years(target, comments)
        if adjacent:
            return adjacent != {target_year % 100}
        years = {int(v) for v in re.findall(r"\b20\d{2}\b", text)}
        if years and target_year not in years:
            return True
    return False


def scan(targets, stream, links=None):
    by_doi = defaultdict(list)
    by_title = defaultdict(list)
    by_article = defaultdict(list)
    by_external_id = defaultdict(list)
    links = links or {}
    for group in targets.values():
        for paper in group:
            for title in {of_title(value) for value in (paper['title'], *paper.get('title_aliases', ()))} - {''}:
                by_title[title].append(paper)
            doi = (paper.get('doi') or '').lower()
            if doi:
                by_doi[doi].append(paper)
                if doi in links:
                    by_external_id[links[doi]].append(paper)
            if paper['venue'] == 'pr' and re.fullmatch(r'10\.1016/j\.patcog\.\d{4}\.1\d{5}', doi):
                by_article[doi.rsplit('.', 1)[1]].append(paper)
    hits = defaultdict(dict)
    title_and_roster_ids = defaultdict(set)
    diagnostics = Counter()
    for row in stream:
        diagnostics['records'] += 1
        ref = row.get('journal-ref') or ''
        doi_field = row.get('doi') or ''
        title = of_title(row.get('title') or '')
        candidates = list(by_title.get(title, ()))
        candidates.extend(by_external_id.get(row.get('id'), ()))
        dois = published_dois(doi_field)
        refs = published_dois(ref) if '10.' in ref else set()
        for d in dois | refs:
            candidates.extend(by_doi.get(d, ()))
        pr_reference = bool(re.match(r'^\s*(?:[Ii]n\s+)?(?:[Pp]attern [Rr]ecogni(?:tion|t)\b)(?!\s+[Ll]etters)', ref))
        articles = set(NUMBER.findall(ref)) if pr_reference else set()
        for number in articles:
            candidates.extend(by_article.get(number, ()))
        if not candidates:
            continue
        diagnostics['candidate_records'] += 1
        ident = row.get('id') or ''
        versions = row.get('versions') or []
        if (
            not ARXIV.fullmatch(ident)
            or not versions
            or not re.fullmatch(r'v[1-9]\d*', versions[-1].get('version') or '')
        ):
            continue
        ref = JOINED_EDITION.sub(r'\g<0> ', ref)
        comments = JOINED_EDITION.sub(r'\g<0> ', row.get('comments') or '')
        if re.search(r'\bwithdrawn\b|\bretracted\b', comments, re.I):
            continue
        text = ' '.join((row.get('abstract') or '').split())
        if len(text.split()) < 20:
            continue
        named = [' '.join(part for part in name if part) for name in row.get('authors_parsed') or []]
        roster = public_roster(named)
        for p in {(p['venue'], p['year'], p['id']): p for p in candidates}.values():
            official = public_roster(p.get('authors'))
            same_title = bool(title and any(title == of_title(value)
                                           for value in (p['title'], *p.get('title_aliases', ()))))
            same_authors = bool(official and official == roster)
            if same_title and not same_authors and set(official).intersection(roster):
                spelling = latin_roster(official)
                same_authors = bool(spelling and spelling == latin_roster(roster))
            key = (p['venue'], p['year'], p['id'])
            if same_title and same_authors:
                title_and_roster_ids[key].add(ident)
            doi = (p.get('doi') or '').lower()
            if (dois | refs) - {doi}:
                diagnostics['other_doi'] += 1
                continue
            doi_match = bool(doi and doi in (dois | refs))
            same_article = p['venue'] == 'pr' and doi.rsplit('.', 1)[-1] in articles
            match = ''
            if not same_title and re.match(r'^(?:corrigendum|correction|erratum|retraction)\b', p['title'], re.I):
                continue
            if doi_match and (same_title or same_authors):
                match = '出版 DOI 与题名或全体作者已核对'
            elif doi_match and same_doi_authors(p.get('authors'), row.get('authors_parsed') or []):
                match = '出版 DOI 及全体作者姓与名已核对，题名有更新'
            elif doi and links.get(doi) == ident and (same_title or same_authors):
                match = '出版 DOI 关联至该 arXiv ID，题名或全体作者已核对'
            elif same_article and (same_title or same_authors):
                match = '期刊、文章编号与题名或全体作者已核对'
            elif same_title and same_authors and not has_conflict(p, ref, comments):
                if re.search(r'withdraw|reject', p.get('status') or '', re.I) and re.search(
                    r'\b(?:accepted|published|presented|to appear)\b', ref + ' ' + comments, re.I
                ):
                    continue
                match = 'same_authors'
                if p['venue'] in CONFERENCE:
                    event = re.compile(r'\b(?:' + VENUES[p['venue']] + r')\b', re.I)
                    year = int(p['year']) % 100
                    if year in conference_years(event, ref) or (
                        year in conference_years(event, comments)
                        and re.search(r'\b(?:accepted|published|presented|to appear)\b', comments, re.I)
                    ):
                        match = '同题、全体作者及公开会议年份已核对'
            if match:
                url = 'https://arxiv.org/abs/' + ident + versions[-1]['version']
                hits[key][ident] = (p, match, text, url)
    strong = defaultdict(dict)
    independent = defaultdict(dict)
    weak_ids = defaultdict(set)
    for key, options in hits.items():
        for ident, (p, kind, _, _) in options.items():
            if kind == 'same_authors':
                weak_ids[ident].add((p.get('doi') or '').lower() or key)
    for key, options in hits.items():
        bound = {identifier: match for identifier, match in options.items() if match[1] != 'same_authors'}
        if bound:
            options = bound
        elif len(title_and_roster_ids[key]) != 1:
            diagnostics['ambiguous_preprints'] += 1
            continue
        if len(options) != 1:
            diagnostics['ambiguous_preprints'] += 1
            continue
        ident, (p, kind, text, url) = next(iter(options.items()))
        edition = (p['venue'], p['year'])
        if kind == 'same_authors':
            if len(weak_ids[ident]) != 1:
                diagnostics['ambiguous_local_paper'] += 1
                continue
            independent[edition][p['id']] = {
                'id': p['id'],
                'title': p['title'],
                'author_roster_hash': roster_signature(p['authors']),
                'preprint_abstract': text,
                'preprint_source': SNAPSHOT_PREPRINT_SOURCE,
                'preprint_url': url,
            }
        else:
            strong[edition][p['id']] = {
                'id': p['id'],
                'title': p['title'],
                'abstract': text,
                'abstract_source': 'arXiv 作者预印本（' + kind + '）',
                'abstract_url': url,
            }
    return strong, independent, diagnostics


def save_independent(directory, targets, independent):
    """Replace scanned entries while preserving versions verified through other sources."""
    import fcntl
    import hashlib

    directory.mkdir(parents=True, exist_ok=True)
    locks = LIBRARY.parent / '.runtime' / 'abstract-locks'
    locks.mkdir(parents=True, exist_ok=True)
    for edition, papers in targets.items():
        path = directory / f'{edition[0]}-{edition[1]}.jsonl'
        new = independent.get(edition, {})
        if not path.exists() and not new:
            continue
        lock = locks / hashlib.sha256(str(path.resolve()).encode()).hexdigest()
        with lock.open('a') as stream:
            fcntl.flock(stream, fcntl.LOCK_EX)
            previous = {r['id']: r for r in read_entries(path)}
            current = {r['id'] for r in papers}
            updated = dict(new)
            # A title/roster scan cannot invalidate a version matched by other evidence.
            updated.update({
                key: row for key, row in previous.items()
                if key not in current or row.get('preprint_source') != SNAPSHOT_PREPRINT_SOURCE
            })
            if updated == previous:
                continue
            with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=directory, delete=False) as out:
                tmp = Path(out.name)
                try:
                    for key in sorted(updated):
                        out.write(json.dumps(updated[key], ensure_ascii=False, separators=(',', ':')) + '\n')
                    out.close()
                    tmp.chmod(0o644)
                    tmp.replace(path)
                finally:
                    tmp.unlink(missing_ok=True)


def discard_other_publications(independent, targets, library=LIBRARY):
    """An author version shared by different published records needs stronger attribution."""
    if not any(independent.values()):
        return
    if __package__:
        from .paper_keywords import public_author_names
    else:
        from paper_keywords import public_author_names
    candidates = defaultdict(list)
    for edition, papers in targets.items():
        for paper in papers:
            row = independent.get(edition, {}).get(paper['id'])
            if row:
                candidates[of_title(row['title'])].append((edition, row, paper.get('doi'), latin_roster(public_roster(paper['authors']))))
    for meta in json.loads((library / 'catalog.json').read_text())['datasets']:
        if not meta.get('author_count'):
            continue
        edition = meta['venue'], meta['year']
        path = library / edition[0] / str(edition[1]) / 'papers.jsonl'
        mirror = library.parent / f'iclr{edition[1]}' / 'raw/papercopilot.json'
        if path.is_file():
            with path.open() as source:
                check_records(edition, map(json.loads, source), candidates, independent, public_author_names)
        elif edition[0] == 'iclr' and mirror.is_file():
            with mirror.open() as source:
                check_records(edition, json.load(source), candidates, independent, public_author_names)


def check_records(edition, rows, candidates, independent, public_author_names):
    for paper in rows:
        matches = candidates.get(of_title(paper.get('title') or ''))
        if not matches or re.search(r'reject|withdraw', paper.get('status') or '', re.I):
            continue
        names = public_author_names(paper.get('authors') or paper.get('author'))
        signature = roster_signature(names)
        spelling = latin_roster(public_roster(names))
        identity = paper.get('openreview_forum') or paper.get('id')
        for original, row, doi, original_spelling in matches:
            if (edition, identity) == (original, row['id']) or (doi and doi == paper.get('doi')):
                continue
            if row['author_roster_hash'] == signature or (spelling and spelling == original_spelling):
                independent[original].pop(row['id'], None)


def download(version, directory):
    from shutil import copyfileobj
    from urllib.request import Request, urlopen

    directory.mkdir(parents=True, exist_ok=True)
    dest = directory / f'cornell-arxiv-v{version}.zip'
    if dest.exists():
        return dest
    url = f'https://www.kaggle.com/api/v1/datasets/download/Cornell-University/arxiv?datasetVersionNumber={version}'
    with tempfile.NamedTemporaryFile(dir=directory, delete=False) as out:
        tmp = Path(out.name)
        try:
            with urlopen(
                Request(url, headers={'User-Agent': 'PaperReading/1.0 (public academic metadata)'}), timeout=60
            ) as response:
                copyfileobj(response, out, 4 * 1024 * 1024)
            out.close()
            with ZipFile(tmp) as archive:
                if sum(Path(n).name == 'arxiv-metadata-oai-snapshot.json' for n in archive.namelist()) != 1:
                    raise ValueError('Not a Cornell arXiv metadata archive')
            tmp.replace(dest)
        finally:
            tmp.unlink(missing_ok=True)
    return dest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument('--snapshot', type=Path)
    source.add_argument('--download-version', type=int)
    parser.add_argument('--cache-directory', type=Path, default=Path('/var/tmp/paperreading-public/arxiv'))
    parser.add_argument('--editions', nargs='+', help='Limit the scan to venue/year pairs')
    parser.add_argument('--output', type=Path, default=LIBRARY / 'abstracts')
    args = parser.parse_args()
    snapshot = args.snapshot or download(args.download_version, args.cache_directory)
    targets = load_targets(args.editions)
    updates = (row for venue, year in targets
               for row in read_entries(LIBRARY / 'abstracts/arxiv-updates' / f'{venue}-{year}.jsonl'))
    strong, independent, counts = scan(targets, include_recent_records(records(snapshot), updates))
    discard_other_publications(independent, targets)
    save(args.output, strong)
    save_independent(args.output / 'author-preprints', targets, independent)
    print(dict(counts))
    for key in sorted(targets):
        print(
            f'{key[0]}/{key[1]}: '
            + str(len(strong.get(key, {})))
            + ' publication-linked, '
            + str(len(independent.get(key, {})))
            + ' independent author versions'
        )


if __name__ == '__main__':
    main()
