"""Check public OpenReview submission keywords against a local venue snapshot."""

import argparse
import asyncio
from collections import Counter
from datetime import date
import json
from urllib.parse import urlsplit

from scripts import browser_session
from scripts.abstract_backfill import LIBRARY, read_entries, title_key
from scripts.openreview_tracks import NEURIPS_TRACKS
from scripts.paper_keywords import public_keyword_terms
from scripts.storage import atomic_text, file_lock
from scripts.sync_library import ROOT, write_json

PAGE_SIZE = 250
REQUEST_INTERVAL = 1.5


async def page(target, invitation, offset):
    expression = """(async () => {
      if (location.pathname === '/login') return {error: 'login_required'};
      if (location.pathname === '/challenge') return {error: 'verification_required'};
      const query = new URLSearchParams(PARAMS);
      const response = await fetch('https://api2.openreview.net/notes?' + query, {
        credentials: 'include', headers: {Accept: 'application/json'}, signal: AbortSignal.timeout(25000)
      });
      if (!response.ok) return {error: response.status};
      if (!response.headers.get('content-type')?.includes('application/json'))
        return {error: 'verification_required'};
      const data = await response.json();
      if (!Number.isInteger(data.count) || !Array.isArray(data.notes)) return {error: 'invalid_response'};
      const publicField = field => !field?.nonreaders?.length &&
        (!field?.readers || field.readers.includes('everyone'));
      return {count: data.count, received: data.notes.length, notes: data.notes.filter(note =>
        !note.ddate && note.readers?.includes('everyone') && !note.nonreaders?.length &&
        note.invitations?.includes(query.get('invitation')) && publicField(note.content?.title)).map(note => ({
          id: note.id, title: note.content?.title?.value,
          keywords: publicField(note.content?.keywords) ? note.content?.keywords?.value : null
        }))};
    })()""".replace("PARAMS", json.dumps(dict(invitation=invitation, offset=offset, limit=PAGE_SIZE,
                                             sort="number:asc", count="true")))
    result = await browser_session.command("Runtime.evaluate", {
        "expression": expression, "returnByValue": True, "awaitPromise": True,
    }, target)
    return result.get("result", {}).get("value") or {"error": "unavailable"}


async def collect(year, target):
    info = (await browser_session.command("Target.getTargets"))["targetInfos"]
    tab = next((tab for tab in info if tab["targetId"] == target and tab["type"] == "page"), None)
    if not tab or urlsplit(tab["url"]).hostname != "openreview.net":
        raise ValueError("Select an OpenReview page in the current persistent browser")
    local = {p["id"]: p for p in read_entries(LIBRARY / f"neurips/{year}/papers.jsonl")}
    found = {}
    coverage = {}
    for track in NEURIPS_TRACKS[year]:
        invitation = f"NeurIPS.cc/{year}/{track}/-/Submission"
        offset, expected, seen = 0, None, set()
        while True:
            data = await page(target, invitation, offset)
            if error := data.get("error"):
                raise RuntimeError(f"OpenReview {error} at {track} offset {offset}")
            if expected is None:
                expected = data["count"]
            elif expected != data["count"]:
                raise ValueError(f"OpenReview submission count changed for {track}")
            for note in data["notes"]:
                paper_id = note["id"]
                if paper_id in seen:
                    raise ValueError(f"Repeated public submission {paper_id}")
                seen.add(paper_id)
                if (paper := local.get(paper_id)) and isinstance(note.get("title"), str):
                    titles = (paper["title"], *paper.get("title_aliases", ()))
                    if title_key(note["title"]) in map(title_key, titles):
                        raw = note.get("keywords")
                        terms = raw.split(";") if isinstance(raw, str) else raw if isinstance(raw, list) else []
                        found[paper_id] = public_keyword_terms(terms)
            offset += data["received"]
            if offset == expected:
                break
            if not data["received"] or offset > expected:
                raise ValueError(f"Incomplete OpenReview pagination for {track}")
            await asyncio.sleep(REQUEST_INTERVAL)
        coverage[track] = dict(api_count=expected, public_submissions=len(seen))
        print(track, coverage[track], flush=True)
        await asyncio.sleep(REQUEST_INTERVAL)
    write_results(year, local, found, coverage)


def write_results(year, local, found, coverage):
    path = LIBRARY / f"keywords/neurips-{year}.jsonl"
    audit = LIBRARY / f"keywords/neurips-{year}-openreview-audit.json"
    with file_lock(ROOT / ".runtime/catalog.lock"):
        known = {row["id"] for row in read_entries(path)}
        records = [dict(id=paper_id, title=local[paper_id]["title"], keywords=terms,
                        source_url=f"https://openreview.net/forum?id={paper_id}")
                   for paper_id, terms in sorted(found.items()) if terms and paper_id not in known
                   and not local[paper_id].get("keywords")]
        if records:
            original = path.read_text() if path.is_file() else ""
            with atomic_text(path) as stream:
                stream.write(original)
                stream.writelines(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n" for row in records)
        counts = Counter("public_keywords" if terms else "no_public_keywords" for terms in found.values())
        write_json(audit, dict(checked_at=date.today().isoformat(), source="https://openreview.net/",
                               tracks=coverage, matched_local=len(found), counts=dict(counts),
                               no_public_keywords=sorted(key for key, terms in found.items() if not terms)))
    print(f"{len(found)} local submissions matched. {dict(counts)}. {len(records)} newly collected.", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--year", type=int, choices=NEURIPS_TRACKS, required=True)
    parser.add_argument("--target", required=True, help="Current OpenReview target ID from browser_session.py tabs")
    args = parser.parse_args()
    asyncio.run(collect(args.year, args.target))


if __name__ == "__main__":
    main()
