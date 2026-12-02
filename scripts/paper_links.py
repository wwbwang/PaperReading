"""Verified publication links for legacy schedule IDs, with a stable local record ID."""
import json
import re
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

LINKS = Path(__file__).resolve().parents[1] / "library/paper-links"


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


def verified_links(venue, year, directory=LINKS):
    path = directory / f"{venue}-{year}.json"
    return json.loads(path.read_text()) if path.is_file() else {}


def publication_exclusions(venue, year, library=LINKS.parent):
    path = library / "presentations/excluded-publication-records.jsonl"
    entries = (json.loads(line) for line in path.read_text().splitlines()) if path.is_file() else ()
    return {e["id"]: e for e in entries if (e["venue"], e["year"]) == (venue, int(year))}
