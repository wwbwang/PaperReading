"""Link audited ACCV, BMVC, and IJCAI presentation labels to official schedules."""
import argparse
from collections import defaultdict
import json
from pathlib import Path
import re
import sys
from urllib.parse import quote, urlsplit
from urllib.request import build_opener

from bs4 import BeautifulSoup

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.abstract_backfill import read_entries, title_key
from scripts.paper_links import openreview_id
from scripts.sync_library import Cache, DATA, write_json
from scripts.sync_vision_presentations import author_keys

LABELS = ("Oral", "Poster")
ACCV = "https://accv2026.org/conference-program/"
IJCAI = "https://2026.ijcai.org/accepted-papers/"
IJCAI_2025 = "https://2025.ijcai.org/author-presentation-requirements/"
IJCAI_2025_JOURNALS = "/guangzhou-main-track-accepted-papers-copy/"
IJCAI_2025_DOCTORAL_VARIANTS = {
    "F1: Agent-based Modelling for Policy-Making in Inequity Contexts": ("3c2bf6e3dfef28094e6d3726", "Alba Aguilera"),
    "Transfer in RL via Q-Manipulation": ("10a590d1d6af85b5cc7534e1", "Kevin Jatin Vora"),
    "Toward Interpretable Time Series Modeling: A Kernel Representation Perspective": ("ecbfb1b79bb7d097a3d43929", "Kunpeng Xu"),
}
ACMMM_EVENT = "sa54pNCpHUFy1OTIEiEzceQu5kPuSm3dYlEnqAJdV4o%3D"
ACMMM_AGENDA = "https://acmmm2025.org/acm-mm25-conference-agends/"
ACMMM_DATA = "https://whova.com/xems/apis/event_webpage/agenda/public/get_agendas/?event_id=" + ACMMM_EVENT
# These programme titles differ from the ACM proceedings. The ID and the full
# scheduled title must both agree before retaining the association on refresh.
ACMMM_2025_VARIANTS = {
    "MMPro: A Decoupled Perception-Thinking-Action Framework for Secure GUI Agent": "01c250b08db91324e203aedf",
    "AutoVec: Automatic generation of data and vector embeddings for arbitrary domains and cross-domain mappings using LLMs": "2a2062da303ff85edee47cc1",
    "DNCOT: Diffusion-Cascaded Neural Optimal Transport for Scalable Multi-Domain Image-to-Image Translation": "32176881086852b0d30f5d11",
    "ShieldVLM: Safeguarding the Multimodal Implicit Toxicity via Deliberative Reasoning with LVLMs": "3803797d8ed8eb8223b8c516",
    "MVQA-68K: A multi-dimensional and casually-annotated dataset with quality interpretability for video assessment": "3e5d53207814aa740539eb47",
    "$D-Judge:$ How Far Are We? Accessing the Discrepancies Between AI-synthesized and Natural Images through Multimodal Guidance": "44d22177dbc2a3c2b98580ae",
    "Multi-Modal Semantic Parsing for the Automatic Interpretation of Tombstone Inscriptions": "7aa176705016cff9aacc2d5c",
    "Generating 3D Hair Strands from Images with Arbitrary Styles and Viewpoints": "7b9f2eccadb3cbdde9e9b712",
    r"Quantifying Structural Aesthetic Features and Personality Trait Preferences in $\textit{Kai Shu}$ Calligraphy": "7d8497aace66db08f42fa08f",
    "Try Harder: Hard Sample Generation and Learning for Clothes-Changing Person Re-ID": "8bfbefaae3cd5462bc3212d0",
    "lumos dataset: lumbar multimodal osteoporosis screening with x-ray and ct images": "9214ff45b77507b28d3f8737",
    "See Through the Occlusions: Amodal Gaussian Splatting for Few-Shot 3D Reconstruction": "98ef894dc5a62a0dc2ade92b",
    "CLIP-Guided Backdoor Defense via Entropy-Based Data Separation": "c2f172d5b28253ea9469972f",
    "MCM-DPO: Multifaceted Cross-Modal Direct Preference Optimization for Alter-text Generation": "d34609a38bd176cff1b20e0d",
    r"$\mathcal{A}LLM4ADD$: Unlocking the Capabilities of Audio Large Language Models for Audio Deepfake Detection": "db16b7eb61359cccc12c3976",
    "Walking vs. Teleport in VR: Why Walking and Portals Matter in Small Spaces": "ea282d820a947c19dde7e8f5",
    "A Multi-illumination Dataset and a Illumination Domain Adaptation Network for Finger Vein Identification": "fcf31b155408bad295eaa36d",
}


