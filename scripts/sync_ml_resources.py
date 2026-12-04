"""Attach resources and presentation materials from the public ICLR and ICML programs."""

import argparse
from collections import Counter, defaultdict
from pathlib import Path
import sys
from urllib.parse import urlsplit
from urllib.request import build_opener

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.abstract_backfill import read_entries, title_key
from scripts.paper_links import is_non_media_resource, openreview_id, program_presentation_media, program_resource_url, valid_forum, verified_links
from scripts.sync_library import Cache, DATA, ROOT, apply_program_titles, write_json

EDITIONS = ("iclr/2025", "iclr/2026", "icml/2025", "icml/2026")
RESEARCH_STATUSES = {"Oral", "Spotlight", "Poster", "Poster (program only)"}
POSTER_TYPES = {"Poster", "Oral Poster", "Spotlight Poster"}
PUBLICATION_HOSTS = {"openreview.net", "arxiv.org", "doi.org", "proceedings.mlr.press", "proceedings.iclr.cc",
                     "iclr.cc", "icml.cc", "jmlr.org", "www.jmlr.org", "projecteuclid.org"}


def schedule_event(event, year):
    kind = event.get("event_type")
    event_type = "oral" if kind == "Oral" else "poster"
    return (kind in POSTER_TYPES | {"Oral"} and event.get("visible") is True
            and event.get("virtualsite_url") == f"/virtual/{year}/{event_type}/{event['id']}")


def presentation_records(event, relevant):
    # Some oral event pages use a synthetic ID; the linked poster uses the submission ID.
    records = [event]
    if event["event_type"] == "Oral":
        records.extend(peer for related_id in event.get("related_events_ids") or ()
                       if (peer := relevant.get(related_id)) and peer["event_type"] in POSTER_TYPES
                       and peer.get("sourceurl") == event.get("sourceurl"))
    return records


def presentation_identity(event, relevant):
    records = presentation_records(event, relevant)
    forums = {forum for row in records if valid_forum(forum := openreview_id(row.get("paper_url")))}
    forum = forums.pop() if len(forums) == 1 else ""
    return forum, {title_key(row["name"]) for row in records}


def select_resources(groups):
    return {paper_id: next(iter(best.values())) for paper_id, options in groups.items()
            if len(best := options[max(options)]) == 1}


