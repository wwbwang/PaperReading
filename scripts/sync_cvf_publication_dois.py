"""Join CVF proceedings to the matching IEEE volumes deposited in Crossref."""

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
from scripts.paper_links import verified_links
from scripts.sync_library import Cache, DATA, crossref_styled_title, write_papers


@dataclass(frozen=True)
class Proceedings:
    index: str
    volume: str
    front_and_back_matter: int | None = None
    page_offsets: tuple[int, ...] = (0,)


ICCV_WORKSHOPS = "2025 IEEE/CVF International Conference on Computer Vision Workshops (ICCVW)"
PROCEEDINGS = {
    ("iccv", 2025): (
        Proceedings("ICCV2025?day=all", "2025 IEEE/CVF International Conference on Computer Vision (ICCV)", 8),
        Proceedings("ICCV2025_workshops/Findings", ICCV_WORKSHOPS),
    ),
    ("cvpr", 2025): (
        Proceedings("CVPR2025?day=all", "2025 IEEE/CVF Conference on Computer Vision and Pattern Recognition (CVPR)", 10),
    ),
    ("cvpr", 2026): (
        Proceedings("CVPR2026_findings?day=all",
                    "2026 IEEE/CVF Conference on Computer Vision and Pattern Recognition- FINDINGS Track (CVPRF)", 5),
    ),
    ("wacv", 2025): (
        Proceedings("WACV2025?day=all", "2025 IEEE/CVF Winter Conference on Applications of Computer Vision (WACV)",
                    11, page_offsets=(0, 11, 18)),
    ),
    ("wacv", 2026): (
        Proceedings("WACV2026?day=all", "2026 IEEE/CVF Winter Conference on Applications of Computer Vision (WACV)", 9),
    ),
    ("ntire", 2025): (
        Proceedings("CVPR2025_workshops/NTIRE", "2025 IEEE/CVF Conference on Computer Vision and Pattern Recognition Workshops (CVPRW)",
                    page_offsets=(0, -9)),
    ),
    ("aim", 2025): (Proceedings("ICCV2025_workshops/AIM", ICCV_WORKSHOPS),),
}
MANUAL_MATCHES = {
    "Saleh_DAViD_Data-efficient_and_Accurate_Vision_Models_from_Synthetic_Data_ICCV_2025_paper.html":
        ("10.1109/iccv51701.2025.00508", "title_with_trailing_footnote_and_pages", 6),
    "Guo_ImageGem_In-the-wild_Generative_Image_Interaction_Dataset_for_Generative_Model_Personalization_ICCV_2025_paper.html":
        ("10.1109/iccv51701.2025.01820", "title_and_roster_with_deposit_errors", 6),
    "Yang_MolRecBench-Wild_A_Real-World_Benchmark_for_Optical_Chemical_Structure_Recognition_CVPRF_2026_paper.html":
        ("10.1109/cvprf71909.2026.00189", "title_and_author_agreement_with_deposit_errors", 6),
    "Shoby_Overthinking_Causes_Hallucination_Tracing_Confounder_Propagation_in_Vision_Language_Models_CVPRF_2026_paper.html":
        ("10.1109/cvprf71909.2026.00881", "title_and_author_agreement_with_deposit_errors", 6),
    "Nguyen_Improving_Zero-Shot_Object-Level_Change_Detection_by_Incorporating_Visual_Correspondence_WACV_2025_paper.html":
        ("10.1109/wacv61041.2025.00855", "title_and_author_agreement_with_cvf_page_error", 3),
}


def page_range(value):
    return tuple(map(int, value.groups()))


def cvf_pages(cache, index_url):
    pages = {}
    for block in re.split(r"<dt class=[\"']ptitle[\"']>", cache.get(index_url).decode())[1:]:
        link = re.search(r'<a href="([^\"]+)"', block.split("</dt>", 1)[0])
        numbers = re.search(r"pages\s*=\s*\{\s*(\d+)\s*[-–]+\s*(\d+)\s*\}", block)
        if not link or not numbers:
            raise ValueError("CVF article is missing a URL or page range")
        url = urljoin(index_url, link[1])
        if url in pages:
            raise ValueError(f"Duplicate CVF paper URL: {url}")
        pages[url] = page_range(numbers)
    return pages


