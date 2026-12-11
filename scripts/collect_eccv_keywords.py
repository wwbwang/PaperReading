#!/usr/bin/env python3
"""Collect explicitly labelled keywords from official ECCV 2026 manuscripts."""

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from difflib import SequenceMatcher
from functools import partial
from html import unescape
from http.client import HTTPException, IncompleteRead
import json
from pathlib import Path
import re
from shutil import which
from ssl import SSLEOFError
import subprocess
import sys
from time import sleep
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, build_opener

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.paper_keywords import keyword_search_text
from scripts.sync_library import write_papers

KEYWORD_BLOCK = re.compile(
    r"^[ \t]*key[ \t]*words[ \t]*[:.][ \t]*([^\n\f]*(?:\n[ \t]+[^ \t\n\f][^\n\f]*)*)",
    re.I | re.M,
)
INTRODUCTION = re.compile(r"^[ \t]*(?:1\s*[.]?\s+)?Introduction\b", re.I | re.M)
AUTHOR_FOOTNOTE = re.compile(
    r"\s+[∗*†‡](?:\s+[∗*†‡])*\s+(?:equal contribution|corresponding author|(?:these|both) authors contributed)\b",
    re.I,
)
PDF_URL = re.compile(r"https://media\.eventhosts\.cc/Conferences/ECCV2026/pdfs/[^/?#]+\.pdf")
MAX_PDF_BYTES = 32 * 1024 * 1024


class PDFSizeLimit(ValueError):
    """The complete manuscript exceeds the configured download limit."""


def manuscript_keywords(text, paper, *, canonical_pdf=False):
    """Return terms after checking front-matter identity, or None if inconclusive."""
    front_matter = "\f".join(text.split("\f", 2)[:2])
    abstract = re.search(r"^[ \t]*Abstract[ \t]*(?:[.:]|$)", front_matter, re.I | re.M)
    if not abstract or not (canonical_pdf or paper.get("authors")):
        return None
    header = front_matter[:abstract.start()].splitlines()
    expected_title = keyword_search_text(unescape(paper["title"]))
    if canonical_pdf:
        # The caller checked the article-specific official PDF URL as an independent identity key.
        if not expected_title or f" {expected_title} " not in f" {keyword_search_text(' '.join(header))} ":
            return None
    else:
        first_author = keyword_search_text(paper["authors"][0]).split()
        names = {" ".join(first_author), " ".join(reversed(first_author))} - {""}
        for position, line in enumerate(header):
            name_line = " " + keyword_search_text(re.sub(r"(?<=\w)\d+(?=\b)", "", line)) + " "
            if not any(f" {name} " in name_line for name in names):
                continue
            title_lines = [line for line in header[:position] if line.strip()]
            if any(SequenceMatcher(None, expected_title, keyword_search_text(" ".join(title_lines[start:]))).ratio() >= .84
                   for start in range(len(title_lines))):
                break
        else:
            return None

    front = front_matter[abstract.end():]
    introduction = INTRODUCTION.search(front)
    section = front[:introduction.start()] if introduction else front
    labels = list(KEYWORD_BLOCK.finditer(section))
    if not labels:
        return [] if introduction else None
    if len(labels) != 1:
        return None
    official = unescape(" ".join((paper["title"], paper.get("abstract", ""), text))).casefold()

    def join_word(match):
        left, right = match.groups()
        continuous = left + right
        compound = left + "-" + right
        if (re.search(r"\b" + re.escape(continuous.casefold()) + r"\b", official)
                and not re.search(r"\b" + re.escape(compound.casefold()) + r"\b", official)):
            return continuous
        return compound

    value = re.sub(r"(\w+)-\n[ \t]*(\w+)", join_word, AUTHOR_FOOTNOTE.split(labels[0][1], maxsplit=1)[0])
    value = " ".join(value.split())
    separator = r"[·•;]" if re.search(r"[·•;]", value) else ","
    terms = [term.strip() for term in re.split(separator, value) if term.strip()]
    if not terms or value.endswith("-") or not all(len(term) <= 100 for term in terms):
        return None
    return terms


