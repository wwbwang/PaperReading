"""Build a local watchlist from public author names and explicit identity evidence."""
import argparse
import json
import re
import sqlite3
import sys
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urljoin, urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.paper_keywords import keyword_search_text, public_author_names
from scripts.paper_venues import VENUES
from scripts.research_topics import is_award
from scripts.storage import file_lock
from scripts.sync_library import Cache, clean, write_json


def title_key(value):
    # Punctuation/spacing differences do not change the identity of a title.
    value = re.sub(r"\\(?:textbf|textit|textrm|text|mathrm|mathbf|mathcal|mathbb|mathit)\s*\{([^{}]*)\}", r"\1", value)
    return re.sub(r"[\W_]+", "", keyword_search_text(value))


def author_key(value):
    return " ".join(sorted(keyword_search_text(value).split()))


def parse_publications(content, url, aliases):
    """Read team evidence, excluding preprints; formal local names remain required."""
    names = {author_key(name) for name in aliases}
    publications = []
    for block in re.split(r"<h4\b[^>]*>", content, flags=re.I)[1:]:
        heading = block.split("</h4>", 1)[0]
        details = re.findall(r"<h5\b[^>]*>(.*?)</h5>", block, re.S | re.I)
        if len(details) < 2 or not names.intersection(author_key(name) for name in clean(details[0]).split(",")):
            continue
        venue = clean(details[1])
        if re.search(r"arxiv|preprint|submitted|under review", venue, re.I):
            continue
        link = re.search(r'href=["\']([^"\']+)', heading)
        publications.append({"title": clean(heading), "venue": venue,
                             "url": urljoin(url, link[1]) if link else url})
    return publications


def numbered_publication_rows(content):
    paragraphs = [" ".join(clean(row).split()) for row in re.findall(r"<p\b[^>]*>(.*?)</p>", content, re.S | re.I)]
    starts = [i for i, row in enumerate(paragraphs) if re.match(r"^\d+\.\s*\S", row)]
    for start, end in zip(starts, [*starts[1:], len(paragraphs)]):
        for i in range(start + 2, end):
            venue = paragraphs[i]
            if re.search(r"\b20\d{2}\b", venue) and re.search(r"[A-Za-z]", venue):
                yield {"title": re.sub(r"^\d+\.\s*", "", paragraphs[start]).rstrip(","),
                       "authors": " ".join(paragraphs[start + 1:i]), "venue": venue}
                break


def parse_profile_publications(content, url, aliases, page_format):
    """Read titles, author lists and venue labels from the configured public page."""
    patterns = {
        "lvmin": r'<div class="right-text">\s*<strong>(?P<title>.*?)</strong>\s*</br>(?P<venue>.*?)</br>(?P<authors>.*?)</br>',
        "jinjin": r'<pubtit>(?P<title>.*?)</pubtit>\s*<p>\s*<em>(?P<authors>.*?)</em>\s*<br\s*/?>\s*<strong>(?P<venue>.*?)</strong>',
        "zhiyuan": r'<div class="ptitle">(?P<title>.*?)</div>\s*<div class="pauthors">(?P<authors>.*?)</div>\s*<div class="pvenue">(?P<venue>.*?)(?:<p>|</div>)',
        "insait": r'pub-row-compact__meta">(?P<venue>.*?)</span>\s*</div>\s*<h3[^>]*>\s*<a\s+href="(?P<link>[^"]+)"[^>]*>(?P<title>.*?)</a>\s*</h3>\s*<p[^>]*>(?P<authors>.*?)</p>',
        "liangbin": (
            r'<td>\s*<a(?:\s[^>]*)?><b>(?P<title>[^<]+)</b></a>\s*<br>'
            r'(?P<authors>(?:(?!</td>).)*?)<br>\s*<p[^>]*>\s*'
            r'(?P<venue><em>(?:(?!</em>).)*?</em>\s*20\d{2})\.'
        ),
        "tian-ye": (
            r"<h2><a href=[\"']?(?P<link>[^\"'\s>]+)[\"']?[^>]*>(?P<title>.*?)</a></h2></header>"
            r"<div class=entry-content><div class=pub-authors>(?P<authors>.*?)</div>"
            r"<div class=pub-meta-row><span class=pub-venue>(?P<venue>.*?)</span>"
        ),
    }
    content = re.sub(r"<!--.*?-->", "", content, flags=re.S)
    names = {author_key(name) for name in aliases}
    publications = []
    rows = numbered_publication_rows(content) if page_format == "numbered" else (
        match.groupdict() for match in re.finditer(patterns[page_format], content, re.S))
    for match in rows:
        venue = " ".join(clean(match["venue"]).split())
        if not re.search(r"\b20\d{2}\b", venue) or re.search(r"arxiv|preprint|submitted|under review|tech(?:nical)? report|open-source research", venue, re.I):
            continue
        listed_names = re.split(r",|\s+and\s+", clean(match["authors"]))
        if names.intersection(author_key(name.strip(" *†✉\n")) for name in listed_names):
            link = match.get("link")
            publications.append({"title": " ".join(clean(match["title"]).split()), "venue": venue,
                                 "url": urljoin(url, link) if link else url})
    return publications


