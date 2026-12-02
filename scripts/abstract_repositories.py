"""Look up scholarly deposits by publication DOI or verified conference metadata."""
from collections import defaultdict
import json
import re
from time import sleep
from urllib.parse import urlencode
from xml.etree import ElementTree


def openalex_arxiv_ids(work):
    ids = set()
    for location in work.get('locations') or []:
        for field in ('landing_page_url', 'pdf_url'):
            url = location.get(field) or ''
            found = re.fullmatch(
                r'https?://(?:www\.)?(?:arxiv\.org/(?:pdf|abs)/|doi\.org/10\.48550/arxiv\.)(\d{4}\.\d{4,5})(?:v\d+)?(?:\.pdf|/)?',
                url, re.I)
            if found:
                ids.add(found[1])
    return ids


def deposit_links(targets, fetch, title_key):
    by_doi = defaultdict(list)
    for rows in targets.values():
        for row in rows:
            if row.get('doi'):
                by_doi[row['doi'].lower()].append(row)
    ids = sorted(by_doi)
    links = defaultdict(set)
    for offset in range(0, len(ids), 45):
        batch = ids[offset:offset + 45]
        query = {'filter': 'doi:' + '|'.join(batch), 'select': 'doi,locations', 'per_page': 100}
        works = json.loads(fetch('https://api.openalex.org/works?' + urlencode(query)))['results']
        for work in works:
            doi = (work.get('doi') or '').removeprefix('https://doi.org/').lower()
            links[doi].update(openalex_arxiv_ids(work))
        params = {'filter': 'ids.doi:' + '|'.join(batch), 'select': 'pids,mainTitle', 'page_size': 100}
        records = json.loads(fetch('https://api.openaire.eu/graph/v4/research-products?' + urlencode(params)))['results']
        for work in records:
            pids = work.get('pids') or []
            arxiv = {p['value'] for p in pids if p.get('scheme', '').lower() == 'arxiv' and re.fullmatch(r'\d{4}\.\d{4,5}', p['value'])}
            for pid in pids:
                doi = pid['value'].lower()
                if pid.get('scheme') == 'doi' and any(title_key(r['title']) == title_key(work['mainTitle']) for r in by_doi.get(doi, [])):
                    links[doi].update(arxiv)
        if offset % 450 == 0:
            print(f'Repository links {min(offset + 45, len(ids))}/{len(ids)}', flush=True)
    return {doi: next(iter(arxiv)) for doi, arxiv in links.items() if len(arxiv) == 1}


def accv_hal_abstracts(year, papers, fetch, put, title_key):
    """Match conference deposits to the public program before proceedings DOIs exist."""
    from datetime import datetime, timezone
    if __package__:
        from .abstract_arxiv_snapshot import latin_roster
        from .abstract_preprints import public_roster
    else:
        from abstract_arxiv_snapshot import latin_roster
        from abstract_preprints import public_roster

    targets = defaultdict(list)
    for paper in papers:
        roster = latin_roster(public_roster(paper.get('authors')))
        if not paper.get('doi') and roster:
            targets[title_key(paper['title']), roster].append(paper)
    if not targets:
        return

    today = datetime.now(timezone.utc).date().isoformat()
    params = {'q': '(conferenceTitle_t:ACCV OR conferenceTitle_t:"Asian Conference on Computer Vision")',
              'fq': f'docType_s:COMM AND conferenceStartDateY_i:{year} AND submittedDate_tdate:[* TO {today}T23:59:59Z]',
              'fl': 'docType_s,conferenceTitle_s,conferenceStartDateY_i,title_s,authFullName_s,en_abstract_s,halId_s,version_i',
              'sort': 'halId_s asc', 'rows': 100, 'start': 0, 'wt': 'json'}
    deposits = defaultdict(dict)
    while True:
        result = json.loads(fetch('https://api.archives-ouvertes.fr/search/?' + urlencode(params)))['response']
        for record in result['docs']:
            venue = re.sub(r'Asian Conference on Computer Vision', 'ACCV', record.get('conferenceTitle_s', ''), flags=re.I)
            venue = re.sub(rf'\b(?:\d+(?:st|nd|rd|th)|{year})\b', '', venue, flags=re.I)
            title = record.get('title_s') or []
            abstract = record.get('en_abstract_s') or []
            roster = latin_roster(public_roster(record.get('authFullName_s')))
            identity, version = record.get('halId_s', ''), record.get('version_i')
            if (record.get('docType_s') != 'COMM' or record.get('conferenceStartDateY_i') != year
                    or set(re.findall(r'\w+', venue.casefold())) != {'accv'}
                    or len(title) != 1 or len(abstract) != 1 or not abstract[0].strip()
                    or not re.fullmatch(r'hal-\d+', identity) or type(version) is not int or version < 1):
                continue
            key = title_key(title[0]), roster
            if key in targets:
                deposits[key][f'https://hal.science/{identity}v{version}'] = abstract[0]
        params['start'] += len(result['docs'])
        if not result['docs'] or params['start'] >= result['numFound']:
            break
    for key, sources in deposits.items():
        if len(sources) == len(targets[key]) == 1:
            url, abstract = next(iter(sources.items()))
            put(targets[key][0], abstract, 'HAL 公开存档（会议作者稿，题名与完整署名匹配）', url)


