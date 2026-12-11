"""Backfill paper-level ICASSP 2026 session topics from the official program."""

from collections import defaultdict, deque
from concurrent.futures import ThreadPoolExecutor
import re
from time import sleep
from urllib.error import URLError
from urllib.parse import urlsplit

from bs4 import BeautifulSoup

from scripts.abstract_backfill import LIBRARY, ROOT, read_entries, title_key
from scripts.storage import file_lock
from scripts.sync_library import Cache, write_papers

BASE = "https://www.cmsworkshops.com/ICASSP2026/"
INDEX = BASE + "technical_program.php?bare=1"


def sessions(page):
    result = {}
    for link in BeautifulSoup(page, "html.parser").select("a[href]"):
        match = re.fullmatch(r"(?:/ICASSP2026/)?view_session\.php\?SessionID=(\d+)", link["href"])
        code, sep, name = link.get_text(" ", strip=True).partition(":")
        if match and sep and name.strip() and re.search(r"\d", code):
            result[BASE + "view_session.php?SessionID=" + match[1]] = (code.strip(), name.strip())
    return result


def scheduled_papers(page, code):
    for link in BeautifulSoup(page, "html.parser").select("a[href]"):
        match = re.fullmatch(r"(?:/ICASSP2026/)?view_paper\.php\?PaperNum=(\d+)", link["href"])
        if not match or not (title := link.select_one(".paper-title")):
            continue
        prefix, sep, name = title.get_text(" ", strip=True).partition(":")
        if sep and re.fullmatch(re.escape(code) + r"(?:\.\d+)?", prefix.strip(), re.I):
            yield match[1], title_key(name)


def collect(folder):
    cache = Cache(folder / "raw")
    agenda = sessions(cache.get(INDEX))
    if not agenda:
        raise ValueError("No official session links")
    papers, by_title, by_number = {}, defaultdict(set), defaultdict(set)
    for paper in read_entries(folder / "papers.jsonl"):
        papers[paper["id"]] = paper
        for title in (paper["title"], *paper.get("title_aliases", ())):
            by_title[title_key(title)].add(paper["id"])
        for link in (paper.get("program_url"), paper.get("paper_url")):
            if link:
                url = urlsplit(link)
                if url.hostname in {"cmsworkshops.com", "www.cmsworkshops.com"} and url.path == "/ICASSP2026/view_paper.php":
                    if match := re.search(r"(?:^|&)PaperNum=(\d+)(?:&|$)", url.query):
                        by_number[match[1]].add(paper["id"])
    found = defaultdict(set)
    failed = []

    def fetch(url):
        try:
            return Cache(folder / "raw").get(url)
        except (URLError, OSError, TimeoutError) as error:
            return error

    def batches():
        for url in agenda:
            if not cache.has(url):
                sleep(0.8)
            yield url

    with ThreadPoolExecutor(max_workers=5) as pool:
        urls = iter(batches())
        queue = deque((u, pool.submit(fetch, u)) for u in (next(urls, None) for _ in range(5)) if u)
        while queue:
            url, job = queue.popleft()
            code, topic = agenda[url]
            page = job.result()
            if isinstance(page, Exception):
                failed.append(url)
                if getattr(page, "code", None) in {401, 403, 429}:
                    raise RuntimeError(f"Access restricted by official source: {url}") from page
            else:
                for number, title in scheduled_papers(page, code):
                    matches = by_title[title]
                    if by_number[number]:
                        matches = matches & by_number[number]
                    if len(matches) == 1:
                        found[next(iter(matches))].add((topic, url))
            if next_url := next(urls, None):
                queue.append((next_url, pool.submit(fetch, next_url)))
    result = {}
    for key, assignments in found.items():
        if len({topic for topic, _ in assignments}) == 1:
            topic, url = min(assignments)
            result[key] = dict(id=key, title=papers[key]["title"], program_topics=[topic], source_url=url)
    if not result:
        raise ValueError("No titles matched the local proceedings")
    with file_lock(ROOT / ".runtime/catalog.lock"):
        path = folder / "program-topics.jsonl"
        prior = {row["id"]: row for row in read_entries(path)} if failed else {}
        write_papers(path, {**prior, **result}.values())
    print(f"ICASSP 2026: {len(result)} matches, {len(agenda) - len(failed)}/{len(agenda)} sessions retrieved")


if __name__ == "__main__":
    collect(LIBRARY / "icassp/2026")