def fetch_prefix(url, size, *, complete=False):
    opener = build_opener()
    limit = size + 1 if complete else size
    request = Request(url, headers={"Range": f"bytes=0-{limit - 1}", "User-Agent": "PaperReading/1.0 (public research metadata)"})
    expected = None
    with opener.open(request, timeout=15) as response:
        parts = urlsplit(response.url)
        if parts.scheme != "https" or parts.netloc != "media.eventhosts.cc":
            raise ValueError("Unexpected manuscript host")
        if complete:
            if response.status == 206:
                extent = re.fullmatch(r"bytes 0-\d+/(\d+)", response.headers.get("Content-Range", ""))
                if not extent:
                    raise ValueError("Cannot verify manuscript size from range response")
                expected = int(extent[1])
            else:
                length = response.headers.get("Content-Length", "")
                expected = int(length) if length.isdigit() else None
            if expected is not None and expected > size:
                raise PDFSizeLimit()
        data = response.read(limit)
    if not data.startswith(b"%PDF-"):
        raise ValueError("Source did not return a PDF")
    if complete:
        if len(data) > size:
            raise PDFSizeLimit()
        if (expected is not None and len(data) != expected) or not data[-1024:].rstrip().endswith(b"%%EOF"):
            raise ValueError("Incomplete manuscript")
    return data


def fetch_manuscript(url, size, *, complete=False):
    transient = (SSLEOFError, TimeoutError, ConnectionResetError, IncompleteRead)
    try:
        return fetch_prefix(url, size, complete=complete)
    except (URLError, *transient) as error:
        reason = error.reason if isinstance(error, URLError) else error
        if not isinstance(reason, transient):
            raise
        sleep(2)
        return fetch_prefix(url, size, complete=complete)


def collect(paper, *, complete=False):
    url = paper["pdf_url"]
    pages = [] if complete else ["-l", "2"]
    for size in ((MAX_PDF_BYTES,) if complete else (786_432, 3_145_728)):
        try:
            data = fetch_manuscript(url, size, complete=complete)
            result = subprocess.run(["pdftotext", *pages, "-layout", "-", "-"],
                                    input=data, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                    timeout=15)
        except HTTPError as error:
            return f"http_{error.code}", None
        except PDFSizeLimit:
            return "too_large", None
        except (OSError, HTTPException, subprocess.TimeoutExpired, ValueError):
            return "unavailable", None
        terms = manuscript_keywords(result.stdout.decode(errors="replace"), paper)
        if terms is not None:
            record = {"id": paper["id"], "title": paper["title"], "keywords": terms, "source_url": url}
            return ("matched", record) if terms else ("no_label", None)
        if len(data) < size:
            break
    return "unconfirmed", None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, help="Check at most this many missing papers")
    parser.add_argument("--after", default="", help="Resume with ECCV snapshot IDs after this ID")
    parser.add_argument("--id", action="append", help="Check this snapshot ID. Repeat to check several IDs.")
    parser.add_argument("--complete", action="store_true", help="Check complete official PDFs up to 32 MiB")
    args = parser.parse_args()
    if args.limit is not None and args.limit < 1:
        parser.error("--limit must be positive")
    if not which("pdftotext"):
        parser.error("pdftotext (Poppler) is required")
    path = ROOT / "library/keywords/eccv-2026.jsonl"
    prior = {row["id"]: row for row in map(json.loads, path.read_text().splitlines())} if path.exists() else {}
    selected = set(args.id or ())
    with (ROOT / "library/eccv/2026/papers.jsonl").open() as source:
        targets = [p for p in map(json.loads, source)
                   if p["id"] > args.after and not p["keywords"] and p["id"] not in prior
                   and (not selected or p["id"] in selected)
                   and PDF_URL.fullmatch(p["pdf_url"])]
    targets = sorted(targets, key=lambda p: p["id"])[:args.limit]
    counts = Counter()
    with ThreadPoolExecutor(max_workers=4) as pool:
        for offset in range(0, len(targets), 20):
            papers = targets[offset:offset + 20]
            batch = list(pool.map(partial(collect, complete=args.complete), papers))
            for paper, (status, record) in zip(papers, batch):
                counts[status] += 1
                if record:
                    prior[record["id"]] = record
                elif status != "no_label":
                    print(f"{paper['id']} {status}", flush=True)
            if any(record for _, record in batch):
                write_papers(path, (prior[key] for key in sorted(prior)))
            print(f"{sum(counts.values())}/{len(targets)} checked: {dict(counts)}", flush=True)
            if any(status == "http_429" for status, _ in batch):
                break


if __name__ == "__main__":
    main()