def refresh_profiles(directory, *, author_ids=None, refresh=True):
    registry = json.loads((directory / "watchlist.json").read_text())
    responses = {}
    for profile in registry["authors"]:
        if author_ids is not None and profile["id"] not in author_ids:
            continue
        formats = profile.get("publication_sources")
        # An empty source map keeps a bibliography verified from proceedings by hand.
        if formats == {}:
            continue
        formats = formats or {profile["publications_url"]: "xpixel"}
        sources, publications = [], {}
        for url, page_format in formats.items():
            if url not in responses:
                cache = Cache(directory / "raw" / "bibliographies", refresh=refresh)
                responses[url] = cache.get(url).decode(), cache.sources[-1]
            content, record = responses[url]
            if page_format == "xpixel":
                entries = parse_publications(content, url, profile["aliases"])
            else:
                entries = parse_profile_publications(content, url, profile["aliases"], page_format)
            sources.append(record)
            for entry in entries:
                publications.setdefault(title_key(entry["title"]), entry)
        if not publications:
            raise ValueError(f'No publication evidence for {profile["id"]}; retaining the previous snapshot')
        path = directory / f'{profile["id"]}.json'
        previous = json.loads(path.read_text()) if path.is_file() else {}
        for entry in previous.get("publications", []):
            if entry.get("verification_urls"):
                publications[title_key(entry["title"])] = entry
        write_json(path, {
            "retrieved_at": datetime.now(timezone.utc).isoformat(),
            "sources": sources, "publications": list(publications.values()),
            **({"excluded_records": previous["excluded_records"]} if "excluded_records" in previous else {})})


def classify(paper, profile, evidence):
    names = {author_key(name) for name in public_author_names(paper.get("authors"))}
    if not names.intersection(author_key(name) for name in profile["aliases"]):
        return None, None
    match = next((evidence[key] for title in (paper["title"], *paper.get("title_aliases", ()))
                  if (key := title_key(title)) in evidence), None)
    return ("verified", match["url"]) if match else ("candidate", None)


def safe_url(value):
    return value if isinstance(value, str) and urlsplit(value).scheme in {"http", "https"} else ""


def attach_reader_labels(dist, authors):
    """Reuse the reader's verified presentation and award lists for tracked papers."""
    editions = {}
    for author in authors:
        for paper in author["papers"]:
            edition = (paper["venue"], paper["year"])
            editions.setdefault(edition, {}).setdefault(paper["id"], []).append(paper)
    for (venue, year), papers in editions.items():
        path = dist / venue / str(year) / "_reader.sqlite3"
        if not path.is_file():
            continue
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            rows = db.execute("SELECT id, json_extract(payload, '$.labels') FROM papers "
                              "WHERE id IN (SELECT value FROM json_each(?))", (json.dumps(list(papers)),))
            for paper_id, labels_json in rows:
                labels = json.loads(labels_json or "[]")
                for paper in papers[paper_id]:
                    if labels:
                        paper["labels"] = labels
                        if any(map(is_award, labels)):
                            paper["hasAward"] = True
                    else:
                        paper.pop("labels", None)


