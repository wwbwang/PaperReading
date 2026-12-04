"""Reconcile peer-reviewed NeurIPS research tracks with the local mirror and program supplement."""
import argparse
from collections import defaultdict
import hashlib
import html
from http.client import IncompleteRead
import json
import re
import sys
import unicodedata
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlsplit
from urllib.request import build_opener

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.sync_library import Cache, DATA, base, clean, program_display_title, write_json, write_papers
from scripts.openreview_tracks import NEURIPS_TRACKS
from scripts.paper_keywords import public_author_names
from scripts.paper_links import is_non_media_resource, openreview_id, program_presentation_media, program_resource_url, valid_forum, verified_links

PRESENTATION_LABELS = ("Oral", "Spotlight", "Poster")
PROGRAM_URL = "https://neurips.cc/static/virtual/data/neurips-{}-orals-posters.json"
POSTER_PAGE_FIELDS = {
    "Main Conference Track": "mainPosterPages",
    "Evaluations and Datasets Track": "datasetPosterPages",
    "Position Paper Track": "positionPosterPages",
}


def title_key(title):
    return "".join(c for c in unicodedata.normalize("NFKC", title).lower() if c.isalnum())


def creative_publications(cache, known):
    host = "https://proceedings.neurips.cc"
    volume = cache.get(f"{host}/paper_files/paper/2025").decode()
    paths = re.findall(r'href="(/paper_files/paper/2025/hash/[a-f0-9]+-Abstract-Creative_AI_Track\.html)"', volume)
    if not paths or len(set(paths)) != len(paths):
        raise ValueError("Missing or duplicate publications in the 2025 Creative AI volume")
    for path in paths:
        url = host + path
        identity = hashlib.sha256(url.encode()).hexdigest()[:24]
        if identity in known:
            continue
        article = cache.get(url).decode()
        title = re.search(r'name="citation_title" content="([^"]+)"', article)
        pdf = re.search(r'name="citation_pdf_url" content="([^"]+)"', article)
        abstract = re.search(r'<p class="paper-abstract">(.*?)</section>', article, re.S)
        names = re.findall(r'name="citation_author" content="([^"]+)"', article)
        if not all((title, pdf, abstract, names)):
            raise ValueError(f"Incomplete NeurIPS publication metadata at {url}")
        paper = base("neurips", 2025, identity, html.unescape(title[1]), url)
        authors = [" ".join(reversed(html.unescape(name).split(", ", 1))) for name in names]
        paper.update(authors=public_author_names(authors), abstract=clean(abstract[1]), pdf_url=html.unescape(pdf[1]),
                     program_type="Creative AI Track", source="NeurIPS Creative AI 正式论文集")
        yield paper


def mlrc_forums(cache):
    announcement = "https://blog.neurips.cc/2026/11/04/mlrc-2026-announcing-the-accepted-papers/"
    # The announcement gives each work a numbered title, then its TMLR forum link.
    blocks = re.split(r"<li>\s*<strong>(.*?)</strong>\s*</li>", cache.get(announcement).decode(), flags=re.S)
    forums = {}
    for title, body in zip(blocks[1::2], blocks[2::2]):
        ids = set(re.findall(r'href="https://openreview\.net/forum\?id=([A-Za-z0-9_-]{10})"', body))
        if len(ids) == 1:
            forums[title_key(clean(title))] = ids.pop()
    return forums


def reconcile_titles(directory, papers, events, tracks):
    path = directory / "program-titles.jsonl"
    corrections = {p["id"]: p for p in map(json.loads, path.read_text().splitlines())} if path.exists() else {}
    by_id = {p["id"]: p for p in papers}
    seen = {}
    changed = False
    for event in events:
        if event["eventtype"] != "Poster" or event["sourceurl"] not in tracks:
            continue
        forum = re.fullmatch(r"https://openreview\.net/forum\?id=([A-Za-z0-9_-]{10})", event["paper_url"] or "")
        if not forum or forum[1] not in by_id:
            continue
        paper = by_id[forum[1]]
        program_url = "https://neurips.cc" + event["virtualsite_url"]
        if program_url not in (paper.get("paper_url"), paper.get("program_url")):
            continue
        raw_title = event["name"].strip()
        if not raw_title or seen.setdefault(forum[1], raw_title) != raw_title:
            raise ValueError(f"Missing or conflicting official title for {forum[1]}")
        title = program_display_title(raw_title)
        prior = corrections.get(forum[1], {})
        aliases = list(dict.fromkeys(t for t in [*prior.get("aliases", ()), prior.get("title"), paper["title"], raw_title]
                                     if t and t != title))
        if aliases:
            entry = {"id": forum[1], "title": title, "aliases": aliases, "program_url": program_url}
            if entry != prior:
                corrections[forum[1]] = entry
                changed = True
    if changed:
        write_papers(path, corrections.values())


