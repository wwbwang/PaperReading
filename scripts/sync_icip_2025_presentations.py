"""Link ICIP 2025's lecture, spotlight, poster and journal badges to paper-level schedules."""
import argparse
from collections import defaultdict
import json
from pathlib import Path
import re
import sys
from urllib.parse import urljoin
from urllib.request import build_opener

from bs4 import BeautifulSoup

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.abstract_backfill import read_entries, title_key
from scripts.sync_library import Cache, DATA, base, write_json, write_papers
from scripts.sync_vision_presentations import author_keys

CMS = "https://cmsworkshops.com/ICIP2025/"
PROGRAM = CMS + "technical_program.php"
PRESENTATIONS = ("Oral", "Spotlight", "Poster", "Journal Presentation")
TITLE_VARIANTS = {
    "1701": "b2f0c4963f0f613c1700a21a",
    "2204": "a0af7e4762592427bb9cd88f",
    "1286": "31635da9b7f131429084ec68",
}
JOURNAL_SOURCE = ("https://researchinnovation.kingston.ac.uk/en/publications/"
                  "wavit-cdc-wavelet-vision-transformer-with-central-difference-conv-2/")
JOURNAL_DOI = "10.1109/ojsp.2025.3571679"
JOURNAL_CODE = "2974"


def html(cache, url):
    return BeautifulSoup(cache.get(url), "html.parser")


def session_urls(page):
    result = {}
    for link in page.select(".eventcell a[href]"):
        if not re.fullmatch(r"view_session\.php\?SessionID=[0-9]+", link["href"]):
            continue
        label = link.get_text(" ", strip=True)
        kinds = {badge.get_text(" ", strip=True) for badge in link.find_parent(class_="eventcell").select(".badge")}
        if kinds & {"Satellite Workshop", "Grand Challenge"}:
            continue
        if "Spotlight" in kinds:
            modes = ("Oral", "Spotlight")
        elif re.match(r"\w+\.P[A-Z0-9]+:", label):
            modes = ("Poster",)
        elif re.match(r"\w+\.L[A-Z0-9]+:", label):
            modes = ("Oral",)
        else:
            continue
        result[urljoin(CMS, link["href"])] = modes
    return result


def programme_rows(page):
    for anchor in page.select("a.stretched-link[href]"):
        code = re.fullmatch(r"view_paper\.php\?PaperNum=([0-9]+)", anchor["href"])
        if not code:
            continue
        _, sep, title = anchor.get_text(" ", strip=True).partition(": ")
        authors = anchor.find_parent(class_="card-body").select_one(".author-text")
        if not sep or not title or not authors:
            raise ValueError(f"ICIP schedule entry {code[1]} lacks title or authors")
        yield code[1], title, authors.get_text(" ", strip=True), urljoin(CMS, anchor["href"])


def same_authors(authors, names):
    keys = author_keys(authors)
    full = next(iter(author_keys([names])), "")
    return bool(keys) and all(name in full for name in keys)


def journal_presentation(cache):
    # The official ICIP lecture lists this OJSP paper. Its DOI is the journal
    # publication, while the program supplies the conference event identity.
    work = cache.json(f"https://api.crossref.org/works/{JOURNAL_DOI}")["message"]
    if (work["DOI"].casefold() != JOURNAL_DOI
            or work["container-title"] != ["IEEE Open Journal of Signal Processing"]
            or not any(re.match(r"https://creativecommons\.org/licenses/by/4\.0/", info["URL"])
                       and info.get("content-version") == "vor" for info in work["license"])):
        raise ValueError("Unverified ICIP journal publication")
    source = html(cache, JOURNAL_SOURCE)
    heading = source.select_one("h1")
    abstract = source.select_one("div.textblock")
    if not heading or title_key(heading.get_text(" ", strip=True)) != title_key(work["title"][0]):
        raise ValueError("ICIP journal abstract title does not match the DOI")
    if not any(link["href"].casefold() == f"https://doi.org/{JOURNAL_DOI}" for link in source.select("a[href]")):
        raise ValueError("ICIP journal abstract page is missing its DOI")
    if not abstract or len(summary := abstract.get_text(" ", strip=True)) < 250:
        raise ValueError("Missing ICIP journal abstract")
    journal = base("icip", 2025, f"icip-2025-program-{JOURNAL_CODE}", work["title"][0],
                   f"https://doi.org/{JOURNAL_DOI}")
    journal.update(doi=JOURNAL_DOI, status="Journal Presentation",
                   program_type="IEEE Open Journal of Signal Processing · 口头展示",
                   authors=[f"{name['given']} {name['family']}" for name in work["author"]],
                   source="IEEE ICIP 官方展示日程与出版方 DOI 登记", abstract=summary,
                   abstract_source="Kingston University（按正式 DOI 核对的期刊摘要）",
                   abstract_url=JOURNAL_SOURCE, program_url=CMS + f"view_paper.php?PaperNum={JOURNAL_CODE}")
    return journal


