"""Import assigned ICML poster presentations from the official 2025–2026 schedules."""
import json
import sys
import unicodedata
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.paper_links import openreview_id, valid_forum, verified_links
from scripts.sync_library import DATA, Cache, write_json
from scripts.sync_neurips_program import title_key

NOTE_PREFIX = " 海报筛选"


def author_keys(names):
    def key(name):
        words = "".join(char for char in unicodedata.normalize("NFKD", name)
                        if not unicodedata.combining(char)).split()
        return (title_key(words[0]), title_key(words[-1])) if words else ("", "")

    return Counter(key(name) for name in names)


def collect(year, source):
    directory = DATA / f"icml/{year}"
    program = Cache(directory / "raw").json(source)
    events = program["results"]
    if program.get("next") or len(events) != program["count"]:
        raise ValueError(f"Incomplete official ICML {year} schedule")
    with (directory / "papers.jsonl").open() as stream:
        rows = {row["id"]: row for row in map(json.loads, stream)}
    verified = verified_links("icml", year)
    forums = {record["forum_id"]: key for key, record in verified.items() if record.get("forum_id")}
    journal_rows = [row for row in rows.values() if row["status"] == "Journal Presentation"]
    journal_urls = {url: row["id"] for row in journal_rows for field in ("paper_url", "program_url")
                    if (url := row.get(field))}
    tracks = {f"https://openreview.net/group?id=ICML.cc/{year}/{track}": track
              for track in ("Conference", "Position_Paper_Track")}
    journals = {"https://api.github.com/repos/JmlrOrg/v25"}
    if year == 2026:
        journals.update({"https://api.github.com/repos/JmlrOrg/v26",
                         "https://api.github.com/repos/JmlrOrg/v27", "TMLR-2026", "ANN-STATS-2026"})
    links = {}
    counts = Counter()
    sessions = {(event["room_name"], event["starttime"], event["endtime"])
                for event in events if event["visible"] and event["poster_position"] and event.get("session")}
    for event in events:
        track = event["sourceurl"]
        if track not in tracks and track not in journals:
            continue
        if event["event_type"] not in {"Poster", "Oral Poster", "Spotlight Poster"}:
            continue
        if not (event["visible"] and event["poster_position"] and event["starttime"]):
            continue
        if (event["room_name"], event["starttime"], event["endtime"]) not in sessions:
            raise ValueError(f"Unconfirmed ICML {year} poster session for event {event['id']}")
        if track in tracks:
            forum = openreview_id(event["paper_url"])
            key = forums.get(forum, forum) if valid_forum(forum) else None
            if key and verified.get(key, {}).get("status") == "Retracted Acceptance":
                continue
        else:
            key = journal_urls.get("https://icml.cc" + event["virtualsite_url"])
            if not key:
                names = author_keys(person["fullname"] for person in event["authors"])
                candidates = [row["id"] for row in journal_rows if title_key(row["title"]) == title_key(event["name"])
                              and names and author_keys(row["authors"]) == names]
                key = candidates[0] if len(candidates) == 1 else None
        if key not in rows or key in links:
            raise ValueError(f"Unmatched or repeated ICML {year} poster event {event['id']}")
        if event.get("virtualsite_url") != f"/virtual/{year}/poster/{event['id']}":
            raise ValueError(f"Unexpected ICML {year} poster URL for event {event['id']}")
        links[key] = "https://icml.cc" + event["virtualsite_url"]
        counts[tracks.get(track, "Journal")] += 1
    if not links:
        raise ValueError(f"No assigned posters in the ICML {year} schedule")
    return links, counts


def main():
    path = DATA / "presentations/ml.json"
    audits = json.loads(path.read_text())
    for year in (2025, 2026):
        audit = audits[f"icml/{year}"]
        source = audit["source"]
        links, counts = collect(year, source)
        keys = sorted(links)
        audit.setdefault("groupEvidence", {})["Poster"] = dict(sorted(links.items()))
        audit["groupIds"]["Poster"] = keys
        audit["groupSources"]["Poster"] = source
        audit.setdefault("officialCounts", {})["Poster"] = len(keys)
        audit["note"] = audit["note"].split(NOTE_PREFIX, 1)[0] + (
            f"{NOTE_PREFIX}依据官方会场日期和展板编号，共 {len(keys):,} 篇"
            f"（主赛道 {counts['Conference']:,} 篇、立场论文 {counts['Position_Paper_Track']:,} 篇、"
            f"受邀期刊 {counts['Journal']:,} 篇）。有海报安排的 Oral 和 Spotlight 也可通过此筛选找到。"
        )
        print(f"ICML {year}: {len(keys):,} assigned posters")
    write_json(path, audits)


if __name__ == "__main__":
    main()