def neurips_track(event, tracks):
    source = event.get("sourceurl") or ""
    return tracks.get(source.removeprefix("cdmx-").removesuffix("-cdmx"))


def neurips_events(events, tracks, year):
    for e in events:
        label = e.get("eventtype")
        if label not in {"Poster", "Oral"} or not e.get("visible") or not neurips_track(e, tracks):
            continue
        if type(e.get("id")) is not int or e.get("virtualsite_url") != f"/virtual/{year}/{label.lower()}/{e['id']}":
            continue
        yield e


def oral_forum(event, events, tracks, title_forums):
    track = neurips_track(event, tracks)
    title = title_key(event["name"])
    remaining = [event]
    seen = set()
    forums = set()
    while remaining:
        peer = remaining.pop()
        if peer["id"] in seen or neurips_track(peer, tracks) != track or title_key(peer["name"]) != title:
            continue
        seen.add(peer["id"])
        if (forum := openreview_id(peer.get("paper_url"))) and valid_forum(forum):
            forums.add(forum)
        remaining.extend(events[key] for key in (peer.get("related_events_ids") or ()) if key in events)
    # Some duplicate venue records link only to each other, even though the
    # official poster for that same unique title carries the submission ID.
    candidates = title_forums.get((track, title), set())
    if not forums:
        forums = candidates
    if len(forums) == 1 and (not candidates or forums <= candidates):
        return next(iter(forums))
    return ""


def neurips_research_links(events, tracks, year):
    indexed = {e["id"]: e for e in neurips_events(events, tracks, year)}
    title_forums = defaultdict(set)
    for e in indexed.values():
        if e["eventtype"] == "Poster" and valid_forum(forum := openreview_id(e.get("paper_url"))):
            title_forums[(neurips_track(e, tracks), title_key(e["name"]))].add(forum)
    choices = {label: defaultdict(dict) for label in PRESENTATION_LABELS}
    for e in indexed.values():
        labels = []
        if e["eventtype"] == "Poster":
            forum = openreview_id(e.get("paper_url"))
            if not valid_forum(forum):
                continue
            if e.get("session") and e.get("poster_position"):
                labels.append("Poster")
            if (e.get("decision") or "").lower() == "accept (spotlight)":
                labels.append("Spotlight")
        elif e.get("session") and e.get("starttime"):
            forum = oral_forum(e, indexed, tracks, title_forums)
            if not forum:
                raise ValueError(f"Unverified NeurIPS {year} oral event {e['id']}")
            labels.append("Oral")
        for label in labels:
            # Prefer the primary conference event if the same paper has two
            # oral slots. Retain a Mexico City slot when it is the only one.
            priority = (e["sourceurl"] in tracks, -e["id"])
            choices[label][forum][priority] = "https://neurips.cc" + e["virtualsite_url"]
    return {label: {forum: options[max(options)] for forum, options in records.items()}
            for label, records in choices.items()}


def creative_poster_pages(papers):
    return {p["id"]: url for p in papers if p.get("program_type") == "Creative AI Track"
            and p["status"] == "Poster" and p.get("source") == "NeurIPS Creative AI 官方日程"
            and re.fullmatch(r"https://neurips\.cc/virtual/2026/loc/sydney/[0-9]+", url := p.get("program_url") or "")}


def poster_page_slot(document):
    title = re.search(r'<h1 class="event-title"[^>]*>(.*?)</h1>', document, re.S)
    header = re.search(r'<div class="meta-row"[^>]*>(.*?)</div>', document, re.S)
    if not title or not header:
        return None
    has_slot = bool(re.search(r'<span class="event-type-badge"[^>]*>\s*Poster\s*</span>', header[1])
                    and re.search(r'fa-calendar-alt[^>]*></i>\s*[^<]*\b\d{1,2}:\d{2}\b', header[1])
                    and re.search(r'fa-map-marker-alt[^>]*></i>\s*[^<]*#[A-Za-z]?\d+\b', header[1]))
    return title_key(clean(title[1])), has_slot


