"""Attach verified links to abstracts that readers can consult at the source."""
import re
from urllib.parse import urlsplit

from scripts.abstract_backfill import read_entries, title_key
from scripts.abstract_preprints import roster_signature
from scripts.publication_notices import PUBLICATION_NOTICE_STATUSES, PUBLISHER_NOTICE_TYPES, publication_notice_status


READING_HOSTS = {
    "hdl.handle.net", "ir.pku.edu.cn", "scholars.cityu.edu.hk", "scixplorer.org",
}
ARTICLE_PATHS = {
    "aclanthology.org": re.compile(r"/20[0-9]{2}\.[a-z0-9-]+\.[1-9][0-9]*/?"),
    "alphaminers.ai": re.compile(r"/wp-content/uploads/[0-9]{4}/[0-9]{2}/[A-Za-z0-9_-]+\.pdf"),
    "arxiv.org": re.compile(r"/abs/[0-9]{4}\.[0-9]{4,5}v[1-9][0-9]*"),
    "durham-repository.worktribe.com": re.compile(r"/output/[0-9]+(?:/[a-z0-9-]+)?/?"),
    "ieeexplore.ieee.org": re.compile(r"/(?:abstract/)?document/[0-9]+/?"),
    "ink.library.smu.edu.sg": re.compile(r"/sis_research/[0-9]+/?"),
    "www.sciencedirect.com": re.compile(r"/science/article/(?:abs/)?pii/S(?:00313203|01651684)[0-9]{7}[0-9X]/?"),
    "openresearch.surrey.ac.uk": re.compile(r"/esploro/outputs/journalArticle/[A-Za-z0-9-]+/[0-9]+/?"),
    "orca.cardiff.ac.uk": re.compile(r"/id/eprint/[0-9]+/?"),
    "researchconnect.suny.edu": re.compile(r"/en/publications/[a-z0-9-]+/?"),
    "researchconnect.stonybrook.edu": re.compile(r"/en/publications/[a-z0-9-]+/?"),
    "research.polyu.edu.hk": re.compile(r"/en/publications/[a-z0-9-]+/?"),
    "www.cs.uic.edu": re.compile(r"/~[a-zA-Z0-9_-]+/files/[a-zA-Z0-9_.-]+\.pdf"),
    "pure.seoultech.ac.kr": re.compile(r"/en/publications/[a-z0-9-]+/?"),
    "pubmed.ncbi.nlm.nih.gov": re.compile(r"/[1-9][0-9]*/?"),
    "www.scilit.com": re.compile(r"/publications/[a-f0-9]{32}/?"),
    "strathprints.strath.ac.uk": re.compile(r"/(?:id/eprint/)?[0-9]+/?"),
    "irislab.cau.ac.kr": re.compile(r"/[0-9]{4}/[0-9]{2}/[0-9]{2}/[a-z0-9-]+\.html"),
}
PR_PUBLICATION = re.compile(r"10\.1016/j\.patcog\.\d{4}\.\d+")
PR_PRIMARY_URL = re.compile(r"https://linkinghub\.elsevier\.com/retrieve/pii/(S00313203[0-9]{7}[0-9X])")
PR_ABSTRACT_PREFIX = "https://www.sciencedirect.com/science/article/abs/pii/S00313203"
PR_NOTICE = re.compile(r"^\s*(?:corrigendum|erratum|retraction|expression of concern|editorial)\b", re.I)

def apply_publication_notices(venue, papers, *, year=None, directory=None):
    verified = {}
    if directory is not None:
        for entry in read_entries(directory / f"{venue}-publisher-notices.jsonl"):
            status = PUBLISHER_NOTICE_TYPES.get(entry["publication_type"])
            if entry["venue"] == venue and entry["year"] == year and status:
                verified[entry["id"], entry["doi"].casefold(), entry["title"]] = status
    changed = 0
    for paper in papers:
        identity = (paper["id"], (paper.get("doi") or "").casefold(), paper["title"])
        status = verified.get(identity) or publication_notice_status(venue, paper["title"])
        if paper["status"] == "Published" and status:
            paper["status"] = status
            changed += 1
    return changed


