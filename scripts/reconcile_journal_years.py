"""Reconcile journal entries after refreshing the destination publication year."""

import argparse
import hashlib
import json
from pathlib import Path
import tempfile

from scripts import sync_library as sync
from scripts.abstract_preprints import public_roster
from scripts.paper_keywords import keyword_search_text
from scripts.paper_links import matched_related_source, verified_links
from scripts.paper_venues import ISSNS, VENUES, YEARS
from scripts.raw_sources import crossref_deposits
from scripts.storage import file_lock

JOURNALS = tuple(venue for venue in ISSNS if VENUES[venue][1] == "journal")
ALIAS_FILE = Path("presentations/excluded-publication-records.jsonl")


def edition(venue, year):
    directory = sync.DATA / venue / str(year)
    manifest = json.loads((directory / "manifest.json").read_text())
    papers = (directory / "papers.jsonl").read_bytes()
    if hashlib.sha256(papers).hexdigest() != manifest["sha256"]:
        raise ValueError(f"Invalid snapshot checksum for {venue}/{year}")
    return directory, manifest, {p["doi"].casefold(): p for p in map(json.loads, papers.splitlines())
                                 if p.get("doi") and p["status"] == "Published"}


def keeps_reading_material(previous, current):
    for field in ("abstract", "arxiv_url", "pdf_url", "keywords"):
        if previous.get(field) and not current.get(field):
            return False
    if previous.get("preprint_abstract") and not (current.get("abstract") or current.get("preprint_abstract")):
        return False
    return not previous.get("external_abstract") or any(
        current.get(field) for field in ("abstract", "preprint_abstract", "external_abstract"))


def reconcile(venue, from_year, to_year):
    old_dir, old_manifest, old = edition(venue, from_year)
    new_dir, new_manifest, new = edition(venue, to_year)
    duplicates = old.keys() & new.keys()
    if not duplicates:
        return []
    prefix = f"https://api.crossref.org/journals/{ISSNS[venue]}/works?"
    earlier = crossref_deposits(old_dir / "raw", [*old_manifest["sources"], *old_manifest.get("retained_publication_sources", ())],
                               prefix, {doi: old[doi].get("publication_date") for doi in duplicates})
    later = crossref_deposits(new_dir / "raw", new_manifest["sources"], prefix,
                             {doi: new[doi].get("publication_date") for doi in duplicates})
    link_directory = sync.DATA / "paper-links"
    old_links = verified_links(venue, from_year, link_directory)
    new_links = verified_links(venue, to_year, link_directory)
    path = sync.DATA / ALIAS_FILE
    saved = path.read_text() if path.is_file() else ""
    aliases = {(row["venue"], row["year"], row["id"]): row for row in map(json.loads, saved.splitlines())}
    moves, additions = [], []
    for doi in sorted(duplicates):
        previous, current = old[doi], new[doi]
        roster = public_roster(previous["authors"])
        identity_matches = (previous["id"] == current["id"]
                            and keyword_search_text(previous["title"]) == keyword_search_text(current["title"])
                            and roster and roster == public_roster(current["authors"]))
        year_verified = (doi in earlier and doi in later
                         and previous["publication_date"][0] == from_year and current["publication_date"][0] == to_year
                         and later[doi][0] > earlier[doi][0])
        old_source = matched_related_source(previous, old_links.get(previous["id"], {}))
        new_source = matched_related_source(current, new_links.get(current["id"], {}))
        keeps_source = not old_source or old_source["url"] == (new_source or {}).get("url")
        if not identity_matches or not year_verified or not keeps_source or not keeps_reading_material(previous, current):
            print(f"Unresolved publication year for {doi}")
            continue
        source_id, target_id = (venue, from_year, previous["id"]), (venue, to_year, current["id"])
        alias = aliases.get(source_id)
        if target_id in aliases or (alias and (alias.get("canonical_year"), alias.get("canonical_id"))
                                    != (to_year, current["id"])):
            print(f"Existing alias needs review for {doi}")
            continue
        if not alias:
            additions.append(dict(venue=venue, year=from_year, id=previous["id"], doi=doi, title=previous["title"],
                                  source_url=f"https://api.crossref.org/works/{doi}", canonical_year=to_year,
                                  canonical_id=current["id"], reason="Crossref 出版登记已更新发表年份"))
        moves.append(doi)
    if additions:
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=path.parent) as staging:
            staged = Path(staging) / path.name
            extra = "".join(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n" for row in additions)
            staged.write_text(saved + extra)
            staged.replace(path)
    if moves:
        sync.sync_one(venue, from_year, {})
        sync.publish_catalog()
    return moves


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--venue", choices=JOURNALS, required=True)
    parser.add_argument("--from-year", choices=YEARS, type=int, required=True)
    parser.add_argument("--to-year", choices=YEARS, type=int, required=True)
    args = parser.parse_args()
    if args.from_year == args.to_year:
        parser.error("Choose two different years")
    with file_lock(sync.ROOT / ".runtime/catalog.lock"):
        for doi in reconcile(args.venue, args.from_year, args.to_year):
            print(f"{doi}: {args.from_year} → {args.to_year}")


if __name__ == "__main__":
    main()
