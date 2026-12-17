#!/usr/bin/env python3
"""Create or rebuild the local ICLR dashboard from the reviewed paper snapshot."""

import argparse
import gzip
import hashlib
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from contextlib import ExitStack, closing
from fractions import Fraction
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.storage import file_lock
from scripts.abstract_preprints import roster_signature
from scripts.paper_keywords import keyword_search_text, public_author_names
from scripts.paper_links import matched_related_source, verified_links
from scripts.publication_details import verified_program_topics
from scripts.sync_library import apply_program_titles
WEB = ROOT / "web"


def installed_builder():
    cache = Path(os.environ.get("CODEX_HOME", Path.home() / ".codex")) / "plugins/cache/openai-curated-remote/data-analytics"
    scripts = []
    for path in cache.glob("*/output_formats/html/scripts/data-app.mjs"):
        version = re.fullmatch(r"(\d+(?:\.\d+)*)(?:-([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?", path.parents[3].name)
        if version:
            release, suffix = version.groups()
            parts = tuple((0, int(part)) if part.isdigit() else (1, part) for part in suffix.split(".")) if suffix else ()
            scripts.append((tuple(map(int, release.split("."))), suffix is None, parts, path))
    if not scripts:
        raise FileNotFoundError("未找到 Data 插件构建器，请安装插件或指定 --plugin-root。")
    return max(scripts)[-1]

ARTIFACT_IDS = {2026: "dashboard:paperreading-iclr-2026",
                2027: 'dashboard:f4d4d306-d1e0-4b7f-a31d-63c7e8c00469'}
REVIEW_FIELDS = ["rating", "confidence", "soundness", "presentation", "contribution", "informativeness"]
# Change this when immutable detail payloads change, even if the source snapshot does not.
WEB_SCHEMA = "abstract-search-v4"


