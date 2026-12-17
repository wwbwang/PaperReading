"""Build and query the shared index of published PaperReading editions."""

from contextlib import closing, contextmanager
import hashlib
import json
from pathlib import Path
import os
from concurrent.futures import ThreadPoolExecutor
import sqlite3
from tempfile import TemporaryDirectory
from threading import Lock

from scripts.paper_keywords import author_search_text, keyword_search_text
from scripts.paper_venues import VENUES
from scripts.research_topics import OPTIONS, classify, normalized_query, publication_tags
from scripts.search_subtopics import PARENTS, expand_parent, matched_direction

INDEX = "_library-search.sqlite3"
FIELDS = ("title", "abstract", "keywords", "authors", "topics")
LABELS = dict(zip(FIELDS, ("标题", "摘要", "关键词", "作者", "日程主题")))
COVERAGE = ("abstract", "externalAbstract", "keywords", "topics", "authors", "paperLink", "pdf", "doi", "arxiv")
PAGE_SIZE = 25


def read_database(path):
    return sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)


# The published index lives on a network filesystem and is replaced atomically.
# Keep one local SQLite snapshot per server, including across search pages.
_search_lock = Lock()
_search_version = None
_search_db = None


def index_version(path):
    stat = path.stat()
    return path, stat.st_dev, stat.st_ino, stat.st_mtime_ns, stat.st_ctime_ns, stat.st_size


def local_snapshot(path, version):
    # Only cache the live network deployment. Test and staging databases are already local.
    if path != Path(__file__).resolve().parents[1] / "web/dist" / INDEX:
        return path
    namespace = hashlib.sha256(str(path).encode()).hexdigest()[:16]
    folder = Path("/tmp") / f"paperreading-{os.getuid()}-{namespace}"
    try:
        folder.mkdir(parents=True, mode=0o700, exist_ok=True)
        if folder.is_symlink() or folder.stat().st_uid != os.getuid() or folder.stat().st_mode & 0o077:
            return path
        cached = folder / (hashlib.sha256(repr(version).encode()).hexdigest() + ".sqlite3")
        if cached.is_file() and cached.stat().st_size == version[-1]:
            return cached
        with TemporaryDirectory(dir=folder) as temp:
            copy = Path(temp) / INDEX
            # Several independent reads overlap network latency on the shared mount.
            with path.open("rb") as source, copy.open("xb") as target:
                block = 4 * 1024 * 1024

                def transfer(offset):
                    size = min(block, version[-1] - offset)
                    data = os.pread(source.fileno(), size, offset)
                    if len(data) != size or os.pwrite(target.fileno(), data, offset) != size:
                        raise OSError("Incomplete search snapshot")

                with ThreadPoolExecutor(max_workers=4) as pool:
                    list(pool.map(transfer, range(0, version[-1], block)))
            if copy.stat().st_size != version[-1] or index_version(path) != version:
                return path
            copy.replace(cached)
        for old in folder.glob("*.sqlite3"):
            if old != cached and old.stat().st_mtime_ns < cached.stat().st_mtime_ns:
                old.unlink(missing_ok=True)
        return cached
    except OSError:
        return path


@contextmanager
def search_database(path):
    global _search_version, _search_db
    with _search_lock:
        version = index_version(path)
        if _search_version != version:
            snapshot = local_snapshot(path, version)
            db = sqlite3.connect(snapshot.as_uri() + "?mode=ro&immutable=1", uri=True, check_same_thread=False)
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA mmap_size=1073741824")
            if _search_db is not None:
                _search_db.close()
            _search_db, _search_version = db, version
        yield _search_db


