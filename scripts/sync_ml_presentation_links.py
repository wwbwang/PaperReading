"""Verify the individual Oral, Spotlight and Poster links in ICML and NeurIPS."""
import argparse
from collections import defaultdict
import json
from pathlib import Path
import re
import sys
from urllib.request import build_opener

from bs4 import BeautifulSoup

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.abstract_backfill import read_entries, title_key
from scripts.openreview_tracks import NEURIPS_TRACKS
from scripts.paper_links import openreview_id, valid_forum, verified_links
from scripts.sync_conference_schedule_links import text_fragment
from scripts.sync_icml_posters import collect
from scripts.sync_neurips_program import creative_poster_pages, neurips_research_links, presenting_journal
from scripts.sync_library import Cache, DATA, write_json
from scripts.sync_ml_resources import POSTER_TYPES, presentation_identity, schedule_event
from scripts.sync_vision_presentations import author_keys

LABELS = ("Oral", "Spotlight", "Poster")
NEURIPS_2025_PANELS = (128225, 128226)
NEURIPS_2025_POSITION_TITLES = {
    "mfd6GRW4Az": "Machine Unlearning Doesn’t Do What You Think: Lessons for Generative AI Policy, Research, and Practice",
}
CREATIVE_PROGRAM = "https://neurips.cc/virtual/2025/loc/san-diego/"


def official_events(venue, year, source):
    response = Cache(DATA / f"{venue}/{year}/raw").json(source)
    events = response["results"]
    if response.get("next") or len(events) != response["count"]:
        raise ValueError(f"Incomplete official {venue} {year} schedule")
    return events


def published_ids(audit, papers):
    result = {}
    for label in LABELS:
        keys = {title_key(title) for title in audit.get("groups", {}).get(label, ())}
        result[label] = set(audit.get("groupIds", {}).get(label, ()))
        result[label].update(p["id"] for p in papers if title_key(p["title"]) in keys)
    return result


def scheduled_icml(year, audit):
    posters, _ = collect(year, audit["source"])
    events = [e for e in official_events("icml", year, audit["source"]) if schedule_event(e, year)]
    by_event = {e["id"]: e for e in events}
    verified = verified_links("icml", year)
    aliases = {entry["forum_id"]: pid for pid, entry in verified.items() if entry.get("forum_id")}
    tracks = {f"https://openreview.net/group?id=ICML.cc/{year}/{track}"
              for track in ("Conference", "Position_Paper_Track")}
    result = {"Oral": {}, "Spotlight": {}, "Poster": posters}
    for event in events:
        if event.get("sourceurl") not in tracks:
            continue
        kind = event["event_type"]
        if kind == "Oral" and event.get("session") and event.get("starttime"):
            label = "Oral"
        elif ((year == 2025 and kind == "Spotlight Poster") or
              (year == 2026 and kind in POSTER_TYPES and (event.get("decision") or "").lower() == "accept (spotlight)")):
            label = "Spotlight"
        else:
            continue
        forum, _ = presentation_identity(event, by_event)
        paper = aliases.get(forum, forum)
        if verified.get(paper, {}).get("status") == "Retracted Acceptance":
            continue
        if not paper or paper in result[label]:
            raise ValueError(f"Unverified ICML {year} {label} identity for event {event['id']}")
        result[label][paper] = "https://icml.cc" + event["virtualsite_url"]
    return result


def neurips_evidence(year, audit, papers, links, creative_links=None):
    ids = published_ids(audit, papers)
    result = {label: {pid: url for pid, url in links[label].items() if pid in ids[label]} for label in LABELS}
    for label in ("Oral", "Poster"):
        for pid, url in audit.get(f"main{label}Pages", {}).items():
            if pid in ids[label]:
                result[label].setdefault(pid, url)
    if year == 2025:
        cache = Cache(DATA / "neurips/2025/raw", keep_versions=True, opener=build_opener())
        position = [p for p in papers if p["id"] in ids["Oral"] - result["Oral"].keys()
                    and p.get("program_type") == "Position Paper Track"]
        result["Oral"].update(neurips_position_panels(cache, position))
        result["Poster"].update(creative_links or {})
    else:
        supplement = read_entries(DATA / "presentations/neurips-2026-papers.jsonl")
        result["Poster"].update({pid: url for pid, url in creative_poster_pages(supplement).items()
                                 if pid in ids["Poster"]})
    missing = {label: ids[label] - result[label].keys() for label in LABELS}
    if any(missing.values()):
        raise ValueError(f"Missing NeurIPS {year} paper-level events: {missing}")
    return result