def text_fragment(url, text, anchor=""):
    # Hyphens also delimit context in a text fragment.
    return f"{url}#{anchor}:~:text=" + quote(" ".join(text.split()), safe="").replace("-", "%2D")


def document(cache, url):
    return BeautifulSoup(cache.get(url), "html.parser")


def title_index(papers):
    index = defaultdict(list)
    for paper in papers:
        for title in {title_key(value) for value in (paper["title"], *paper.get("title_aliases", ())) if value}:
            index[title].append(paper)
    return index


def memberships(audit, papers):
    result = {}
    for label in LABELS:
        titles = {title_key(title) for title in audit["groups"].get(label, ())}
        result[label] = set(audit.get("groupIds", {}).get(label, ()))
        result[label].update(p["id"] for p in papers if title_key(p["title"]) in titles)
    return result


def bmvc_rows(page):
    for event in page.select("main .tableevent"):
        heading = event.find("summary")
        if not heading:
            continue
        label = heading.get_text(" ", strip=True).split(" ", 1)[0]
        if label == "Oral":
            for cell in event.select(".oralcell"):
                number = cell.parent.find_previous_sibling("td")
                title, names = cell.find_all("div", recursive=False)
                yield label, number.get_text(strip=True), title.get_text(" ", strip=True), names.get_text(" ", strip=True)
        elif label == "Poster":
            for row in event.select("table.responsive-table tr"):
                cells = row.find_all("td", recursive=False)
                if len(cells) != 3:
                    continue
                number, title, names = [c.get_text(" ", strip=True) for c in cells]
                if re.search(r"\(Oral Presentation", title, re.I):
                    continue
                yield label, number.split(":")[-1].strip(), title, names


def bmvc_links(cache, year, papers, ids):
    by_id = {p["id"]: p for p in papers}
    result = {label: {} for label in LABELS}
    for day in ("monday", "tuesday", "wednesday"):
        url = f"https://bmvc{year}.bmva.org/programme/{day}/"
        for label, number, title, names in bmvc_rows(document(cache, url)):
            paper_id = f"bmvc-{year}-{number}"
            if paper_id not in ids[label]:
                continue
            paper = by_id[paper_id]
            known = {title_key(t) for t in (paper["title"], *paper.get("title_aliases", ()))}
            names_on_schedule = author_keys(names.split(","))
            if title_key(title) not in known and (not names_on_schedule or names_on_schedule != author_keys(paper["authors"])):
                raise ValueError(f"BMVC schedule disagrees with the published paper {paper_id}")
            if paper_id in result[label]:
                raise ValueError(f"Repeated BMVC {label} for {paper_id}")
            result[label][paper_id] = text_fragment(url, title)
    return result


def accv_links(cache, papers, ids):
    by_forum = {openreview_id(p["paper_url"]): p["id"] for p in papers
                if openreview_id(p["paper_url"])}
    result = {label: {} for label in LABELS}
    for session in document(cache, ACCV).select("article.session[id]"):
        anchor = session["id"]
        if not (match := re.fullmatch(r"(oral|poster)-[1-9][0-9]*", anchor)):
            continue
        label = match[1].title()
        for row in session.select("li.paper[data-presentation-id]"):
            link = row.select_one(".paper-title a[href]")
            marker = row["data-presentation-id"]
            if not link or not re.fullmatch(r"[OP][1-9][0-9]*-[1-9][0-9]*", marker):
                continue
            paper_id = by_forum.get(openreview_id(link["href"]))
            if paper_id not in ids[label] or paper_id in result[label]:
                raise ValueError(f"Unexpected ACCV {label} {marker}")
            # Both rows show the same O-number. A text fragment would jump to
            # the earlier oral row, so use the poster session's own anchor.
            result[label][paper_id] = (f"{ACCV}#{anchor}" if label == "Poster" and marker.startswith("O")
                                       else text_fragment(ACCV, marker, anchor))
    return result


