"""Resolve author preprint abstracts from a pinned public arXiv metadata snapshot."""
from collections import defaultdict
import re

# Cornell's public arXiv metadata, mirrored by Hugging Face librarians.
SNAPSHOT = 'https://huggingface.co/datasets/librarian-bots/arxiv-metadata-snapshot/tree/c428226b689a0e17db2cd55265133b9eca15d97f'


def collect_preprints(targets, directory, put, title_key, author_keys, links=None):
    """Collect publication-linked versions into the ordinary abstract overlay.

    The standalone Cornell snapshot runner additionally writes independent author versions.
    Keep the legacy arguments for callers sharing this interface with the Atom collector.
    """
    if __package__:
        from .abstract_arxiv_snapshot import records, scan
    else:
        from abstract_arxiv_snapshot import records, scan
    linked, _, _ = scan(targets, records(directory), links=links)
    for edition, rows in targets.items():
        for paper in rows:
            entry = linked.get(edition, {}).get(paper['id'])
            if entry:
                put(paper, entry['abstract'], entry['abstract_source'], entry['abstract_url'])


def arxiv_versions(ids, fetch, batch_size=30):
    """Yield versioned metadata from the official Atom API."""
    from time import sleep
    from urllib.parse import urlencode
    from xml.etree import ElementTree
    ids = sorted(set(ids))
    ns = {'a':'http://www.w3.org/2005/Atom', 'x':'http://arxiv.org/schemas/atom'}
    for offset in range(0, len(ids), batch_size):
        if offset:
            sleep(3)
        batch = ids[offset:offset + batch_size]
        params = {'id_list': ','.join(batch), 'max_results': batch_size}
        feed = ElementTree.fromstring(fetch('https://export.arxiv.org/api/query?' + urlencode(params)))
        for entry in feed.findall('a:entry', ns):
            url = entry.findtext('a:id', '', ns).replace('http://', 'https://', 1)
            match = re.fullmatch(r'https://arxiv\.org/abs/(\d{4}\.\d{4,5})v\d+', url)
            if not match or match[1] not in batch:
                continue
            doi = entry.findtext('x:doi', '', ns).strip().lower()
            title = ' '.join(entry.findtext('a:title', '', ns).split())
            names = [a.text for a in entry.findall('a:author/a:name', ns) if a.text]
            text = ' '.join(entry.findtext('a:summary', '', ns).split())
            yield match[1], url, doi, title, names, text, entry.findtext('x:journal_ref', '', ns), entry.findtext('x:comment', '', ns)


def collect_linked_api(targets, links, fetch, put, title_key, author_keys):
    """Resolve the latest version from the official Atom API when deposits postdate the snapshot."""
    by_id = defaultdict(list)
    for rows in targets.values():
        for paper in rows:
            ident = links.get((paper.get('doi') or '').lower())
            if ident:
                by_id[ident].append(paper)
    for ident, url, doi, title, names, text, _, _ in arxiv_versions(by_id, fetch):
        for paper in by_id[ident]:
            if doi and doi != (paper.get('doi') or '').lower():
                continue
            if title_key(title) == title_key(paper['title']):
                identity = '题名'
            elif names and len(names) == len(paper['authors']) == len(author_keys(names)) and author_keys(names) == author_keys(paper['authors']):
                identity = '全部作者'
            else:
                continue
            if len(text.split()) >= 20:
                put(paper, text, f'arXiv 作者预印本（出版 DOI 关联至该 arXiv ID，{identity}已核对）', url)


def public_roster(names):
    """A complete author multiset, retaining full names and ignoring name order and punctuation."""
    import unicodedata
    if not isinstance(names, (tuple, list)) or not names:
        return ()
    roster = []
    for name in names:
        if not isinstance(name, str):
            return ()
        tokens = re.findall(r"[^\W_]+", unicodedata.normalize("NFKC", name).casefold())
        if (not tokens or "anonymous" in tokens or "others" in tokens or tokens == ["authors"] or
                ("et" in tokens and "al" in tokens) or "…" in name or "..." in name):
            return ()
        if tokens and all(len(token) <= 1 for token in tokens):
            return ()
        if any(character.isdigit() for character in name):
            # Affiliation superscripts or profile disambiguators need upstream
            # source-specific interpretation before they can establish identity.
            return ()
        roster.append(tuple(sorted(tokens)))
    return tuple(sorted(roster))


def roster_signature(names):
    import hashlib
    import json
    roster = public_roster(names)
    if not roster:
        return ""
    return hashlib.sha256(json.dumps(roster, ensure_ascii=False).encode()).hexdigest()


def apply_author_preprints(venue, year, papers, directory=None):
    """Replay the separately sourced author versions without changing the formal abstract or author list."""
    from pathlib import Path
    if __package__:
        from .abstract_backfill import LIBRARY, read_entries, title_key
    else:
        from abstract_backfill import LIBRARY, read_entries, title_key
    root = Path(directory) if directory is not None else LIBRARY / 'abstracts' / 'author-preprints'
    data = {entry['id']: entry for entry in read_entries(root / f'{venue}-{year}.jsonl')}
    changed = 0
    fields = ('preprint_abstract', 'preprint_source', 'preprint_url')
    for paper in papers:
        entry = data.get(paper['id'])
        url = entry.get('preprint_url', '') if entry else ''
        valid = (
            entry and not (paper.get('abstract') or '').strip()
            and title_key(paper.get('title') or '') == title_key(entry['title'])
            and all(entry.get(field) for field in fields)
            and (url.startswith('https://arxiv.org/abs/')
                 or re.fullmatch(r'https://openreview\.net/forum\?id=[A-Za-z0-9_-]{10}', url)
                 or re.fullmatch(r'https://zenodo\.org/records/[1-9][0-9]*', url))
            and public_roster(paper.get('authors'))
            and (not entry.get('author_roster_hash') or entry['author_roster_hash'] == roster_signature(paper['authors']))
        )
        if valid:
            if any(paper.get(field) != entry[field] for field in fields):
                paper.update({field: entry[field] for field in fields})
                changed += 1
        elif any(field in paper for field in fields):
            for field in fields:
                paper.pop(field, None)
            changed += 1
    return changed