def neurips_journal_links(year, audit, papers, events, cache):
    label = "Journal Presentation"
    expected = set(audit["groupIds"][label])
    audited = {p["id"]: p for p in papers if p["id"] in expected}
    result = {}
    for event in events:
        if (event["eventtype"] != "Poster" or not event.get("visible")
                or not presenting_journal(year, event.get("sourceurl") or "")):
            continue
        paper_id = f"journal-{event['id']}"
        if (paper := audited.get(paper_id)) is None or paper["source"] != "NeurIPS 期刊展示官方日程":
            continue
        path = f"/virtual/{year}/poster/{event['id']}"
        url = "https://neurips.cc" + path
        if (event["virtualsite_url"] != path or paper.get("program_url") != url
                or title_key(event["name"]) != title_key(paper["title"]) or paper_id in result):
            raise ValueError(f"Conflicting NeurIPS {year} journal poster: {paper_id}")
        result[paper_id] = url
    pending = [paper for paper in audited.values() if paper["source"] == "NeurIPS 官方期刊邀请名单"]
    if pending:
        source = audit["groupSources"][label]
        page = BeautifulSoup(cache.get(source), "html.parser")
        for paper in pending:
            forum = openreview_id(paper["paper_url"])
            titles = set()
            for link in page.select("p > a[href]"):
                if not forum or openreview_id(link["href"]) != forum:
                    continue
                authors = link.parent.find_previous_sibling("p")
                heading = authors.find_previous_sibling("p") if authors else None
                if heading:
                    title = heading.get_text(" ", strip=True)
                    if title_key(re.sub(r"^\d+\)\s*", "", title)) == title_key(paper["title"]):
                        titles.add(title)
            if len(titles) == 1:
                result[paper["id"]] = text_fragment(source, next(iter(titles)))
    if result.keys() != expected:
        raise ValueError(f"Missing NeurIPS {year} journal evidence: {expected - result.keys()}")
    return result


def neurips_position_panels(cache, papers):
    result = {}
    for panel in NEURIPS_2025_PANELS:
        url = f"https://neurips.cc/virtual/2025/panel/{panel}"
        page = BeautifulSoup(cache.get(url), "html.parser")
        description = title_key(page.get_text(" ", strip=True))
        for paper in papers:
            title = NEURIPS_2025_POSITION_TITLES.get(paper["id"], re.sub(r"^Position:\s*", "", paper["title"]))
            if title_key(title) in description:
                if paper["id"] in result:
                    raise ValueError(f"Ambiguous 2025 position panel for {paper['id']}")
                result[paper["id"]] = url
    return result


