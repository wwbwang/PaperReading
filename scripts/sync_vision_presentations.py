"""Link audited vision-conference presentation badges to official programmes."""
import argparse
from collections import defaultdict
from difflib import SequenceMatcher
import json
from pathlib import Path
import re
import sys
from urllib.parse import unquote, urlsplit
from urllib.request import build_opener

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.abstract_backfill import read_entries, title_key
from scripts.paper_keywords import author_search_text
from scripts.sync_library import Cache, DATA, write_json
from scripts.sync_vision_resources import CVPR_POSTER_SCHEDULE, EDITIONS, OPENREVIEW_GROUP, schedule_site

CVPR_ORAL_SCHEDULE = CVPR_POSTER_SCHEDULE.replace("type=Poster", "type=Oral")
LABELS = ("Poster", "Oral", "Highlight", "Spotlight")


def audited_ids(audit, papers):
    by_title = defaultdict(set)
    for paper in papers:
        by_title[title_key(paper["title"])].add(paper["id"])
    ids = {label: set(audit.get("groupIds", {}).get(label, ())) for label in LABELS}
    for label in LABELS:
        for title in audit.get("groups", {}).get(label, ()):
            matches = by_title[title_key(title)]
            if len(matches) == 1:
                ids[label].update(matches)
    return ids


def structured_entries(venue, year, schedule):
    events = schedule["results"]
    if schedule.get("next") or not events or schedule["count"] != len(events):
        raise ValueError(f"Incomplete official schedule for {venue}/{year}")
    site = schedule_site(venue)
    group = f"thecvf.com/{venue.upper()}/{year}/Conference"
    tracks = {group} if (venue, year) != ("wacv", 2027) else {group + "_Round_1", group + "_Round_2"}
    for event in events:
        label = event.get("eventtype")
        if label not in ("Oral", "Poster", "Spotlight") or event.get("visible") is not True:
            continue
        event_id = str(event["id"])
        path = f"/virtual/{year}/{label.lower()}/{event_id}"
        track = (event.get("sourceurl") or "").removeprefix(OPENREVIEW_GROUP)
        oral_slot = label == "Oral" and not track and (event.get("session") or "").startswith("Oral ")
        if (not re.fullmatch(r"[1-9][0-9]*", event_id) or path != event.get("virtualsite_url")
                or not (track in tracks or oral_slot)):
            continue
        authors = [author.get("fullname") for author in event.get("authors") or ()]
        title = event["name"]
        first, line_break, remainder = title.partition("\n")
        roster = author_keys(authors)
        if line_break and roster and author_keys(first.split(",")) == roster:
            title = remainder
        # ICCV also uses the poster event number as a local identifier for
        # published papers, including records whose printed titles changed.
        poster_id = event_id if (venue, year, label) == ("iccv", 2025, "Poster") else ""
        yield label, title, authors, site + path, event.get("paper_pdf_url"), poster_id


def cvpr_entries(markup, label, source):
    from bs4 import BeautifulSoup

    for card in BeautifulSoup(markup, "html.parser").select(f".maincard.{label.lower()}[id]"):
        title = card.select_one(".maincardBody")
        authors = card.select_one(".maincardFooter")
        if title and authors and re.fullmatch(r"maincard_[1-9][0-9]*", card["id"]):
            yield (label, title.get_text(" ", strip=True), authors.get_text(" ", strip=True).split(" ⋅ "),
                   f"{source}#{card['id']}", "", "")


def publication_key(value):
    url = urlsplit(value or "")
    if url.scheme == "https" and url.netloc == "openaccess.thecvf.com":
        return unquote(url.path).removesuffix(".html")
    return ""


def author_keys(authors):
    return {author_search_text(name).replace(" ", "") for name in authors if name} - {""}


def match_entries(papers, entries, ids):
    publications, titles, authors = defaultdict(set), defaultdict(set), defaultdict(set)
    keys, names = {}, {}
    for paper in papers:
        paper_id = paper["id"]
        if key := publication_key(paper.get("paper_url")):
            publications[key].add(paper_id)
        keys[paper_id] = {title_key(value) for value in (paper["title"], *paper.get("title_aliases", ()))}
        names[paper_id] = author_keys(paper.get("authors") or ())
        for key in keys[paper_id]:
            titles[key].add(paper_id)
        for name in names[paper_id]:
            authors[name].add(paper_id)

    links = {label: defaultdict(set) for label in LABELS}
    for label, title, roster, evidence, publication, poster_id in entries:
        allowed = ids[label]
        key = title_key(title)
        named = author_keys(roster)
        published_matches = publications[publication_key(publication)]
        exact = (published_matches or titles[key]) & allowed
        if exact:
            matches = exact if len(exact) == 1 else {paper for paper in exact if names[paper] == named}
        elif published_matches:
            continue
        elif (poster_id in allowed and poster_id in names and len(names[poster_id] & named) >= 2
              and len(names[poster_id] & named) * 2 >= max(len(names[poster_id]), len(named))):
            matches = {poster_id}
        else:
            candidates = {paper for name in named for paper in authors[name]} & allowed
            matches = {paper for paper in candidates if len(names[paper] & named) >= min(2, len(names[paper]))
                       and any(SequenceMatcher(None, key, known, autojunk=False).ratio() >= 0.90 for known in keys[paper])}
        if len(matches) == 1:
            paper, = matches
            links[label][paper].add(evidence)
    results = {label: {paper: next(iter(urls)) for paper, urls in candidates.items() if len(urls) == 1}
               for label, candidates in links.items()}
    results["Highlight"] = {paper: url for paper, url in results["Poster"].items() if paper in ids["Highlight"]}
    return results


def sync(edition, audit, refresh=False):
    venue, year_text = edition.split("/")
    year = int(year_text)
    folder = DATA / edition
    cache = Cache(folder / "raw", refresh=refresh, keep_versions=True, opener=build_opener())
    papers = read_entries(folder / "papers.jsonl")
    ids = audited_ids(audit, papers)
    if edition == "cvpr/2026":
        entries = [card for label, source in (("Poster", CVPR_POSTER_SCHEDULE), ("Oral", CVPR_ORAL_SCHEDULE))
                   for card in cvpr_entries(cache.get(source), label, source)]
    else:
        source = f"{schedule_site(venue)}/static/virtual/data/{venue}-{year}-orals-posters.json"
        entries = structured_entries(venue, year, cache.json(source))
    evidence = match_entries(papers, entries, ids)
    if not evidence["Poster"]:
        raise ValueError(f"No verified poster links for {edition}")
    if gaps := {label: len(missing) for label in LABELS if (missing := ids[label] - evidence[label].keys())}:
        raise ValueError(f"Incomplete {edition} schedule linkage: {gaps}")
    stored = audit.setdefault("groupEvidence", {})
    for label, links in evidence.items():
        if links:
            stored[label] = dict(sorted(links.items()))
    counts = {label: f"{len(evidence[label])}/{len(ids[label])}" for label in LABELS if ids[label]}
    print(edition, counts, flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--editions", nargs="+", choices=EDITIONS, default=EDITIONS)
    parser.add_argument("--refresh", action="store_true")
    args = parser.parse_args()
    path = DATA / "presentations/vision.json"
    audits = json.loads(path.read_text())
    for edition in args.editions:
        sync(edition, audits[edition], args.refresh)
    write_json(path, audits)


if __name__ == "__main__":
    main()