def sciencedirect_abstract_url(record):
    """Resolve a Pattern Recognition PII from Elsevier's Crossref deposit."""
    if (not PR_PUBLICATION.fullmatch((record.get("DOI") or "").lower())
            or record.get("update-to")):
        return ""
    title = (record.get("title") or [""])[0]
    if PR_NOTICE.match(title) or publication_notice_status("pr", title):
        return ""
    primary = (record.get("resource") or {}).get("primary") or {}
    match = PR_PRIMARY_URL.fullmatch(primary.get("URL") or "")
    if not match or match[1] not in (record.get("alternative-id") or []):
        return ""
    return f"https://www.sciencedirect.com/science/article/abs/pii/{match[1]}"


def valid_reading_url(url):
    if not isinstance(url, str) or "\\" in url or any(ord(c) <= 32 or ord(c) == 127 for c in url):
        return False
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    if parts.scheme != "https":
        return False
    if parts.netloc in READING_HOSTS:
        return bool(parts.path.strip("/"))
    if parts.netloc == "abstracts.societyforscience.org":
        return (parts.path == "/Home/FullAbstract" and not parts.fragment
                and re.fullmatch(r"ProjectId=[1-9][0-9]*", parts.query) is not None)
    if parts.netloc == "underline.io":
        return (parts.query == "tab=abstract" and not parts.fragment
                and re.fullmatch(r"/events/[0-9]+/posters/[0-9]+/poster/[0-9]+-[a-z0-9-]+", parts.path) is not None)
    if parts.netloc in {"xzhang9308.github.io", "mail-research.com"}:
        return (parts.path == "/publications/" and not parts.query
                and re.fullmatch(r"[a-z]+[0-9]{4}[a-z0-9]+", parts.fragment) is not None)
    if parts.netloc == "sites.google.com":
        return (parts.path == "/nitech.jp/tamaki-lab/%E7%99%BA%E8%A1%A8%E8%AB%96%E6%96%87" and not parts.query
                and re.fullmatch(r":~:text=[A-Za-z0-9%_-]+", parts.fragment) is not None)
    if parts.netloc == "cetinkayakoc.net":
        return (not parts.query and re.fullmatch(r"/docs/j[0-9]+\.pdf", parts.path) is not None
                and re.fullmatch(r"page=[1-9][0-9]*", parts.fragment) is not None)
    article_path = ARTICLE_PATHS.get(parts.netloc)
    return bool(article_path and not parts.query and not parts.fragment and article_path.fullmatch(parts.path))


def apply_external_abstracts(venue, year, papers, directory):
    by_id = {}
    for row in read_entries(directory / f"{venue}-external-abstracts.jsonl"):
        if row.get("venue") == venue and row.get("year") == year:
            if row["id"] in by_id:
                raise ValueError(f"Duplicate external abstract for {venue}/{year}/{row['id']}")
            by_id[row["id"]] = row

    changed = 0
    for paper in papers:
        row = by_id.get(paper["id"])
        doi = (paper.get("doi") or "").casefold()
        publisher_url = paper.get("publisher_abstract_url")
        link = None
        if (not (paper.get("abstract") or "").strip() and not (paper.get("preprint_abstract") or "").strip()
                and paper["status"] not in PUBLICATION_NOTICE_STATUSES
                and not publication_notice_status(venue, paper["title"])):
            if (row and title_key(paper["title"]) == title_key(row["title"])
                    and matches_abstract_record(paper, row, doi)
                    and row.get("abstract_source") and valid_reading_url(row.get("abstract_url"))):
                link = {"url": row["abstract_url"], "source": row["abstract_source"]}
            elif (venue == "pr" and PR_PUBLICATION.fullmatch(doi) and valid_reading_url(publisher_url)
                    and publisher_url.startswith(PR_ABSTRACT_PREFIX)):
                link = {"url": publisher_url, "source": "ScienceDirect"}
        if link != paper.get("external_abstract"):
            if link:
                paper["external_abstract"] = link
            else:
                del paper["external_abstract"]
            changed += 1
    return changed


def matches_abstract_record(paper, row, doi):
    if expected_doi := row.get("doi"):
        return doi == expected_doi.casefold()
    # Workshop schedules may contain an abstract-bearing author version before a DOI is assigned.
    original_url = row.get("original_url")
    roster = row.get("author_roster_hash")
    return bool(original_url and original_url in (paper.get("paper_url"), paper.get("program_url"))
                and roster and roster == roster_signature(paper.get("authors")))