def pubmed_abstracts(dois, fetch):
    api = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/"
    params = {"db": "pubmed", "term": " OR ".join(f'"{doi}"[AID]' for doi in dois),
              "retmode": "json", "retmax": 100, "tool": "paperreading"}
    search = json.loads(fetch(api + "esearch.fcgi?" + urlencode(params)))["esearchresult"]
    ids = search["idlist"]
    if not ids:
        return
    sleep(0.35)
    params = {"db": "pubmed", "id": ",".join(ids), "retmode": "xml", "tool": "paperreading"}
    articles = ElementTree.fromstring(fetch(api + "efetch.fcgi?" + urlencode(params)))
    for record in articles.findall("PubmedArticle"):
        article = record.find("MedlineCitation/Article")
        pmid = record.findtext("MedlineCitation/PMID", "")
        doi = record.findtext("PubmedData/ArticleIdList/ArticleId[@IdType='doi']", "")
        if article is None or pmid not in ids or not doi:
            continue
        title = article.find("ArticleTitle")
        if title is None:
            continue
        sections = ["".join(part.itertext()).strip() for part in article.findall("Abstract/AbstractText")]
        yield doi, ["".join(title.itertext())], ["\n\n".join(filter(None, sections))], f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/"


def archive_abstracts(targets, fetch, put, title_key, plain, archive):
    """Get labelled abstracts from records matching a DOI or an ACCV program entry."""
    if archive == 'hal':
        for (venue, year), rows in targets.items():
            if venue == 'accv':
                accv_hal_abstracts(year, rows, fetch, put, title_key)
    by_doi = defaultdict(list)
    for rows in targets.values():
        for paper in rows:
            if paper.get('doi'):
                by_doi[paper['doi'].lower()].append(paper)
    dois = sorted(by_doi)
    for offset in range(0, len(dois), 45):
        batch = dois[offset:offset + 45]
        if archive == 'hal':
            params = {'q': 'doiId_s:(' + ' OR '.join('"' + d + '"' for d in batch) + ')',
                      'fl': 'doiId_s,title_s,en_abstract_s,uri_s', 'rows': 100, 'wt': 'json'}
            url = 'https://api.archives-ouvertes.fr/search/?' + urlencode(params)
            records = json.loads(fetch(url))['response']['docs']
            matches = [(r.get('doiId_s'), r.get('title_s', []), r.get('en_abstract_s', []), r.get('uri_s'))
                       for r in records]
            source = 'HAL 公开存档（按出版 DOI 和题名匹配）'
        elif archive == 'europepmc':
            params = {'query': ' OR '.join('DOI:"' + d + '"' for d in batch),
                      'format': 'json', 'resultType': 'core', 'pageSize': 100}
            url = 'https://www.ebi.ac.uk/europepmc/webservices/rest/search?' + urlencode(params)
            records = json.loads(fetch(url))['resultList']['result']
            matches = [(r.get('doi'), [r.get('title')], [r.get('abstractText')],
                        f"https://europepmc.org/article/{r['source']}/{r['id']}") for r in records]
            source = 'Europe PMC（按出版 DOI 和题名匹配）'
        elif archive == 'pubmed':
            if offset:
                sleep(0.35)
            matches = pubmed_abstracts(batch, fetch)
            source = 'PubMed（按出版 DOI 和题名匹配）'
        else:
            raise ValueError(archive)
        for doi, titles, abstracts, url in matches:
            identifiers = doi if isinstance(doi, list) else [doi]
            titles = titles if isinstance(titles, list) else [titles]
            abstracts = abstracts if isinstance(abstracts, list) else [abstracts]
            names = {title_key(t) for t in titles if t}
            for identifier in identifiers:
                for paper in by_doi.get((identifier or '').lower(), []):
                    if title_key(paper['title']) not in names or not (url or '').startswith('https://'):
                        continue
                    for value in abstracts:
                        text = plain(value)
                        if len(text.split()) >= 30:
                            put(paper, text, source, url)
                            break