def evidence(cache, papers, audit):
    by_id = {p["id"]: p for p in papers}
    by_title = defaultdict(set)
    for paper in by_id.values():
        for title in (paper["title"], *paper.get("title_aliases", ())):
            by_title[title_key(title)].add(paper["id"])
    journal_id = f"icip-2025-program-{JOURNAL_CODE}"
    expected = {
        label: set(audit["groupIds"].get(label, ())) |
        {pid for title in audit["groups"].get(label, ()) for pid in by_title[title_key(title)]}
        for label in PRESENTATIONS
    }
    for label in ("Oral", "Journal Presentation"):
        expected[label].add(journal_id)
    result = {label: {} for label in PRESENTATIONS}
    for url, modes in session_urls(html(cache, PROGRAM)).items():
        for code, title, names, href in programme_rows(html(cache, url)):
            exact = by_title[title_key(title)]
            paper_id = f"icip-2025-program-{code}"
            candidates = (exact | ({paper_id} & by_id.keys())) & expected[modes[0]]
            if variant := TITLE_VARIANTS.get(code):
                if not same_authors(by_id[variant]["authors"], names) or (candidates and candidates != {variant}):
                    raise ValueError(f"ICIP variant #{code} conflicts with the programme")
                candidates = {variant}
            if len(candidates) != 1:
                raise ValueError(f"Unverified ICIP schedule entry #{code} ({list(candidates)})")
            paper_id, = candidates
            if code == JOURNAL_CODE and not same_authors(by_id[paper_id]["authors"], names):
                raise ValueError("ICIP journal presentation authors do not match the DOI")
            labels = (*modes, "Journal Presentation") if paper_id in expected["Journal Presentation"] else modes
            for label in labels:
                if paper_id in result[label] and result[label][paper_id] != href:
                    raise ValueError(f"Repeated ICIP {label} for {paper_id}")
                result[label][paper_id] = href
    for label in PRESENTATIONS:
        if result[label].keys() != expected[label]:
            raise ValueError(f"Incomplete ICIP {label}: {sorted(expected[label] - result[label].keys())}")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--refresh", action="store_true")
    args = parser.parse_args()
    cache = Cache(DATA / "icip/2025/raw", refresh=args.refresh, keep_versions=True, opener=build_opener())
    paper = journal_presentation(cache)
    supplement = DATA / "presentations/icip-2025-papers.jsonl"
    supplemental = {p["id"]: p for p in read_entries(supplement)}
    supplemental[paper["id"]] = paper
    path = DATA / "presentations/other.json"
    audits = json.loads(path.read_bytes())
    audit = audits["icip/2025"]
    local = read_entries(DATA / "icip/2025/papers.jsonl")
    links = evidence(cache, [*local, paper], audit)
    audit.setdefault("groupEvidence", {}).update({label: dict(sorted(rows.items())) for label, rows in links.items()})
    audit.setdefault("groupIds", {})["Journal Presentation"] = sorted(links["Journal Presentation"])
    audit.setdefault("officialCounts", {}).update({label: len(rows) for label, rows in links.items()})
    audit["sources"] = list(dict.fromkeys([*audit["sources"], PROGRAM, JOURNAL_SOURCE]))
    audit["note"] = audit["note"].replace("共 27 篇", "共 28 篇")
    write_papers(supplement, supplemental.values())
    write_json(path, audits)
    print({label: len(rows) for label, rows in links.items()})


if __name__ == "__main__":
    main()
