"""Match archived ICLR 2026 poster assignments to current main-track records."""
import csv
import hashlib
import io
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.sync_library import DATA, ROOT, Cache, write_json
from scripts.sync_neurips_program import title_key

INDEX = "https://iclr.cc/virtual/2026/papers.html?layout=mini"
ARCHIVE = (
    "https://raw.githubusercontent.com/naufalso/ICLR-2026-Explorer/"
    "627cdcfc16997a512c80fde7610b5a5896340b16/data/iclr2026/papers.csv"
)
ARCHIVE_SHA256 = "4a7f58e95d99cb3d5590b1d5c38bbe6f4fc7ee820187986c56b900392208c8c7"
BOARD = re.compile(r"Pavilion [34] (?:P[34]-#|#P[34]-)\d+")
PAPER_PAGE = re.compile(r"https://iclr\.cc/virtual/2026/poster/\d+")


def rows_from(path):
    with path.open() as stream:
        return list(map(json.loads, stream))


def match_posters(archive, papers, aliases):
    by_title = defaultdict(set)
    by_page = {}
    for paper_id, paper in papers.items():
        record = aliases.get(paper_id, {})
        for title in [paper["title"], record.get("title", ""), *record.get("aliases", [])]:
            if title:
                by_title[title_key(title)].add(paper_id)
        if url := record.get("schedule_url"):
            by_page[url] = paper_id

    matches = set()
    for event in csv.DictReader(io.StringIO(archive.decode("utf-8"))):
        page = event["paper_url"]
        if (event["source_list_url"] != INDEX or event["session_type"] != "Poster"
                or event["schedule_source"] != "detail_page"
                or not PAPER_PAGE.fullmatch(page) or not BOARD.fullmatch(event["room"])
                or not all(event[field] for field in ("session_date", "session_start", "session_end"))):
            continue
        candidates = by_title[title_key(event["title"])]
        paper_id = by_page.get(page)
        if paper_id is None and len(candidates) == 1:
            paper_id = next(iter(candidates))
        if paper_id:
            matches.add(paper_id)
    return matches


def main():
    directory = DATA / "iclr/2026"
    archive = Cache(directory / "raw").get(ARCHIVE)
    if hashlib.sha256(archive).hexdigest() != ARCHIVE_SHA256:
        raise ValueError("Unexpected ICLR 2026 schedule archive checksum")
    papers = {row["id"]: row for row in rows_from(ROOT / "iclr2026/papers.jsonl")
              if row["status"] in {"Oral", "Poster"}}
    aliases = {row["id"]: row for row in rows_from(directory / "program-titles.jsonl")}
    matches = match_posters(archive, papers, aliases)
    if not matches:
        raise ValueError("No ICLR 2026 poster assignments matched")
    counts = Counter(row["status"] for row in papers.values())
    with_oral = sum(papers[key]["status"] == "Oral" for key in matches)
    audit_path = DATA / "presentations/ml.json"
    audits = json.loads(audit_path.read_text())
    audit = audits["iclr/2026"]
    audit["groupIds"]["Poster"] = sorted(matches)
    audit["groupSources"]["Poster"] = INDEX
    audit["sources"] = list(dict.fromkeys([*audit.get("sources", []), audit["source"], INDEX, ARCHIVE]))
    audit["note"] = (
        f"本地快照有 {len(papers):,} 篇主会录取，录取类别为 Oral 的有 {counts['Oral']:,} 篇、"
        f"Poster 的有 {counts['Poster']:,} 篇。Poster 展示筛选按官方会议页面的公开存档核对，"
        f"逐篇匹配了 {len(matches):,} 篇有时段和展板的海报，含 {with_oral:,} 篇 Oral。"
        f"另有 {len(papers) - len(matches):,} 篇录取论文尚未从该存档匹配到展板。"
    )
    write_json(audit_path, audits)
    print(f"ICLR 2026: {len(matches):,} assigned posters, including {with_oral:,} Oral papers")


if __name__ == "__main__":
    main()
