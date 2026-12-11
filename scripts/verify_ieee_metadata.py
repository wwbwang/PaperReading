"""Verify served keywords and publisher details against the local IEEE snapshots."""

import argparse
import json
from urllib.parse import urlencode
from urllib.request import urlopen

from scripts.abstract_backfill import LIBRARY, read_entries


def verify(venue, year, site, library=LIBRARY):
    def get(path):
        with urlopen(site.rstrip("/") + path, timeout=30) as response:
            return json.load(response)

    folder = library / venue / year
    if not (folder / "papers.jsonl").is_file():
        raise ValueError(f"{venue}/{year}: local snapshot is missing")
    base = f"/{venue}/{year}/"
    manifest = get(base + "data-app-build.json")
    data = get(base + manifest["snapshot"]["path"])
    config = data["iclr"]
    rows = {row["id"]: row["detail_chunk"] for row in data["queries"]["papers"]["rows"]}
    local = {row["id"]: row["keywords"] for row in read_entries(folder / "papers.jsonl")}
    if rows.keys() != local.keys():
        raise ValueError(f"{venue}/{year}: served paper IDs differ from the local snapshot")

    ids = list(rows)
    count = sum(map(bool, local.values()))
    if count != config["keywordPaperCount"]:
        raise ValueError(f"{venue}/{year}: served keyword count differs from the local snapshot")
    for start in range(0, len(ids), 25):
        batch = ids[start:start + 25]
        params = urlencode(dict(conference=venue, year=year, revision=config["revision"], ids=",".join(batch)))
        keywords = get("/api/keywords?" + params)["keywords"]
        if keywords != {key: local[key] for key in batch}:
            raise ValueError(f"{venue}/{year}: served keywords differ in batch starting at {batch[0]}")

    records = read_entries(library / f"publication-details/{venue}-{year}.jsonl")
    chunks = {}
    for record in records:
        paper_id = record["id"]
        chunk = rows[paper_id]
        if chunk not in chunks:
            chunks[chunk] = get(config["detailBase"] + chunk + ".json")
        expected = {k: v for k, v in record.items() if k not in {"id", "title", "doi", "source_sha256"}}
        if chunks[chunk][paper_id].get("publisher_details") != expected:
            raise ValueError(f"{venue}/{year}: publisher details differ for {paper_id}")
    return count, len(local), len(records)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--editions", nargs="+", required=True, metavar="VENUE/YEAR")
    parser.add_argument("--site", default="http://127.0.0.1:8000")
    args = parser.parse_args()
    for edition in args.editions:
        venue, _, year = edition.partition("/")
        if not venue.isalnum() or not year.isascii() or not year.isdecimal() or len(year) != 4:
            parser.error(f"Invalid edition: {edition}")
        count, total, publisher = verify(venue, year, args.site)
        print(f"{edition}: {count}/{total} with keywords, {publisher} publisher details verified")


if __name__ == "__main__":
    main()