def ieee_records(cache, volume):
    records, expected, cursor = {}, None, "*"
    while expected is None or len(records) < expected:
        url = "https://api.crossref.org/works?" + urlencode(dict(
            rows=1000, cursor=cursor, select="DOI,title,page,author,container-title,resource",
            filter=f"prefix:10.1109,container-title:{volume},type:proceedings-article"))
        page = cache.json(url)["message"]
        if expected is None:
            expected = page["total-results"]
        if expected != page["total-results"] or not page["items"]:
            raise ValueError("Crossref publication list changed or ended during pagination")
        for work in page["items"]:
            doi = work["DOI"].lower()
            if work["container-title"] != [volume] or doi in records:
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


def match_records(papers, pages, records, links, page_offsets=(0,)):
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
    indexed_urls = set()
    for paper in papers:
        url = paper["paper_url"]
        indexed_url = url
        if indexed_url not in pages:
            link = links.get(paper["id"], {})
            if link.get("publisher_url") == url:
                indexed_url = link.get("schedule_url")
        if indexed_url not in pages:
            continue
        if indexed_url in indexed_urls:
            raise ValueError(f"CVF index entry matches multiple local papers: {indexed_url}")
        indexed_urls.add(indexed_url)
        keys = {title_key(strip_accents(t)) for t in (paper["title"], *paper.get("title_aliases", ()))}
        authors = roster(paper["authors"])
        title_matches = set().union(*(titles[key] for key in keys))
        page_matches = ranges[pages[indexed_url]]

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
            manual = MANUAL_MATCHES.get(indexed_url.rsplit("/", 1)[-1])
            if manual and (manual[0] in title_matches or manual[0] in page_matches) and shared_authors(manual[0]) >= manual[2]:
                hit = manual[:2]
            elif len(title_matches) == 1:
                candidate = next(iter(title_matches))
                registered = re.fullmatch(r"(\d+)\s*[-–]+\s*(\d+)", records[candidate].get("page") or "")
                if registered and shared_authors(candidate) >= max(2, .65 * max(len(authors), len(info[candidate].authors))):
                    first, last = page_range(registered)
                    cvf_first, cvf_last = pages[indexed_url]
                    if any(max(abs(first - cvf_first - offset), abs(last - cvf_last - offset)) <= 3
                           for offset in page_offsets):
                        hit = (candidate, "title_and_author_agreement_with_page_offset")
                    elif first == 1 and last - first == cvf_last - cvf_first:
                        hit = (candidate, "title_and_author_agreement_with_local_pagination")
        if not hit:
            raise ValueError(f"No verified DOI for {paper['id']}: {paper['title']}")
        doi, method = hit
        if doi in matches:
            raise ValueError(f"DOI matches multiple CVF articles: {doi}")
        first, last = pages[indexed_url]
        matches[doi] = dict(id=paper["id"], paper_url=url, doi=doi, pages=f"{first}-{last}", match=method)
        # A proceedings entry can describe only the supplement even when CVF serves the full paper.
        if info[doi].title.startswith("supplementarymaterial") and not title_key(paper["title"]).startswith("supplementarymaterial"):
            matches[doi]["supplemental"] = True
        if indexed_url != url:
            matches[doi]["indexed_url"] = indexed_url
    return matches


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--edition", choices=[f"{v}-{y}" for v, y in PROCEEDINGS], default="iccv-2025")
    parser.add_argument("--refresh", action="store_true")
    args = parser.parse_args()
    venue, year = args.edition.split("-")
    volumes = PROCEEDINGS[venue, int(year)]
    folder = DATA / venue / year
    cache = Cache(folder / "raw", refresh=args.refresh, keep_versions=True, opener=build_opener())
    papers = read_entries(folder / "papers.jsonl")
    links = verified_links(venue, int(year))
    edition_matches = {}
    for volume in volumes:
        pages = cvf_pages(cache, "https://openaccess.thecvf.com/" + volume.index)
        works = ieee_records(cache, volume.volume)
        matches = match_records(papers, pages, works, links, volume.page_offsets)
        if not pages or len(matches) != len(pages) or edition_matches.keys() & matches.keys():
            raise ValueError(f"CVF and IEEE proceedings did not reconcile: {volume.index}")
        if volume.front_and_back_matter is not None:
            matter = works.keys() - matches.keys()
            if len(matter) != volume.front_and_back_matter or any(works[d].get("author") for d in matter):
                raise ValueError(f"Unexpected unmatched IEEE records: {volume.index}")
        edition_matches.update(matches)
        print(f"Matched {len(matches):,} papers in {volume.index}.", flush=True)
    write_papers(DATA / f"publications/{args.edition}-dois.jsonl", edition_matches.values())
    for source in cache.sources:
        print(source["retrieved_at"], source["sha256"], flush=True)


if __name__ == "__main__":
    main()
