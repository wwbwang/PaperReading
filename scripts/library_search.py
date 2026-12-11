"""Build and query the shared index of published PaperReading editions."""

from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory

from scripts.paper_keywords import keyword_search_text
from scripts.search_subtopics import PARENTS, expand_parent, matched_direction

INDEX = "_library-search.sqlite3"
FIELDS = ("title", "abstract", "keywords", "authors", "topics")
LABELS = dict(zip(FIELDS, ("标题", "摘要", "关键词", "作者", "日程主题")))
COVERAGE = ("abstract", "externalAbstract", "keywords", "topics", "authors", "paperLink", "pdf", "doi", "arxiv")
PAGE_SIZE = 25


def read_database(path):
    return sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)


def fingerprint(dist, entries):
    sources = [Path(__file__), Path(__file__).with_name("search_subtopics.py"),
               Path(__file__).with_name("paper_keywords.py"),
               Path(__file__).parents[1] / "web/src/content/dashboard/restoration-topics.json"]
    build_state = [(e["venue"], e["year"], (dist / e["url"].strip("/") / "_reader.sqlite3").stat().st_mtime_ns)
                   for e in entries if e["paperCount"]]
    return hashlib.sha256(b"\0".join([p.read_bytes() for p in sources] + [json.dumps(build_state).encode()])).hexdigest()


def build_index(dist, entries):
    dest = dist / INDEX
    revision = fingerprint(dist, entries)
    if dest.exists():
        with closing(read_database(dest)) as current:
            saved = current.execute("SELECT revision, coverage FROM metadata").fetchone()
        if saved and saved[0] == revision:
            return json.loads(saved[1])
    metrics = {}
    with TemporaryDirectory(dir=dist, prefix="_library-index-") as stage:
        path = Path(stage) / INDEX
        with closing(sqlite3.connect(path)) as db, db:
            db.executescript("""
                CREATE TABLE papers (
                    id INTEGER PRIMARY KEY, venue TEXT, year INTEGER, paper TEXT, display_title TEXT,
                    title TEXT, abstract TEXT, keywords TEXT, authors TEXT, topics TEXT, video TEXT, image TEXT
                );
                CREATE INDEX editions ON papers(venue, year);
                CREATE INDEX years ON papers(year);
                CREATE INDEX video_topics ON papers(video) WHERE video <> '';
                CREATE INDEX image_topics ON papers(image) WHERE image <> '';
                CREATE TABLE metadata (revision TEXT, coverage TEXT);
                CREATE VIRTUAL TABLE terms USING fts5(body, tokenize='trigram', detail=none, content='');
            """)
            for entry in entries:
                venue, year = entry["venue"], entry["year"]
                counts = metrics[f"{venue}/{year}"] = dict.fromkeys(COVERAGE, 0)
                if not entry["paperCount"]:
                    continue
                rows = []
                with closing(read_database(dist / venue / str(year) / "_reader.sqlite3")) as source:
                    for (payload,) in source.execute("SELECT payload FROM papers"):
                        row = json.loads(payload)
                        paper, detail = row["paper"], row["detail"]
                        authors, topics = detail.get("authors") or [], detail.get("program_topics") or []
                        abstract = detail.get("abstract") or detail.get("preprint_abstract") or ""
                        keyword = row.get("keywords") or ""
                        link = detail.get("paper_url") or ""
                        values = (abstract, detail.get("external_abstract"), keyword, topics, authors, link,
                                  detail.get("pdf_url") or detail.get("publisher_details", {}).get("open_fulltext_url"),
                                  detail.get("doi_url") or detail.get("crossref_details", {}).get("source_url")
                                  or (link.startswith("https://doi.org/") and link),
                                  detail.get("arxiv_url") or (link.startswith("https://arxiv.org/abs/") and link))
                        for key, value in zip(COVERAGE, values):
                            counts[key] += bool(value)
                        fields = tuple(map(keyword_search_text, (" ".join([paper["title"], *detail.get("title_aliases", [])]),
                                                                 abstract, keyword, " ".join(authors), " ".join(topics))))
                        directions = [matched_direction(parent, fields) or "" for parent in PARENTS]
                        rows.append((venue, year, paper["id"], paper["title"], *fields, *directions))
                if len(rows) != entry["paperCount"]:
                    raise ValueError(f"Reader and catalog disagree for {venue}/{year}")
                db.executemany("INSERT INTO papers VALUES (NULL, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", rows)
            db.execute("""INSERT INTO terms(rowid, body)
                          SELECT id, title || char(10) || abstract || char(10) || keywords ||
                              char(10) || authors || char(10) || topics FROM papers""")
            db.execute("INSERT INTO terms(terms) VALUES ('optimize')")
            db.execute("INSERT INTO metadata VALUES (?, ?)", (revision, json.dumps(metrics)))
        path.replace(dest)
    return metrics


