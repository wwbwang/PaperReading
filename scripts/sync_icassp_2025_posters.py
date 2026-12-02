"""Reconcile the official ICASSP 2025 poster and lecture schedules with IEEE proceedings."""
import json
import re
import sys
from collections import defaultdict
from pathlib import Path
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.sync_library import DATA, Cache, base, clean, write_json, write_papers
from scripts.paper_links import program_resource_url
from scripts.sync_neurips_program import title_key

PROGRAM = "https://icassp25.conflux.events/program"
API = "https://icassp25.conflux.events/api/conflux/timeblocks"
DOI = re.compile(r"10\.1109/icassp49660\.2025\.(\d+)", re.I)
DOCUMENT = re.compile(r"https://ieeexplore\.ieee\.org/(?:abstract/)?document/(\d+)/?")
PROGRAM_IDS = {"Poster": "icassp-2025-poster-", "Oral": "icassp-2025-oral-"}
# The program gives these works a different title. Match by author roster and abstract.
PROCEEDINGS_NUMBERS = {
    47237: "10889546",
    47575: "10888561",
    48448: "10889376",
    49627: "10887786",
    50907: "10890635",
    51413: "10887965",
    51535: "10890661",
    52130: "10889454",
    52339: "10888779",
    52840: "10890709",
    53782: "10890572",
    53787: "10888470",
}


def program_paper(label, event, numbers):
    url = f"https://ieeexplore.ieee.org/document/{next(iter(numbers))}" if len(numbers) == 1 else PROGRAM
    authors = list(dict.fromkeys(
        user["display_name"].strip() for user in event["users"] or ()
        if "AUTHOR" in (user.get("roles") or ()) and (user.get("display_name") or "").strip()
    ))
    paper = base("icassp", 2025, f"{PROGRAM_IDS[label]}{event['id']}", event["name"], url)
    paper.update(abstract=clean(event["abstract"]), authors=authors, status=f"{label} (program only)",
                 program_type={"Poster": "官方海报日程", "Oral": "官方口头报告日程"}[label],
                 program_url=PROGRAM, source="ICASSP 官方日程",
                 abstract_source="官方日程摘要", abstract_url=PROGRAM)
    if not paper["title"] or not paper["abstract"] or not authors:
        raise ValueError(f"Incomplete metadata for ICASSP 2025 {label} event {event['id']}")
    return paper


def presentation_media(label, event):
    directory, name = ("posters", "Posters?") if label == "Poster" else ("slides", "Slides")
    files = set()
    for item in event["links"] or ():
        if item.get("type") != "DOCUMENT" or not re.fullmatch(name + r"(?: [0-9]+ \(PDF\))?", item.get("name") or ""):
            continue
        url = program_resource_url(item.get("url"))
        parsed = urlsplit(url)
        if (parsed.netloc in {"confcats-event-sessions.s3.amazonaws.com", "confcats-event-sessions.s3.us-east-1.amazonaws.com"}
                and re.fullmatch(rf"/icassp25/{directory}/[0-9]+(?:_[0-9]+)?\.pdf", parsed.path)
                and (not parsed.query or re.fullmatch(r"VersionId=[-._A-Za-z0-9%]+", parsed.query))
                and not parsed.fragment):
            files.add(url)
    return next(iter(files)) if len(files) == 1 else None