def recover_poster_pages(edition, scheduled, papers, fetch):
    # Earlier editions of the structured feed already matched these pages to forum IDs.
    # Only consult individual pages for missing slots, and verify title, session time and board.
    known = {forum: url for field in POSTER_PAGE_FIELDS.values() for forum, url in edition.get(field, {}).items()}
    candidates = {**edition.get("pendingPosterPages", {}), **edition.get("groupEvidence", {}).get("Poster", {}), **known}
    verified = {field: {} for field in POSTER_PAGE_FIELDS.values()}
    pending = {}
    checked = {}
    rate_limited = False
    for paper in papers:
        forum = paper["id"]
        if forum in scheduled or not valid_forum(forum):
            continue
        url = candidates.get(forum, "")
        if not re.fullmatch(r'https://neurips\.cc/virtual/2026/(?:loc/(?:sydney|atlanta|paris)/)?poster/\d+', url):
            continue
        field = POSTER_PAGE_FIELDS.get(paper.get("program_type") or "Main Conference Track")
        if not field:
            continue
        # The normalized snapshot and program supplement can contain the same forum.
        if url not in checked and not rate_limited:
            checked[url] = None
            try:
                checked[url] = poster_page_slot(fetch(url).decode())
            except (URLError, TimeoutError, ConnectionError, IncompleteRead) as error:
                if isinstance(error, HTTPError):
                    if error.code in (404, 410):
                        checked[url] = ("", False)
                        continue
                    rate_limited = error.code == 429
                print(f"NeurIPS poster page unavailable: {url}: {error}", file=sys.stderr, flush=True)
        has_slot = None
        if (slot := checked.get(url)) is not None:
            title, assigned = slot
            names = (paper["title"], *paper.get("title_aliases", ()))
            has_slot = assigned and title in map(title_key, names)
        # Only evidence previously confirmed on the individual page survives an unavailable response.
        if has_slot or (has_slot is None and edition.get(field, {}).get(forum) == url):
            verified[field][forum] = url
        elif has_slot is None:
            pending[forum] = url
    return verified, pending


def recover_spotlight_pages(previous, posters, papers, fetch):
    """Match venue Spotlight listings to verified individual poster pages."""
    known = {forum: url for forum, url in previous.items() if forum in posters}
    if not fetch or not posters:
        return known
    by_forum = {paper["id"]: paper for paper in papers}
    by_event = {url.rsplit("/", 1)[-1]: by_forum[forum] for forum, url in posters.items() if forum in by_forum}
    recovered = {}
    for site in ("sydney", "atlanta", "paris"):
        url = f"https://neurips.cc/virtual/2026/loc/{site}/events/spotlights-2026"
        try:
            document = fetch(url).decode()
        except (URLError, TimeoutError, ConnectionError, IncompleteRead) as error:
            print(f"NeurIPS Spotlight listing unavailable: {url}: {error}", file=sys.stderr, flush=True)
            document = ""
        rows = re.findall(r'<h3 class="event-title">\s*<a href="/virtual/2026/poster/(\d+)">([^<]+)</a>', document)
        if f"{site.title()} Spotlights" not in document or not rows:
            recovered.update({forum: link for forum, link in known.items() if link.startswith(url + "#")})
            continue
        for event_id, raw_title in rows:
            if paper := by_event.get(event_id):
                title = clean(raw_title)
                if title_key(title) in map(title_key, (paper["title"], *paper.get("title_aliases", ()))):
                    recovered[paper["id"]] = f"{url}#:~:text={quote(title, safe='').replace('-', '%2D')}"
    return recovered


