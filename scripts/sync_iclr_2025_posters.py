"""Match ICLR 2025 poster pages to published main-conference papers."""
import hashlib
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.paper_links import openreview_id
from scripts.sync_library import DATA, Cache, write_json

INDEX = "https://iclr2025.vizhub.ai/"
ARCHIVE = INDEX + "data/iclr_2025_v1_enriched.json"
DOWNLOADS = "https://iclr.cc/Downloads/2025"
SHA256 = "9048b3e0cf1599dc798faa2cb553fc2b53ba22c3d67c6afa7725257887e3ab2c"
POSTER_PAGE = re.compile(r"/virtual/2025/poster/\d+")
# These entries are listed by title in the official downloads directory.
ADDITIONAL_PAGES = {
    "hJVdwBpWjt": "/virtual/2025/poster/28770",
    "rDLgnYLM5b": "/virtual/2025/poster/28211",
    "wgDB1QuxIA": "/virtual/2025/poster/27830",
}


def main():
    directory = DATA / "iclr/2025"
    archive = Cache(directory / "raw").get(ARCHIVE)
    if hashlib.sha256(archive).hexdigest() != SHA256:
        raise ValueError("Unexpected ICLR 2025 poster index checksum")
    with (directory / "papers.jsonl").open() as stream:
        published = {row["id"] for row in map(json.loads, stream)
                     if row["status"] in {"Poster", "Spotlight", "Oral"}}
    pages = {}
    for record in json.loads(archive):
        paper_id = openreview_id(record.get("paper_url"))
        page = record.get("vs_url") or ""
        if paper_id in published and POSTER_PAGE.fullmatch(page):
            if paper_id in pages:
                raise ValueError(f"Duplicate ICLR 2025 poster for {paper_id}")
            pages[paper_id] = page
    for paper_id, page in ADDITIONAL_PAGES.items():
        if paper_id in published and pages.setdefault(paper_id, page) != page:
            raise ValueError(f"Conflicting ICLR 2025 poster pages for {paper_id}")
    if pages.keys() != published or len(set(pages.values())) != len(pages):
        raise ValueError("Incomplete or invalid ICLR 2025 poster page mapping")
    path = DATA / "presentations/ml.json"
    audits = json.loads(path.read_text())
    audit = audits["iclr/2025"]
    oral = len(set(audit["groupIds"]["Oral"]) & pages.keys())
    spotlight = len(set(audit["groupIds"]["Spotlight"]) & pages.keys())
    audit["groupIds"]["Poster"] = sorted(pages)
    audit["groupSources"]["Poster"] = DOWNLOADS
    audit["sources"] = list(dict.fromkeys([*audit.get("sources", []), audit["source"], INDEX, ARCHIVE, DOWNLOADS]))
    audit["note"] = audit["note"].split(" Poster 筛选", 1)[0] + (
        f" Poster 筛选按官方海报页面、公开索引和 OpenReview 论坛编号核对，共 {len(pages):,} 篇，"
        f"含 {oral:,} 篇 Oral 和 {spotlight:,} 篇 Spotlight。"
        "此处统计官网的海报页面，现场展板待独立核实。"
    )
    write_json(path, audits)
    print(f"ICLR 2025: {len(pages):,} poster pages, including {oral:,} Oral and {spotlight:,} Spotlight")


if __name__ == "__main__":
    main()
