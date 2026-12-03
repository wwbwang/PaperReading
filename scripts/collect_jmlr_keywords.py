"""Collect author keywords from JMLR PDFs linked to invited conference presentations."""

import argparse
from collections import Counter
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import re
from ssl import SSLEOFError
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen
import unicodedata

from scripts.abstract_backfill import LIBRARY, read_entries, title_key
from scripts.paper_keywords import author_search_text
from scripts.sync_library import write_papers

EDITIONS = ("icml/2025", "icml/2026", "neurips/2025", "neurips/2026")
JMLR = r"https://(?:www\.)?jmlr\.org"
MAX_PDF_BYTES = 32 * 1024 * 1024
ABSTRACT = re.compile(r"^[ \t]*Abstract[ \t]*$", re.I | re.M)
KEYWORDS = re.compile(r"^[ \t]*Keywords:[ \t]*", re.I | re.M)
SECTION = re.compile(r"^[ \t]*(?:\d+(?:\.\d+)*\.?[ \t]+[^\W\d_]|Contents[ \t]*$)", re.M)
FOOTER = re.compile(r"^[ \t]*(?:c⃝|©)[ \t]*\d{4}\b|^[ \t]*License:", re.M)


def journal_pdf(paper):
    article = re.fullmatch(JMLR + r"/papers/v(\d+)/(\d{2}-\d{4})\.html", paper.get("paper_url") or "")
    if paper.get("status") != "Journal Presentation" or not article:
        return ""
    volume, number = article.groups()
    expected = JMLR + rf"/papers/volume{volume}/{number}/{number}\.pdf"
    pdf = paper.get("pdf_url") or ""
    return pdf if re.fullmatch(expected, pdf) else ""


def manuscript_keywords(text, paper):
    text = unicodedata.normalize("NFKC", text)
    abstract = ABSTRACT.search(text)
    if not abstract or not paper.get("authors"):
        return []
    header = text[:abstract.start()]
    header_title = title_key(header)
    titles = (paper["title"], *paper.get("title_aliases", ()))
    if not any(title_key(title) in header_title for title in titles):
        return []
    # PDFs may separate a diacritic from the following letters, as in "L¨ utzow".
    author = author_search_text(paper["authors"][0]).replace(" ", "")
    if not author or author not in author_search_text(header).replace(" ", ""):
        return []
    front = SECTION.split(text[abstract.end():], maxsplit=1)[0]
    if not (label := KEYWORDS.search(front)):
        return []
    value = FOOTER.split(front[label.end():], maxsplit=1)[0].strip()
    evidence = unicodedata.normalize("NFKC", paper["title"] + "\n" + text).casefold()

    def join_word(match):
        left, right = match.groups()
        joined, hyphenated = left + right, left + "-" + right
        if (re.search(r"\b" + re.escape(joined.casefold()) + r"\b", evidence)
                and not re.search(r"\b" + re.escape(hyphenated.casefold()) + r"\b", evidence)):
            return joined
        return hyphenated

    value = re.sub(r"(\w+)-[ \t]*\n[ \t]*(\w+)", join_word, value)
    terms = [term.strip() for term in re.split(r";|,(?![^()]*\))", " ".join(value.split()).removesuffix("."))]
    return terms if all(0 < len(term) <= 120 for term in terms) else []


def read_pdf(url, cache_file):
    if cache_file and cache_file.is_file():
        data = cache_file.read_bytes()
    else:
        parts = urlsplit(url)
        alternate = parts._replace(netloc="www.jmlr.org" if parts.netloc == "jmlr.org" else "jmlr.org").geturl()
        for source in (url, alternate, url):
            try:
                with urlopen(Request(source, headers={"User-Agent": "PaperReading/1.0 (public research metadata)"}), timeout=12) as response:
                    final = urlsplit(response.geturl())
                    if final.scheme != "https" or final.netloc not in ("jmlr.org", "www.jmlr.org") or final.path != parts.path:
                        raise ValueError("Unexpected publisher redirect")
                    data = response.read(MAX_PDF_BYTES + 1)
                break
            except (URLError, TimeoutError, ConnectionResetError) as error:
                reason = error.reason if isinstance(error, URLError) else error
                if isinstance(error, HTTPError) or not isinstance(reason, (SSLEOFError, TimeoutError, ConnectionResetError)):
                    raise
        else:
            raise OSError("Publisher PDF connection failed")
    if len(data) > MAX_PDF_BYTES or not data.startswith(b"%PDF-") or not data.rstrip().endswith(b"%%EOF"):
        raise ValueError("Incomplete or oversized publisher PDF")
    if cache_file and not cache_file.exists():
        cache_file.write_bytes(data)
    return data


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--editions", nargs="+", choices=EDITIONS, default=EDITIONS)
    parser.add_argument("--pdf-cache", type=Path, help="Reuse or save verified publisher PDFs in this directory")
    args = parser.parse_args()
    try:
        from pypdf import PdfReader
        from pypdf.errors import PdfReadError
    except ImportError:
        parser.error("Install pypdf to collect new keywords")
    if args.pdf_cache:
        args.pdf_cache.mkdir(parents=True, exist_ok=True)
    for edition in args.editions:
        venue, year = edition.split("/")
        target = LIBRARY / "keywords" / f"{venue}-{year}.jsonl"
        entries = {row["id"]: row for row in read_entries(target)}
        outcomes = Counter()
        for paper in read_entries(LIBRARY / edition / "papers.jsonl"):
            key = paper["id"]
            if paper.get("keywords") or key in entries or not re.fullmatch(r"[A-Za-z0-9_-]+", key) or not (url := journal_pdf(paper)):
                continue
            try:
                data = read_pdf(url, args.pdf_cache / f"{key}.pdf" if args.pdf_cache else None)
                text = "\n".join(page.extract_text() for page in PdfReader(BytesIO(data)).pages[:3])
            except (OSError, ValueError, PdfReadError) as error:
                outcomes["unavailable"] += 1
                print(f"{edition} {key}: {error}", flush=True)
                continue
            terms = manuscript_keywords(text, paper)
            if not terms:
                outcomes["unconfirmed"] += 1
                print(f"{edition} {key}: no verified keyword list", flush=True)
                continue
            entries[key] = dict(id=key, title=paper["title"], keywords=terms, source_url=url,
                                publisher_url=paper["paper_url"], source_pdf_sha256=sha256(data).hexdigest())
            outcomes["added"] += 1
        if outcomes["added"]:
            target.parent.mkdir(parents=True, exist_ok=True)
            write_papers(target, entries.values())
        print(f"{edition}: {dict(outcomes)}", flush=True)


if __name__ == "__main__":
    main()
