"""Index ICIP 2026 workshop, challenge, and Show & Tell presentations."""

import argparse
from collections import Counter, defaultdict
import json
import re

from scripts.abstract_backfill import title_key
from scripts.abstract_preprints import public_roster
from scripts.abstract_programs import ICIP_2026_PROGRAM, icip_2026_program_entries
from scripts.paper_links import program_resource_url
from scripts.sync_library import Cache, DATA, base, write_json


PROGRAM_ACTIVITY = re.compile(
    r"^(?:invited|keynote|opening|closing|panel|break|introduction|conclusion|welcome|remarks|"
    r"discussion|group discussion|award|q\s*&\s*a)\b|\broundtable discussion\b", re.I
)
ICIP_WORKSHOPS = 'https://2026.ieeeicip.org/satellite-workshops/'


def new_program_papers(entries, existing, category='workshop'):
    ids = {paper["id"] for paper in existing}
    known_titles = {title_key(title) for paper in existing
                    for title in (paper["title"], *paper.get("title_aliases", ())) if title}
    candidates = [entry for entry in entries if entry[category] and entry["title"] and entry["abstract"] and not entry["doi"]
                  and public_roster(entry["authors"]) and not PROGRAM_ACTIVITY.search(entry["title"])]
    numbers = Counter(entry["number"] for entry in candidates)
    titles = Counter(title_key(entry["title"]) for entry in candidates)
    for entry in candidates:
        key = title_key(entry["title"])
        identity = f"icip-2026-{category}-{entry['number']}"
        if identity in ids or not key or key in known_titles or titles[key] != 1 or numbers[entry["number"]] != 1:
            continue
        paper = base("icip", 2026, identity, entry["title"], entry["url"])
        label = {"workshop": "Satellite Workshop", "challenge": "Grand Challenge"}[category]
        paper.update(status=f"{label} (program only)", authors=entry["authors"],
                     abstract=entry["abstract"], program_type=entry[category], source="ICIP 官方逐日日程",
                     abstract_source="ICIP 官方日程", abstract_url=entry["url"])
        yield paper


def demo_evidence(entries, papers):
    """Attach each demo to the publication or presentation linked by the official program."""
    by_number = defaultdict(list)
    by_title = defaultdict(dict)
    for entry in entries:
        by_number[entry['number']].append(entry)
    for paper in papers:
        for title in (paper['title'], *paper.get('title_aliases', ())):
            by_title[title_key(title)][paper['id']] = paper

    def matching(entry):
        key = title_key(entry['title'])
        roster = public_roster(entry['authors'])
        return {ident for ident, paper in by_title[key].items()
                if (entry['doi'] and entry['doi'] == (paper.get('doi') or '').lower())
                or entry['url'] in (paper.get('paper_url'), paper.get('program_url'), paper.get('abstract_url'))
                or (not entry['doi'] and roster and roster == public_roster(paper.get('authors')))}

    matches = defaultdict(set)
    for entry in entries:
        if not entry['demo']:
            continue
        candidates = {ident for link in entry['links'] for target in by_number[link] for ident in matching(target)}
        if not candidates:
            candidates = matching(entry)
        if len(candidates) == 1:
            matches[next(iter(candidates))].add(entry['url'])
    return {ident: next(iter(urls)) for ident, urls in sorted(matches.items()) if len(urls) == 1}


def paper_presentation_evidence(entries, papers):
    by_url = defaultdict(list)
    for entry in entries:
        by_url[entry['url']].append(entry)
    evidence = defaultdict(dict)
    status_label = {'Poster': 'Poster', 'Oral': 'Oral', 'Work-in-Progress': 'Poster',
                    'Journal Presentation': 'Journal Presentation'}
    for paper in papers:
        ident, status = paper['id'], paper['status']
        link = paper.get('program_url') or paper.get('paper_url')
        if status == 'Satellite Workshop (program only)':
            if url := program_resource_url(link):
                evidence['Satellite Workshop'][ident] = url
            continue
        if status not in status_label or not link:
            continue
        titles = {title_key(title) for title in (paper['title'], *paper.get('title_aliases', ()))}
        doi = (paper.get('doi') or '').lower()
        candidates = [entry for entry in by_url[link] if not (entry['demo'] or entry['workshop'] or entry['challenge'])
                      and (entry['doi'] == doi if doi and entry['doi'] else title_key(entry['title']) in titles)]
        if len(candidates) != 1:
            continue
        entry, = candidates
        label = status_label[status]
        if entry['timed'] == (label != 'Poster'):
            evidence[label][ident] = link
        if entry['spotlight'] and entry['timed']:
            evidence['Spotlight'][ident] = link
        if entry['top_three'] and entry['spotlight'] and entry['timed']:
            evidence['Top 3%'][ident] = link
    return evidence


def update_presentation_audit(path, entries, papers):
    audit = json.loads(path.read_text())
    edition = audit['icip/2026']
    original = json.dumps(edition)
    for label, links in paper_presentation_evidence(entries, papers).items():
        stored = edition['groupEvidence'].get(label, {})
        edition['groupEvidence'][label] = dict(sorted({**stored, **links}.items()))
        edition['groupSources'][label] = ICIP_WORKSHOPS if label == 'Satellite Workshop' else ICIP_2026_PROGRAM
        if label == 'Satellite Workshop':
            edition['groupIds'][label] = sorted(edition['groupEvidence'][label])
    if demos := demo_evidence(entries, papers):
        edition['groupIds']['Show & Tell'] = sorted(demos)
        edition['groupEvidence']['Show & Tell'] = demos
        edition['groupSources']['Show & Tell'] = ICIP_2026_PROGRAM
    if challenges := {paper['id']: paper['paper_url'] for paper in papers
                      if paper['status'] == 'Grand Challenge (program only)'}:
        edition['groupIds']['Grand Challenge'] = sorted(challenges)
        edition['groupEvidence']['Grand Challenge'] = dict(sorted(challenges.items()))
        edition['groupSources']['Grand Challenge'] = 'https://2026.ieeeicip.org/grand-challenges/'
    if json.dumps(edition) != original:
        write_json(path, audit)
    return len(demos), len(challenges)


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
    added = list(new_program_papers(entries, existing + saved))
    added.extend(new_program_papers(entries, existing + saved + added, 'challenge'))
    if added:
        temporary = supplement.with_suffix(".jsonl.tmp")
        try:
            new_rows = "".join(json.dumps(paper, ensure_ascii=False) + "\n" for paper in added)
            temporary.write_bytes(original.rstrip(b"\n") + b"\n" + new_rows.encode())
            temporary.replace(supplement)
        finally:
            temporary.unlink(missing_ok=True)
    papers = {paper['id']: paper for paper in (*saved, *added, *existing)}
    demos, challenges = update_presentation_audit(DATA / 'presentations/other.json', entries, papers.values())
    print(f"ICIP 2026: added {len(added)} program records; verified {demos} demos and {challenges} challenge reports")


if __name__ == "__main__":
    main()
