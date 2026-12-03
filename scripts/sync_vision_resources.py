"""Link vision conference papers to resources listed in their public schedules."""

import argparse
from collections import defaultdict
import json
from pathlib import Path
import re
import sys
from urllib.parse import urlsplit
from urllib.request import build_opener

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.abstract_arxiv_snapshot import latin_roster
from scripts.abstract_backfill import read_entries, title_key
from scripts.abstract_preprints import public_roster
from scripts.paper_links import program_presentation_media, program_resource_url, verified_links
from scripts.sync_library import Cache, DATA, write_json

EDITIONS = ("cvpr/2025", "cvpr/2026", "iccv/2025", "eccv/2026", "wacv/2026", "wacv/2027")
OPENREVIEW_GROUP = "https://openreview.net/group?id="
CVPR_POSTER_SCHEDULE = "https://cvpr.thecvf.com/Conferences/2026/Schedule?type=Poster"
CVPR_SLIDES = "CVPR 官方幻灯片"
CVPR_POSTER = "CVPR 官方海报"
CVPR_MEDIA_LABELS = {CVPR_SLIDES, CVPR_POSTER}


def schedule_site(venue):
    return "https://eccv.ecva.net" if venue == "eccv" else f"https://{venue}.thecvf.com"


def paper_lookup(papers):
    by_reference = defaultdict(list)
    for paper in papers:
        if roster := latin_roster(public_roster(paper.get("authors"))):
            for title in {title_key(name) for name in (paper["title"], *paper.get("title_aliases", ()))}:
                by_reference[title, roster].append(paper)
    return by_reference


def matching_posters(venue, year, papers, events):
    by_reference = paper_lookup(papers)
    site = schedule_site(venue)
    group = f"thecvf.com/{venue.upper()}/{year}/Conference"
    groups = {group}
    if (venue, year) == ("wacv", 2027):
        groups = {f"{group}_Round_{round}" for round in (1, 2)}
    for event in events:
        track = (event.get("sourceurl") or "").removeprefix(OPENREVIEW_GROUP)
        if event.get("eventtype") != "Poster" or track not in groups or not event.get("visible"):
            continue
        path = f"/virtual/{year}/poster/{event['id']}"
        if event.get("virtualsite_url") != path:
            continue
        roster = latin_roster(public_roster([author.get("fullname") for author in (event.get("authors") or ())]))
        candidates = by_reference[title_key(event["name"]), roster]
        if len(candidates) != 1:
            continue
        yield candidates[0], event, site + path


def match_resources(venue, year, papers, events, links):
    site = schedule_site(venue)
    resources, conflicts = {}, set()
    for paper, event, poster in matching_posters(venue, year, papers, events):
        paper_id = paper["id"]
        known = links.get(paper_id, {})
        existing = known.get("related_source")
        if existing and existing.get("label") not in CVPR_MEDIA_LABELS:
            continue
        publication_urls = (paper["paper_url"], paper.get("pdf_url"), paper.get("arxiv_url"),
                            known.get("arxiv_url"), poster)
        url = program_resource_url(event.get("url"))
        label = "官方日程列出的资源"
        if not url or url in publication_urls or urlsplit(url).hostname in {
            "arxiv.org", "doi.org", "openreview.net", "openaccess.thecvf.com"}:
            if existing:
                continue
            media, label = program_presentation_media(venue, year, event)
            url = site + media if media else ""
        if not url or url in publication_urls:
            continue
        record = {"title": paper["title"], "original_url": paper["paper_url"], "url": url,
                  "label": label, "evidence_url": poster}
        if resources.setdefault(paper_id, record) != record:
            conflicts.add(paper_id)
    return {paper_id: record for paper_id, record in resources.items() if paper_id not in conflicts}


def has_non_media_resource(link):
    resource = link.get("related_source")
    return resource and not resource["label"].endswith((" 官方海报", " 官方幻灯片"))


def match_presentation_media(venue, year, papers, events, links):
    site = schedule_site(venue)
    media, conflicts = {}, set()
    for paper, event, poster in matching_posters(venue, year, papers, events):
        paper_id = paper["id"]
        current = links.get(paper_id, {})
        if not has_non_media_resource(current):
            continue
        path, label = program_presentation_media(venue, year, event)
        existing = current.get("presentation_media", {})
        if not path or site + path == current["related_source"]["url"]:
            continue
        if existing.get("label", "").endswith(" 官方幻灯片") and label.endswith(" 官方海报"):
            continue
        record = {"title": paper["title"], "original_url": paper["paper_url"], "url": site + path,
                  "label": label, "evidence_url": poster}
        if media.setdefault(paper_id, record) != record:
            conflicts.add(paper_id)
    return {paper_id: record for paper_id, record in media.items()
            if paper_id not in conflicts and record != links[paper_id].get("presentation_media")}


