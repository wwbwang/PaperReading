"""Match the official AAAI poster schedules to local paper and program records."""
import argparse
import json
import re
import sys
from bisect import bisect_right
from collections import Counter, defaultdict
from datetime import date
from difflib import SequenceMatcher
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
        for page_number, page in enumerate(pdf, start=1):
            tables = page.find_tables().tables
            if not tables:
                for title, authors in borderless_schedule_rows(page):
                    yield page_number, title, authors
            for table in tables:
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
                        yield page_number, row[title], re.split(r"[;,]", row[authors])


def borderless_schedule_rows(page):
    """Read AAAI's Date / Board / Paper Title / Authors layout without printed edges."""
    words = page.get_text("words")
    if not words:
        return
    first_line = min(word[1] for word in words)
    header = sorted((word for word in words if word[1] < first_line + 2), key=lambda word: word[0])
    if [word[4] for word in header] != ["Date", "Board", "Paper", "Title", "Authors"]:
        return
    _, board_x, title_x, _, author_x = (word[0] for word in header)
    boundaries = sorted(word[1] - 2 for word in words
                        if abs(word[0] - board_x) < 1 and re.fullmatch(r"[0-9]+", word[4]))
    cells = [([], []) for _ in boundaries]
    for word in words:
        if word[0] < title_x - 1:
            continue
        index = bisect_right(boundaries, word[1]) - 1
        if index >= 0:
            column = int(word[0] >= author_x - 1)
            cells[index][column].append(word)

    def cell_text(cell):
        return " ".join(word[4] for word in sorted(cell, key=lambda word: (round(word[1]), word[0])))

    for title, authors in cells:
        if title and authors:
            yield cell_text(title), re.split(r"[;,]", cell_text(authors))


def name_key(name):
    # Some schedule cells concatenate a given name and surname.
    return author_search_text(name).replace(" ", "")


def schedule_text(value):
    # Some AAAI PDF cells render UTF-8 bytes as Mac Roman characters.
    try:
        return value.encode("mac_roman").decode("utf-8")
    except UnicodeError:
        return value


def name_forms(value):
    parts = author_search_text(value).split()
    if len(parts) > 2 and any(len(part) == 1 for part in parts[1:-1]):
        parts = [parts[0], *(part for part in parts[1:-1] if len(part) > 1), parts[-1]]
    return {"".join(parts), "".join(parts[-1:] + parts[:-1])} - {""}


def author_match_count(published, scheduled):
    published_forms = list(map(name_forms, published))
    scheduled_forms = list(map(name_forms, scheduled))
    pairs = [(i, j) for i, left in enumerate(published_forms)
             for j, right in enumerate(scheduled_forms) if left & right]
    left_counts = Counter(i for i, _ in pairs)
    right_counts = Counter(j for _, j in pairs)
    return sum(1 for i, j in pairs if left_counts[i] == right_counts[j] == 1)


def close_title(schedule, published):
    if min(len(schedule), len(published)) < 30:
        return False
    # Require a prefix or suffix for added subtitles and a close edit otherwise.
    if schedule.startswith(published) or schedule.endswith(published):
        return True
    if published.startswith(schedule) or published.endswith(schedule):
        return True
    return SequenceMatcher(None, schedule, published, autojunk=False).ratio() >= 0.90