def sync_presentation_ids(events, tracks, path, *, creative_posters=(), creative_pages=None, papers=(),
                          fetch_poster=None, fetch_spotlight=None):
    if not path.is_file():
        return
    edition = json.loads(path.read_text())["neurips/2026"]
    names = {"Oral": set(), "Spotlight": set()}
    forums = {label: set() for label in (*names, "Poster")}
    track_forums = {track: set() for track in NEURIPS_TRACKS[2026].values()}
    for event in events:
        track = tracks.get(event["sourceurl"])
        if not track or event["eventtype"] != "Poster":
            continue
        match = re.fullmatch(r"https://openreview\.net/forum\?id=([A-Za-z0-9_-]{10})", event["paper_url"] or "")
        if not match:
            raise ValueError(f"Missing forum for {track} paper {event['id']}")
        forum = match[1]
        track_forums[track].add(forum)
        if event.get("visible") and event.get("session") and event.get("poster_position"):
            forums["Poster"].add(forum)
        decision = (event.get("decision") or "").lower()
        label = {"accept (oral)": "Oral", "accept (spotlight)": "Spotlight"}.get(decision)
        if not label:
            continue
        forums[label].add(forum)
        if track == "Main Conference Track":
            names[label].add(event["name"].strip())
    if not all(names.values()) or forums["Oral"] & forums["Spotlight"]:
        raise ValueError("Incomplete or conflicting NeurIPS presentation labels")
    scheduled_posters = len(forums["Poster"])
    scheduled_forums = set().union(*track_forums.values())
    if fetch_poster:
        poster_pages, pending_posters = recover_poster_pages(edition, forums["Poster"], papers, fetch_poster)
    else:
        poster_pages = {
            field: {forum: url for forum, url in edition.get(field, {}).items() if forum not in scheduled_forums}
            for field in POSTER_PAGE_FIELDS.values()
        }
        pending_posters = {forum: url for forum, url in edition.get("pendingPosterPages", {}).items()
                           if forum not in forums["Poster"]}
    saved_poster_pages = {
        field: {**{forum: url for forum, url in edition.get(field, {}).items() if forum in forums["Poster"]}, **pages}
        for field, pages in poster_pages.items() if field in edition or pages
    }
    oral_pages = {forum: url for forum, url in edition.get("mainOralPages", {}).items() if forum not in scheduled_forums}
    recovered_posters = {forum: url for pages in poster_pages.values() for forum, url in pages.items()}
    evidence = neurips_research_links(events, tracks, 2026)
    verified_posters = {**evidence["Poster"], **recovered_posters}
    assigned = forums["Spotlight"] | forums["Oral"] | oral_pages.keys()
    spotlights = recover_spotlight_pages(
        edition.get("spotlightProgramPages", {}),
        {forum: url for forum, url in verified_posters.items() if forum not in assigned},
        papers, fetch_spotlight)
    detail_only = {"Poster": recovered_posters, "Oral": oral_pages, "Spotlight": spotlights}
    for label, pages in detail_only.items():
        forums[label].update(pages)
    forums["Poster"].update(creative_posters)
    fields = {"groups": names, "groupIds": forums}
    updated = {field: {**edition[field], **{label: sorted(values) for label, values in groups.items()}}
               for field, groups in fields.items()}
    updated["groupSources"] = {**edition.get("groupSources", {}), "Poster": PROGRAM_URL.format(2026)}
    updated["officialCounts"] = {**edition.get("officialCounts", {}), "Poster": len(forums["Poster"])}
    if fetch_poster:
        updated.update(saved_poster_pages)
    if pending_posters or "pendingPosterPages" in edition:
        updated["pendingPosterPages"] = dict(sorted(pending_posters.items()))
    if spotlights or "spotlightProgramPages" in edition:
        updated["spotlightProgramPages"] = dict(sorted(spotlights.items()))
    for label, pages in detail_only.items():
        evidence[label].update(pages)
    evidence["Poster"].update(creative_pages or {})
    updated["groupEvidence"] = {
        **edition.get("groupEvidence", {}),
        **{label: {pid: url for pid, url in sorted(pages.items()) if pid in forums[label]}
           for label, pages in evidence.items()},
    }
    main = track_forums["Main Conference Track"]
    datasets = track_forums["Evaluations and Datasets Track"]
    position = track_forums["Position Paper Track"]

    def counts(ids):
        return f"{len(ids & forums['Oral']):,} 篇 Oral、{len(ids & forums['Spotlight']):,} 篇 Spotlight"

    updated["scheduleNote"] = (
        f"按官方结构化日程的论坛 ID 合并场次。主赛道日程共 {len(main):,} 篇，含 {counts(main)}。"
        f"Evaluations and Datasets 日程共 {len(datasets):,} 篇，含 {counts(datasets)}。"
        f"Position 日程共 {len(position):,} 篇，含 {counts(position)}。"
        f"结构化日程列出 {scheduled_posters:,} 篇有海报场次和展位的研究论文。"
        + "".join(f"另有 {len(poster_pages[field]):,} 篇{label}海报已通过官方单篇页面核对。"
                  for field, label in (("mainPosterPages", "主赛道"), ("datasetPosterPages", " Evaluations and Datasets "),
                                       ("positionPosterPages", " Position "))
                  if poster_pages[field])
        + (f"另有 {len(oral_pages):,} 篇主赛道口头报告已通过官方单篇页面核对。" if oral_pages else "")
        + (f"另有 {len(spotlights):,} 篇 Spotlight 已从各会场官方 Spotlight 名单核对。" if spotlights else "")
        + (f"另有 {len(pending_posters):,} 篇曾列于海报日程，当前场次待复查。" if pending_posters else "")
    )
    if any(edition.get(field) != values for field, values in updated.items()):
        # Individual page checks can take a while. Keep other editions' intervening updates.
        audit = json.loads(path.read_text())
        audit["neurips/2026"].update(updated)
        write_json(path, audit)


