"""Link WACV 2025 presentation badges to the corresponding official programme pages."""
import argparse
from collections import defaultdict
import json
from pathlib import Path
import re
import sys
from urllib.request import build_opener

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.abstract_backfill import read_entries, title_key
from scripts.sync_library import Cache, DATA, write_json
from scripts.sync_vision_presentations import audited_ids, match_entries

SESSION = re.compile(r"^\s*\x07?(Oral|Poster) Session [1-9][,.\s+:]")
ROW = re.compile(r"^\s*(?:[1-9][0-9]*\.?|•)\t[ \t\x07]*(.*)$")
HEADER = re.compile(r"^\s*(?:PROGRAM GUIDE|\d+(?:\s+[|]\s+WACV 2025.*)?|"
                    r"(?:SATURDAY|SUNDAY|MONDAY), MARCH [1-3])\s*$", re.I)
PRINTED_TITLES = {
    "40f2127f95": "Mind the map! Accounting for existing map information when estimating online HDMaps from sensors",
    "4202c5a497": "Improving Change Detection by Incorporating Correspondence Information",
    "481ab6650d": "On-the-Fly Representative Point Selection for Object Detection in Point Cloud",
    "4a564acad5": "Real-Time High Resolution Image Inpainting On Edge Devices",
    "c389f3bfbc": "Gaussian Déjà-vu: Creating Controllable 3D Gaussian Head-Avatars",
    "c3c2ea451f": "MimicGait: A Model Agnostic approach for Occluded Gait Recognition",
    # The programme uses the correct team but expands the name incorrectly.
    "dd70de30bd": "CRAFT: Designing Creative and Functional 3D Objects",
}


def programme_entries(document, label, url):
    import pymupdf

    pages = defaultdict(list)
    rows = []
    active = None
    current = None
    with pymupdf.open(stream=document, filetype="pdf") as pdf:
        for index in range(10, 36):
            for line in pdf[index].get_text().split("\n"):
                if HEADER.fullmatch(line):
                    continue
                if marker := SESSION.match(line):
                    active = marker[1]
                    current = None
                    continue
                if active != label:
                    continue
                pages[index + 1].append(line)
                if re.match(r"^\d{1,2}:\d\d[-–]\d{1,2}:\d\d", line):
                    current = None
                elif row := ROW.match(line):
                    current = [row[1]]
                    rows.append((index + 1, current))
                elif current is not None:
                    current.append(line)
    entries = []
    for page, row in rows:
        text = " ".join(row).replace("\xad ", "").strip(" \x07")
        text = re.sub(r"^\[\d+\]\s*", "", text)
        title, *byline = re.split(r"[, ]?\u2002|\t", text, maxsplit=1)
        authors = byline[0].split(",") if byline else ()
        entries.append((label, title.strip(), authors, f"{url}#page={page}", "", ""))
    return entries, {page: title_key(" ".join(lines)) for page, lines in pages.items()}


def programme_links(papers, ids, evidence, pages, url):
    for paper in papers:
        paper_id = paper["id"]
        if paper_id not in ids or paper_id in evidence:
            continue
        title = title_key(PRINTED_TITLES.get(paper_id, paper["title"]))
        names = {name for author in paper["authors"] if (name := title_key(author))}
        if not title or not names:
            continue
        candidates = []
        for page, text in pages.items():
            combined = text + pages.get(page + 1, "")
            start = combined.find(title)
            if 0 <= start < len(text):
                byline = combined[start + len(title):start + len(title) + 400]
                if sum(name in byline for name in names) >= min(2, len(names)):
                    candidates.append(page)
        if len(candidates) == 1:
            evidence[paper_id] = f"{url}#page={candidates[0]}"
    return evidence


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--refresh", action="store_true")
    args = parser.parse_args()
    folder = DATA / "wacv/2025"
    cache = Cache(folder / "raw", refresh=args.refresh, keep_versions=True, opener=build_opener())
    path = DATA / "presentations/vision.json"
    audits = json.loads(path.read_text())
    audit = audits["wacv/2025"]
    papers = read_entries(folder / "papers.jsonl")
    ids = audited_ids(audit, papers)
    for label in ("Poster", "Oral"):
        url = audit["groupSources"][label]
        entries, pages = programme_entries(cache.get(url), label, url)
        known = match_entries(papers, entries, ids)[label]
        links = programme_links(papers, ids[label], known, pages, url)
        if links.keys() != ids[label]:
            raise ValueError(f"Missing WACV 2025 {label} pages: {sorted(ids[label] - links.keys())}")
        audit.setdefault("groupEvidence", {})[label] = dict(sorted(links.items()))
        print(f"WACV 2025 {label}: {len(links):,} verified programme links")
    write_json(path, audits)


if __name__ == "__main__":
    main()
