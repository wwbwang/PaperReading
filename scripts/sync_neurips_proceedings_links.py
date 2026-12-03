"""Match NeurIPS 2025's three research tracks to the official proceedings."""

import argparse
from collections import defaultdict
from hashlib import sha256
import json
from urllib.request import build_opener

from scripts.openreview_tracks import NEURIPS_TRACKS
from scripts.sync_iclr_proceedings_links import (
    match_unlinked_abstracts,
    proceedings_entries,
    reconcile,
    save_proceedings_links,
)
from scripts.sync_library import Cache, DATA


PUBLISHER = "https://proceedings.neurips.cc"
YEAR = 2025
SOURCE = f"{PUBLISHER}/paper_files/paper/{YEAR}/vol38-main-conference"
TRACKS = {key: value for key, value in NEURIPS_TRACKS[YEAR].items() if key != "Creative_AI_Track"}
PRESENTATIONS = {"Accepted", "Oral", "Poster", "Spotlight"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--refresh", action="store_true")
    parser.add_argument("--verify-unmatched", action="store_true")
    args = parser.parse_args()
    folder = DATA / f"neurips/{YEAR}"
    cache = Cache(folder / "raw", refresh=args.refresh, keep_versions=True, opener=build_opener())
    index = cache.get(SOURCE)
    entries = proceedings_entries(index, YEAR, PUBLISHER, TRACKS)
    digest = sha256(index).hexdigest()
    path = folder / "program-titles.jsonl"
    existing = {row["id"]: row for row in map(json.loads, path.read_text().splitlines())} if path.exists() else {}
    results = existing.copy()
    snapshot = (folder / "papers.jsonl").read_bytes()
    if sha256(snapshot).hexdigest() != json.loads((folder / "manifest.json").read_text())["sha256"]:
        raise ValueError("NeurIPS 2025 snapshot checksum mismatch")
    papers_by_track = defaultdict(list)
    for line in snapshot.splitlines():
        paper = json.loads(line)
        if paper["status"] in PRESENTATIONS:
            papers_by_track[paper.get("program_type") or "Main Conference Track"].append(paper)
    for suffix, track in TRACKS.items():
        published = {key: row for key, row in entries.items() if row[2].endswith(f"-Paper-{suffix}.pdf")}
        papers = papers_by_track[track]
        previous = {paper["id"]: existing[paper["id"]] for paper in papers if paper["id"] in existing}
        matched = reconcile(papers, previous, published, digest)
        if args.verify_unmatched:
            match_unlinked_abstracts(papers, matched, published, cache, digest, PUBLISHER)
        results.update(matched)
        linked = {matched.get(paper["id"], {}).get("pdf_url", paper["pdf_url"]) for paper in papers}
        listed = {row[2] for row in published.values()}
        print(f"{track}: {len(linked & listed)}/{len(listed)} papers linked", flush=True)
    if results != existing:
        save_proceedings_links(path, results)


if __name__ == "__main__":
    main()