def creative_2025_links(cache, papers, existing):
    scheduled = defaultdict(dict)
    for session in range(129139, 129143):
        page = BeautifulSoup(cache.get(f"{CREATIVE_PROGRAM}session/{session}"), "html.parser")
        for a in page.select("h5 a[href]"):
            if match := re.fullmatch(r"/virtual/2025/(129[0-9]{3})", a["href"]):
                names = a.find_parent("h5").find_next_sibling("p", class_="text-muted")
                if names:
                    scheduled[title_key(a.get_text(" ", strip=True))][match[1]] = (
                        session - 129138, author_keys(names.get_text(" ", strip=True).split("⋅")))
    direct, updated = {}, {}
    for paper in papers:
        if paper.get("program_type") != "Creative AI Track":
            continue
        pid = paper["id"]
        title = title_key(paper["title"])
        roster = author_keys(paper["authors"])
        if pid == "2cd17f359b6cd05122ba3134" and "tosinsinaakerele" in roster:
            # The programme omits one author's middle name.
            roster = (roster - {"tosinsinaakerele"}) | {"tosinakerele"}
        matches = {}
        for event_id, (session, names) in scheduled[title].items():
            if not names or roster != names:
                continue
            url = CREATIVE_PROGRAM + event_id
            page = BeautifulSoup(cache.get(url), "html.parser")
            heading = page.select_one("h1.event-title")
            badge = page.select_one(".event-type-badge")
            abstracts = [h.parent for h in page.select("h3") if h.get_text(" ", strip=True) == "Abstract"]
            abstract = title_key(paper["abstract"])
            page_forums = {fid for a in page.select("a[href]") if a.get_text(" ", strip=True) == "OpenReview"
                           and valid_forum(fid := openreview_id(a["href"]))}
            if (heading and title == title_key(heading.get_text(" ", strip=True))
                    and badge and badge.get_text(" ", strip=True) == f"Poster in Session: Creative AI Session {session}"
                    and len(abstract) >= 180 and len(abstracts) == 1
                    and abstract in title_key(abstracts[0].get_text(" ", strip=True))
                    and len(page_forums) == 1):
                matches[next(iter(page_forums))] = url
        prior = existing.get(pid, {})
        old_forum = prior.get("forum_id")
        if old_forum in matches:
            forum = old_forum
        elif len(matches) == 1:
            forum = next(iter(matches))
        else:
            raise ValueError(f"Ambiguous or missing NeurIPS Creative AI poster for {pid}: {list(matches)}")
        direct[pid] = matches[forum]
        record = {**prior, "publisher_url": paper["paper_url"], "forum_id": forum,
                  "verification_urls": list(dict.fromkeys([*prior.get("verification_urls", ()), *matches.values()]))}
        if old_forum and old_forum != forum:
            record["verification_urls"].append(f"https://openreview.net/forum?id={old_forum}")
            record["verification_note"] = "按正式论文集题名、完整署名与摘要对应官方海报详情，采用官网链接的 OpenReview 论坛。"
        updated[pid] = record
    return direct, updated


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--venues", nargs="+", choices=("icml", "neurips"), default=("icml", "neurips"))
    args = parser.parse_args()
    path = DATA / "presentations/ml.json"
    audits = json.loads(path.read_bytes())
    updated_forums = {}
    for venue in args.venues:
        for year in (2025, 2026):
            edition = f"{venue}/{year}"
            audit = audits[edition]
            papers = read_entries(DATA / edition / "papers.jsonl")
            if venue == "icml":
                evidence = scheduled_icml(year, audit)
                for label, links in evidence.items():
                    if links.keys() != set(audit["groupIds"][label]):
                        raise ValueError(f"ICML {year} {label} schedule differs from the audited IDs")
            else:
                tracks = {f"https://openreview.net/group?id=NeurIPS.cc/{year}/{key}": label
                          for key, label in NEURIPS_TRACKS[year].items()}
                events = official_events(venue, year, audit["source"])
                creative = None
                if year == 2025:
                    cache = Cache(DATA / edition / "raw", keep_versions=True, opener=build_opener())
                    creative, updated_forums = creative_2025_links(cache, papers, verified_links("neurips", 2025))
                    audit["sources"] = list(dict.fromkeys([*audit.get("sources", ()),
                        *(f"{CREATIVE_PROGRAM}session/{i}" for i in range(129139, 129143)),
                        *(f"https://neurips.cc/virtual/2025/panel/{i}" for i in NEURIPS_2025_PANELS)]))
                evidence = neurips_evidence(year, audit, papers, neurips_research_links(events, tracks, year), creative)
                cache = Cache(DATA / edition / "raw", keep_versions=True, opener=build_opener())
                evidence["Journal Presentation"] = neurips_journal_links(year, audit, papers, events, cache)
            audit.setdefault("groupEvidence", {}).update({label: dict(sorted(links.items())) for label, links in evidence.items()})
            print(edition, {label: len(links) for label, links in evidence.items()}, flush=True)
    write_json(path, audits)
    if updated_forums:
        paper_links = verified_links("neurips", 2025)
        write_json(DATA / "paper-links/neurips-2025.json", {**paper_links, **updated_forums})


if __name__ == "__main__":
    main()
