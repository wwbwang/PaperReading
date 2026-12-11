"""Compare the published detail payloads with the maintained metadata supplements."""

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import json
from urllib.request import urlopen

from scripts.abstract_backfill import LIBRARY, read_entries
from scripts.publication_details import doi_library_routes


def verify(venue, year, site, routes):
    def get(path):
        with urlopen(site + path, timeout=30) as reply:
            return json.load(reply)

    prefix = f"/{venue}/{year}/"
    snapshot = get(prefix + get(prefix + "data-app-build.json")["snapshot"]["path"])
    rows = {row["id"]: row["detail_chunk"] for row in snapshot["queries"]["papers"]["rows"]}
    root = snapshot["iclr"]["detailBase"]
    files = {
        "crossref_details": LIBRARY / f"crossref-details/{venue}-{year}.jsonl",
        "publisher_details": LIBRARY / f"publication-details/{venue}-{year}.jsonl",
        "program_topics": LIBRARY / venue / year / "program-topics.jsonl",
    }
    counts, chunks, references = Counter(), {}, {}
    for kind, path in files.items():
        for record in read_entries(path):
            paper = record["id"]
            chunk = rows[paper]
            if chunk not in chunks:
                chunks[chunk] = get(root + chunk + ".json")
            served = chunks[chunk][paper]
            if kind == "program_topics":
                expected = {"program_topics": record["program_topics"], "program_topics_source": record["source_url"]}
                actual = {key: served.get(key) for key in expected}
            else:
                expected = {key: value for key, value in record.items()
                            if key not in {"id", "title", "doi", "source_sha256", "references"}}
                actual = dict(served[kind])
                if kind == "crossref_details" and (refs := record.get("references")):
                    url = actual.pop("reference_url")
                    if not url.startswith(root + "references-") or actual.pop("reference_count") != len(refs):
                        raise ValueError(f"{paper}: invalid reference index")
                    if url not in references:
                        references[url] = get(url)
                    expected_refs = [{**ref, **({"library_url": link} if (link := routes.get(ref.get("doi"))) else {})}
                                     for ref in refs]
                    if references[url][paper] != expected_refs:
                        raise ValueError(f"{paper}: reference mismatch")
                    counts["references"] += 1
                    counts["local_links"] += sum("library_url" in ref for ref in expected_refs)
            if actual != expected:
                raise ValueError(f"{venue}/{year}/{paper}: {kind} mismatch")
            counts[kind] += 1
    if not counts:
        raise ValueError(f"{venue}/{year}: no supplemental metadata to verify")
    return counts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--editions", nargs="+", required=True, metavar="VENUE/YEAR")
    parser.add_argument("--site", default="http://127.0.0.1:8000")
    args = parser.parse_args()
    routes = doi_library_routes()
    with ThreadPoolExecutor(4) as pool:
        def run(edition):
            return verify(*edition.split("/"), args.site.rstrip("/"), routes)
        for key, totals in zip(args.editions, pool.map(run, args.editions)):
            print(key, dict(totals), flush=True)


if __name__ == "__main__":
    main()
