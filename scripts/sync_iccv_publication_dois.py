"""Join ICCV 2025's CVF main proceedings to the IEEE deposits in Crossref."""

import argparse
from collections import Counter, defaultdict
from dataclasses import dataclass
from difflib import SequenceMatcher
import re
import unicodedata
from urllib.parse import urlencode, urljoin
from urllib.request import build_opener

from scripts.abstract_backfill import read_entries
from scripts.author_tracking import author_key, title_key
from scripts.sync_library import Cache, DATA, crossref_styled_title, write_papers

VOLUME = "2025 IEEE/CVF International Conference on Computer Vision (ICCV)"
CVF_INDEX = "https://openaccess.thecvf.com/ICCV2025?day=all"
MANUAL_MATCHES = {
    "Saleh_DAViD_Data-efficient_and_Accurate_Vision_Models_from_Synthetic_Data_ICCV_2025_paper.html":
        ("10.1109/iccv51701.2025.00508", "title_with_trailing_footnote_and_pages"),
    "Guo_ImageGem_In-the-wild_Generative_Image_Interaction_Dataset_for_Generative_Model_Personalization_ICCV_2025_paper.html":
        ("10.1109/iccv51701.2025.01820", "title_and_roster_with_deposit_errors"),
}


def page_range(value):
    return tuple(map(int, value.groups()))


def cvf_pages(cache):
    pages = {}
    for block in re.split(r"<dt class=[\"']ptitle[\"']>", cache.get(CVF_INDEX).decode())[1:]:
        link = re.search(r'<a href="([^\"]+)"', block.split("</dt>", 1)[0])
        numbers = re.search(r"pages\s*=\s*\{\s*(\d+)\s*[-–]+\s*(\d+)\s*\}", block)
        if not link or not numbers:
            raise ValueError("CVF article is missing a URL or page range")
        url = urljoin(CVF_INDEX, link[1])
        if url in pages:
            raise ValueError(f"Duplicate CVF paper URL: {url}")
        pages[url] = page_range(numbers)
    return pages


def ieee_records(cache):
    records, expected, cursor = {}, None, "*"
    while expected is None or len(records) < expected:
        url = "https://api.crossref.org/works?" + urlencode(dict(
            rows=1000, cursor=cursor, select="DOI,title,page,author,container-title,resource",
            filter=f"prefix:10.1109,container-title:{VOLUME},type:proceedings-article"))
        page = cache.json(url)["message"]
        if expected is None:
            expected = page["total-results"]
        if expected != page["total-results"] or not page["items"]:
            raise ValueError("Crossref publication list changed or ended during pagination")
        for work in page["items"]:
            doi = work["DOI"].lower()
            if work["container-title"] != [VOLUME] or doi in records:
                raise ValueError(f"Unexpected or repeated publication DOI: {doi}")
            records[doi] = work
        cursor = page["next-cursor"]
    if len(records) != expected:
        raise ValueError("Crossref publication count did not reconcile")
    return records


def strip_accents(value):
    return "".join(c for c in unicodedata.normalize("NFKD", value) if not unicodedata.combining(c))


def roster(names):
    return tuple(sorted(author_key(strip_accents(name)) for name in names))


@dataclass(frozen=True)
class Publication:
    title: str
    authors: tuple


def match_records(papers, pages, records):
    titles, ranges, rosters = defaultdict(set), defaultdict(set), defaultdict(set)
    info = {}
    for doi, record in records.items():
        title = title_key(strip_accents(crossref_styled_title(record["title"][0])))
        authors = roster(a.get("name") or f"{a.get('given', '')} {a.get('family', '')}"
                         for a in record.get("author", ()))
        info[doi] = Publication(title, authors)
        titles[title].add(doi)
        rosters[authors].add(doi)
        if numbers := re.fullmatch(r"(\d+)\s*[-–]+\s*(\d+)", record.get("page") or ""):
            ranges[page_range(numbers)].add(doi)

    matches = {}
    for paper in papers:
        url = paper["paper_url"]
        if url not in pages:
            continue
        keys = {title_key(strip_accents(t)) for t in (paper["title"], *paper.get("title_aliases", ()))}
        authors = roster(paper["authors"])
        title_matches = set().union(*(titles[key] for key in keys))
        page_matches = ranges[pages[url]]

        def shared_authors(doi):
            return sum((Counter(authors) & Counter(info[doi].authors)).values())

        def similarity(doi):
            return max(SequenceMatcher(None, info[doi].title, key, autojunk=False).ratio() for key in keys)

        passes = (
            ("title_and_roster", [d for d in title_matches if info[d].authors == authors]),
            ("title_and_pages", title_matches & page_matches),
            ("pages_and_author_agreement", [d for d in page_matches if similarity(d) >= .75
             and shared_authors(d) >= max(1, .62 * max(len(authors), len(info[d].authors)))]),
            ("unique_roster_and_similar_title", [d for d in rosters[authors] if len(authors) >= 2 and similarity(d) >= .84]),
        )
        hit = next(((next(iter(ids)), method) for method, ids in passes if len(ids) == 1), None)
        if not hit:
            hit = MANUAL_MATCHES.get(url.rsplit("/", 1)[-1])
            if not hit or not (hit[0] in title_matches or hit[0] in page_matches) or shared_authors(hit[0]) < 6:
                raise ValueError(f"No verified DOI for {paper['id']}: {paper['title']}")
        doi, method = hit
        if doi in matches:
            raise ValueError(f"DOI matches multiple CVF articles: {doi}")
        first, last = pages[url]
        matches[doi] = dict(id=paper["id"], paper_url=url, doi=doi, pages=f"{first}-{last}", match=method)
    return matches


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--refresh", action="store_true")
    args = parser.parse_args()
    folder = DATA / "iccv/2025"
    cache = Cache(folder / "raw", refresh=args.refresh, keep_versions=True, opener=build_opener())
    pages = cvf_pages(cache)
    works = ieee_records(cache)
    matches = match_records(read_entries(folder / "papers.jsonl"), pages, works)
    matter = works.keys() - matches.keys()
    if len(matches) != len(pages) or len(matter) != 8 or any(works[d].get("author") for d in matter):
        raise ValueError("CVF and IEEE proceedings did not reconcile")
    write_papers(DATA / "publications/iccv-2025-dois.jsonl", matches.values())
    print(f"Matched {len(matches):,} papers. Excluded {len(matter)} front and back matter records.", flush=True)
    for source in cache.sources:
        print(source["retrieved_at"], source["sha256"], flush=True)


if __name__ == "__main__":
    main()