def match_posters(papers, schedules, confirmed=()):
    """Return the first verified PDF page where each local paper appears."""
    by_title = defaultdict(list)
    by_roster = defaultdict(list)
    by_doi = defaultdict(set)
    for paper in papers:
        authors = paper["authors"]
        names = frozenset(map(name_key, authors)) - {""}
        titles = {title_key(t) for t in (paper["title"], *paper.get("title_aliases", ()))}
        for title in titles:
            by_title[title].append((paper["id"], authors, names))
        if names and len(names) == len(authors):
            by_roster[names].append((paper["id"], titles))
        if paper.get("doi"):
            by_doi[paper["doi"].lower()].add(paper["id"])

    confirmed_rows = defaultdict(set)
    for entry in confirmed:
        title = title_key(schedule_text(entry["schedule_title"]))
        names = frozenset(map(name_key, map(schedule_text, entry["schedule_authors"]))) - {""}
        confirmed_rows[title, names].update(by_doi.get(entry["doi"], ()))

    found = {}
    for page, title, authors in schedules:
        title = title_key(schedule_text(title))
        authors = list(map(schedule_text, authors))
        names = frozenset(map(name_key, authors)) - {""}
        verified = confirmed_rows.get((title, names))
        if verified:
            if len(verified) == 1:
                found.setdefault(next(iter(verified)), page)
            continue
        same_title = by_title.get(title, ())
        candidates = [key for key, _, published in same_title
                      if published and len(published & names) >= min(2, len(published))]
        if not candidates and same_title:
            candidates = [key for key, listed, published in same_title
                          if published and author_match_count(listed, authors) >= min(2, len(published))]
        if not same_title and len(names) == len(authors):
            roster_matches = by_roster.get(names, ())
            if len(roster_matches) == 1:
                key, titles = roster_matches[0]
                if any(close_title(title, published) for published in titles):
                    candidates = [key]
        if len(candidates) == 1:
            found.setdefault(candidates[0], page)
    return found


def sync(year, refresh):
    directory = DATA / "aaai" / str(year)
    cache = Cache(directory / "raw", refresh=refresh)
    with (directory / "papers.jsonl").open() as stream:
        papers = [json.loads(line) for line in stream]
    matches = DATA / "presentations" / "aaai-poster-matches.jsonl"
    confirmed = defaultdict(list)
    if matches.is_file():
        with matches.open() as stream:
            for entry in map(json.loads, stream):
                if entry["year"] == year:
                    confirmed[entry["schedule"]].append(entry)
    program, schedules = SOURCES[year]
    sources = {url for _, url in schedules}
    # These rows have been checked against their exact PDF pages. Some have
    # corrected titles or names that cannot be matched to the printed cells.
    evidence = {}
    for paper in papers:
        if paper["status"] != "Poster (program only)" or paper.get("source") != "AAAI 官方海报日程":
            continue
        url, _, fragment = paper["paper_url"].partition("#")
        if url not in sources or not re.fullmatch(r"page=[1-9][0-9]*", fragment):
            raise ValueError(f"Unverified schedule URL for AAAI {year} paper {paper['id']}")
        evidence[paper["id"]] = paper["paper_url"]
    program_only = len(evidence)
    for label, url in schedules:
        rows = list(schedule_rows(cache.get(url)))
        if not rows:
            raise ValueError(f"No poster schedule rows found in {label}: {url}")
        matched = match_posters(papers, rows, confirmed[label])
        for paper_id, page in matched.items():
            evidence.setdefault(paper_id, f"{url}#page={page}")
        print(f"{year} {label}: {len(matched):,} distinct local records from {len(rows):,} rows", flush=True)

    path = DATA / "presentations" / "ml.json"
    audit = json.loads(path.read_text())
    edition = audit[f"aaai/{year}"]
    edition.setdefault("groupIds", {})["Poster"] = sorted(evidence)
    edition.setdefault("groupEvidence", {})["Poster"] = dict(sorted(evidence.items()))
    edition["groupSources"]["Poster"] = program
    edition.setdefault("officialCounts", {})["Poster"] = len(evidence)
    edition["scheduleNote"] = f"Poster 筛选收录与官方海报日程核对的 {len(evidence):,} 条本地记录。标签直达 PDF 对应页。"
    if program_only:
        edition["scheduleNote"] += f"其中 {program_only:,} 条仅见于日程，正式出版待核实。"
    edition["sources"] = list(dict.fromkeys([*edition["sources"], program, *(url for _, url in schedules)]))
    edition["verified_at"] = date.today().isoformat()
    write_json(path, audit)
    print(f"{year}: verified {len(evidence):,} Poster records with PDF page links", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--year", required=True, type=int, choices=SOURCES)
    parser.add_argument("--refresh", action="store_true")
    args = parser.parse_args()
    sync(args.year, args.refresh)
