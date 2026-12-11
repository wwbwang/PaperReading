"""Replay publisher details and missing abstracts from already downloaded IEEE pages."""

import argparse
from collections import defaultdict
from datetime import datetime
from hashlib import sha256
import re
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from zoneinfo import ZoneInfo

from scripts.abstract_backfill import LIBRARY, ROOT, abstract_text, read_entries, save, title_key
from scripts.abstract_programs import ieee_document_metadata, plain
from scripts.collect_ieee_keywords import article_numbers
from scripts.paper_keywords import author_search_text
from scripts.paper_links import publication_doi_links
from scripts.paper_venues import VENUES, YEARS
from scripts.publication_details import valid_orcid
from scripts.storage import file_lock
from scripts.sync_library import write_papers


def metadata_fields(paper, data, number):
    local = [author_search_text(name) for name in paper.get("authors", [])]
    author_rows = [author for author in data.get("authors", []) if isinstance(author, dict)]
    names = [author_search_text(a.get("name")) for a in author_rows]
    authors = []
    if local and local == names and all(local) and len(set(local)) == len(local):
        for name, author in zip(paper["authors"], author_rows):
            values = author.get("affiliation")
            affiliations = [plain(x) for x in values if isinstance(x, str)] if isinstance(values, list) else []
            affiliations = list(dict.fromkeys(x for x in affiliations if 0 < len(x) <= 600))
            orcid = author.get("orcid")
            entry = {"name": name}
            if affiliations:
                entry["affiliations"] = affiliations
            if valid_orcid(orcid):
                entry["orcid"] = orcid
            if len(entry) > 1:
                authors.append(entry)
    result = dict(authors=authors) if authors else {}
    metrics = data.get("metrics") or {}
    citations = metrics.get("citationCountPaper") if isinstance(metrics, dict) else None
    if type(citations) is int and citations >= 0:
        result["citation_count"] = citations
    if data.get("isOpenAccess") is True or data.get("isFreeDocument") is True:
        value = data.get("pdfUrl")
        parsed = urlsplit(value or "") if isinstance(value, str) else None
        if (parsed and not parsed.netloc and not parsed.scheme and not parsed.fragment
                and parsed.path == "/stamp/stamp.jsp"
                and parse_qs(parsed.query).get("arnumber") == [str(number)]):
            result["open_fulltext_url"] = f"https://ieeexplore.ieee.org/stamp/stamp.jsp?arnumber={number}"
    return result


def collect(venue, year, cache):
    folder = LIBRARY / venue / str(year)
    papers = read_entries(folder / "papers.jsonl")
    linked = publication_doi_links(venue, year, papers)
    candidates = []
    for paper in papers:
        doi = (paper.get("doi") or linked.get(paper["id"], "").removeprefix("https://doi.org/")).lower()
        if re.fullmatch(r"10\.1109/[a-z0-9.]+", doi):
            candidates.append({**paper, "doi": doi})
    numbers = article_numbers((venue, year), candidates)
    records, abstracts = {}, {}
    for paper in candidates:
        if not (number := numbers.get(paper["doi"])):
            continue
        url = f"https://ieeexplore.ieee.org/abstract/document/{number}"
        raw = cache / sha256(url.encode()).hexdigest()
        if not raw.is_file():
            continue
        content = raw.read_bytes()
        data = ieee_document_metadata(content.decode(errors="replace"), paper["doi"], str(number),
                                      [paper["title"], *paper.get("title_aliases", ())], title_key)
        if not data:
            continue
        paper_id = paper["id"]
        if fields := metadata_fields(paper, data, number):
            checked = datetime.fromtimestamp(raw.stat().st_mtime, ZoneInfo("Asia/Shanghai")).date().isoformat()
            records[paper_id] = dict(id=paper_id, title=paper["title"], doi=paper["doi"], source_url=url,
                                     source_sha256=sha256(content).hexdigest(), observed_at=checked, **fields)
        if not paper.get("abstract") and isinstance(text := data.get("abstract"), str):
            if len(text := abstract_text(text)) >= 50 and not text.endswith(("…", "...")):
                abstracts[paper_id] = dict(id=paper_id, title=paper["title"], abstract=text,
                                           abstract_source="IEEE Xplore 官方摘要", abstract_url=url)
    path = LIBRARY / f"publication-details/{venue}-{year}.jsonl"
    with file_lock(ROOT / ".runtime/catalog.lock"):
        previous = {r["id"]: r for r in read_entries(path)}
        merged = {**previous, **records}
        if merged != previous:
            path.parent.mkdir(parents=True, exist_ok=True)
            write_papers(path, merged.values())
        if abstracts:
            save(LIBRARY / "abstracts", {(venue, year): abstracts})
    return len(records), len(abstracts)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, default=ROOT / ".runtime/abstract-sources")
    parser.add_argument("--editions", nargs="+", required=True,
                        choices=[f"{venue}/{year}" for venue in VENUES for year in YEARS])
    args = parser.parse_args()
    for edition in args.editions:
        venue, year = edition.split("/")
        details, abstracts = collect(venue, int(year), args.cache)
        print(f"{edition}: {details} publisher records, {abstracts} missing abstracts recovered", flush=True)


if __name__ == "__main__":
    main()
