"""Import the separate IEEE ICASSPW 2025 proceedings into PaperReading."""

import argparse
import hashlib
import json
from pathlib import Path
import re
import sys
import time
from urllib.parse import urlencode
from urllib.request import build_opener

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.abstract_backfill import acquire, openalex_abstract, openalex_doi_url, read_entries, title_key
from scripts.sync_library import Cache, DATA, crossref_paper, write_json, write_papers

EDITION = ("icassp", 2025)
LABEL = "Satellite Workshop"
PROCEEDINGS = "https://doi.org/10.1109/ICASSPW65056.2025"
CONTENTS = "https://www.proceedings.com/content/080/080468webtoc.pdf"
CONTAINER = "2025 IEEE International Conference on Acoustics, Speech, and Signal Processing Workshops (ICASSPW)"
DOI = re.compile(r"10\.1109/icasspw65056\.2025\.(\d{8})")
CROSSREF = "https://api.crossref.org/works?" + urlencode({
    "filter": "prefix:10.1109,type:proceedings-article,from-pub-date:2025-01-01,until-pub-date:2025-12-31",
    "query.container-title": CONTAINER, "rows": 160,
})
CONTENTS_SHA256 = "e3708d6fb803498dba8f3cb563b303c0da43cdb3aabcd52024d458826e9b0a0a"
# Sorted DOI/title pairs of the 64 articles, matched individually to the printed contents.
ARTICLES_SHA256 = "822319c00c1d124149095cbc0f8908da65602c37a424fc56162fb2d57c5e8287"
NON_PAPERS = {"Author Index", "Copyright and Reprint Permission", "Front Matter", "ICASSPW 2025 Cover Page", "Table of Contents"}


def workshop_papers(records):
    papers = []
    for record in records:
        doi = (record.get("DOI") or "").lower()
        if not (match := DOI.fullmatch(doi)):
            continue
        if (record.get("publisher"), record.get("container-title"), record.get("type")) != (
                "IEEE", [CONTAINER], "proceedings-article"):
            raise ValueError(f"Unexpected publication metadata for {doi}")
        if not record.get("author") and (record.get("title") or [""])[0] in NON_PAPERS:
            continue
        paper = crossref_paper(record, *EDITION)
        url = f"https://ieeexplore.ieee.org/document/{match[1]}/"
        if not paper["title"] or not paper["authors"] or record["resource"]["primary"]["URL"] != url:
            raise ValueError(f"Incomplete IEEE workshop record: {doi}")
        paper.update(source="IEEE ICASSPW 2025 出版登记", program_type="卫星工作坊 · 独立论文集")
        papers.append(paper)
    return papers


def verify_contents(contents, papers):
    keys = sorted(f"{p['doi']}\t{title_key(p['title'])}" for p in papers)
    if (hashlib.sha256(contents).hexdigest() != CONTENTS_SHA256
            or hashlib.sha256("\n".join(keys).encode()).hexdigest() != ARTICLES_SHA256):
        raise ValueError("ICASSPW 2025 papers no longer match the verified IEEE table of contents")


def add_abstract(paper, abstract, source, url):
    paper.update(abstract=abstract, abstract_source=source, abstract_url=url)


def enrich_abstracts(pending, cache):
    cache.mkdir(exist_ok=True)
    opener = build_opener()
    unavailable = 0
    for paper in pending:
        url = openalex_doi_url(paper["doi"])
        try:
            work = json.loads(acquire(url, cache, opener=opener))
        except (OSError, ValueError):
            unavailable += 1
            continue
        except RuntimeError as error:
            if str(error).startswith("HTTP 404 "):
                continue
            print(f"OpenAlex abstract lookup stopped: {error}", file=sys.stderr, flush=True)
            break
        if ((work.get("doi") or "").casefold() == paper["paper_url"]
                and title_key(work.get("title") or "") == title_key(paper["title"])
                and (abstract := openalex_abstract(work.get("abstract_inverted_index")))):
            add_abstract(paper, abstract, "OpenAlex（按出版 DOI 和题名核对）", work["id"])
        time.sleep(.2)
    if unavailable:
        print(f"OpenAlex abstract lookups unavailable: {unavailable}", file=sys.stderr, flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--refresh", action="store_true", help="Refresh the publisher's metadata and table of contents")
    args = parser.parse_args()
    raw = DATA / "icassp/2025/raw"
    cache = Cache(raw, refresh=args.refresh, keep_versions=True, opener=build_opener())
    papers = workshop_papers(cache.json(CROSSREF)["message"]["items"])
    verify_contents(cache.get(CONTENTS), papers)

    supplement = DATA / "presentations/icassp-2025-papers.jsonl"
    existing = {p["id"]: p for p in read_entries(supplement)}
    for paper in papers:
        saved = existing.get(paper["id"], {})
        if saved.get("abstract") and not paper["abstract"]:
            add_abstract(paper, saved["abstract"], saved["abstract_source"], saved["abstract_url"])
    pending = [paper for paper in papers if not paper["abstract"]]
    if pending:
        enrich_abstracts(pending, raw / "workshops-openalex")

    path = DATA / "presentations/other.json"
    audits = json.loads(path.read_bytes())
    audit = audits["icassp/2025"]
    audit["groupSources"][LABEL] = PROCEEDINGS
    audit["groupIds"][LABEL] = sorted(p["id"] for p in papers)
    audit.setdefault("groupEvidence", {})[LABEL] = {p["id"]: p["paper_url"] for p in sorted(papers, key=lambda p: p["id"])}
    audit.setdefault("officialCounts", {})[LABEL] = len(papers)
    audit["sources"] = list(dict.fromkeys([*audit["sources"], PROCEEDINGS, CONTENTS, CROSSREF]))
    existing.update((p["id"], p) for p in papers)
    write_papers(supplement, existing.values())
    write_json(path, audits)
    print(f"ICASSPW 2025: {len(papers)} published papers, {sum(bool(p['abstract']) for p in papers)} abstracts")


if __name__ == "__main__":
    main()