def doctoral_links(cache, year, papers):
    suffix = "-program" if year == 2025 else ""
    url = f"https://{year}.ijcai.org/doctoral-consortium{suffix}/"
    result = {}
    doctoral = [p for p in papers if p.get("program_type") == "Doctoral Consortium"]
    index = title_index(doctoral)
    by_id = {p["id"]: p for p in doctoral}
    for table in document(cache, url).select("main .entry-content table"):
        for cell in table.select("td:last-child"):
            strings = list(cell.stripped_strings)
            for position, title in enumerate(strings):
                prefix, sep, tail = title.partition(": ")
                key = title_key(tail if sep and re.fullmatch(r"[A-Z][0-9]+", prefix) else title)
                if len(matches := index[key]) == 1:
                    result[matches[0]["id"]] = text_fragment(url, title)
                    continue
                if year == 2025:
                    context = " ".join(strings[position:position + 2])
                    for variant, (paper_id, speaker) in IJCAI_2025_DOCTORAL_VARIANTS.items():
                        if (title.startswith(variant) and speaker in context and paper_id in by_id
                                and speaker in by_id[paper_id]["authors"]):
                            result[paper_id] = text_fragment(url, variant)
    return result


def ijcai_2026_links(cache, papers, ids):
    by_doi = {p["doi"]: p for p in papers if p.get("doi")}
    result = {label: {} for label in LABELS}
    for row in document(cache, IJCAI).select("li.ij-paper"):
        doi_link = row.select_one(".ij-doilink a[href]")
        title_node = row.select_one(".ij-ptitle")
        if not doi_link or not title_node:
            continue
        doi = doi_link["href"].removeprefix("https://doi.org/")
        paper = by_doi[doi]
        title = title_node.get_text(" ", strip=True)
        if title_key(title) != title_key(paper["title"]):
            names = author_keys([n.get_text(" ", strip=True) for n in row.select(".ij-author")])
            if not names or names != author_keys(paper["authors"]):
                raise ValueError(f"IJCAI programme disagrees with DOI {doi}")
        for label, kind in (("Oral", "talk"), ("Poster", "poster")):
            if row.select_one(f".ij-when--{kind}"):
                paper_id = paper["id"]
                if paper_id not in ids[label] or paper_id in result[label]:
                    raise ValueError(f"Unexpected IJCAI {label} for DOI {doi}")
                result[label][paper_id] = text_fragment(IJCAI, title)
    result["Oral"].update(doctoral_links(cache, 2026, papers))
    return result


def ijcai_2025_links(cache, papers, ids):
    # The official navigation lists the actual pages for both venues.
    menu = document(cache, IJCAI_2025)
    urls = {a["href"] for a in menu.select("a[href]") if
            (parsed := urlsplit(a["href"])).scheme == "https" and parsed.netloc == "2025.ijcai.org"
            and (re.fullmatch(r"/(?:(?:montreal|guangzhou)-)?[a-z0-9-]*track-[a-z0-9-]*papers/", parsed.path)
                 or parsed.path == IJCAI_2025_JOURNALS)}
    index = defaultdict(list)
    for paper in papers:
        title = paper["title"].removesuffix(" (Abstract Reprint)").removesuffix(" Author Links Open Overlay Panel")
        index[ijcai_2025_title(title)].append(paper)
    matched = defaultdict(set)
    for url in sorted(urls):
        page = document(cache, url)
        for row in page.select("#papers .paper"):
            prefix = row.find("strong", recursive=False)
            if not prefix:
                continue
            title_parts = []
            for node in prefix.next_siblings:
                if node.name in {"a", "br", "div"}:
                    break
                title_parts.append(str(node) if node.name is None else node.get_text(" ", strip=True))
            title = " ".join("".join(title_parts).split())
            if not title or not row.select_one(".info .loc"):
                continue
            candidates = [p for p in index[ijcai_2025_title(title)] if p["id"] in ids["Oral"]]
            name_line = row.select_one(".info")
            names = author_keys(name_line.get_text(" ", strip=True).removeprefix("Authors:").split(","))
            if len(candidates) > 1:
                candidates = [p for p in candidates if names == author_keys(p["authors"])]
            if not candidates and title_key(title) == "groundedpredictionsofteamworkasaoneshotgameamultiagentmultiarmedbanditsapproach":
                # The conference paper abstract reprint uses the other journal talk's title.
                candidates = [p for p in papers if p.get("doi") == "10.24963/ijcai.2025/1229"
                              and p["id"] in ids["Oral"] and names == author_keys(p["authors"])]
            if len(candidates) == 1:
                matched[candidates[0]["id"]].add(text_fragment(url, title))
    oral = {paper_id: next(iter(links)) for paper_id, links in matched.items() if len(links) == 1}
    oral.update(doctoral_links(cache, 2025, papers))
    return {"Oral": oral, "Poster": {paper_id: url for paper_id, url in oral.items() if paper_id in ids["Poster"]}}


