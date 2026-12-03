"""Link accepted ICLR papers to the official proceedings PDF."""

import argparse
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from difflib import SequenceMatcher
from hashlib import sha256
import json
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from unicodedata import combining, normalize
from urllib.request import build_opener

from bs4 import BeautifulSoup

from scripts.abstract_backfill import title_key
from scripts.paper_keywords import public_author_names
from scripts.paper_links import openreview_id
from scripts.sync_library import Cache, DATA, ROOT


PUBLISHER = "https://proceedings.iclr.cc"
ACCEPTED = {"Oral", "Spotlight", "Poster"}


def paper_keys(title, authors):
    byline = tuple("".join(c for c in normalize("NFKD", name).casefold() if c.isalnum() and not combining(c))
                   for name in public_author_names(authors))
    return title_key(title), byline


def proceedings_entries(content, year, publisher=PUBLISHER, tracks=("Conference",)):
    page = BeautifulSoup(content, "html.parser")
    track_pattern = "|".join(re.escape(track) for track in tracks)
    pattern = re.compile(rf"/paper_files/paper/{year}/hash/([a-f0-9]{{32}})-Abstract-({track_pattern})\.html")
    entries = {}
    for card in page.select(".paper-content"):
        anchor = card.select_one('a[title="paper title"]')
        byline = card.select_one(".paper-authors")
        match = pattern.fullmatch(anchor.get("href", "")) if anchor and byline else None
        if not match or match[1] in entries:
            raise ValueError(f"Unexpected or repeated {publisher} {year} proceedings listing")
        key = paper_keys(anchor.get_text(" ", strip=True), byline.get_text(" ", strip=True).split(", "))
        pdf = f"{publisher}/paper_files/paper/{year}/file/{match[1]}-Paper-{match[2]}.pdf"
        entries[match[1]] = (key, publisher + match[0], pdf)
    count = re.search(r"\b(\d+) papers\b", page.get_text(" ", strip=True))
    if not entries or not count or len(entries) != int(count[1]):
        raise ValueError(f"Incomplete {publisher} {year} proceedings index")
    return entries


def paper_rows(year):
    directory = ROOT / "iclr2026" if year == 2026 else DATA / "iclr/2025"
    manifest = json.loads((directory / "manifest.json").read_text())
    papers = (directory / "papers.jsonl").read_bytes()
    expected = manifest["output_sha256"]["papers.jsonl"] if year == 2026 else manifest["sha256"]
    if sha256(papers).hexdigest() != expected:
        raise ValueError("Paper snapshot checksum mismatch")
    authors = {}
    if year == 2026 and manifest["provenance"]["source"] == "papercopilot":
        raw = (directory / "raw/papercopilot.json").read_bytes()
        if sha256(raw).hexdigest() != manifest["provenance"]["sha256"]:
            raise ValueError("Paper Copilot author source checksum mismatch")
        authors = {(row.get("openreview_forum") or row["id"]): row.get("author") for row in json.loads(raw)}
    for line in papers.splitlines():
        row = json.loads(line)
        forum = openreview_id(row["paper_url"]) or openreview_id(row["pdf_url"]) or row.get("review_forum_id")
        if row["status"] in ACCEPTED and forum == row["id"]:
            yield {**row, "authors": row.get("authors", authors.get(row["id"]))}


