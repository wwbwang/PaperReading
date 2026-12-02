"""Match the official AAAI poster schedules to published local records."""
import argparse
import json
import re
import sys
from collections import defaultdict
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.abstract_backfill import title_key
from scripts.paper_keywords import author_search_text
from scripts.sync_library import Cache, DATA, write_json


SITE = "https://aaai.org"
SOURCES = {
    2025: (
        SITE + "/conference/aaai/aaai-25/main-technical-track/",
        tuple((day, SITE + f"/wp-content/uploads/2025/02/AAAI-25-{day}-Poster-Schedule-2.27.25.pdf")
              for day in ("Thursday", "Friday", "Saturday")),
    ),
    2026: (
        SITE + "/conference/aaai/aaai-26/aaai-26-know-before-you-go/#poster-board-display-locations",
        tuple((track, SITE + path) for track, path in (
            ("Main", "/2026-main-track-posters/"),
            ("AI for Social Impact", "/2026-ai-for-social-impact-posters/"),
            ("AI Alignment", "/2026-ai-alignment-posters/"),
            ("Student Abstracts", "/2026-student-abstracts-and-posters-program-posters/"),
            ("IAAI", "/2026-innovative-applications-of-ai-posters/"),
            ("Undergraduate Consortium", "/2026-undergraduate-consortium-posters/"),
        )),
    ),
}


def schedule_rows(document):
    """Read the titled columns of the conference's export tables."""
    import pymupdf

    columns = {}
    with pymupdf.open(stream=document, filetype="pdf") as pdf:
        for page in pdf:
            for table in page.find_tables().tables:
                rows = table.extract()
                if not rows:
                    continue
                header = rows[0]
                normalized = [title_key(name or "") for name in header]
                title = next((i for i, name in enumerate(normalized) if name in {"title", "papertitle"}), None)
                authors = next((i for i, name in enumerate(normalized) if name in {"author", "authors"}), None)
                if title is not None and authors is not None:
                    columns[len(header)] = title, authors
                    rows = rows[1:]
                elif len(header) in columns:
                    # Later pages of the same PDF may begin directly with a paper.
                    title, authors = columns[len(header)]
                else:
                    continue
                for row in rows:
                    if row[title] and row[authors]:
                        yield row[title], re.split(r"[;,]", row[authors])


def name_key(name):
    # Some schedule cells concatenate a given name and surname.
    return author_search_text(name).replace(" ", "")


def match_posters(papers, schedules):
    by_title = defaultdict(list)
    for paper in papers:
        names = set(map(name_key, paper["authors"])) - {""}
        for title in {title_key(t) for t in (paper["title"], *paper.get("title_aliases", ()))}:
            by_title[title].append((paper["id"], names))

    found = set()
    for title, authors in schedules:
        names = set(map(name_key, authors)) - {""}
        candidates = [key for key, published in by_title.get(title_key(title), ())
                      if published and len(published & names) >= min(2, len(published))]
        if len(candidates) == 1:
            found.add(candidates[0])
    return found


def sync(year, refresh):
    directory = DATA / "aaai" / str(year)
    cache = Cache(directory / "raw", refresh=refresh)
    with (directory / "papers.jsonl").open() as stream:
        papers = [json.loads(line) for line in stream]
    program, schedules = SOURCES[year]
    ids = set()
    for label, url in schedules:
        rows = list(schedule_rows(cache.get(url)))
        if not rows:
            raise ValueError(f"No poster schedule rows found in {label}: {url}")
        matched = match_posters(papers, rows)
        ids.update(matched)
        print(f"{year} {label}: {len(matched):,} distinct local records from {len(rows):,} rows", flush=True)

    path = DATA / "presentations" / "ml.json"
    audit = json.loads(path.read_text())
    edition = audit[f"aaai/{year}"]
    edition.setdefault("groupIds", {})["Poster"] = sorted(ids)
    edition["groupSources"]["Poster"] = program
    edition.setdefault("officialCounts", {})["Poster"] = len(ids)
    edition["scheduleNote"] = f"Poster 筛选收录与官方海报日程按题名和作者核对的 {len(ids):,} 条本地记录。"
    edition["sources"] = list(dict.fromkeys([*edition["sources"], program, *(url for _, url in schedules)]))
    edition["verified_at"] = date.today().isoformat()
    write_json(path, audit)
    print(f"{year}: verified {len(ids):,} Poster records", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--year", required=True, type=int, choices=SOURCES)
    parser.add_argument("--refresh", action="store_true")
    args = parser.parse_args()
    sync(args.year, args.refresh)