def match_resources(venue, year, papers, events, links):
    site = f"https://{venue}.cc"
    group = f"https://openreview.net/group?id={venue.upper()}.cc/{year}/"
    tracks = {group + "Conference"}
    if venue == "icml":
        tracks.add(group + "Position_Paper_Track")
    by_forum, by_schedule_url, by_journal_url = defaultdict(list), defaultdict(list), defaultdict(list)
    for paper in papers:
        known = links.get(paper["id"], {})
        if paper["status"] == "Journal Presentation" and venue == "icml":
            for url in {paper.get("paper_url"), paper.get("program_url")} - {"", None}:
                by_journal_url[url].append(paper)
        if paper["status"] not in RESEARCH_STATUSES or known.get("status") == "Retracted Acceptance":
            continue
        forums = {openreview_id(paper.get("paper_url")), openreview_id(paper.get("pdf_url")), paper.get("review_forum_id")}
        if paper["paper_url"] in (known.get("publisher_url"), known.get("schedule_url")):
            forums.add(known.get("forum_id"))
        forums = {forum for forum in forums if valid_forum(forum)}
        if len(forums) == 1:
            by_forum[forums.pop()].append(paper)
        elif not forums:
            for url in {paper.get("paper_url"), paper.get("program_url")} - {"", None}:
                by_schedule_url[url].append(paper)

    relevant = {event["id"]: event for event in events if schedule_event(event, year)}
    media = defaultdict(lambda: defaultdict(dict))
    projects = defaultdict(lambda: defaultdict(dict))
    for event in relevant.values():
        path, label = program_presentation_media(venue, year, event)
        track = event.get("sourceurl")
        project = program_resource_url(event.get("url")) if track in tracks else ""
        if project and urlsplit(project).hostname in PUBLICATION_HOSTS:
            project = ""
        if not (path or project):
            continue
        page = site + event["virtualsite_url"]
        if track in tracks:
            forum, event_titles = presentation_identity(event, relevant)
            candidates = by_forum.get(forum, ())
            if not candidates and forum:
                # Published records may use the official poster URL as their landing page.
                candidates = {paper["id"]: paper for row in presentation_records(event, relevant)
                              for paper in by_schedule_url.get(site + row["virtualsite_url"], ())}.values()
        else:
            candidates = by_journal_url.get(page) or by_journal_url.get(event.get("paper_url"), ())
            event_titles = {title_key(event["name"])}
        matches = [paper for paper in candidates
                   if event_titles.intersection(map(title_key, (paper["title"], *paper.get("title_aliases", ()))))]
        if len(matches) != 1:
            continue
        paper, = matches
        paper_id = paper["id"]
        evidence = {"title": paper["title"], "original_url": paper["paper_url"], "evidence_url": page}
        if path:
            rank = (label.endswith("官方幻灯片"), event["event_type"] == "Oral")
            url = site + path
            media[paper_id][rank][url] = {**evidence, "url": url, "label": label}
        known = links.get(paper_id, {})
        if project and project not in (paper["paper_url"], paper.get("pdf_url"), paper.get("arxiv_url"), known.get("arxiv_url")):
            # The poster entry is the program's canonical paper record.
            rank = event["event_type"] in POSTER_TYPES
            projects[paper_id][rank][project] = {**evidence, "url": project, "label": "官方日程列出的资源"}

    selected_media = select_resources(media)
    selected_projects = select_resources(projects)
    changes = {}
    for paper_id in selected_media.keys() | selected_projects.keys():
        known = links.get(paper_id, {})
        current = known.get("related_source")
        existing_project = current if is_non_media_resource(current) else None
        project = existing_project or selected_projects.get(paper_id)
        article_media = selected_media.get(paper_id)
        records = {"related_source": project or article_media}
        if project:
            article_media = article_media or known.get("presentation_media") or (None if existing_project else current)
            if article_media and article_media["url"] != project["url"]:
                records["presentation_media"] = article_media
        if update := {key: value for key, value in records.items() if value != known.get(key)}:
            changes[paper_id] = update
    return changes


def sync(edition, *, refresh=False):
    venue, year_text = edition.split("/")
    year = int(year_text)
    folder = DATA / edition
    source = f"https://{venue}.cc/static/virtual/data/{venue}-{year}-orals-posters.json"
    cache = Cache(folder / "raw", refresh=refresh, keep_versions=True, opener=build_opener())
    schedule = cache.json(source)
    events = schedule["results"]
    if not events or schedule.get("next") or len(events) != schedule["count"]:
        raise ValueError(f"Incomplete official schedule for {edition}")
    paper_file = (ROOT / "iclr2026" if edition == "iclr/2026" else folder) / "papers.jsonl"
    papers = read_entries(paper_file)
    if not papers:
        raise ValueError(f"No local paper snapshot for {edition}")
    if edition == "iclr/2026":
        apply_program_titles(folder, papers)
    links = verified_links(venue, year)
    resources = match_resources(venue, year, papers, events, links)
    for paper_id in sorted(resources):
        links.setdefault(paper_id, {}).update(resources[paper_id])
    if resources:
        write_json(DATA / "paper-links" / f"{venue}-{year}.json", links)
    counts = Counter(record["label"] for fields in resources.values() for record in fields.values())
    print(f"{edition}: {len(resources):,} changed links from {len(events):,} schedule entries {dict(counts)}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--editions", nargs="+", choices=EDITIONS, default=EDITIONS)
    parser.add_argument("--refresh", action="store_true")
    args = parser.parse_args()
    for edition in args.editions:
        sync(edition, refresh=args.refresh)


if __name__ == "__main__":
    main()