def snapshot(year=2027, assets=None):
    directory = ROOT / f"iclr{year}"
    manifest = json.loads((directory / "manifest.json").read_text())
    if manifest["conference"] != f"ICLR {year}":
        raise ValueError("Requested year does not match the dataset manifest")
    if hashlib.sha256((directory / "papers.jsonl").read_bytes()).hexdigest() != manifest["output_sha256"]["papers.jsonl"]:
        raise ValueError("Normalized paper snapshot checksum mismatch")
    scale = manifest.get("rating_scale", {"min": 0, "max": 10, "values": [0, 2, 4, 6, 8, 10]})
    revision_inputs = {"papers": manifest["output_sha256"]["papers.jsonl"],
                       "source": manifest["provenance"].get("sha256"), "schema": WEB_SCHEMA}
    if year == 2026:
        revision_inputs["score_buckets"] = "exact"
    source_kind = manifest["provenance"]["source"]
    mirror = source_kind == "papercopilot"
    if source_kind == "openreview":
        revision_inputs["review_note_ids"] = True
    allow_authors = year != 2027 or source_kind == "openreview"
    if not allow_authors:
        revision_inputs["authors"] = "official-only"
    program_titles = ROOT / f"library/iclr/{year}/program-titles.jsonl"
    if program_titles.is_file():
        revision_inputs["program_titles"] = hashlib.sha256(program_titles.read_bytes()).hexdigest()
    topic_file = program_titles.with_name("program-topics.jsonl")
    if topic_file.is_file():
        revision_inputs["program_topics"] = hashlib.sha256(topic_file.read_bytes()).hexdigest()
    paper_links = verified_links("iclr", year, ROOT / "library/paper-links")
    for field, revision_field in (("related_source", "related_sources"), ("presentation_media", "presentation_media")):
        links = {paper_id: record[field] for paper_id, record in paper_links.items() if record.get(field)}
        if links:
            revision_inputs[revision_field] = links
    poster_pages = {paper_id: record["unassigned_poster_url"] for paper_id, record in paper_links.items()
                    if record.get("unassigned_poster_url")}
    if poster_pages:
        revision_inputs["poster_pages"] = poster_pages
    arxiv_links = {paper_id: {k: r[k] for k in (
                       "arxiv_url", "arxiv_title", "arxiv_author_roster_hash", "arxiv_mirror_roster_hash") if k in r}
                   for paper_id, r in paper_links.items()
                   if all(r.get(k) for k in ("arxiv_url", "arxiv_title", "arxiv_author_roster_hash"))
                   and re.fullmatch(r"https://arxiv\.org/abs/\d{4}\.\d{4,5}v[1-9]\d*", r["arxiv_url"])}
    if arxiv_links:
        revision_inputs["arxiv_links"] = arxiv_links
    revision = hashlib.sha256(json.dumps(revision_inputs, sort_keys=True).encode()).hexdigest()
    keywords, authors = {}, {}
    if mirror:
        raw = (directory / "raw/papercopilot.json").read_bytes()
        if hashlib.sha256(raw).hexdigest() != manifest["provenance"]["sha256"]:
            raise ValueError("Keyword source does not match the pinned mirror")
        for row in json.loads(raw):
            paper_id = row.get("openreview_forum") or row["id"]
            keywords[paper_id] = row.get("keywords") or ""
            if allow_authors:
                authors[paper_id] = public_author_names(row.get("author"))
        del raw
    rows, available_fields, chunks = [], set(), {}
    author_paper_count = keyword_paper_count = 0
    with ExitStack() as resources:
        database = None
        if assets is not None:
            assets.mkdir(parents=True, exist_ok=True)
            database_path = assets / "_search.sqlite3"
            database_path.unlink(missing_ok=True)
            database = resources.enter_context(closing(sqlite3.connect(database_path)))
            database.execute("CREATE TABLE papers (id TEXT PRIMARY KEY, search TEXT NOT NULL, keywords TEXT NOT NULL, keyword_search TEXT NOT NULL, title_search TEXT NOT NULL, abstract_search TEXT NOT NULL)")
            database.execute("CREATE TABLE abstracts (id TEXT PRIMARY KEY, text TEXT NOT NULL) WITHOUT ROWID")
            database.execute("CREATE TABLE authors (paper_id TEXT NOT NULL, name TEXT NOT NULL, search TEXT NOT NULL)")
            database.execute("CREATE INDEX authors_paper_id ON authors (paper_id)")
            database.execute("CREATE TABLE metadata (revision TEXT NOT NULL)")
            database.execute("INSERT INTO metadata VALUES (?)", (revision,))
        paper_file = resources.enter_context((directory / "papers.jsonl").open(encoding="utf-8"))
        papers = map(json.loads, paper_file)
        if "program_titles" in revision_inputs or topic_file.is_file():
            papers = list(papers)
        if "program_titles" in revision_inputs:
            apply_program_titles(program_titles.parent, papers)
        topics = verified_program_topics("iclr", year, papers, directory=ROOT / "library") if topic_file.is_file() else {}
        for paper in papers:
            if paper.get("conference", manifest["conference"]) != manifest["conference"]:
                raise ValueError("Paper belongs to a different conference")
            scores = [v for v in paper["ratings"] if v is not None]
            if any(score not in scale["values"] for score in scores):
                raise ValueError(f"Invalid rating for {manifest['conference']}: {paper['id']}")
            row = {key: paper[key] for key in [
                "id", "title", "status", "rating_mean",
            ]}
            paper_keywords = paper.get("keywords", keywords.get(paper["id"], ""))
            paper_authors = public_author_names(paper.get("authors", authors.get(paper["id"], []))) if allow_authors else []
            author_paper_count += bool(paper_authors)
            keyword_paper_count += bool(paper_keywords.strip())
            row["rating_count"] = len(scores)
            mean = Fraction(sum(scores), len(scores)) if scores else None
            row["bin"] = f"{mean.numerator}/{mean.denominator}" if mean is not None else None
            row["ratings_json"] = json.dumps(paper["ratings"], separators=(",", ":"))
            available_fields.update(key for r in paper["reviews"] for key in REVIEW_FIELDS if r.get(key) is not None)
            chunk = hashlib.sha256(paper["id"].encode()).hexdigest()[:2]
            row["detail_chunk"] = chunk
            detail = {key: paper[key] for key in ["id", "abstract", "paper_url", "pdf_url"]}
            detail["authors"] = paper_authors
            if arxiv := arxiv_links.get(paper["id"]):
                titles = (paper["title"], *paper.get("title_aliases", ()))
                if (roster_signature(paper_authors) in {
                        arxiv["arxiv_author_roster_hash"], arxiv.get("arxiv_mirror_roster_hash")}
                        and keyword_search_text(arxiv["arxiv_title"]) in map(keyword_search_text, titles)):
                    detail["arxiv_url"] = arxiv["arxiv_url"]
            if paper["id"] in topics:
                detail.update(topics[paper["id"]])
                row["official_topics"] = detail["program_topics"]
            if paper.get("title_aliases"):
                detail["title_aliases"] = paper["title_aliases"]
            if poster_page := poster_pages.get(paper["id"]):
                detail["conference_page_url"] = poster_page
            if related := matched_related_source(paper, paper_links.get(paper["id"], {})):
                detail["related_source"] = related
            if media := matched_related_source(paper, paper_links.get(paper["id"], {}), field="presentation_media"):
                detail["presentation_media"] = media
            detail["reviews_json"] = json.dumps([
                {**{k: r.get(k) for k in ["reviewer", *REVIEW_FIELDS]},
                 **({"note_id": r["review_id"]} if source_kind == "openreview" and r.get("review_id") else {})}
                for r in paper["reviews"]
            ], separators=(",", ":"))
            if assets is not None:
                chunks.setdefault(chunk, {})[paper["id"]] = detail
                titles = "\n".join([paper["title"], *paper.get("title_aliases", ())])
                database.execute("INSERT INTO papers VALUES (?, ?, ?, ?, ?, ?)",
                                 (paper["id"], (titles + "\n" + (paper["abstract"] or "")).lower(), paper_keywords, keyword_search_text(paper_keywords), keyword_search_text(titles), keyword_search_text(paper["abstract"])))
                database.execute("INSERT INTO abstracts VALUES (?, ?)", (paper["id"], paper["abstract"] or ""))
                database.executemany("INSERT INTO authors VALUES (?, ?, ?)",
                                     [(paper["id"], name, keyword_search_text(name)) for name in paper_authors])
            rows.append(row)
        if database is not None:
            database.commit()
    if assets is not None:
        for chunk, papers in chunks.items():
            write_json(assets / f"{chunk}.json", papers)
    source_label = "Paper Copilot 公开镜像" if mirror else "OpenReview 官方公开数据"
    source_url = ("https://github.com/papercopilot/paperlists/commit/" + manifest["provenance"]["commit"]
                  if mirror else f"https://openreview.net/group?id=ICLR.cc/{year}/Conference")
    source = {
        "label": f"ICLR {year} 主会公开投稿 · {source_label}",
        "files": [f"iclr{year}/papers.jsonl", f"iclr{year}/manifest.json", *([f"iclr{year}/raw/papercopilot.json"] if mirror else [])],
        "executedAt": manifest["provenance"]["retrieved_at"],
        "links": [{"label": "原始来源", "url": source_url}],
        "caveats": manifest["limitations"],
        "metricDefinitions": [
            {"label": "平均分", "definition": "每篇论文所有非空审稿总评分的算术平均，使用该届原始尺度，不进行十分制换算。"},
            {"label": "精确均分", "definition": "每个实际出现的均分对应一根柱。数值相同的均分合并，标签保留两位小数，筛选使用未舍入的均分。"},
            {"label": "论文数", "definition": "按 OpenReview forum ID 去重的主会投稿数量，包含撤稿和直接拒稿。"},
        ],
        "evidenceFlow": [
            {"title": "原始来源", "detail": source_label + "；" + source_url},
            {"title": "本地核对", "detail": "核对原始镜像、论文导出和逐条评分。官方总投稿数按组委会统计另行核实。"
             if mirror else "核对公开接口的分页数量和论文 ID，再校验本地论文与评分导出。官方总投稿数按组委会统计另行核实。"},
            {"title": "网站变换", "detail": "scripts/build_iclr_web.py 按指定年份加载主会记录，使用原始总评分计算精确均分。模糊查询默认覆盖标题、关键词和摘要，多词须全部命中；使用 Unicode 归一化并忽略大小写和分隔符。作者仅使用会议公开名单，忽略 Anonymous 等占位值；不从预印本或标题推断作者。作者查询的所有词需命中同一作者；浏览器交集筛选后重新计数。"},
        ],
    }
    if "program_titles" in revision_inputs:
        source["files"].append(str(program_titles.relative_to(ROOT)))
        source["links"].append({"label": "正式论文集", "url": f"https://proceedings.iclr.cc/paper_files/paper/{year}"})
    return {
        "title": "PaperReading", "surface": "dashboard", "status": "reviewed",
        "buildStatus": "complete", "generatedAt": manifest["generated_at"], "filters": [],
        "iclr": {"year": year, "conference": manifest["conference"], "ratingScale": scale, "exactScores": True,
                 "authorPaperCount": author_paper_count, "keywordPaperCount": keyword_paper_count,
                 "reviewFields": [field for field in REVIEW_FIELDS if field in available_fields],
                 "retrievedAt": manifest["provenance"]["retrieved_at"], "source": source_label,
                 "officialCoverageVerified": manifest["provenance"]["official_coverage_verified"],
                 "revision": revision, "detailBase": f"/data/iclr/{year}/{revision}/"},
        "queries": {"papers": {"rows": rows, "source": source,
                                "payloadColumns": ["ratings_json"],
                                "methods": [{"language": "python", "code": f"python scripts/build_iclr_web.py --year {year}"}]}},
    }


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, separators=(",", ":")) + "\n")