def fingerprint(dist, entries):
    sources = [Path(__file__), Path(__file__).with_name("research_topics.py"), Path(__file__).with_name("search_subtopics.py"),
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
                CREATE INDEX paper_keys ON papers(venue, year, paper);
                CREATE INDEX video_topics ON papers(video) WHERE video <> '';
                CREATE INDEX image_topics ON papers(image) WHERE image <> '';
                CREATE TABLE cards (id INTEGER PRIMARY KEY, payload TEXT);
                CREATE TABLE facets (tag TEXT, paper_id INTEGER, PRIMARY KEY(tag, paper_id)) WITHOUT ROWID;
                CREATE TABLE metadata (revision TEXT, coverage TEXT);
                CREATE VIRTUAL TABLE terms USING fts5(body, tokenize='trigram', detail=none, content='');
            """)
            for entry in entries:
                venue, year = entry["venue"], entry["year"]
                counts = metrics[f"{venue}/{year}"] = dict.fromkeys(COVERAGE, 0)
                if not entry["paperCount"]:
                    continue
                rows, cards, facets = [], [], []
                first = db.execute("SELECT coalesce(max(id), 0) + 1 FROM papers").fetchone()[0]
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
                        title = " ".join([paper["title"], *detail.get("title_aliases", [])])
                        names = dict.fromkeys(normalize(name) for name in authors
                                              for normalize in (keyword_search_text, author_search_text))
                        fields = (keyword_search_text(title), keyword_search_text(abstract),
                                  keyword_search_text(keyword), "\n".join(names),
                                  keyword_search_text(" ".join(topics)))
                        directions = [matched_direction(parent, fields) or "" for parent in PARENTS]
                        labels = row.get("labels") or []
                        tags = classify((fields[0], fields[1], fields[2], fields[4]), directions, labels)
                        primary = (fields[0], fields[2])
                        direct = classify(primary, [matched_direction(parent, primary) for parent in PARENTS], [])
                        tags.update(direct)
                        tags.update("primary:" + tag for tag in direct)
                        tags.update(publication_tags(paper.get("status"), labels))
                        facets.extend((tag, first + len(rows)) for tag in tags)
                        cards.append((first + len(rows), json.dumps({
                            "abstract": abstract, "preprint": bool(abstract and not detail.get("abstract")),
                            "authors": authors, "keywords": [k.strip() for k in keyword.split(";") if k.strip()],
                            "status": paper.get("status", ""), "labels": labels,
                            "inferred": [label for group in OPTIONS.values() for key, label in group.items() if key in tags],
                        }, ensure_ascii=False)))
                        rows.append((venue, year, paper["id"], paper["title"], *fields, *directions))
                if len(rows) != entry["paperCount"]:
                    raise ValueError(f"Reader and catalog disagree for {venue}/{year}")
                db.executemany("INSERT INTO cards VALUES (?, ?)", cards)
                db.executemany("INSERT INTO facets VALUES (?, ?)", facets)
                db.executemany("INSERT INTO papers VALUES (NULL, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", rows)
            db.execute("""INSERT INTO terms(rowid, body)
                          SELECT id, title || char(10) || abstract || char(10) || keywords ||
                              char(10) || authors || char(10) || topics FROM papers""")
            db.execute("INSERT INTO terms(terms) VALUES ('optimize')")
            db.execute("INSERT INTO metadata VALUES (?, ?)", (revision, json.dumps(metrics)))
        path.replace(dest)
    return metrics


def matching_author(authors, words):
    # A partial single token can occur anywhere. For names, require each part
    # to start a token of the same person, in either order.
    return next((name for name in authors.splitlines()
                 if all((word in name if len(words) == 1 else " " + word in " " + name)
                        for word in words)), None)


def candidates(words, columns=FIELDS):
    clauses, params = [], []
    for word in words:
        clauses.append("(" + " OR ".join(f"instr({column}, ?) > 0" for column in columns) + ")")
        params.extend([word] * len(columns))
    return " AND ".join(clauses) or "1", params


def search_library(path, query, *, venue="", year="", page=1, expand=False, daily_keys=None, author_only=False,
                   area="", method="", presentation="", hidden=None, decision="", award="", evidence="", sort=""):
    if not author_only:
        query = normalized_query(query)
    terms = list(dict.fromkeys((author_search_text(query) if author_only else query).split()))
    browsing = bool(area or method or presentation or decision or award)
    if daily_keys is not None and ((not terms and not browsing) or not daily_keys):
        return {"keys": []}
    if not terms and not browsing:
        return {"total": 0, "papers": [], "pageSize": PAGE_SIZE}
    scope, scope_params = "", []
    for column, value in (("venue", venue), ("year", year)):
        if value:
            scope += f" AND {column} = ?"
            scope_params.append(value)
    primary = "primary:" if evidence == "primary" else ""
    for tag in (primary + area if area else "", primary + method if method else "", decision, award):
        if tag:
            scope += " AND id IN (SELECT paper_id FROM facets WHERE tag=?)"
            scope_params.append(tag)
    if presentation:
        scope += " AND id IN (SELECT paper_id FROM facets WHERE tag IN (SELECT value FROM json_each(?)))"
        scope_params.append(json.dumps(presentation.split(",")))
    if hidden:
        scope += """ AND id NOT IN (SELECT paper.id FROM json_each(?) AS item
            JOIN papers AS paper ON paper.venue=item.value ->> 0
            AND paper.year=CAST(item.value ->> 1 AS INTEGER) AND paper.paper=item.value ->> 2)"""
        scope_params.append(json.dumps([key.split("/", 2) for key in hidden]))
    if daily_keys is not None:
        scope += """ AND id IN (
            SELECT paper.id FROM json_each(?) AS item
            JOIN papers AS paper ON paper.venue = item.value ->> 0
                AND paper.year = CAST(item.value ->> 1 AS INTEGER) AND paper.paper = item.value ->> 2
        )"""
        scope_params.append(json.dumps([key.split("/", 2) for key in daily_keys]))
    columns = ("authors",) if author_only else FIELDS
    literal, args = candidates(terms, columns)
    if len(terms) > 1:
        literal += " AND same_author(authors, title, abstract, keywords, topics)"
    pieces = [f"SELECT id FROM papers WHERE {literal}{scope}"]
    args.extend(scope_params)
    # detail=none supports one trigram per term. The full substring is verified in papers.
    trigrams = {term[i:i + 3] for term in terms for i in range(len(term) - 2)}
    if trigrams and daily_keys is None:
        pieces[0] += " AND id IN (SELECT rowid FROM terms WHERE terms MATCH ?)"
        args.append(" AND ".join(f'"{part}"' for part in sorted(trigrams)))
    parent, extra = expand_parent(query) if expand and not author_only else (None, [])
    medium = parent["medium"] if parent else None
    if medium:
        predicate, parameters = candidates(extra)
        if len(extra) > 1:
            predicate += " AND extra_author(authors, title, abstract, keywords, topics)"
        pieces.append(f"SELECT id FROM papers WHERE {medium} <> '' AND {predicate}{scope}")
        args.extend([*parameters, *scope_params])

    def author_filter(words):
        def same_author(authors, *text_fields):
            required = words if author_only else [word for word in words if not any(word in text for text in text_fields)]
            return not required or matching_author(authors, required) is not None
        return same_author

    with search_database(path) as db:
        db.create_function("same_author", 5, author_filter(terms), deterministic=True)
        if len(extra) > 1:
            db.create_function("extra_author", 5, author_filter(extra), deterministic=True)
        union = " UNION ".join(pieces)
        if daily_keys is not None:
            rows = db.execute(f"SELECT venue, year, paper FROM papers WHERE id IN ({union})", args)
            return {"keys": [f"{venue}/{year}/{paper}" for venue, year, paper in rows]}
        order, title_params = candidates(terms, ("title",))
        priority = "CASE venue " + " ".join(f"WHEN '{v}' THEN {i}" for i, v in enumerate(VENUES)) + " ELSE 999 END"
        ranking = {"year": ["year DESC", "title_hit DESC"], "venue": ["priority", "year DESC", "title_hit DESC"]}
        columns_order = ranking.get(sort, ["title_hit DESC", "year DESC"]) + ["display_title", "id"]
        outer_order = ", ".join("selected." + col for col in columns_order)
        rows = db.execute(f"""
            WITH matched AS MATERIALIZED (
                SELECT id, ({order}) AS title_hit, year, display_title, {priority} AS priority FROM papers
                WHERE id IN ({union})
            ), selected AS (
                SELECT * FROM matched
                ORDER BY {", ".join(columns_order)} LIMIT ? OFFSET ?
            )
            SELECT total, papers.*, cards.payload FROM (SELECT count(*) AS total FROM matched)
            LEFT JOIN selected ON TRUE LEFT JOIN papers ON papers.id = selected.id LEFT JOIN cards ON cards.id = selected.id
            ORDER BY {outer_order}
        """, [*title_params, *args, PAGE_SIZE, (page - 1) * PAGE_SIZE]).fetchall()
    total = rows[0]["total"]
    papers = []
    for row in rows:
        if row["id"] is None:
            continue
        matches = {LABELS[column]: [word for word in terms if word in row[column]]
                   for column in columns if column != "authors"}
        author_terms = [word for word in terms if word in row["authors"]]
        if author_terms:
            name = matching_author(row["authors"], author_terms)
            if name:
                matches["作者"] = [name]
            else:
                required = [word for word in author_terms if not any(word in values for values in matches.values())]
                if required and (name := matching_author(row["authors"], required)):
                    matches["作者"] = [name]
        direct = all(any(word in row[column] for column in FIELDS) for word in terms)
        direction = row[medium] if medium and not direct else ""
        if direction:
            for column in FIELDS:
                if match := matched_direction(parent, [row[column]], include_phrase=True):
                    matches[LABELS[column]] = list(dict.fromkeys([match[1], *matches[LABELS[column]]]))
                    break
        papers.append({**json.loads(row["payload"]), "id": row["paper"], "venue": row["venue"], "year": row["year"], "title": row["display_title"],
                       "matches": {label: words for label, words in matches.items() if words}, "direction": direction})
    return {"total": total, "papers": papers, "pageSize": PAGE_SIZE}


def paper_titles(path, keys):
    with search_database(path) as db:
        rows = db.execute("""SELECT item.value AS key, p.display_title AS title
            FROM json_each(?) AS item JOIN papers AS p ON p.venue=item.value ->> 0
            AND p.year=CAST(item.value ->> 1 AS INTEGER) AND p.paper=item.value ->> 2""",
            (json.dumps([key.split("/", 2) for key in keys]),))
        return {"/".join(json.loads(row["key"])): row["title"] for row in rows}