def candidates(words, columns=FIELDS):
    clauses, params = [], []
    for word in words:
        clauses.append("(" + " OR ".join(f"instr({column}, ?) > 0" for column in columns) + ")")
        params.extend([word] * len(columns))
    return " AND ".join(clauses) or "1", params


def search_library(path, query, *, venue="", year="", page=1, expand=False, daily_keys=None):
    terms = list(dict.fromkeys(keyword_search_text(query).split()))
    if daily_keys is not None and (not terms or not daily_keys):
        return {"keys": []}
    if not terms:
        return {"total": 0, "papers": [], "pageSize": PAGE_SIZE}
    scope, scope_params = "", []
    for column, value in (("venue", venue), ("year", year)):
        if value:
            scope += f" AND {column} = ?"
            scope_params.append(value)
    if daily_keys is not None:
        scope += """ AND id IN (
            SELECT paper.id FROM json_each(?) AS item
            JOIN papers AS paper ON paper.venue = item.value ->> 0
                AND paper.year = CAST(item.value ->> 1 AS INTEGER) AND paper.paper = item.value ->> 2
        )"""
        scope_params.append(json.dumps([key.split("/", 2) for key in daily_keys]))
    literal, args = candidates(terms)
    pieces = [f"SELECT id FROM papers WHERE {literal}{scope}"]
    args.extend(scope_params)
    # detail=none supports one trigram per term. The full substring is verified in papers.
    trigrams = {term[i:i + 3] for term in terms for i in range(len(term) - 2)}
    if trigrams and daily_keys is None:
        pieces[0] += " AND id IN (SELECT rowid FROM terms WHERE terms MATCH ?)"
        args.append(" AND ".join(f'"{part}"' for part in sorted(trigrams)))
    parent, extra = expand_parent(query) if expand else (None, [])
    medium = parent["medium"] if parent else None
    if medium:
        predicate, parameters = candidates(extra)
        pieces.append(f"SELECT id FROM papers WHERE {medium} <> '' AND {predicate}{scope}")
        args.extend([*parameters, *scope_params])
    with closing(read_database(path)) as db:
        union = " UNION ".join(pieces)
        if daily_keys is not None:
            rows = db.execute(f"SELECT venue, year, paper FROM papers WHERE id IN ({union})", args)
            return {"keys": [f"{venue}/{year}/{paper}" for venue, year, paper in rows]}
        db.row_factory = sqlite3.Row
        order, title_params = candidates(terms, ("title",))
        rows = db.execute(f"""
            WITH matched AS MATERIALIZED (
                SELECT id, ({order}) AS title_hit, year, display_title FROM papers
                WHERE id IN ({union})
            ), selected AS (
                SELECT id, title_hit, year, display_title FROM matched
                ORDER BY title_hit DESC, year DESC, display_title, id LIMIT ? OFFSET ?
            )
            SELECT total, papers.* FROM (SELECT count(*) AS total FROM matched)
            LEFT JOIN selected ON TRUE LEFT JOIN papers ON papers.id = selected.id
            ORDER BY selected.title_hit DESC, selected.year DESC, selected.display_title, selected.id
        """, [*title_params, *args, PAGE_SIZE, (page - 1) * PAGE_SIZE]).fetchall()
    total = rows[0]["total"]
    papers = []
    for row in rows:
        if row["id"] is None:
            continue
        matches = {LABELS[column]: [word for word in terms if word in row[column]] for column in FIELDS}
        direct = all(any(word in row[column] for column in FIELDS) for word in terms)
        direction = row[medium] if medium and not direct else ""
        if direction:
            for column in FIELDS:
                if match := matched_direction(parent, [row[column]], include_phrase=True):
                    matches[LABELS[column]] = list(dict.fromkeys([match[1], *matches[LABELS[column]]]))
                    break
        papers.append({"id": row["paper"], "venue": row["venue"], "year": row["year"], "title": row["display_title"],
                       "matches": {label: words for label, words in matches.items() if words}, "direction": direction})
    return {"total": total, "papers": papers, "pageSize": PAGE_SIZE}