def reconcile(label, sessions, by_number, by_title):
    events = [paper for session in sessions for paper in session["presentations"] or ()]
    if not events or len({paper["id"] for paper in events}) != len(events):
        raise ValueError(f"Missing or duplicated ICASSP 2025 {label} events")
    matched = set()
    program_only = []
    evidence = {}
    for event in events:
        numbers = {link[1] for item in event["links"] or () if (link := DOCUMENT.fullmatch(item["url"] or ""))}
        if number := PROCEEDINGS_NUMBERS.get(event["id"]):
            if number not in by_number or (numbers and number not in numbers):
                raise ValueError(f"Conflicting IEEE document number for ICASSP 2025 {label} event {event['id']}")
            numbers.add(number)
        candidates = {by_number[number] for number in numbers if number in by_number}
        if not numbers:
            candidates = by_title[title_key(event["name"])]
        if len(candidates) != 1:
            if candidates:
                raise ValueError(f"Ambiguous match for ICASSP 2025 {label} event {event['id']}")
            paper = program_paper(label, event, numbers)
            program_only.append(paper)
            paper_id = paper["id"]
        else:
            paper_id = next(iter(candidates))
            if paper_id in matched:
                raise ValueError(f"Multiple {label} events matched ICASSP 2025 paper {paper_id}")
            matched.add(paper_id)
        if url := presentation_media(label, event):
            evidence[paper_id] = url
    if not matched:
        raise ValueError(f"No ICASSP 2025 {label} events matched the proceedings")
    # A file assigned to multiple papers cannot verify any individual entry.
    counts = defaultdict(int)
    for url in evidence.values():
        counts[urlsplit(url).path] += 1
    return matched, program_only, {paper_id: url for paper_id, url in evidence.items() if counts[urlsplit(url).path] == 1}


def main():
    directory = DATA / "icassp/2025"
    archive = Cache(directory / "raw").json(API)
    sessions = [session for day in archive["processedData"]["timeblocksByDay"] for session in day["sessions"]]
    if not archive["success"] or len(sessions) != archive["itemsRetrieved"] or len(sessions) != archive["totalItemsAvailable"]:
        raise ValueError("Incomplete ICASSP 2025 program response")
    sessions = [session for session in sessions if session["status"] == "PUBLISHED"]
    schedule = {
        "Oral": [session for session in sessions if any(kind["name"] == "Lecture" for kind in session["types"] or ())],
        "Poster": [session for session in sessions if session["type"] == "POSTER SESSION"],
    }

    prefixes = tuple(PROGRAM_IDS.values())
    by_number = {}
    by_title = defaultdict(set)
    with (directory / "papers.jsonl").open() as stream:
        for paper in map(json.loads, stream):
            if paper["id"].startswith(prefixes):
                continue
            by_title[title_key(paper["title"])].add(paper["id"])
            if match := DOI.fullmatch(paper.get("doi") or ""):
                by_number[match[1]] = paper["id"]

    path = DATA / "presentations/other.json"
    audits = json.loads(path.read_text())
    audit = audits["icassp/2025"]
    audit["source"] = PROGRAM
    audit["sources"] = list(dict.fromkeys([PROGRAM, API, *audit.get("sources", [])]))
    supplemental_rows = []
    notes = []
    for label, sessions in schedule.items():
        matched, program_only, evidence = reconcile(label, sessions, by_number, by_title)
        scheduled_ids = matched | {paper["id"] for paper in program_only}
        audit.setdefault("groupIds", {})[label] = sorted(scheduled_ids)
        audit.setdefault("groupEvidence", {})[label] = dict(sorted(evidence.items()))
        audit["groupSources"][label] = PROGRAM
        additional = {paper_id for title in audit["groups"][label] for paper_id in by_title[title_key(title)]} - matched
        notes.append(
            f"{label} 按官方日程核对 {len(sessions):,} 个场次、{len(scheduled_ids):,} 条展示记录，"
            f"其中 {len(matched):,} 篇已与会议论文集对应，{len(program_only):,} 篇按官方日程收录。"
            + (f"另保留 {len(additional):,} 篇已核实的论文。" if additional else "")
        )
        supplemental_rows.extend(program_only)
        print(f"ICASSP 2025 {label}: {len(matched):,} proceedings matches, {len(program_only):,} program-only records, {len(evidence):,} materials")
    audit["note"] = ("".join(notes) + "带链接的 Poster、Oral 分别打开主办方日程列出的海报和幻灯片。"
                     "三个 Industry Spotlight 专题为活动场次，无逐篇论文名单。")
    supplement = DATA / "presentations/icassp-2025-papers.jsonl"
    with supplement.open() as stream:
        existing = [paper for paper in map(json.loads, stream) if not paper["id"].startswith(prefixes)]
    write_papers(supplement, [*existing, *supplemental_rows])
    write_json(path, audits)


if __name__ == "__main__":
    main()