def match_cvpr_media(papers, markup, links, poster_ids):
    from bs4 import BeautifulSoup

    site = schedule_site("cvpr")
    by_reference = paper_lookup(papers)
    matches, conflicts = {}, set()
    for card in BeautifulSoup(markup, "html.parser").select(".maincard.poster[id]"):
        event = re.fullmatch(r"maincard_([1-9][0-9]*)", card["id"])
        title = card.select_one(".maincardBody")
        authors = card.select_one(".maincardFooter")
        if not (event and title and authors):
            continue
        roster = latin_roster(public_roster(authors.get_text(" ", strip=True).split(" ⋅ ")))
        candidates = by_reference[title_key(title.get_text(" ", strip=True)), roster]
        if len(candidates) != 1:
            continue
        paper, = candidates
        paper_id = paper["id"]
        existing = links.get(paper_id, {}).get("related_source")
        if paper_id not in poster_ids or (existing and existing.get("label") not in CVPR_MEDIA_LABELS):
            continue
        media = {(link.get("title"), link["href"].partition("?")[0]) for link in card.select("a[href][title]")}
        slides = f"/media/cvpr-2026/Slides/{event[1]}.pdf"
        poster = f"/media/PosterPDFs/CVPR%202026/{event[1]}.png"
        if ("Slides", slides) in media:
            path, label = slides, CVPR_SLIDES
        elif ("Poster", poster) in media:
            path, label = poster, CVPR_POSTER
        else:
            continue
        record = {"title": paper["title"], "original_url": paper["paper_url"], "url": site + path,
                  "label": label, "evidence_url": CVPR_POSTER_SCHEDULE + f"#{card['id']}"}
        if matches.setdefault(paper_id, record) != record:
            conflicts.add(paper_id)
    updates = {}
    for paper_id, record in matches.items():
        existing = links.get(paper_id, {}).get("related_source", {})
        if (paper_id not in conflicts and existing != record
                and (record["label"] == CVPR_SLIDES or existing.get("label") != CVPR_SLIDES)):
            updates[paper_id] = record
    return updates


def sync(edition, *, refresh=False):
    venue, year_text = edition.split("/")
    year = int(year_text)
    source = f"{schedule_site(venue)}/static/virtual/data/{venue}-{year}-orals-posters.json"
    folder = DATA / venue / year_text
    cache = Cache(folder / "raw", refresh=refresh, keep_versions=True, opener=build_opener())
    schedule = cache.json(source)
    rows = schedule["results"]
    total = schedule["count"]
    if not rows or len(rows) > total or (not schedule.get("next") and len(rows) != total):
        raise ValueError("Unexpected official program coverage")
    links = verified_links(venue, year)
    papers = read_entries(folder / "papers.jsonl")
    resources = match_resources(venue, year, papers, rows, links)
    for paper_id, record in resources.items():
        links.setdefault(paper_id, {})["related_source"] = record
    secondary_media = match_presentation_media(venue, year, papers, rows, links)
    media = {}
    if edition == "cvpr/2026":
        audit = json.loads((DATA / "presentations/vision.json").read_text())[edition]
        poster_ids = set(audit["groupIds"]["Poster"])
        markup = cache.get(CVPR_POSTER_SCHEDULE)
        media = match_cvpr_media(papers, markup, links, poster_ids)
        for paper_id, record in media.items():
            links.setdefault(paper_id, {})["related_source"] = record
        secondary_papers = [paper for paper in papers if has_non_media_resource(links.get(paper["id"], {}))]
        existing_media = {paper["id"]: {"related_source": current}
                          for paper in secondary_papers if (current := secondary_media.get(paper["id"])
                                                            or links[paper["id"]].get("presentation_media"))}
        extra_media = match_cvpr_media(secondary_papers, markup, existing_media, poster_ids)
        secondary_media.update(extra_media)
        print(f"{edition}: {len(media):,} new media links from the public poster schedule", flush=True)
    secondary_media = {paper_id: record for paper_id, record in secondary_media.items()
                       if record != links[paper_id].get("presentation_media")}
    for paper_id, record in secondary_media.items():
        links[paper_id]["presentation_media"] = record
    if resources or media or secondary_media:
        write_json(DATA / "paper-links" / f"{venue}-{year}.json", links)
    print(f"{edition}: {len(resources):,} new resources and {len(secondary_media):,} additional presentation links "
          f"from {len(rows):,}/{total:,} public schedule records", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--editions", nargs="+", choices=EDITIONS, default=EDITIONS)
    parser.add_argument("--refresh", action="store_true")
    args = parser.parse_args()
    for edition in args.editions:
        sync(edition, refresh=args.refresh)


if __name__ == "__main__":
    main()
