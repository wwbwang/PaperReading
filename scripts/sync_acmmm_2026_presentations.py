"""Match the official ACM MM 2026 poster and oral sessions to local papers."""
import argparse
from collections import Counter, defaultdict
from difflib import SequenceMatcher
import json
from pathlib import Path
import re
import sys
from urllib.request import build_opener

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.abstract_arxiv_snapshot import latin_roster
from scripts.abstract_backfill import read_entries, title_key
from scripts.abstract_preprints import public_roster
from scripts.sync_library import DATA, Cache, write_json

SITE = "https://2026.acmmm.org/site/"
PROGRAMME = SITE + "technical-programme.html"
SOURCE = SITE + "program-data.json"
PDF = SITE + "ACMMM2026_Full_Programme.pdf"
ORAL_SESSIONS = {"oral", "datasets", "bni"}


def abstract_key(text):
    return title_key(re.sub(r"\\(?:begin|end)\{abstract\}", "", text or ""))


def presentation_entries(programme):
    for session in programme["entries"]:
        if (session["kind"] != "session" or session.get("in_detail_listing") is False
                or not session.get("start_time") or not session.get("end_time")
                or type(session["id"]) is not int or session["id"] < 1):
            continue
        for paper in session.get("papers") or ():
            if session["type"] == "poster" and re.fullmatch(
                    r"Poster-[A-Za-z]{2}-[A-Z]+[1-9][0-9]*", paper.get("poster_id") or ""):
                yield "Poster", session, paper, paper["poster_id"]
            elif session["type"] in ORAL_SESSIONS and re.fullmatch(
                    r"Oral-[\w ()]+-[1-9][0-9]*", paper.get("oral_id") or ""):
                yield "Oral", session, paper, paper["oral_id"]


def match_presentations(papers, programme):
    by_title, by_roster, by_abstract = defaultdict(set), defaultdict(set), defaultdict(set)
    records = {paper["id"]: paper for paper in papers}
    abstracts = {}
    for paper in papers:
        paper_id = paper["id"]
        for title in (paper["title"], *paper.get("title_aliases", ())):
            by_title[title_key(title)].add(paper_id)
        if roster := latin_roster(public_roster(paper.get("authors"))):
            by_roster[roster].add(paper_id)
        if len(abstract := abstract_key(paper["abstract"])) >= 200:
            abstracts[paper_id] = abstract
            by_abstract[abstract].add(paper_id)
    evidence = {"Poster": {}, "Oral": {}}
    locators = set()
    modes = Counter()
    for label, session, paper, locator in presentation_entries(programme):
        if locator in locators:
            raise ValueError(f"Repeated ACM MM presentation {locator}")
        locators.add(locator)
        names = latin_roster(public_roster(paper.get("authors")))
        title = title_key(paper["title"])
        abstract = abstract_key(paper.get("abstract"))
        same_title, same_roster = by_title[title], by_roster[names]
        exact = same_title & same_roster
        exact_text = by_abstract[abstract] & (same_title | same_roster)
        if not names and not abstract and paper.get("track") == "Main Track" and len(same_title) == 1:
            # Two title-only programme rows can be reconciled against the official proceedings.
            canonical, = same_title
            published = re.fullmatch(r"10\.1145/3767308\.\d+", records[canonical].get("doi") or "")
            title_only = {canonical} if published and len(title) >= 45 else set()
        else:
            title_only = set()
        if exact:
            matches, mode = exact, "title and roster"
        elif exact_text:
            matches, mode = exact_text, "corroborated abstract"
        elif title_only:
            matches, mode = title_only, "unique proceedings title"
        else:
            matches = {paper_id for paper_id in same_roster if len(abstract) >= 200 and paper_id in abstracts
                       and SequenceMatcher(None, abstracts[paper_id], abstract, autojunk=False).ratio() >= 0.97}
            mode = "roster and near-identical abstract"
        if len(matches) != 1:
            raise ValueError(f"Unverified ACM MM presentation {locator} ({paper['paper_id']})")
        paper_id, = matches
        if paper_id in evidence[label]:
            raise ValueError(f"More than one ACM MM {label} assigned to {paper_id}")
        evidence[label][paper_id] = f"{PROGRAMME}#entry-session-{session['id']}"
        modes[mode] += 1
    if not all(evidence.values()):
        raise ValueError("ACM MM programme has no verified poster or oral presentations")
    return evidence, modes


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--refresh", action="store_true")
    args = parser.parse_args()
    folder = DATA / "acmmm/2026"
    cache = Cache(folder / "raw", refresh=args.refresh, keep_versions=True, opener=build_opener())
    evidence, modes = match_presentations(read_entries(folder / "papers.jsonl"), cache.json(SOURCE))
    path = DATA / "presentations/other.json"
    audits = json.loads(path.read_text())
    audit = audits["acmmm/2026"]
    for label, data in evidence.items():
        audit["groups"].pop(label, None)
        audit.setdefault("groupIds", {})[label] = sorted(data)
        audit.setdefault("groupEvidence", {})[label] = dict(sorted(data.items()))
        audit.setdefault("officialCounts", {})[label] = len(data)
        audit["groupSources"][label] = PROGRAMME
    audit["scheduleSnapshot"] = cache.sources[-1]
    audit["sources"] = list(dict.fromkeys([*audit.get("sources", []), PROGRAMME, SOURCE, PDF]))
    audit["note"] = (
        f"官方日程逐篇核对 {len(evidence['Poster']):,} 项有展板号的 Poster 和 {len(evidence['Oral']):,} 项 Oral。"
        "同时安排口头报告和海报的论文保留两个标签。Best Paper 和 Outstanding Paper 为官网按主题公布的奖项。"
    )
    write_json(path, audits)
    print({label: len(items) for label, items in evidence.items()}, dict(modes))


if __name__ == "__main__":
    main()
