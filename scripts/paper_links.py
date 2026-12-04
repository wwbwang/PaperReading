"""Verified publication links for legacy schedule IDs, with a stable local record ID."""
import json
import re
from pathlib import Path
from urllib.parse import parse_qs, quote, urlsplit

LINKS = Path(__file__).resolve().parents[1] / "library/paper-links"
PUBLICATION_DOI = re.compile(r"10\.[0-9]{4,}/[^\s\\\x00-\x1f\x7f]+", re.I)


def valid_forum(value):
    return bool(re.fullmatch(r"[A-Za-z0-9_-]{10}", str(value)) and not str(value).isdigit())


def openreview_id(url):
    parsed = urlsplit(url or "")
    if parsed.hostname != "openreview.net" or parsed.path not in ("/forum", "/pdf"):
        return ""
    return parse_qs(parsed.query).get("id", [""])[0]


def program_resource_url(value):
    if not isinstance(value, str):
        return ""
    url = value.strip()
    if not url.startswith("https://") or re.search(r"[\s\\\x00-\x1f\x7f]", url):
        return ""
    try:
        parsed = urlsplit(url)
        return url if parsed.hostname and parsed.username is None else ""
    except ValueError:
        return ""


def program_presentation_media(venue, year, event):
    """Return the public slide or poster path for this exact program event."""
    event_id = str(event["id"])
    if not event_id.isascii() or not event_id.isdigit():
        return "", ""
    name = "NeurIPS" if venue == "neurips" else venue.upper()
    suffix = rf"{event_id}(?:_[A-Za-z0-9]+)?"
    for kind, media_name, field, pattern, label in (
        ("PDF", "Slides", "uri", rf"/media/{venue}-{year}/Slides/{suffix}\.pdf", "官方幻灯片"),
        ("Poster", "Poster", "file", rf"/media/PosterPDFs/{name}%20{year}/{suffix}\.png", "官方海报"),
    ):
        paths = {path for media in event.get("eventmedia") or () if media.get("visible") is True
                 and media.get("type") == kind and media.get("name") == media_name
                 and isinstance(path := media.get(field), str) and re.fullmatch(pattern, path)}
        if len(paths) == 1:
            return paths.pop(), f"{name} {label}"
    return "", ""


def verified_links(venue, year, directory=LINKS):
    path = directory / f"{venue}-{year}.json"
    return json.loads(path.read_text()) if path.is_file() else {}


def publication_doi_links(venue, year, papers, directory=LINKS.parent / "publications"):
    """Show a DOI alongside a distinct primary paper page."""
    path = directory / f"{venue}-{year}-dois.jsonl"
    associations = {}
    dois = set()
    if path.is_file():
        with path.open() as stream:
            for record in map(json.loads, stream):
                doi, url = record["doi"], record["paper_url"]
                urls = {url, record.get("indexed_url") or url}
                if not re.fullmatch(r"10\.1109/[a-z0-9.]+", doi) or doi in dois or urls.intersection(associations):
                    raise ValueError(f"Invalid or duplicate publication DOI in {path.name}")
                associations.update(dict.fromkeys(urls, None if record.get("supplemental") else doi))
                dois.add(doi)
    result = {}
    for paper in papers:
        primary = paper.get("paper_url") or ""
        registered = (paper.get("doi") or "").strip()
        matched = associations.get(primary)
        if matched and registered and matched.casefold() != registered.casefold():
            raise ValueError(f"Publication DOI conflicts with {path.name} for {paper['id']}")
        doi = matched or registered
        if not PUBLICATION_DOI.fullmatch(doi) or any(part in {".", ".."} for part in doi.split("/")):
            continue
        link = "https://doi.org/" + quote(doi, safe="/:()")
        if primary.casefold() not in {link.casefold(), ("https://doi.org/" + doi).casefold()}:
            result[paper["id"]] = link
    return result


def matched_related_source(paper, record, *, field="related_source"):
    link = record.get(field)
    if (link and link["original_url"] in (paper.get("paper_url"), paper.get("previous_paper_url"))
            and link["title"] in (paper["title"], *paper.get("title_aliases", ()))):
        return {"url": link["url"], "label": link["label"]}
    return None


def is_non_media_resource(resource):
    return bool(resource and not resource["label"].endswith((" 官方海报", " 官方幻灯片")))


def publication_exclusions(venue, year, library=LINKS.parent):
    path = library / "presentations/excluded-publication-records.jsonl"
    entries = (json.loads(line) for line in path.read_text().splitlines()) if path.is_file() else ()
    return {e["id"]: e for e in entries if (e["venue"], e["year"]) == (venue, int(year))}


def historical_review_link(venue, year, forum, directory):
    """Return a verified reading link for a submission outside the current edition."""
    if not valid_forum(forum):
        return None
    path = directory / f"{venue}-{year}-historical-forums.json"
    try:
        row = json.loads(path.read_text())["forums"].get(forum, {})
        identifier = row.get("archive_submission_id")
        date = (row.get("archive_retrieved_at") or "")[:10]
    except (OSError, ValueError, KeyError, AttributeError, TypeError):
        return None
    if type(identifier) is int and identifier > 0 and re.fullmatch(r"20\d{2}-\d{2}-\d{2}", date):
        return f"https://potentialpaper.com/s/{identifier}", date
    return None