def presenting_journal(year, source):
    if year == 2025:
        if re.fullmatch(r"https://api\.github\.com/repos/JmlrOrg/v(?:25|26)", source):
            return "JMLR"
        if (source == "https://imstat.org/journals-and-publications/annals-of-statistics/annals-of-statistics-future-papers/"
                or re.fullmatch(r"https://projecteuclid\.org/journals/annals-of-statistics/volume-\d+/issue-\d+", source)):
            return "AoS"
    if year == 2026:
        journal = re.fullmatch(r"journal-track/NeurIPS_2026-Posters_(TMLR|JMLR|AoS)\.xlsx", source)
        if journal:
            return journal[1]
    return None


def journal_paper_links(journal, url):
    url = (url or "").strip()
    if journal == "TMLR":
        forum = re.fullmatch(r"https://openreview\.net/(?:forum|pdf)\?id=([A-Za-z0-9_-]{10})", url)
        if forum:
            return {"paper_url": f"https://openreview.net/forum?id={forum[1]}", "pdf_url": f"https://openreview.net/pdf?id={forum[1]}"}
    if journal == "JMLR" and re.fullmatch(r"https://(?:www\.)?jmlr\.org/papers/v\d+/[\w-]+\.html", url):
        return {"paper_url": url}
    if journal == "AoS":
        doi = re.fullmatch(r"https://projecteuclid\.org/journals/annals-of-statistics/[^?#]+/(10\.1214/\d+-AOS\d+)(?:\.(?:short|full))?", url, re.I)
        if doi:
            return {"paper_url": "https://doi.org/" + doi[1].lower(), "doi": doi[1].lower()}
    return {}


def record_research_pdf_links(year, papers, events, tracks, source, directory):
    """Persist forum PDFs for papers whose official program page is their local landing page."""
    verified = verified_links("neurips", year, directory)
    pending = {p["id"]: p for p in papers if not p.get("pdf_url") and p["id"] not in verified
               and p["status"] in {"Accepted", "Oral", "Poster", "Spotlight"}}
    updates = {}
    for event in events:
        if event.get("eventtype") != "Poster" or event.get("sourceurl") not in tracks:
            continue
        forum = openreview_id(event.get("paper_url"))
        paper = pending.get(forum)
        if not paper or not valid_forum(forum):
            continue
        path = event.get("virtualsite_url")
        if path != f"/virtual/{year}/poster/{event['id']}":
            continue
        page = "https://neurips.cc" + path
        if paper["paper_url"] != page or title_key(event["name"]) != title_key(paper["title"]):
            continue
        updates[forum] = {"schedule_url": page, "publisher_url": page,
                          "pdf_url": f"https://openreview.net/pdf?id={forum}",
                          "verification_urls": [source, f"https://openreview.net/forum?id={forum}"]}
    if updates:
        write_json(directory / f"neurips-{year}.json", {**verified, **updates})
    return len(updates)


