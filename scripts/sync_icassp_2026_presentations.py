"""Publish ICASSP 2026 paper links from the audited official programme."""
import json
import re
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.abstract_backfill import read_entries, title_key
from scripts.sync_library import DATA, write_json

PAPER_PAGE = "https://cmsworkshops.com/ICASSP2026/view_paper.php?PaperNum="


def match_presentation_links(papers, schedule, memberships):
    by_id = {paper["id"]: paper for paper in papers}
    links = {label: {} for label in ("Oral", "Poster")}
    seen = set()
    for listing in schedule:
        paper_id, label, number = (listing[k] for k in ("matched_paper_id", "session_type", "number"))
        page = PAPER_PAGE + number
        source_url = page + "&bare=1"
        if (not re.fullmatch(r"[1-9][0-9]*", number) or number in seen
                or listing["source_url"] != source_url or paper_id not in memberships.get(label, ())):
            raise ValueError(f"Unexpected ICASSP presentation {number}")
        seen.add(number)
        paper = by_id[paper_id]
        if (title_key(listing["title"]) not in map(title_key, (paper["title"], *paper.get("title_aliases", ())))
                and paper.get("program_url") not in (page, source_url)):
            raise ValueError(f"Schedule title no longer matches ICASSP paper {paper_id}")
        if canonical := listing.get("canonical_doi"):
            # A duplicated publication can have a second poster slot. Keep the canonical slot.
            if canonical.lower() != (paper.get("doi") or "").lower() or canonical.lower() == listing.get("doi", "").lower():
                raise ValueError(f"Invalid duplicate ICASSP publication {number}")
            continue
        if paper_id in links[label]:
            raise ValueError(f"Duplicate {label} links for ICASSP paper {paper_id}")
        links[label][paper_id] = page
    for label, evidence in links.items():
        if not evidence or evidence.keys() != memberships[label]:
            raise ValueError(f"Incomplete ICASSP 2026 {label} schedule linkage")
    links["Journal Presentation"] = {}
    for paper_id in memberships.get("Journal Presentation", ()):
        paper = by_id[paper_id]
        page = paper.get("program_url", "").removesuffix("&bare=1")
        if paper["status"] != "Journal Presentation" or not re.fullmatch(re.escape(PAPER_PAGE) + r"[1-9][0-9]*", page):
            raise ValueError(f"Unverified ICASSP journal presentation {paper_id}")
        links["Journal Presentation"][paper_id] = page
    return links


def main():
    folder = DATA / "icassp/2026"
    schedule = read_entries(folder / "raw/official-program.jsonl")
    if not schedule:
        raise ValueError("The audited ICASSP 2026 programme is missing")
    path = DATA / "presentations/other.json"
    audits = json.loads(path.read_text())
    edition = audits["icassp/2026"]
    memberships = {label: set(papers) for label, papers in edition["groupIds"].items()}
    evidence = match_presentation_links(read_entries(folder / "papers.jsonl"), schedule, memberships)
    for label, links in evidence.items():
        if links:
            edition["groupEvidence"][label] = dict(sorted(links.items()))
    write_json(path, audits)
    print({label: len(links) for label, links in evidence.items()})


if __name__ == "__main__":
    main()
