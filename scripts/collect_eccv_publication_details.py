"""Extract ECCV 2026 publication details from the cached Springer chapters."""

from datetime import date
import re

from bs4 import BeautifulSoup, SoupStrainer

from scripts.abstract_backfill import LIBRARY, ROOT, read_entries, title_key
from scripts.paper_keywords import author_search_text
from scripts.publication_details import SPRINGER_ECCV_SOURCE
from scripts.storage import file_lock
from scripts.sync_library import Cache, write_papers


def chapter_details(paper, raw):
    html = BeautifulSoup(raw, "html.parser", parse_only=SoupStrainer(["meta", "time", "p"]))
    meta = {}
    authors = []
    for tag in html.select("meta[name^=citation_]"):
        key, value = tag["name"], tag.get("content", "").strip()
        if key == "citation_author":
            family, separator, given = value.partition(",")
            name = f"{given.strip()} {family.strip()}" if separator else value
            authors.append({"name": name, "affiliations": []})
        elif key == "citation_author_institution" and authors and value:
            authors[-1]["affiliations"].append(value)
        else:
            meta[key] = value
    if (meta.get("citation_doi", "").casefold() != paper["doi"].casefold()
            or title_key(meta.get("citation_title", "")) not in map(title_key, (paper["title"], *paper.get("title_aliases", ())))
            or title_key(meta.get("citation_inbook_title", "")) != "computervisioneccv2026"):
        return {}
    result = {"publisher_label": "Springer Nature"}
    dates = {tag["datetime"] for tag in html.select("time[datetime]")}
    if len(dates) == 1:
        try:
            result["publication_date"] = date.fromisoformat(next(iter(dates))).isoformat()
        except ValueError:
            pass
    if series := html.select_one('p[data-test="series-link"]'):
        if match := re.search(r"\bLNCS\s*,\s*volume\s+(\d+)\b", series.get_text(" ", strip=True)):
            result["volume"] = match[1]
    names = paper.get("authors") or []
    if names and list(map(author_search_text, names)) == [author_search_text(a["name"]) for a in authors]:
        result["authors"] = [{**a, "name": name, "affiliations": list(dict.fromkeys(a["affiliations"]))}
                             for a, name in zip(authors, names) if a["affiliations"]]
    return result if len(result) > 1 else {}


def main():
    folder = LIBRARY / "eccv/2026"
    cache = Cache(folder / "raw")
    records = []
    for paper in read_entries(folder / "papers.jsonl"):
        doi = (paper.get("doi") or "").casefold()
        if not re.fullmatch(r"10\.1007/978-[0-9-]+_\d+", doi):
            continue
        url = SPRINGER_ECCV_SOURCE + doi
        if cache.has(url) and (fields := chapter_details(paper, cache.get(url))):
            source = cache.sources[-1]
            records.append(dict(id=paper["id"], title=paper["title"], doi=doi, source_url=url,
                                source_sha256=source["sha256"], observed_at=source["retrieved_at"][:10], **fields))
    if not records:
        raise ValueError("No matched Springer chapters")
    with file_lock(ROOT / ".runtime/catalog.lock"):
        write_papers(LIBRARY / "publication-details/eccv-2026.jsonl", records)
    print(f"ECCV 2026: {len(records)} Springer chapters verified")


if __name__ == "__main__":
    main()