def record_program_resources(year, papers, events, tracks, directory):
    """Keep resources linked by the official program to the same forum and title."""
    links = verified_links("neurips", year, directory)
    by_id = {paper["id"]: paper for paper in papers}
    resources = {}
    conflicts = set()
    for event in events:
        if (event.get("eventtype") != "Poster" or not event.get("visible")
                or event.get("sourceurl") not in tracks):
            continue
        forum = openreview_id(event.get("paper_url"))
        paper = by_id.get(forum)
        if not paper or not valid_forum(forum):
            continue
        path = event.get("virtualsite_url")
        titles = (paper["title"], *paper.get("title_aliases", ()))
        if path != f"/virtual/{year}/poster/{event['id']}" or title_key(event["name"]) not in map(title_key, titles):
            continue
        current = links.get(forum, {})
        existing = {paper.get(field) for field in ("paper_url", "pdf_url", "program_url", "arxiv_url")}
        existing.add(current.get("arxiv_url"))
        url = program_resource_url(event.get("url"))
        media_path, media_label = program_presentation_media("neurips", year, event)
        media_url = "https://neurips.cc" + media_path if media_path else ""
        evidence = {"title": paper["title"], "original_url": paper["paper_url"],
                    "evidence_url": "https://neurips.cc" + path}
        media = {**evidence, "url": media_url, "label": media_label} if media_url and media_url not in existing else None
        primary = current.get("related_source")
        additions = {}
        if not primary:
            if (url and url not in existing and urlsplit(url).hostname not in
                    {"arxiv.org", "doi.org", "openreview.net", "neurips.cc", "proceedings.neurips.cc"}):
                primary = {**evidence, "url": url, "label": "官方日程列出的资源"}
            else:
                primary = media
            if primary:
                additions["related_source"] = primary
        previous_media = current.get("presentation_media", {})
        if (media and is_non_media_resource(primary) and media["url"] != primary["url"]
                and media != previous_media
                and not (previous_media.get("label", "").endswith(" 官方幻灯片") and media_label.endswith(" 官方海报"))):
            additions["presentation_media"] = media
        if not additions:
            continue
        if resources.setdefault(forum, additions) != additions:
            conflicts.add(forum)
    for forum in conflicts:
        del resources[forum]
    if resources:
        for forum, records in resources.items():
            links.setdefault(forum, {}).update(records)
        write_json(directory / f"neurips-{year}.json", links)
    return len(resources)


