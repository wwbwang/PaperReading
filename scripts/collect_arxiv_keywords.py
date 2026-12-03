"""Collect author keywords from the verified arXiv versions in local snapshots."""

import argparse
from collections import Counter
import fcntl
import os
import re
from time import sleep, time
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener

from bs4 import BeautifulSoup

from scripts.abstract_backfill import LIBRARY, read_entries, title_key
from scripts.paper_venues import VENUES, YEARS
from scripts.sync_library import write_papers

ARXIV_VERSION = re.compile(r"https://arxiv\.org/abs/(\d{4}\.\d{4,5}v[1-9]\d*)")
KEYWORDS_LABEL = re.compile(r"^(?:Key\s*words|Index Terms)\s*[:.—–-]\s*", re.I)
# arxiv.org/robots.txt allows /html with a 15-second crawl delay.
REQUEST_INTERVAL = 15


def pace_requests(lock):
    elapsed = max(0, time() - os.fstat(lock.fileno()).st_mtime)
    sleep(max(0, REQUEST_INTERVAL - elapsed))
    requested_at = time()
    os.utime(lock.fileno(), (requested_at, requested_at))


def author_keywords(html, paper):
    document = BeautifulSoup(html, "html.parser")
    article = document.select_one("article")
    if not article or not (title := article.select_one(".ltx_title_document")):
        return []
    expected = {title_key(name) for name in (paper["title"], *paper.get("title_aliases", ()))}
    if title_key(title.get_text(" ", strip=True)) not in expected:
        return []
    blocks = [block for block in article.select(".ltx_keywords") if not block.find_parent(class_="ltx_section")]
    if len(blocks) != 1:
        return []
    value = KEYWORDS_LABEL.sub("", blocks[0].get_text(" ", strip=True)).removesuffix(".")
    terms = [term.strip() for term in re.split(r";|,(?![^()]*\))", value)]
    return terms if terms and all(0 < len(term) <= 120 for term in terms) else []


def collect(paper):
    version = ARXIV_VERSION.fullmatch(paper["arxiv_url"])[1]
    url = f"https://arxiv.org/html/{version}"
    request = Request(url, headers={"User-Agent": "PaperReading/1.0 (public research metadata)"})
    try:
        with build_opener(ProxyHandler({})).open(request, timeout=12) as response:
            if response.geturl() != url:
                return "no_html", None
            html = response.read(4_000_001)
    except HTTPError as error:
        return f"http_{error.code}", None
    except OSError:
        return "unavailable", None
    if len(html) > 4_000_000:
        return "too_large", None
    if terms := author_keywords(html, paper):
        return "matched", {"id": paper["id"], "title": paper["title"], "keywords": terms, "source_url": url}
    return "no_match", None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--editions", nargs="+", required=True, metavar="VENUE/YEAR",
                        choices=[f"{venue}/{year}" for venue in VENUES for year in YEARS])
    parser.add_argument("--limit", type=int, help="Check at most this many papers per edition, newest arXiv IDs first")
    args = parser.parse_args()
    if args.limit is not None and args.limit < 1:
        parser.error("--limit must be positive")
    lock_path = LIBRARY.parent / ".runtime/arxiv-keywords.lock"
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        for edition in args.editions:
            venue, year = edition.split("/")
            path = LIBRARY / "keywords" / f"{venue}-{year}.jsonl"
            prior = {row["id"]: row for row in read_entries(path)}
            papers = read_entries(LIBRARY / edition / "papers.jsonl")
            pending = [p for p in papers if p["id"] not in prior and not p.get("keywords")
                       and ARXIV_VERSION.fullmatch(p.get("arxiv_url") or "")]
            pending.sort(key=lambda p: p["arxiv_url"], reverse=True)
            pending = pending[:args.limit]
            counts = Counter()
            for checked, paper in enumerate(pending, 1):
                pace_requests(lock)
                status, row = collect(paper)
                counts[status] += 1
                if row:
                    prior[row["id"]] = row
                    path.parent.mkdir(parents=True, exist_ok=True)
                    write_papers(path, prior.values())
                if checked % 12 == 0 or checked == len(pending) or status == "http_429":
                    print(f"{edition}: {checked}/{len(pending)} {dict(counts)}", flush=True)
                if status == "http_429":
                    return


if __name__ == "__main__":
    main()