BROTLI_COMPRESS = """
const fs = require('node:fs');
const { brotliCompressSync, constants } = require('node:zlib');
const input = fs.readFileSync(0);
fs.writeFileSync(1, brotliCompressSync(input, { params: {
  [constants.BROTLI_PARAM_QUALITY]: Number(process.argv[1]),
  [constants.BROTLI_PARAM_SIZE_HINT]: input.length,
} }));
"""
LARGE_SNAPSHOT_BYTES = 4 * 1024 * 1024


def compress(directory, *, brotli=False):
    for path in directory.rglob("*") if directory.is_dir() else [directory]:
        if path.suffix not in (".json", ".html", ".js", ".mjs", ".css"):
            continue
        with path.open("rb") as source:
            source_stat = os.fstat(source.fileno())
            encodings = [".gz"]
            is_snapshot = path.name.startswith("snapshot.")
            large_page = source_stat.st_size >= 65536 and (path.suffix == ".html" or is_snapshot)
            if brotli or large_page:
                encodings.append(".br")
            for suffix in encodings:
                compressed = path.with_name(path.name + suffix)
                if compressed.exists() and compressed.stat().st_mtime_ns >= source_stat.st_mtime_ns:
                    continue
                source.seek(0)
                with tempfile.NamedTemporaryFile(dir=path.parent, suffix=suffix + ".tmp", delete=False) as stream:
                    temporary = Path(stream.name)
                    try:
                        if suffix == ".br":
                            quality = "10" if is_snapshot and source_stat.st_size >= LARGE_SNAPSHOT_BYTES else "8"
                            subprocess.run(["node", "-e", BROTLI_COMPRESS, quality], stdin=source, stdout=stream, check=True)
                        else:
                            stream.write(gzip.compress(source.read(), compresslevel=6, mtime=0))
                        stream.close()
                        # Use the input's timestamp so late compression cannot make old bytes look newer.
                        os.utime(temporary, ns=(source_stat.st_atime_ns, source_stat.st_mtime_ns))
                        temporary.replace(compressed)
                    finally:
                        temporary.unlink(missing_ok=True)


def build_portal():
    from scripts.build_library import portal
    portal()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--year", type=int, choices=[2026, 2027], help="Rebuild one year; default: both years")
    parser.add_argument("--prepare-only", action="store_true")
    parser.add_argument("--plugin-root", type=Path)
    args = parser.parse_args()
    node = shutil.which("node")
    if not node:
        parser.error("Node.js is required to build the dashboard")
    if not WEB.exists():
        parser.error("The existing Data app workspace is required")
    with file_lock(ROOT / ".runtime/catalog.lock"):
        build(args)


def build(args):
    from scripts.build_library import build_one
    for year in [args.year] if args.year else [2026, 2027]:
        if args.prepare_only:
            data = snapshot(year)
            data["id"] = ARTIFACT_IDS[year]
            data["exportPreferences"] = json.loads((WEB / "src/data.json").read_text()).get("exportPreferences", {"selected": None, "destinations": []})
            write_json(WEB / "src/data.json", data)
        else:
            build_one("iclr", year, builder=args.plugin_root / "output_formats/html/scripts/data-app.mjs" if args.plugin_root else None)
    if not args.prepare_only:
        build_portal()
        print("PaperReading ready: http://localhost:8000/", flush=True)


if __name__ == "__main__":
    main()
