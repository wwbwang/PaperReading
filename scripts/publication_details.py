"""Load and match supplemental publisher metadata for a paper."""

from pathlib import Path
import re
from collections import defaultdict
from functools import lru_cache

from scripts.abstract_backfill import read_entries, title_key

LIBRARY = Path(__file__).resolve().parents[1] / "library"
IEEE_SOURCE = re.compile(r"https://ieeexplore\.ieee\.org/abstract/document/([0-9]+)")
SPRINGER_ECCV_SOURCE = "https://link.springer.com/chapter/"
PROGRAM_TOPIC_SITES = {"neurips": "https://neurips.cc", "eccv": "https://eccv.ecva.net",
                       "icml": "https://icml.cc", "iclr": "https://iclr.cc"}


def valid_orcid(value):
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{4}-\d{4}-\d{3}[\dX]", value, re.ASCII):
        return False
    digits = value.replace("-", "")
    check = 0
    for digit in digits[:-1]:
        check = (check + int(digit)) * 2
    return digits[-1] == "0123456789X"[(12 - check % 11) % 11]


def verified_publisher_details(venue, year, papers, doi_links, *, directory=LIBRARY):
    records = {r["id"]: r for r in read_entries(directory / f"publication-details/{venue}-{year}.jsonl")}
    result = {}
    for paper in papers:
        if not (row := records.get(paper["id"])):
            continue
        doi = paper.get("doi") or doi_links.get(paper["id"], "").removeprefix("https://doi.org/")
        titles = (paper["title"], *paper.get("title_aliases", ()))
        source = row["source_url"]
        valid_source = IEEE_SOURCE.fullmatch(source) or ((venue, year) == ("eccv", 2026)
                       and re.fullmatch(r"10\.1007/978-[0-9-]+_\d+", row["doi"])
                       and source == SPRINGER_ECCV_SOURCE + row["doi"])
        if (row["doi"] == doi.casefold() and valid_source
                and title_key(row["title"]) in map(title_key, titles)):
            result[paper["id"]] = {k: v for k, v in row.items() if k not in {"id", "title", "doi", "source_sha256"}}
    return result


def verified_program_topics(venue, year, papers, *, directory=LIBRARY):
    if (venue, year) == ("icassp", 2025):
        source = re.compile(r"https://icassp25\.conflux\.events/program")
    elif (venue, year) == ("icassp", 2026):
        source = re.compile(r"https://www\.cmsworkshops\.com/ICASSP2026/view_session\.php\?SessionID=\d+")
    elif venue in PROGRAM_TOPIC_SITES:
        source = re.compile(rf"{re.escape(PROGRAM_TOPIC_SITES[venue])}/virtual/{year}/poster/[0-9]+")
    else:
        return {}
    rows = {r["id"]: r for r in read_entries(directory / f"{venue}/{year}/program-topics.jsonl")}
    result = {}
    for paper in papers:
        if not (row := rows.get(paper["id"])):
            continue
        titles = (paper["title"], *paper.get("title_aliases", ()))
        if source.fullmatch(row["source_url"]) and title_key(row["title"]) in map(title_key, titles):
            result[paper["id"]] = {"program_topics": row["program_topics"], "program_topics_source": row["source_url"]}
    return result


def verified_crossref_details(venue, year, papers, *, directory=LIBRARY):
    rows = {r["id"]: r for r in read_entries(directory / f"crossref-details/{venue}-{year}.jsonl")}
    return {p["id"]: {k: v for k, v in r.items() if k not in {"id", "title", "doi", "source_sha256"}}
            for p in papers if (r := rows.get(p["id"])) and p.get("doi", "").casefold() == r["doi"]
            and r["source_url"] == "https://doi.org/" + r["doi"]
            and title_key(r["title"]) in map(title_key, (p["title"], *p.get("title_aliases", ())))}


@lru_cache(maxsize=2)
def doi_library_routes(directory=LIBRARY):
    from scripts.paper_links import publication_doi_links
    from scripts.paper_venues import ISSNS

    routes = defaultdict(set)
    for path in sorted(directory.glob("*/20[0-9][0-9]/papers.jsonl")):
        venue, year = path.parent.parent.name, path.parent.name
        papers = read_entries(path)
        supplemental = publication_doi_links(venue, int(year), papers, directory / "publications")
        for p in papers:
            doi = p.get("doi") or supplemental.get(p["id"], "").removeprefix("https://doi.org/")
            if doi and re.fullmatch(r"[a-z0-9-]+", venue) and re.fullmatch(r"[A-Za-z0-9_-]+", p["id"]):
                routes[doi.casefold()].add((venue in ISSNS, f"/{venue}/{year}/?paper={p['id']}"))
    result = {}
    for doi, values in routes.items():
        preferred = [url for journal, url in values if journal] or [url for _, url in values]
        if len(preferred) == 1:
            result[doi] = preferred[0]
    return result