def ijcai_2025_title(title):
    return title_key(title.replace("×", "x"))


def acmmm_presentations(data):
    if data["event_basics"]["event_name"] != "ACM Multimedia 2025" or data["event_basics"]["timezone"] != "Europe/Dublin":
        raise ValueError("Unexpected Whova conference")
    for day in data["agenda"]:
        if day["date"] not in {"Oct 29, 2025", "Oct 30, 2025", "Oct 31, 2025"}:
            continue
        for _, groups in day["time_ranges"]:
            for group in groups:
                for lane in group:
                    for session in lane["sessions"]:
                        tags = {tag["name"] for tag in session["tags"]}
                        if tags <= {"Dataset", "Brave New Ideas", "Reproducability"}:
                            for block in session["programs"]:
                                yield from block


def acmmm_2025_links(cache, papers, ids):
    index = title_index([p for p in papers if p["id"] in ids["Oral"]])
    result = {}
    for talk in acmmm_presentations(cache.json(ACMMM_DATA)["data"]):
        title = talk["name"]
        exact = index[title_key(title)]
        variant = ACMMM_2025_VARIANTS.get(title)
        paper_id = exact[0]["id"] if len(exact) == 1 else variant
        if not paper_id:
            continue
        if (paper_id not in ids["Oral"] or paper_id in result or type(talk["id"]) is not int
                or talk["id"] < 1 or not talk.get("calendar_stime") or not talk.get("place")):
            raise ValueError(f"Unverified ACM MM subsession {talk['id']}")
        result[paper_id] = f"https://whova.com/embedded/session/{ACMMM_EVENT}/{talk['id']}/?widget=primary"
    return {"Oral": result}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--refresh", action="store_true")
    args = parser.parse_args()
    for file, editions in (
        ("vision.json", [("bmvc/2025", bmvc_links), ("bmvc/2026", bmvc_links), ("accv/2026", accv_links)]),
        ("ml.json", [("ijcai/2025", ijcai_2025_links), ("ijcai/2026", ijcai_2026_links)]),
        ("other.json", [("acmmm/2025", acmmm_2025_links)]),
    ):
        path = DATA / "presentations" / file
        audits = json.loads(path.read_text())
        for edition, collect in editions:
            papers = read_entries(DATA / edition / "papers.jsonl")
            audit = audits[edition]
            ids = memberships(audit, papers)
            cache = Cache(DATA / edition / "raw", refresh=args.refresh, keep_versions=True, opener=build_opener())
            if collect is bmvc_links:
                links = collect(cache, int(edition.split("/")[1]), papers, ids)
            else:
                links = collect(cache, papers, ids)
            stored = audit.setdefault("groupEvidence", {})
            for label, records in links.items():
                if not records or records.keys() - ids[label]:
                    raise ValueError(f"Invalid {edition} {label} citation set")
                if records.keys() != ids[label]:
                    raise ValueError(f"Incomplete {edition} {label}: {sorted(ids[label] - records.keys())}")
                if not set(stored.get(label, {})) <= records.keys():
                    raise ValueError(f"Previously linked {edition} {label} publications are missing")
                stored[label] = dict(sorted(records.items()))
            audit["sources"] = list(dict.fromkeys([*audit.get("sources", ()), *(s["url"] for s in cache.sources)]))
            if edition == "acmmm/2025" and ACMMM_AGENDA not in audit["sources"]:
                audit["sources"].insert(0, ACMMM_AGENDA)
            print(edition, {label: f"{len(records)}/{len(ids[label])}" for label, records in links.items()})
        write_json(path, audits)


if __name__ == "__main__":
    main()
