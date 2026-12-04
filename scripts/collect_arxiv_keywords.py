"""Collect author keywords from the verified arXiv versions in local snapshots."""

import argparse
from collections import Counter
import fcntl
from hashlib import sha256
from io import BytesIO
import os
from pathlib import Path
import re
from time import sleep, time
import unicodedata
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener

from bs4 import BeautifulSoup

from scripts.abstract_backfill import LIBRARY, read_entries, title_key
from scripts.paper_keywords import pdf_keyword_terms
from scripts.paper_venues import VENUES, YEARS
from scripts.sync_library import write_papers

ARXIV_VERSION = re.compile(r"https://arxiv\.org/abs/(\d{4}\.\d{4,5}v[1-9]\d*)")
KEYWORDS_LABEL = re.compile(r"^(?:Key\s*words|Index Terms)\s*[:.—–-]\s*", re.I)
PDF_LABEL = re.compile(r"^[ \t]*(?:Key[ \t]*words(?: and phrases)?|Index Terms)[ \t]*[:.][ \t]*", re.I | re.M)
PDF_SECTION = re.compile(r"^[ \t]*(?:\d+(?:\.\d+)*\.?[ \t]+[A-Z]|Contents[ \t]*$)", re.M)
PDF_FOOTER = re.compile(
    r"^[ \t]*(?:arXiv:|MSC\b|AMS\b|20\d{2}[ \t]+Mathematics|[©∗*†‡§]|c⃝|\d+[ \t]*$|The research of\b)",
    re.M | re.I,
)
MAX_PDF_BYTES = 20 * 1024 * 1024
# arxiv.org/robots.txt allows /html and /pdf with a 15-second crawl delay.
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


def author_pdf_keywords(pages, paper):
    text = unicodedata.normalize("NFKC", "\n".join(pages[:2]))
    header = re.split(r"^[ \t]*Abstract\b", text, maxsplit=1, flags=re.I | re.M)[0]
    header = title_key("\n".join(header.splitlines()[:16]))
    if not any(title_key(title) in header for title in (paper["title"], *paper.get("title_aliases", ()))):
        return []
    front = PDF_SECTION.split(text, maxsplit=1)[0]
    labels = list(PDF_LABEL.finditer(front))
    if not labels and pages:
        # Some journals place this explicit label in a footnote below the introduction.
        front = unicodedata.normalize("NFKC", pages[0])
        labels = [label for label in PDF_LABEL.finditer(front) if "and phrases" in label[0].casefold()]
    if len(labels) != 1:
        return []
    value = PDF_FOOTER.split(front[labels[0].end():], maxsplit=1)[0]
    return pdf_keyword_terms(value, paper["title"] + "\n" + text)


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


def collect_pdf(paper, cache=None):
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError

    version = ARXIV_VERSION.fullmatch(paper["arxiv_url"])[1]
    url = f"https://arxiv.org/pdf/{version}"
    try:
        if cache is not None and cache.is_file():
            data = cache.read_bytes()
        else:
            request = Request(url, headers={"User-Agent": "PaperReading/1.0 (public research metadata)"})
            with build_opener().open(request, timeout=12) as response:
                if response.geturl() not in {url, url + ".pdf"}:
                    return "no_pdf", None
                data = response.read(MAX_PDF_BYTES + 1)
        if len(data) > MAX_PDF_BYTES or not data.startswith(b"%PDF-") or not data.rstrip().endswith(b"%%EOF"):
            return "invalid_pdf", None
        pages = [page.extract_text() for page in PdfReader(BytesIO(data)).pages[:2]]
        if cache is not None and not cache.is_file():
            cache.write_bytes(data)
    except HTTPError as error:
        return f"http_{error.code}", None
    except (OSError, PdfReadError, ValueError):
        return "unavailable", None
    if terms := author_pdf_keywords(pages, paper):
        return "matched", dict(id=paper["id"], title=paper["title"], keywords=terms, source_url=url,
                               source_pdf_sha256=sha256(data).hexdigest())
    return "no_match", None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--editions", nargs="+", required=True, metavar="VENUE/YEAR",
                        choices=[f"{venue}/{year}" for venue in VENUES for year in YEARS])
    parser.add_argument("--limit", type=int, help="Check at most this many papers per edition, newest arXiv IDs first")
    parser.add_argument("--id", action="append", help="Limit collection to specified local paper IDs")
    parser.add_argument("--pdf", action="store_true", help="Use explicit author keywords in the verified version's PDF")
    parser.add_argument("--pdf-cache", type=Path, help="Reuse or save PDFs keyed by arXiv ID and version")
    args = parser.parse_args()
    if args.limit is not None and args.limit < 1:
        parser.error("--limit must be positive")
    if args.pdf_cache and not args.pdf:
        parser.error("--pdf-cache requires --pdf")
    if args.pdf:
        try:
            import pypdf
        except ImportError:
            parser.error("Install pypdf to use --pdf")
    if args.pdf_cache:
        args.pdf_cache.mkdir(parents=True, exist_ok=True)
    lock_path = LIBRARY.parent / ".runtime/arxiv-keywords.lock"
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        for edition in args.editions:
            venue, year = edition.split("/")
            path = LIBRARY / "keywords" / f"{venue}-{year}.jsonl"
            prior = {row["id"]: row for row in read_entries(path)}
            papers = read_entries(LIBRARY / edition / "papers.jsonl")
            pending = []
            for paper in papers:
                if paper["id"] in prior or paper.get("keywords") or (args.id and paper["id"] not in args.id):
                    continue
                url = paper.get("arxiv_url") or paper.get("preprint_url") or ""
                if ARXIV_VERSION.fullmatch(url):
                    pending.append({**paper, "arxiv_url": url})
            pending.sort(key=lambda p: p["arxiv_url"], reverse=True)
            pending = pending[:args.limit]
            counts = Counter()
            for checked, paper in enumerate(pending, 1):
                version = ARXIV_VERSION.fullmatch(paper["arxiv_url"])[1]
                cache = args.pdf_cache / f"{version}.pdf" if args.pdf_cache else None
                if not cache or not cache.is_file():
                    pace_requests(lock)
                status, row = collect_pdf(paper, cache) if args.pdf else collect(paper)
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
