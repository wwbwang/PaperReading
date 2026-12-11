"""Load and match supplemental publisher metadata for a paper."""

from pathlib import Path
import re

from scripts.abstract_backfill import read_entries, title_key

LIBRARY = Path(__file__).resolve().parents[1] / "library"
IEEE_SOURCE = re.compile(r"https://ieeexplore\.ieee\.org/abstract/document/([0-9]+)")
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
        if (row["doi"] == doi.casefold() and IEEE_SOURCE.fullmatch(row["source_url"])
                and title_key(row["title"]) in map(title_key, titles)):
            result[paper["id"]] = {k: v for k, v in row.items() if k not in {"id", "title", "doi", "source_sha256"}}
    return result


def verified_program_topics(venue, year, papers, *, directory=LIBRARY):
    if (venue, year) == ("icassp", 2025):
        source = re.compile(r"https://icassp25\.conflux\.events/program")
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
