"""Replay DOI-matched journal metadata from archived Crossref deposits."""

import argparse
from datetime import date
import json
import re

from scripts.abstract_backfill import LIBRARY, ROOT, read_entries, title_key
from scripts.paper_keywords import author_search_text, public_author_names
from scripts.publication_details import valid_orcid
from scripts.raw_sources import source_bytes
from scripts.storage import file_lock
from scripts.sync_library import write_papers

VENUES = ("pr", "tpami", "ijcv", "tip", "tcsvt", "tmm", "tci")
DOI = re.compile(r"10\.\d{4,9}/[^\s<>?#]+", re.ASCII)


def normalize_doi(value):
    value = value.strip().casefold() if isinstance(value, str) else ""
    return value if DOI.fullmatch(value) else ""


def text(value):
    return " ".join(value.split()) if isinstance(value, str) else ""


def author_records(paper, work):
    names = public_author_names(paper.get("authors"))
    authors = work.get("author") or []
    source = [author_search_text(f"{a.get('given') or ''} {a.get('family') or ''}") for a in authors]
    if not names or list(map(author_search_text, names)) != source:
        return []
    result = []
    for name, author in zip(names, authors):
        row = {"name": name}
        orcid = text(author.get("ORCID")).removeprefix("https://orcid.org/").removeprefix("http://orcid.org/")
        if valid_orcid(orcid):
            row["orcid"] = orcid
        affiliations = list(dict.fromkeys(x for a in author.get("affiliation") or [] if (x := text(a.get("name")))))
        if affiliations:
            row["affiliations"] = affiliations
        if len(row) > 1:
            result.append(row)
    return result


def metadata(paper, work):
    fields = {}
    if type(count := work.get("is-referenced-by-count")) is int and count >= 0:
        fields["citation_count"] = count
    if authors := author_records(paper, work):
        fields["authors"] = authors
    funders = []
    for item in work.get("funder") or []:
        name, doi = text(item.get("name")), normalize_doi(item.get("DOI"))
        awards = list(dict.fromkeys(x for a in item.get("award") or [] if (x := text(a))))
        if name:
            row = {"name": name}
            if doi:
                row["doi"] = doi
            if awards:
                row["awards"] = awards
            if row not in funders:
                funders.append(row)
    if funders:
        fields["funders"] = funders
    references = []
    for item in work.get("reference") or []:
        row = {}
        if doi := normalize_doi(item.get("DOI")):
            row["doi"] = doi
        for target, key in (("title", "article-title"), ("author", "author"), ("year", "year"), ("venue", "journal-title")):
            if value := text(item.get(key)):
                row[target] = value
        if not row.get("title") and (display := text(item.get("unstructured"))):
            row = {"text": display, **({"doi": doi} if doi else {})}
        if row:
            references.append(row)
    if references:
        fields["references"] = references
    return fields


def collect(venue, year, library=LIBRARY):
    folder = library / venue / str(year)
    if not (folder / "papers.jsonl").is_file():
        return []
    manifest = json.loads((folder / "manifest.json").read_bytes())
    papers = {}
    for paper in read_entries(folder / "papers.jsonl"):
        if doi := normalize_doi(paper.get("doi")):
            papers.setdefault(doi, []).append(paper)
    result = {}
    for source in manifest["sources"]:
        url = source["url"]
        if not url.startswith("https://api.crossref.org/") or not source.get("sha256"):
            continue
        if not (raw := source_bytes(folder / "raw", source)):
            continue
        for work in json.loads(raw)["message"].get("items", []):
            doi = normalize_doi(work.get("DOI"))
            candidates = papers.get(doi, [])
            title = title_key((work.get("title") or [""])[0])
            matched = [p for p in candidates if title and title in map(title_key, (p["title"], *p.get("title_aliases", ())))]
            if len(matched) != 1:
                continue
            paper, = matched
            indexed = (work.get("indexed") or {}).get("date-time", "")
            retrieved = source.get("retrieved_at") or ""
            observed = retrieved or indexed
            try:
                stamp = date.fromisoformat(observed[:10]).isoformat()
            except ValueError:
                continue
            priority = (observed, indexed)
            if paper["id"] in result and result[paper["id"]][0] >= priority:
                continue
            if fields := metadata(paper, work):
                row = dict(id=paper["id"], title=paper["title"], doi=doi, source_url="https://doi.org/" + doi,
                           source_sha256=source["sha256"], observed_at=stamp,
                           date_basis="retrieved" if retrieved else "indexed", **fields)
                result[paper["id"]] = (priority, row)
    return [row for _, row in result.values()]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--venues", nargs="+", choices=VENUES, default=VENUES)
    args = parser.parse_args()
    out = LIBRARY / "crossref-details"
    out.mkdir(exist_ok=True)
    for venue in args.venues:
        for year in (2025, 2026, 2027):
            if rows := collect(venue, year):
                with file_lock(ROOT / ".runtime/catalog.lock"):
                    write_papers(out / f"{venue}-{year}.jsonl", rows)
                print(f"{venue}/{year}: {len(rows)} Crossref records", flush=True)


if __name__ == "__main__":
    main()
