"""Reconcile ICML 2025's published volume and its official oral and poster schedule."""
import html
import json
import re
import sys
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.paper_links import openreview_id, verified_links
from scripts.sync_library import DATA, Cache, base, clean, write_json, write_papers
from scripts.sync_neurips_program import title_key

VOLUME = "https://proceedings.mlr.press/v267/"
SCHEDULE = "https://icml.cc/static/virtual/data/icml-2025-orals-posters.json"
ROOT_TRACK = "https://openreview.net/group?id=ICML.cc/2025/"


def publications(document):
    works = {}
    for block in document.split('<div class="paper">')[1:]:
        link = re.search(r'href="(https://openreview.net/forum\?id=[\w-]+)"', block)
        if not link:
            raise ValueError("PMLR paper has no corresponding forum")
        key = openreview_id(link[1])
        url = re.search(r'href="(https://proceedings.mlr.press/v267/[\w-]+\.html)"', block)
        title = re.search(r'<p class="title">(.*?)</p>', block, re.S)
        pdf = re.search(r'href="(https://[^"]+\.pdf)"', block)
        if key in works or not (title and pdf and url):
            raise ValueError(f"Ambiguous PMLR publication: {key}")
        works[key] = (html.unescape(title[1]).strip(), url[1], html.unescape(pdf[1]))
    if not works:
        raise ValueError("Empty PMLR volume")
    return works


def supplement():
    directory = DATA / "icml/2025"
    cache = Cache(directory / "raw")
    works = publications(cache.get(VOLUME).decode())
    program = cache.json(SCHEDULE)
    if program.get("next") or len(program["results"]) != program["count"]:
        raise ValueError("Incomplete ICML schedule")
    local = {p["id"]: p for p in map(json.loads, (directory / "papers.jsonl").read_text().splitlines())}
    verified = verified_links("icml", 2025)
    aliases = {v["forum_id"]: key for key, v in verified.items() if v.get("forum_id")}
    retractions = {key for key, record in verified.items() if record.get("status") == "Retracted Acceptance"}
    events = defaultdict(list)
    for event in program["results"]:
        if event["sourceurl"] in {ROOT_TRACK + "Conference", ROOT_TRACK + "Position_Paper_Track"}:
            forum = openreview_id(event["paper_url"])
            if not forum:
                raise ValueError(f"Missing ICML forum for event {event['id']}")
            events[forum].append(event)
    output = DATA / "presentations/icml-2025-papers.jsonl"
    rows = {p["id"]: p for p in map(json.loads, output.read_text().splitlines())} if output.is_file() else {}

    def retrieve(item):
        forum, (title, url, pdf) = item
        key = aliases.get(forum, forum)
        current = local.get(key)
        agenda = events.get(forum, [])
        position = any(e["sourceurl"] == ROOT_TRACK + "Position_Paper_Track" for e in agenda)
        if current and not position and title_key(current["title"]) == title_key(title) and key not in rows:
            return None
        page = cache.get(url).decode()
        abstract = re.search(r'<div id="abstract" class="abstract">(.*?)</div>', page, re.S)
        authors = re.findall(r'<meta name="citation_author" content="([^"]+)"', page)
        if not abstract or not authors or f"https://openreview.net/forum?id={forum}" not in page:
            raise ValueError(f"Could not reconcile PMLR metadata for {url}")
        record = base("icml", 2025, key, title, current["paper_url"] if key != forum and current else url)
        record.update(abstract=clean(abstract[1]), abstract_url=url, abstract_source="PMLR 正式出版摘要",
                      authors=[html.unescape(a) for a in authors], pdf_url=pdf, source="ICML 官方日程及 PMLR 论文集")
        status = {e["decision"] for e in agenda}
        if len(status) > 1:
            raise ValueError(f"Inconsistent presentation decision for {forum}")
        record["status"] = {"Accept (oral)": "Oral", "Accept (spotlight poster)": "Spotlight",
                            "Accept (poster)": "Poster"}.get(next(iter(status), ""), (current or {}).get("status", "Published"))
        if position:
            record["program_type"] = "Position Paper"
        if agenda:
            record["program_url"] = "https://icml.cc" + agenda[0]["virtualsite_url"]
        if current and title_key(current["title"]) != title_key(title):
            record["previous_title"] = current["title"]
        elif key in rows and rows[key].get("previous_title"):
            record["previous_title"] = rows[key]["previous_title"]
        return record

    with ThreadPoolExecutor(max_workers=4) as pool:
        for record in pool.map(retrieve, works.items()):
            if record:
                rows[record["id"]] = record
    write_papers(output, rows.values())
    audit_path = DATA / "presentations/ml.json"
    audits = json.loads(audit_path.read_text())
    audit = audits["icml/2025"]
    labels = {"Oral": "Oral", "Spotlight": "Spotlight Poster"}
    for label, kind in labels.items():
        keys = {aliases.get(forum, forum) for forum, agenda in events.items() if any(e["event_type"] == kind for e in agenda)}
        keys.difference_update(retractions)
        if not keys <= (set(local) | set(rows)):
            raise ValueError(f"Unindexed {kind} in ICML program")
        audit["groups"][label] = []
        audit.setdefault("groupIds", {})[label] = sorted(keys)
    audit["note"] = "主赛道日程原列 108 篇 Oral、312 篇 Spotlight Poster，其中 100 篇同时安排两种场次。扣除后来经程序主席批准撤稿的 1 篇 Spotlight，现存主赛道 Spotlight 为 311 篇。立场论文另有 12 篇 Oral 和 12 篇 Spotlight Poster。"
    write_json(audit_path, audits)
    print(f"{len(works)} PMLR publications, {len(rows)} supplemental records")


if __name__ == "__main__":
    supplement()
