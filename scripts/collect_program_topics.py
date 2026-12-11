"""Read public, conference-assigned topics separately from author keywords."""

import argparse
import re
from collections import defaultdict
from urllib.request import build_opener

from scripts.abstract_backfill import LIBRARY, ROOT, read_entries, title_key
from scripts.paper_links import openreview_id
from scripts.paper_keywords import pdf_keyword_terms, public_keyword_terms
from scripts.publication_details import PROGRAM_TOPIC_SITES as SITES
from scripts.storage import file_lock
from scripts.sync_icassp_2025_posters import API as ICASSP_API, DOI as ICASSP_DOI, PROGRAM as ICASSP_PROGRAM, PROGRAM_IDS, reconcile
from scripts.sync_library import Cache, apply_program_titles, clean, write_papers
from scripts.sync_vision_resources import matching_posters

def matched_posters(venue, year, papers, events):
    if venue == "eccv":
        yield from matching_posters(venue, year, papers, events)
        return
    by_url = defaultdict(list)
    by_forum = {}
    for paper in papers:
        for url in {paper.get("paper_url"), paper.get("program_url")} - {None, ""}:
            by_url[url].append(paper)
        by_forum[paper["id"]] = paper
    for event in events:
        path = f"/virtual/{year}/poster/{event['id']}"
        if (event.get("eventtype") != "Poster" or event.get("visible") is not True
                or event.get("virtualsite_url") != path):
            continue
        url = SITES[venue] + path
        matches = {paper["id"]: paper for paper in by_url[url]}
        if paper := by_forum.get(openreview_id(event.get("paper_url"))):
            matches[paper["id"]] = paper
        if len(matches) != 1:
            continue
        paper, = matches.values()
        if title_key(event["name"]) in {title_key(t) for t in (paper["title"], *paper.get("title_aliases", ()))}:
            yield paper, event, url


def topics(venue, year, papers, events):
    found, conflicts = {}, set()
    for paper, event, url in matched_posters(venue, year, papers, events):
        raw = event.get("keywords") if venue == "eccv" else event.get("topic")
        if isinstance(raw, str):
            raw = [re.sub(r"\s*->\s*", " › ", raw)]
        terms = public_keyword_terms(raw if isinstance(raw, list) else [])
        if not terms:
            continue
        row = dict(id=paper["id"], title=paper["title"], program_topics=terms, source_url=url)
        if found.setdefault(paper["id"], row) != row:
            conflicts.add(paper["id"])
    return {key: row for key, row in found.items() if key not in conflicts}


def icassp_2025_metadata(papers, page):
    sessions = [s for day in page["processedData"]["timeblocksByDay"] for s in day["sessions"]]
    if not page["success"] or len(sessions) != page["itemsRetrieved"] or len(sessions) != page["totalItemsAvailable"]:
        raise ValueError("Incomplete ICASSP 2025 public schedule")
    sessions = [s for s in sessions if s["status"] == "PUBLISHED"]
    groups = {
        "Oral": [s for s in sessions if any(t["name"] == "Lecture" for t in s["types"] or ())],
        "Poster": [s for s in sessions if s["type"] == "POSTER SESSION"],
    }
    by_id = {paper["id"]: paper for paper in papers}
    by_number, by_title = {}, defaultdict(set)
    for paper in papers:
        if paper["id"].startswith(tuple(PROGRAM_IDS.values())):
            continue
        by_title[title_key(paper["title"])].add(paper["id"])
        if m := ICASSP_DOI.fullmatch(paper.get("doi") or ""):
            by_number[m[1]] = paper["id"]
    assigned, keywords = defaultdict(set), {}
    for label, selected in groups.items():
        *_, identities = reconcile(label, selected, by_number, by_title)
        for session in selected:
            name = clean(session["name"]).strip()
            for event in session["presentations"] or ():
                paper_id = identities[event["id"]]
                if not (paper := by_id.get(paper_id)):
                    continue
                if name:
                    assigned[paper_id].add(name)
                if paper.get("keywords") or title_key(event["name"]) != title_key(paper["title"]):
                    continue
                abstract = event.get("abstract") or ""
                if match := re.search(r"(?:^|[.!?]\s+)\s*(?:index terms|key\s*words)\s*[:—–-]\s*(.+)\Z", abstract, re.I | re.S):
                    terms = public_keyword_terms(pdf_keyword_terms(match[1], abstract[:match.start()]))
                    if 2 <= len(terms) <= 12:
                        keywords[paper_id] = dict(id=paper_id, title=paper["title"], keywords=terms,
                                                  source_url=ICASSP_PROGRAM, program_event_id=event["id"])
    records = {key: dict(id=key, title=by_id[key]["title"], program_topics=sorted(names), source_url=ICASSP_PROGRAM)
               for key, names in assigned.items()}
    return records, keywords


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--venues", nargs="+", choices=[*SITES, "icassp"], required=True)
    parser.add_argument("--year", type=int, choices=(2025, 2026), default=2026)
    parser.add_argument("--refresh", action="store_true")
    args = parser.parse_args()
    year = args.year
    if "icassp" in args.venues and year != 2025:
        parser.error("ICASSP program topics are supported only for 2025")
    for venue in args.venues:
        folder = LIBRARY / venue / str(year)
        cache = Cache(folder / "raw", refresh=args.refresh, opener=build_opener())
        if venue == "icassp":
            page = cache.json(ICASSP_API)
        else:
            source = f"{SITES[venue]}/static/virtual/data/{venue}-{year}-orals-posters.json"
            page = cache.json(source)
            events = page["results"]
            if not events or page.get("next") or page["count"] != len(events):
                raise ValueError(f"{venue}: incomplete public schedule")
        with file_lock(ROOT / ".runtime/catalog.lock"):
            paper_path = ROOT / "iclr2026/papers.jsonl" if (venue, year) == ("iclr", 2026) else folder / "papers.jsonl"
            papers = read_entries(paper_path)
            apply_program_titles(folder, papers)
            if venue == "icassp":
                records, keywords = icassp_2025_metadata(papers, page)
                keyword_path = LIBRARY / "keywords/icassp-2025.jsonl"
                prior = {r["id"]: r for r in read_entries(keyword_path)}
                added = {key: dict(row, source_sha256=cache.sources[0]["sha256"])
                         for key, row in keywords.items() if key not in prior}
                if added:
                    write_papers(keyword_path, [*prior.values(), *added.values()])
                print(f"icassp/2025: {len(added)} keyword blocks explicitly labeled in published abstracts", flush=True)
            else:
                records = topics(venue, year, papers, events)
            if not records:
                raise ValueError(f"{venue}: no topics validated")
            path = folder / "program-topics.jsonl"
            if {r["id"]: r for r in read_entries(path)} != records:
                write_papers(path, records.values())
        print(f"{venue}/{year}: {len(records)} paper topics from the official program", flush=True)


if __name__ == "__main__":
    main()
