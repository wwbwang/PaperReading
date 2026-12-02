#!/usr/bin/env python3
"""Verify NeurIPS 2026 arXiv candidates against arXiv's public DataCite deposits."""

import argparse
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import re
from urllib.parse import urlencode
from urllib.request import build_opener

from scripts.abstract_arxiv_snapshot import discard_other_publications, has_conflict, latin_roster, published_dois
from scripts.abstract_backfill import LIBRARY, ROOT, acquire, read_entries, title_key
from scripts.abstract_preprints import public_roster, roster_signature
from scripts.paper_links import openreview_id, valid_forum
from scripts.sync_library import write_json

EDITION = ("neurips", 2026)
DOI_PREFIX = "10.48550/arxiv."
BATCH_SIZE = 40


def candidates(papers, mirror_rows):
    by_id = defaultdict(dict)
    for row in mirror_rows:
        paper_id = row["paper_id"]
        arxiv_id = row["arxiv_id"] or ""
        paper = papers.get(paper_id)
        if (paper and valid_forum(paper_id) and openreview_id(row["paper_url"]) == paper_id
                and re.fullmatch(r"\d{4}\.\d{4,5}", arxiv_id)
                and title_key(row["title"]) in {title_key(t) for t in (paper["title"], *paper.get("title_aliases", ()))}
                and public_roster(paper["authors"])):
            by_id[DOI_PREFIX + arxiv_id][paper_id] = paper
    # A manuscript claimed by two local papers requires separate verification.
    return {doi: next(iter(records.values())) for doi, records in by_id.items() if len(records) == 1}


def verified_link(doi, paper, record):
    arxiv_id = doi.removeprefix(DOI_PREFIX)
    base_url = "https://arxiv.org/abs/" + arxiv_id
    version = str(record.get("version") or "")
    if (record.get("publisher") != "arXiv" or record.get("isActive") is not True
            or record.get("url") != base_url or not re.fullmatch(r"[1-9]\d*", version)
            or not any(date.get("dateType") == "Submitted" and date.get("dateInformation") == "v" + version
                       for date in record.get("dates", []))):
        return None
    titles = {title_key(entry.get("title") or "") for entry in record.get("titles", [])}
    if not titles & {title_key(t) for t in (paper["title"], *paper.get("title_aliases", ()))}:
        return None
    formal = latin_roster(public_roster(paper["authors"]))
    listed = latin_roster(public_roster([creator.get("name") or "" for creator in record.get("creators", [])]))
    if not formal or formal != listed:
        return None
    notes = " ".join(d.get("description") or "" for d in record.get("descriptions", [])
                     if d.get("descriptionType") == "Other")
    related = {ref["relatedIdentifier"].lower() for ref in record.get("relatedIdentifiers", [])
               if ref.get("relatedIdentifierType") == "DOI" and ref.get("relationType") in
               ("IsPreprintOf", "IsVersionOf", "IsPublishedIn", "IsIdenticalTo")}
    official_doi = (paper.get("doi") or "").lower()
    if (published_dois(" ".join(related)) - {official_doi}
            or re.search(r"\b(?:withdrawn|retracted|workshop)\b", notes, re.I)
            or has_conflict(paper, "", notes)):
        return None
    return {
        "arxiv_url": f"{base_url}v{version}",
        "arxiv_title": paper["title"],
        "arxiv_author_roster_hash": roster_signature(paper["authors"]),
        "source_url": "https://api.datacite.org/dois/" + doi,
    }


def lookup(matches, fetch):
    keys = sorted(matches)
    batches = [keys[start:start + BATCH_SIZE] for start in range(0, len(keys), BATCH_SIZE)]

    def get_batch(batch):
        query = "doi:(" + " OR ".join(f'"{doi}"' for doi in batch) + ")"
        url = "https://api.datacite.org/dois?" + urlencode({
            "query": query, "page[size]": len(batch), "disable-facets": "true",
        })
        page = json.loads(fetch(url))
        if page["meta"]["total"] != len(page["data"]):
            raise ValueError("DataCite returned a partial batch")
        return [item["attributes"] for item in page["data"] if item["attributes"]["doi"].lower() in batch]

    links = defaultdict(list)
    seen = set()
    with ThreadPoolExecutor(max_workers=4) as executor:
        for count, batch in enumerate(executor.map(get_batch, batches), 1):
            for record in batch:
                doi = record["doi"].lower()
                if doi in seen:
                    raise ValueError(f"Duplicate DataCite record {doi}")
                seen.add(doi)
                paper = matches[doi]
                if link := verified_link(doi, paper, record):
                    links[paper["id"]].append(link)
            if count % 25 == 0 or count == len(batches):
                print(f"DataCite batches {count}/{len(batches)}, DOI records {len(seen)}", flush=True)
    return {paper_id: items[0] for paper_id, items in links.items() if len(items) == 1}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mirror", type=Path, help="Local ai-conferences/NeurIPS2026 paper metadata parquet")
    parser.add_argument("--cache", type=Path, default=ROOT / ".runtime/neurips-arxiv-datacite")
    args = parser.parse_args()
    import pyarrow.parquet as parquet

    venue, year = EDITION
    papers = {paper["id"]: paper for paper in read_entries(LIBRARY / venue / str(year) / "papers.jsonl")
              if (paper.get("program_type") in (None, "Main Conference Track")
                  and paper["status"] in ("Oral", "Spotlight", "Poster") and not paper.get("arxiv_url"))}
    columns = ["paper_id", "title", "paper_url", "arxiv_id"]
    matches = candidates(papers, parquet.read_table(args.mirror, columns=columns).to_pylist())
    print(f"Checking {len(matches):,} arXiv DOI candidates", flush=True)
    args.cache.mkdir(parents=True, exist_ok=True)
    links = lookup(matches, lambda url: acquire(url, args.cache, 4_000_000, opener=build_opener()))
    independent = {EDITION: {paper_id: {"id": paper_id, "title": link["arxiv_title"],
                                       "author_roster_hash": link["arxiv_author_roster_hash"]}
                             for paper_id, link in links.items()}}
    discard_other_publications(independent, {EDITION: papers.values()})
    path = LIBRARY / "paper-links" / f"{venue}-{year}.json"
    previous = json.loads(path.read_text())
    added = 0
    for paper_id in sorted(independent[EDITION]):
        entry = previous.setdefault(paper_id, {})
        if not entry.get("arxiv_url"):
            entry.update(links[paper_id])
            added += 1
    if added:
        write_json(path, previous)
    print(f"Matched {len(links):,}, added {added:,} arXiv links")


if __name__ == "__main__":
    main()
