"""Verify IJCV notices whose public Springer article page does not supply an abstract."""

import argparse
import hashlib
from html import unescape
import json
from pathlib import Path
import re
from tempfile import NamedTemporaryFile


LIBRARY = Path(__file__).resolve().parents[1] / "library"
EVIDENCE = LIBRARY / "abstracts/ijcv-publisher-notices.jsonl"


def notice_type(page, paper):
    """Require the same registered publication and a complete publisher landing page."""
    meta = {key: unescape(value) for key, value in
            re.findall(r'<meta name="([^"]+)" content="([^"]*)"', page)}
    if (meta.get("citation_journal_title") != "International Journal of Computer Vision"
            or meta.get("citation_doi", "").casefold() != paper["doi"].casefold()
            or meta.get("citation_title") != paper["title"]
            or 'id="citeas"' not in page or "</html>" not in page):
        return None
    if (meta.get("dc.description") != "" or meta.get("description") != ""
            or meta.get("citation_abstract") or re.search(r'\bid="Abs\d|data-title="Abstract"', page, re.I)):
        return None
    headings = re.findall(r'<h[1-6]\b[^>]*>(.*?)</h[1-6]>', page, re.S | re.I)
    if any(unescape(re.sub(r"<[^>]+>", "", heading)).strip().lower() == "abstract" for heading in headings):
        return None
    kind = meta.get("dc.type")
    label = meta.get("citation_article_type")
    title = paper["title"].replace("’", "'").lower()
    if kind == "Erratum" and label == "Correction" and title.startswith("correction:"):
        return "Correction"
    if kind == "EditorialNotes" and (label == "Guest Editorial" or title.startswith("guest editorial:")):
        return "Guest Editorial"
    if kind == "News" and label == "Article" and title.startswith("editor's note:"):
        return "Editor's Note"
    return None


def collect(rows_path):
    directory = rows_path.parent
    for line in rows_path.read_text().splitlines():
        paper = json.loads(line)
        doi = paper.get("doi")
        if paper.get("abstract") or not doi:
            continue
        url = "https://link.springer.com/article/" + doi
        cache = directory / "raw" / hashlib.sha256(url.encode()).hexdigest()
        if not cache.is_file():
            raise FileNotFoundError(f"Missing Springer page for {doi}: {cache}")
        raw = cache.read_bytes()
        receipt = json.loads(cache.with_suffix(".json").read_text())
        digest = hashlib.sha256(raw).hexdigest()
        if receipt["url"] != url or receipt["sha256"] != digest or receipt["bytes"] != len(raw):
            raise ValueError(f"Cached Springer source mismatch for {doi}")
        kind = notice_type(raw.decode("utf-8"), paper)
        if kind:
            yield {"venue": "ijcv", "year": int(directory.name), "id": paper["id"],
                   "doi": doi, "title": paper["title"], "publication_type": kind,
                   "abstract_status": "publisher_page_without_abstract", "source_url": url,
                   "source_sha256": digest, "source_retrieved_at": receipt["retrieved_at"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true", help="Update the evidence from cached publisher pages.")
    options = parser.parse_args()
    previous = [json.loads(line) for line in EVIDENCE.read_text().splitlines()] if EVIDENCE.exists() else []
    datasets = sorted((LIBRARY / "ijcv").glob("*/papers.jsonl"))
    if {row["year"] for row in previous} - {int(path.parent.name) for path in datasets}:
        raise SystemExit("A previously verified local IJCV dataset is missing.")
    entries = [row for path in datasets for row in collect(path)]
    if not entries:
        raise SystemExit("No verified IJCV notices found in the local publisher cache.")
    entries.sort(key=lambda r: (r["year"], r["doi"]))
    if options.write:
        with NamedTemporaryFile("w", dir=EVIDENCE.parent, delete=False) as file:
            temporary = Path(file.name)
            try:
                file.writelines(json.dumps(row, ensure_ascii=False) + "\n" for row in entries)
                file.close()
                temporary.replace(EVIDENCE)
            finally:
                temporary.unlink(missing_ok=True)
    elif entries != previous:
        raise SystemExit("The recorded evidence differs from the cached publisher pages.")
    print(f"{len(entries)} IJCV notices verified from local publisher pages.")


if __name__ == "__main__":
    main()
