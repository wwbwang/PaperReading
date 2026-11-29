#!/usr/bin/env python3
"""Recover missing abstracts from the public Semantic Scholar bulk search, by DOI and title."""
import argparse
from collections import defaultdict
from datetime import timezone
from email.utils import parsedate_to_datetime
import hashlib
import json
from pathlib import Path
import tempfile
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import ProxyHandler, Request, build_opener

from abstract_backfill import LIBRARY, ROOT, load_targets, save
from abstract_pr import semantic_page
from paper_venues import VENUES

API = 'https://api.semanticscholar.org/graph/v1/paper/search/bulk'
BATCH_API = 'https://api.semanticscholar.org/graph/v1/paper/batch'
FIELDS = 'title,externalIds,abstract,openAccessPdf,publicationDate'


def cooldown_seconds(value):
    if value and value.isdigit():
        return max(1, int(value))
    if value:
        try:
            return max(1, parsedate_to_datetime(value).astimezone(timezone.utc).timestamp() - time.time())
        except (TypeError, ValueError, OverflowError):
            pass
    return 180


def fetch_page(url, cache, cache_only=False, *, ids=None):
    body = json.dumps({'ids': ids}).encode() if ids is not None else None
    key = url.encode() + (b'\n' + body if body else b'')
    file = cache / hashlib.sha256(key).hexdigest()
    cooldown = cache / 'retry-after'
    cached = file.is_file()
    if cached:
        result = file.read_bytes()
    else:
        if cache_only or (cooldown.exists() and float(cooldown.read_text()) > time.time()):
            return None
        headers = {'User-Agent': 'PaperReading/1.0 (public scholarly metadata)', 'Accept': 'application/json'}
        if body:
            headers['Content-Type'] = 'application/json'
        req = Request(url, data=body, headers=headers)
        opener = build_opener(ProxyHandler({}))
        for delay in (2, 4, None):
            try:
                with opener.open(req, timeout=45) as response:
                    result = response.read()
                break
            except HTTPError as exc:
                if exc.code == 429:
                    cooldown.write_text(str(time.time() + cooldown_seconds(exc.headers.get('Retry-After'))))
                    return None
                raise
            except (URLError, TimeoutError):
                if delay is None:
                    raise
                time.sleep(delay)
    page = json.loads(result)
    if ids is not None:
        if not isinstance(page, list) or len(page) != len(ids):
            raise ValueError('Unexpected Semantic Scholar DOI batch')
        page = {'data': [paper for paper in page if paper is not None]}
    elif not isinstance(page.get('data'), list):
        raise ValueError('Unexpected Semantic Scholar response')
    if not cached:
        with tempfile.NamedTemporaryFile(dir=cache, delete=False) as output:
            output.write(result)
            temporary = Path(output.name)
        temporary.replace(file)
        time.sleep(2)
    return page


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--venues', nargs='+', choices=VENUES, required=True)
    parser.add_argument('--years', nargs='+', type=int, required=True)
    parser.add_argument('--cache', type=Path, default=ROOT/'.runtime/semantic-scholar')
    parser.add_argument('--cache-only', action='store_true', help='Replay saved pages without contacting the provider')
    parser.add_argument('--exact-doi', action='store_true', help='Fetch only the DOIs missing abstracts in the local library')
    args = parser.parse_args()
    args.cache.mkdir(parents=True, exist_ok=True)
    targets = load_targets({f'{venue}/{year}' for venue in args.venues for year in args.years})
    saved = defaultdict(dict)

    def emit(row, abstract, source, url):
        saved[row['venue'],row['year']][row['id']] = dict(id=row['id'], title=row['title'], abstract=abstract,
                                                          abstract_source=source, abstract_url=url)

    try:
        for venue in args.venues:
            lookup = {p['doi'].lower():p for year in args.years for p in targets.get((venue,year),[]) if p.get('doi')}
            if not lookup:
                continue
            if args.exact_doi:
                ids = ['DOI:' + doi for doi in sorted(lookup)]
                url = BATCH_API + '?' + urlencode({'fields': FIELDS})
                for start in range(0, len(ids), 200):
                    batch = ids[start:start + 200]
                    page = fetch_page(url, args.cache, args.cache_only, ids=batch)
                    if page is None:
                        print(f'{venue}: DOI batch not available; resume after the provider cooldown.', flush=True)
                        break
                    semantic_page(lookup, page, emit)
                    print(f'{venue}: checked {start + len(batch)}/{len(ids)} DOIs.', flush=True)
                continue
            params = {'venue':VENUES[venue][2], 'year':f'{min(args.years)}-{max(args.years)}', 'fields':FIELDS}
            seen = set()
            while True:
                page = fetch_page(API + '?' + urlencode(params), args.cache, args.cache_only)
                if page is None:
                    print(f'{venue}: no cached continuation; resume after the provider cooldown.', flush=True)
                    break
                semantic_page(lookup, page, emit)
                token = page.get('token')
                if not token:
                    break
                if token in seen:
                    raise ValueError('Repeated page token in Semantic Scholar results')
                seen.add(token)
                params['token'] = token
    finally:
        save(LIBRARY/'abstracts', saved)
        print('Matched abstracts', {f'{v}/{y}':len(r) for (v,y),r in saved.items()}, flush=True)


if __name__ == '__main__':
    main()