def build_tracking(dist, datasets, directory=None, *, paper_aliases=None):
    directory = directory or ROOT / "library/authors"
    profiles = json.loads((directory / "watchlist.json").read_text())["authors"]
    output = directory / "index.json"
    previous = json.loads(output.read_text()) if output.exists() else {"authors": []}
    old = {a["id"]: a for a in previous["authors"]}
    updated = datetime.now(timezone.utc).isoformat()
    paper_aliases = paper_aliases or {}
    result, evidence, exclusions, first_seen, owners = {}, {}, {}, {}, {}
    coverage = []
    for profile in profiles:
        profile_id = profile["id"]
        try:
            bibliography = json.loads((directory / f"{profile_id}.json").read_text())
        except FileNotFoundError:
            bibliography = {"retrieved_at": None, "publications": []}
        evidence[profile_id] = {title_key(p["title"]): p for p in bibliography["publications"]}
        exclusions[profile_id] = {entry["key"]: title_key(entry["title"])
                                  for entry in bibliography.get("excluded_records", [])}
        seen = {p["key"]: p["first_seen"] for p in old.get(profile_id, {}).get("papers", [])}
        for source, date in tuple(seen.items()):
            if destination := paper_aliases.get(source):
                seen[destination] = min(date, seen.get(destination, date))
        first_seen[profile_id] = seen
        result[profile_id] = {**profile, "evidence_retrieved_at": bibliography["retrieved_at"],
                              "verifiedCount": 0, "candidateCount": 0, "papers": [], "coverage": coverage}
        for name in map(keyword_search_text, profile["aliases"]):
            for alias in (name, " ".join(name.split()[::-1])):
                owners.setdefault(alias, set()).add(profile_id)
    for meta, rows in datasets:
        venue, year = meta["venue"], meta["year"]
        coverage.append({"venue": venue, "year": year, "status": meta.get("datasetStatus", "available"),
                         "papers": len(rows), "publicAuthorPapers": meta.get("authorPaperCount", 0)})
        folder = dist / meta["detailBase"].lstrip("/")
        path = folder / "_search.sqlite3"
        if not rows or not path.exists() or not owners:
            continue
        candidates, keywords = {}, {}
        with closing(sqlite3.connect(f"file:{path}?mode=ro", uri=True)) as database:
            marks = ",".join("?" for _ in owners)
            query = f"""SELECT authors.paper_id, authors.search, papers.keywords
                        FROM authors JOIN papers ON papers.id = authors.paper_id
                        WHERE authors.search IN ({marks})"""
            for paper_id, name, terms in database.execute(query, tuple(owners)):
                candidates.setdefault(paper_id, set()).update(owners[name])
                if terms and paper_id not in keywords:
                    keywords[paper_id] = list(dict.fromkeys(term for part in terms.split(";") if (term := part.strip())))
        chunks = {}
        for row in rows:
            if row["id"] not in candidates:
                continue
            chunk = row["detail_chunk"]
            if chunk not in chunks:
                chunks[chunk] = json.loads((folder / f"{chunk}.json").read_text())
            detail = chunks[chunk][row["id"]]
            arxiv_url = safe_url(detail.get("arxiv_url"))
            terms = keywords.get(row["id"])
            key = f'{venue}/{year}/{row["id"]}'
            for profile_id in candidates[row["id"]]:
                if key in exclusions[profile_id] and exclusions[profile_id][key] == title_key(row["title"]):
                    continue
                profile = result[profile_id]
                state, evidence_url = classify({**row, **detail}, profile, evidence[profile_id])
                if state is None:
                    continue
                profile["papers"].append({"key": key, "id": row["id"], "title": row["title"], "venue": venue,
                    "venueLabel": VENUES[venue][0], "year": year, "status": row["status"],
                    "authors": public_author_names(detail.get("authors")), "identity": state,
                    **({"keywords": terms} if terms else {}),
                    **({"keyword_status": detail.get("keyword_status", "unverified")} if not terms else {}),
                    **({"program_topics": detail["program_topics"],
                        "program_topics_source": safe_url(detail.get("program_topics_source"))}
                       if detail.get("program_topics") else {}),
                    "evidence_url": safe_url(evidence_url), "paper_url": safe_url(detail.get("paper_url")),
                    **({"arxiv_url": arxiv_url} if arxiv_url else {}),
                    "pdf_url": safe_url(detail.get("pdf_url")), "rating_mean": row["rating_mean"],
                    "rating_count": row["rating_count"], "first_seen": first_seen[profile_id].get(key, updated)})
    for profile in result.values():
        papers = profile["papers"]
        papers.sort(key=lambda p: (-p["year"], p["venue"], p["title"].casefold()))
        profile["verifiedCount"] = sum(p["identity"] == "verified" for p in papers)
        profile["candidateCount"] = len(papers) - profile["verifiedCount"]
    payload = {"updated_at": updated, "years": [2025, 2026, 2027], "authors": list(result.values())}
    attach_reader_labels(dist, payload["authors"])
    write_json(output, payload)
    write_json(dist / "authors.json", payload)
    return payload


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--refresh-profiles", action="store_true", help="Refresh public team bibliography evidence")
    args = parser.parse_args()
    from scripts.build_library import portal
    with file_lock(ROOT / ".runtime/catalog.lock"):
        if args.refresh_profiles:
            refresh_profiles(ROOT / "library/authors")
        portal()


if __name__ == "__main__":
    main()