def reconcile(papers, previous, entries, digest):
    by_title = defaultdict(dict)
    by_id = {paper["id"]: paper for paper in papers}
    for paper_id, paper in by_id.items():
        correction = previous.get(paper_id, {})
        for title in (paper["title"], correction.get("title", ""), *correction.get("aliases", ())):
            key, authors = paper_keys(title, paper["authors"])
            if key and authors:
                by_title[key][paper_id] = authors
    published_counts = defaultdict(int)
    for (title, _), _, _ in entries.values():
        published_counts[title] += 1
    matches = defaultdict(list)
    for (title, published_authors), page, pdf in entries.values():
        candidates = by_title.get(title, {})
        for paper_id, authors in candidates.items():
            common = len(set(authors).intersection(published_authors))
            majority = max(2, max(len(authors), len(published_authors)) // 2 + 1)
            if authors == published_authors:
                matches[paper_id].append((page, pdf, "full_byline"))
            elif len(candidates) == published_counts[title] == 1 and common >= majority:
                # A unique title and a majority of the same authors corroborate spelling variants.
                matches[paper_id].append((page, pdf, "majority_byline"))
    results = previous.copy()
    for paper_id, urls in matches.items():
        if len(urls) != 1:
            continue
        paper = by_id[paper_id]
        row = results.get(paper_id, {"id": paper_id, "title": paper["title"], "aliases": [],
                                     "program_url": paper["paper_url"]})
        if row["program_url"] != paper["paper_url"] or row.get("pdf_url"):
            continue
        page, pdf, rule = urls[0]
        results[paper_id] = {**row, "evidence_url": row.get("evidence_url", page),
                             "pdf_url": pdf, "pdf_evidence_url": page, "index_sha256": digest,
                             "pdf_match": rule}
    return results


def verify_abstract(paper, page, pdf, source):
    document = BeautifulSoup(source, "html.parser")
    title = document.find("meta", attrs={"name": "citation_title"})
    citation_pdf = document.find("meta", attrs={"name": "citation_pdf_url"})
    abstract = document.select_one(".paper-abstract")
    if not title or not citation_pdf or not abstract or citation_pdf.get("content") != pdf:
        return None
    if title_key(title.get("content", "")) != title_key(paper["title"]):
        return None
    original = title_key(paper.get("abstract") or "")
    published = title_key(abstract.get_text(" ", strip=True))
    if min(len(original), len(published)) < 250:
        return None
    match = SequenceMatcher(None, original, published, autojunk=False)
    if match.quick_ratio() < .95 or (similarity := match.ratio()) < .95:
        return None
    return {"pdf_url": pdf, "pdf_evidence_url": page, "pdf_match": "official_abstract",
            "pdf_evidence_sha256": sha256(source).hexdigest(), "abstract_similarity": round(similarity, 4)}


def match_unlinked_abstracts(papers, records, entries, cache, index_digest, publisher=PUBLISHER):
    existing = {row["pdf_url"] for row in records.values() if row.get("pdf_url")}
    existing.update(paper["pdf_url"] for paper in papers if paper.get("pdf_url", "").startswith(publisher + "/"))
    by_title = defaultdict(list)
    for (title, _), page, pdf in entries.values():
        by_title[title].append((page, pdf))
    local = defaultdict(list)
    for paper in papers:
        local[title_key(paper["title"])].append(paper)
    candidates = []
    for title, rows in local.items():
        sources = by_title.get(title, ())
        if len(rows) == len(sources) == 1:
            paper, (page, pdf) = rows[0], sources[0]
            row = records.get(paper["id"], {})
            if (not row.get("pdf_url") and pdf not in existing
                    and row.get("program_url", paper["paper_url"]) == paper["paper_url"]):
                candidates.append((paper, page, pdf))

    def check(candidate):
        paper, page, pdf = candidate
        try:
            return paper, verify_abstract(paper, page, pdf, cache.get(page))
        except OSError as error:
            print(f"Unable to read {page}: {error}", flush=True)
            return paper, None

    with ThreadPoolExecutor(max_workers=4) as pool:
        for paper, proof in pool.map(check, candidates):
            if proof:
                row = records.get(paper["id"], {"id": paper["id"], "title": paper["title"], "aliases": [],
                                                 "program_url": paper["paper_url"]})
                records[paper["id"]] = {**row, **proof, "evidence_url": row.get("evidence_url", proof["pdf_evidence_url"]),
                                        "index_sha256": index_digest}


def save_proceedings_links(path, records):
    with NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as stream:
        staged = Path(stream.name)
        try:
            for row in sorted(records.values(), key=lambda row: row["id"]):
                stream.write(json.dumps(row, ensure_ascii=False) + "\n")
            stream.close()
            staged.replace(path)
        finally:
            staged.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--years", type=int, choices=(2025, 2026), nargs="+", default=(2025, 2026))
    parser.add_argument("--refresh", action="store_true")
    parser.add_argument("--verify-unmatched", action="store_true",
                        help="Match remaining unique titles against individual official abstracts")
    args = parser.parse_args()
    for year in args.years:
        folder = DATA / "iclr" / str(year)
        source = f"{PUBLISHER}/paper_files/paper/{year}"
        cache = Cache(folder / "raw", refresh=args.refresh, keep_versions=True, opener=build_opener())
        content = cache.get(source)
        entries = proceedings_entries(content, year)
        path = folder / "program-titles.jsonl"
        previous = {row["id"]: row for row in map(json.loads, path.read_text().splitlines())} if path.exists() else {}
        papers = list(paper_rows(year))
        digest = sha256(content).hexdigest()
        results = reconcile(papers, previous, entries, digest)
        if args.verify_unmatched:
            match_unlinked_abstracts(papers, results, entries, cache, digest)
        before = sum(bool(row.get("pdf_url")) for row in previous.values())
        after = sum(bool(row.get("pdf_url")) for row in results.values())
        if after != before:
            save_proceedings_links(path, results)
        print(f"ICLR {year}: {after - before} added, {after} linked, {len(entries)} proceedings entries")


if __name__ == "__main__":
    main()
