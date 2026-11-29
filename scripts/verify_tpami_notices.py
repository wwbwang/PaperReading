"""Verify IEEE Computer Society's public abstract field for registered TPAMI editorials."""

import argparse
import json
import sys
from pathlib import Path
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.abstract_backfill import read_entries, title_key

SOURCE = ROOT / "library/abstracts/tpami-publisher-notices.jsonl"
QUERY = """query ($id: String!) {
  articleById(articleId: $id) { id doi title abstract fno idPrefix issueNum year }
}"""


def verify(record, paper, publisher):
    if publisher.get("idPrefix") != "tp" or publisher["abstract"] is not None:
        raise ValueError(f"Publisher abstract status changed for {record['doi']}")
    source = ("https://www.computer.org/csdl/journal/tp/"
              f"{publisher['year']}/{publisher['issueNum']}/{publisher['fno']}/{publisher['id']}")
    if not (source == record["source_url"]
            and record["abstract_status"] == "publisher_page_without_abstract"
            and record["doi"].casefold() == paper["doi"].casefold() == publisher["doi"].casefold()
            and title_key(record["title"]) == title_key(paper["title"]) == title_key(publisher["title"])
            and int(publisher["year"]) == record["year"] == paper["year"]
            and record["venue"] == paper["venue"] == "tpami"):
        raise ValueError(f"Publisher identity mismatch for {record['id']}")


def online(article_id):
    payload = json.dumps({"query": QUERY, "variables": {"id": article_id}}).encode()
    req = Request("https://www.computer.org/csdl/api/v1/graphql", data=payload,
                  headers={"Content-Type": "application/json", "User-Agent": "PaperReading/1.0"})
    with urlopen(req, timeout=30) as response:
        return json.load(response)["data"]["articleById"]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--online", action="store_true", help="Also recheck the current IEEE public record")
    args = parser.parse_args()
    records = read_entries(SOURCE)
    if not records or len({r["id"] for r in records}) != len(records):
        raise ValueError("Empty or duplicate IEEE editorial notices")
    for year in sorted({r["year"] for r in records}):
        papers = {p["id"]: p for p in read_entries(ROOT / "library/tpami" / str(year) / "papers.jsonl")}
        for record in (r for r in records if r["year"] == year):
            evidence = record["publisher_record"]
            verify(record, papers[record["id"]], evidence)
            if args.online:
                verify(record, papers[record["id"]], online(evidence["id"]))
    print(f"{len(records)} verified IEEE Computer Society editorial notices")
