"""Add research presentations from the ICIP 2026 official workshop program."""

import argparse
from collections import Counter
import json
import re

from scripts.abstract_backfill import title_key
from scripts.abstract_preprints import public_roster
from scripts.abstract_programs import ICIP_2026_PROGRAM, icip_2026_program_entries
from scripts.sync_library import Cache, DATA, base


PROGRAM_ACTIVITY = re.compile(
    r"^(?:invited|keynote|opening|closing|panel|break|introduction|conclusion|welcome|remarks|"
    r"discussion|group discussion|award|q\s*&\s*a)\b|\broundtable discussion\b", re.I
)


def new_workshop_papers(entries, existing):
    ids = {paper["id"] for paper in existing}
    known_titles = {title_key(title) for paper in existing
                    for title in (paper["title"], *paper.get("title_aliases", ())) if title}
    candidates = [entry for entry in entries if entry["workshop"] and entry["title"] and not entry["doi"]
                  and public_roster(entry["authors"]) and not PROGRAM_ACTIVITY.search(entry["title"])]
    numbers = Counter(entry["number"] for entry in candidates)
    titles = Counter(title_key(entry["title"]) for entry in candidates)
    for entry in candidates:
        key = title_key(entry["title"])
        identity = f"icip-2026-workshop-{entry['number']}"
        if identity in ids or not key or key in known_titles or titles[key] != 1 or numbers[entry["number"]] != 1:
            continue
        paper = base("icip", 2026, identity, entry["title"], entry["url"])
        paper.update(status="Satellite Workshop (program only)", authors=entry["authors"],
                     abstract=entry["abstract"], program_type=entry["workshop"], source="ICIP 官方逐日日程",
                     abstract_source="ICIP 官方日程", abstract_url=entry["url"])
        yield paper


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--refresh", action="store_true")
    args = parser.parse_args()
    edition = DATA / "icip/2026"
    supplement = DATA / "presentations/icip-2026-papers.jsonl"
    with (edition / "papers.jsonl").open() as stream:
        existing = [json.loads(line) for line in stream]
    original = supplement.read_bytes()
    saved = [json.loads(line) for line in original.splitlines()]
    cache = Cache(edition / "raw", refresh=args.refresh, keep_versions=True)
    entries = list(icip_2026_program_entries(cache.get(ICIP_2026_PROGRAM)))
    if not any(entry["workshop"] for entry in entries):
        raise ValueError("No workshop papers found in the ICIP daily program")
    added = list(new_workshop_papers(entries, existing + saved))
    if added:
        temporary = supplement.with_suffix(".jsonl.tmp")
        try:
            new_rows = "".join(json.dumps(paper, ensure_ascii=False) + "\n" for paper in added)
            temporary.write_bytes(original.rstrip(b"\n") + b"\n" + new_rows.encode())
            temporary.replace(supplement)
        finally:
            temporary.unlink(missing_ok=True)
    print(f"ICIP 2026: added {len(added)} official workshop program records")


if __name__ == "__main__":
    main()