def deposit_abstract(document, paper, title_key, plain):
    """Read the repository's abstract field and verify the publication identity."""
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(document, 'html.parser')
    meta = {str(m.get('name') or m.get('property') or '').lower(): m.get('content', '')
            for m in soup.find_all('meta')}
    names = ('citation_title', 'dc.title', 'eprints.title', 'og:title')
    if title_key(paper['title']) not in {title_key(meta[k]) for k in names if meta.get(k)}:
        return ''
    if meta.get('citation_doi') and meta['citation_doi'].lower().removeprefix('https://doi.org/') != paper['doi'].lower():
        return ''
    fields = ('citation_abstract', 'dcterms.abstract', 'dc.description.abstract', 'eprints.abstract')
    texts = [meta[k] for k in fields if meta.get(k)]
    for heading in soup.find_all(['h2', 'h3', 'h4', 'dt', 'span']):
        if heading.get_text(strip=True).lower() != 'abstract':
            continue
        sibling = heading.find_next_sibling()
        if sibling and sibling.name in ('p', 'dd', 'div'):
            if sibling.find(['h2', 'h3', 'h4', 'h5']):
                continue
            parts = [p.get_text(' ', strip=True) for p in sibling.find_all('p')]
            text = '\n\n'.join(parts) if parts else sibling.get_text(' ', strip=True)
            if sibling.name == 'p':
                following = sibling.find_next_sibling()
                while following and following.name == 'p':
                    text += '\n\n' + following.get_text(' ', strip=True)
                    following = following.find_next_sibling()
            texts.append(text)
    for value in texts:
        text = plain(value)
        if len(text.split()) >= 30 and not text.endswith(('…', '...')):
            return text
    return ''


def repository_abstracts(targets, fetch, fetch_html, put, title_key, plain):
    """Check university metadata and SSRN deposits linked to the publication DOI."""
    from concurrent.futures import ThreadPoolExecutor
    from urllib.parse import urlsplit
    from urllib.error import URLError
    by_doi = {p['doi'].lower():p for rows in targets.values() for p in rows if p.get('doi')}
    dois = sorted(by_doi)
    hosts = defaultdict(list)
    ssrn = defaultdict(set)
    academic = ('.ac.uk', '.ac.cn', '.ac.be', '.ac.jp', '.edu', '.edu.hk', '.edu.sg', '.edu.au',
                '.ucm.es', '.aau.dk', '.utwente.nl', '.uva.nl', '.utupub.fi')
    for offset in range(0, len(dois), 45):
        params = {'filter':'doi:'+'|'.join(dois[offset:offset+45]), 'select':'doi,locations', 'per_page':100}
        works = json.loads(fetch('https://api.openalex.org/works?' + urlencode(params)))['results']
        for work in works:
            doi = (work.get('doi') or '').lower().removeprefix('https://doi.org/')
            if doi not in by_doi:
                continue
            for location in work.get('locations') or []:
                if (location.get('source') or {}).get('type') != 'repository':
                    continue
                raw = location.get('landing_page_url') or ''
                dest = urlsplit(raw)
                if dest.scheme not in ('http', 'https') or not dest.hostname:
                    continue
                host = dest.hostname
                if host in ('doi.org', 'dx.doi.org') and re.fullmatch(r'/10\.2139/ssrn\.\d+', dest.path, re.I):
                    ssrn[dest.path[1:].lower()].add(doi)
                elif (host=='hdl.handle.net' or host.endswith(academic)) and not dest.path.lower().endswith('.pdf'):
                    hosts[host].append((doi, dest._replace(scheme='https').geturl()))
    def university(items):
        matches = []
        for doi, url in dict.fromkeys(items):
            try:
                data = fetch_html(url)
            except (ValueError, RuntimeError, URLError, TimeoutError) as error:
                if any(token in str(error) for token in ('HTTP 429', 'HTTP 403', 'HTTP 401')):
                    if 'hdl.handle.net' not in url:
                        break
                continue
            if not data.lstrip().lower().startswith((b'<!doctype html', b'<html', b'<?xml')):
                continue
            record = by_doi[doi]
            text = deposit_abstract(data, record, title_key, plain)
            if text:
                matches.append((record, text, '大学公开存档（出版 DOI 关联，题名已核对）', url))
        return matches
    with ThreadPoolExecutor(max_workers=6) as pool:
        for matches in pool.map(university, hosts.values()):
            for match in matches:
                put(*match)
    names = sorted(ident for ident, pubs in ssrn.items() if len(pubs) == 1)
    for offset in range(0, len(names), 40):
        params = {'filter':'ids.doi:'+'|'.join(names[offset:offset+40]), 'select':'mainTitle,pids,descriptions', 'page_size':100}
        records = json.loads(fetch('https://api.openaire.eu/graph/v4/research-products?'+urlencode(params))).get('results') or []
        for work in records:
            for pid in work.get('pids') or []:
                ident = (pid.get('value') or '').lower()
                if pid.get('scheme') != 'doi' or len(ssrn.get(ident, ())) != 1:
                    continue
                paper = by_doi[next(iter(ssrn[ident]))]
                if title_key(work.get('mainTitle') or '') != title_key(paper['title']):
                    continue
                texts = [plain(v) for v in work.get('descriptions') or []]
                for text in texts:
                    if len(text.split()) >= 50 and not text.endswith(('…', '...')):
                        put(paper, text, 'SSRN 作者预印本（出版 DOI 关联，OpenAIRE 题名已核对）', 'https://doi.org/'+ident)
                        break
