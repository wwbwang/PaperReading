"""Recover explicitly labelled author keywords from ACCV 2026's CVF PDFs."""

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from hashlib import sha256
import json
import re
from time import sleep
from urllib.error import HTTPError
from urllib.request import Request, build_opener

from scripts.abstract_backfill import LIBRARY, ROOT, read_entries
from scripts.collect_eccv_keywords import KEYWORD_BLOCK, manuscript_keywords
from scripts.paper_keywords import public_keyword_terms
from scripts.storage import atomic_text, file_lock

CVF_PDF = re.compile(r"https://openaccess\.thecvf\.com/content/ACCV2026/papers/[^/?#]+\.pdf")
MAX_BYTES = 32 * 1024 * 1024
PAGE_BATCH = 15


def restore_keyword_block(layout, blocks):
    """Some CVF PDF fonts lose the dot separator in layout text."""
    originals = [lines for block in blocks if (lines := block.strip().splitlines())
                 and re.match(r"^keywords\s*:", lines[0], re.I)]
    if len(originals) != 1:
        return layout
    raw = "\n".join("  " + line for line in originals[0] if line.strip())
    return KEYWORD_BLOCK.sub(lambda _: raw, layout, count=1)


def classify(paper, text, *, canonical_pdf=False):
    terms = manuscript_keywords(text, paper)
    if terms is None and canonical_pdf:
        terms = manuscript_keywords(text, paper, canonical_pdf=True)
    if terms is None:
        return "unconfirmed", []
    terms = public_keyword_terms(terms)
    return ("matched" if terms else "no_keyword_label"), terms


def fetch(paper):
    url = paper["pdf_url"]
    if not CVF_PDF.fullmatch(url):
        return "unexpected_url", b""
    try:
        request = Request(url, headers={"User-Agent": "PaperReading/1.0 (public research metadata)"})
        with build_opener().open(request, timeout=20) as response:
            if response.geturl() != url:
                return "unexpected_url", b""
            content = response.read(MAX_BYTES + 1)
        if len(content) > MAX_BYTES:
            return "too_large", b""
        if not content.startswith(b"%PDF-") or not content.rstrip().endswith(b"%%EOF"):
            return "invalid_pdf", b""
    except HTTPError as exc:
        return f"http_{exc.code}", b""
    except (OSError, ValueError, RuntimeError):
        return "unavailable", b""
    return None, content


def inspect(paper, downloaded):
    import pymupdf

    error, content = downloaded
    if error:
        return dict(status=error)
    try:
        with pymupdf.open(stream=content, filetype="pdf") as pdf:
            layouts = []
            for i in range(min(len(pdf), 2)):
                page = pdf[i]
                blocks = [block[4] for block in page.get_text("blocks") if block[-1] == 0]
                layouts.append(restore_keyword_block(page.get_text(sort=True), blocks))
            text = "\f".join(layouts)
    except (OSError, ValueError, RuntimeError):
        return dict(status="unavailable")
    status, terms = classify(paper, text, canonical_pdf=True)
    result = dict(status=status, source_pdf_sha256=sha256(content).hexdigest())
    if terms:
        result["keywords"] = terms
    return result


def save(keyword_path, audit_path, rows, *, repair=False):
    with file_lock(ROOT / ".runtime/catalog.lock"):
        previous = {r["id"]: r for r in read_entries(audit_path)}
        previous.update({r["id"]: r for r in rows})
        content = keyword_path.read_text().splitlines() if keyword_path.is_file() else []
        positions = {json.loads(line)["id"]: i for i, line in enumerate(content)}
        updated = False
        for r in rows:
            if r["status"] != "matched" or (not repair and r["id"] in positions):
                continue
            line = json.dumps({k: v for k, v in r.items() if k != "status"}, ensure_ascii=False, separators=(",", ":"))
            if (at := positions.get(r["id"])) is not None:
                content[at] = line
            else:
                content.append(line)
            updated = True
        if updated:
            with atomic_text(keyword_path) as stream:
                stream.writelines(line + "\n" for line in content)
        with atomic_text(audit_path) as stream:
            for row in sorted(previous.values(), key=lambda r: r["id"]):
                row = {k: v for k, v in row.items() if k != "keywords"}
                stream.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, help="Check at most this many missing papers")
    parser.add_argument("--retry", action="store_true", help="Recheck inconclusive results")
    parser.add_argument("--repair", nargs="+", metavar="PAPER_ID", help="Re-extract specific CVF keyword records")
    args = parser.parse_args()
    if args.limit is not None and args.limit < 1:
        parser.error("--limit must be positive")
    keyword_path = LIBRARY / "keywords/accv-2026.jsonl"
    audit_path = LIBRARY / "keywords/accv-2026-pdf-audit.jsonl"
    papers = read_entries(LIBRARY / "accv/2026/papers.jsonl")
    known = {r["id"] for r in read_entries(keyword_path)}
    checked = {(r["id"], r["source_url"], r["title"]) for r in read_entries(audit_path)
               if r["status"] in {"matched", "no_keyword_label"} or not args.retry}
    repair = set(args.repair or ())
    pending = [p for p in papers if CVF_PDF.fullmatch(p.get("pdf_url") or "")
               and (p["id"] in repair if repair else
                    not p["keywords"] and p["id"] not in known
                    and (p["id"], p["pdf_url"], p["title"]) not in checked)][:args.limit]
    print(f"{len(pending)} CVF PDFs to check", flush=True)
    counts = Counter()
    with ThreadPoolExecutor(max_workers=3) as pool:
        for start in range(0, len(pending), PAGE_BATCH):
            batch = pending[start:start + PAGE_BATCH]
            results = []
            for group in range(0, len(batch), 3):
                items = batch[group:group + 3]
                replies = [inspect(paper, data) for paper, data in zip(items, pool.map(fetch, items))]
                results.extend(dict(id=p["id"], title=p["title"], source_url=p["pdf_url"],
                                    verified_at=date.today().isoformat(), **reply)
                               for p, reply in zip(items, replies))
                if any(r["status"] in {"http_403", "http_429"} for r in replies):
                    break
                sleep(1)
            save(keyword_path, audit_path, results, repair=bool(repair))
            counts.update(r["status"] for r in results)
            print(dict(counts), flush=True)
            if len(results) < len(batch) or any(r["status"] in {"http_403", "http_429"} for r in results):
                break


if __name__ == "__main__":
    main()