def supplement(year, cache):
    venue = "neurips"
    directory = DATA / venue / str(year)
    destination = DATA / "presentations" / f"neurips-{year}-papers.jsonl"
    with (directory / "papers.jsonl").open() as stream:
        local = [json.loads(line) for line in stream]
    previous = [json.loads(line) for line in destination.read_text().splitlines()] if destination.exists() else []
    before = len(previous)
    scheduled_invite = False
    invited = {row["paper_url"]: row for row in previous if row.get("source") == "NeurIPS 官方期刊邀请名单"}
    known = {p["id"] for p in local + previous}
    titles = {title_key(p["title"]) for p in local + previous}
    historical = {p["id"]: p for p in previous if p["status"] == "Mirror only"} if year == 2026 else {}
    refreshed_historical = False
    source = PROGRAM_URL.format(year)
    response = cache.json(source)
    events = response["results"]
    if response.get("next") or len(events) != response["count"]:
        raise ValueError("Incomplete official NeurIPS program")
    abstracts = cache.json(source.replace("orals-posters", "abstracts")) if year == 2026 else {}
    tracks = {f"https://openreview.net/group?id=NeurIPS.cc/{year}/{key}": label for key, label in NEURIPS_TRACKS[year].items()}
    if year == 2026:
        reconcile_titles(directory, local, events, tracks)
        creative_posters = {paper["id"] for paper in previous if paper.get("program_type") == "Creative AI Track"
                            and paper["status"] == "Poster" and paper.get("source") == "NeurIPS Creative AI 官方日程"}
        sync_presentation_ids(events, tracks, DATA / "presentations/ml.json",
                              creative_posters=creative_posters, creative_pages=creative_poster_pages(previous),
                              papers=[*previous, *local], fetch_poster=cache.get, fetch_spotlight=cache.get)
    forums = None
    for event in events:
        track = tracks.get(event["sourceurl"])
        if event["eventtype"] != "Poster":
            continue
        journal = presenting_journal(year, event["sourceurl"] or "")
        is_mlrc = year == 2026 and event["sourceurl"] == "mlrc-2026"
        if journal or is_mlrc:
            identity = f"journal-{event['id']}"
            page = "https://neurips.cc" + event["virtualsite_url"]
            links = journal_paper_links(journal, event.get("url"))
            invitation = invited.get(links.get("paper_url"))
            if invitation and title_key(invitation["title"]) == title_key(event["name"]):
                invitation.update(program_url=page, source="NeurIPS 期刊展示官方日程",
                                  program_type=f"{journal} · 受邀期刊展示")
                scheduled_invite = True
                continue
            if identity in known or title_key(event["name"]) in titles:
                continue
            paper = base(venue, year, identity, event["name"], page)
            paper.update(status="Journal Presentation", program_type="MLRC 复现赛道 · TMLR" if is_mlrc else f"{journal} · 受邀期刊展示",
                         authors=public_author_names([a["fullname"] for a in event["authors"]]),
                         abstract=event.get("abstract") or abstracts.get(str(event["id"]), ""),
                         source="NeurIPS 期刊展示官方日程")
            if paper["abstract"]:
                paper.update(abstract_source="NeurIPS 官方展示日程", abstract_url=page)
            paper["program_url"] = page
            if journal:
                paper.update(links)
            if is_mlrc:
                if forums is None:
                    forums = mlrc_forums(cache)
                forum = forums.get(title_key(paper["title"]))
                if forum:
                    paper.update(paper_url=f"https://openreview.net/forum?id={forum}",
                                 pdf_url=f"https://openreview.net/pdf?id={forum}", program_url=page)
                paper["source"] = "NeurIPS MLRC 官方日程"
            previous.append(paper)
            known.add(identity)
            titles.add(title_key(paper["title"]))
            continue
        if not track:
            continue
        url = event["paper_url"]
        match = re.fullmatch(r"https://openreview\.net/forum\?id=([A-Za-z0-9_-]{10})", url or "")
        if not match:
            raise ValueError(f"Missing OpenReview identity for {track} paper {event['id']}")
        identity = match[1]
        key = title_key(event["name"])
        decision = (event["decision"] or "").lower()
        existing = historical.get(identity)
        restore = (existing and existing["paper_url"] == url and existing.get("program_type") == track
                   and title_key(existing["title"]) == key
                   and event["virtualsite_url"] == f"/virtual/{year}/poster/{event['id']}"
                   and re.fullmatch(r"accept(?: \((?:poster|spotlight|oral)\))?", decision))
        if not restore and (identity in known or key in titles):
            continue
        paper = base(venue, year, identity, event["name"], url)
        paper.update(abstract=event.get("abstract") or abstracts.get(str(event["id"]), ""),
                     authors=public_author_names([a["fullname"] for a in event["authors"]]),
                     keywords=";".join(event["keywords"] or []),
                     pdf_url=f"https://openreview.net/pdf?id={identity}",
                     status="Oral" if "(oral)" in decision else "Spotlight" if "(spotlight)" in decision else "Poster",
                     program_url="https://neurips.cc" + event["virtualsite_url"], program_type=track, source="NeurIPS 官方研究赛道日程")
        if restore:
            for field in ("authors", "keywords", "abstract", "pdf_url", "status", "program_url", "source"):
                if paper[field]:
                    existing[field] = paper[field]
            if paper["abstract"]:
                existing.update(abstract_source="NeurIPS 官方研究赛道日程", abstract_url=paper["program_url"])
            historical.pop(identity)
            refreshed_historical = True
            continue
        previous.append(paper)
        known.add(identity)
        titles.add(key)
    if year == 2025:
        for paper in creative_publications(cache, known):
            if title_key(paper["title"]) not in titles:
                previous.append(paper)
                titles.add(title_key(paper["title"]))
    if scheduled_invite or refreshed_historical or len(previous) != before:
        destination.parent.mkdir(parents=True, exist_ok=True)
        write_papers(destination, previous)
    record_research_pdf_links(year, local, events, tracks, source, DATA / "paper-links")
    count = record_program_resources(year, [*previous, *local], events, tracks, DATA / "paper-links")
    if count:
        print(f"NeurIPS {year}: updated resources for {count:,} official program papers", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--year", type=int, choices=(2025, 2026), required=True)
    parser.add_argument("--refresh", action="store_true")
    args = parser.parse_args()
    cache = Cache(DATA / "neurips" / str(args.year) / "raw", refresh=args.refresh, keep_versions=True,
                  opener=build_opener())
    supplement(args.year, cache)
