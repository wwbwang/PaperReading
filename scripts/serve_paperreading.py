#!/usr/bin/env python3
"""Serve PaperReading's static library and snapshot-scoped abstract search."""

import argparse
import gzip
import html
import io
import json
import os
import re
import sqlite3
import sys
from threading import Event, Thread
from contextlib import closing
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from stat import S_ISREG
from urllib.parse import parse_qs, urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.daily_papers import refresh_daily_feed_periodically
from scripts.library_search import INDEX as LIBRARY_INDEX, search_database, search_library, paper_titles
from scripts.openreview_tracks import paper_review_track
from scripts.paper_links import historical_review_link, program_resource_url, publication_exclusions, valid_forum, verified_links
from scripts.review_text import REVIEW_VENUES, retrieve
from scripts.review_coverage import live_coverage
from scripts.paper_keywords import author_search_text, keyword_search_text
from scripts.paper_topics import summarize_topics, topic_index, topic_key
from scripts.snapshot_abstracts import archived_abstracts
from scripts.snapshot_indexes import index_available, open_search_index
from scripts.search_index import exclude_rows, search_paper_ids, search_rows
from scripts.research_topics import DECISIONS, OPTIONS, PRESENTATIONS, normalized_query
from scripts.search_subtopics import expand_parent, expansion_candidates, matched_direction, matches_parent
from scripts.browser_viewer import proxy_browser
from scripts.storage import file_lock
from scripts.paper_venues import VENUES, valid_dataset

DETAIL_PATH = re.compile(r"data/[a-z0-9-]+/20\d{2}/[a-f0-9]{64}/[0-9a-f]{1,2}\.json")


def dashboard_snapshot_name(path, file_version):
    """Read the snapshot reference from the current dashboard HTML."""
    with path.open("rb") as source:
        stat = os.fstat(source.fileno())
        if (stat.st_ino, stat.st_mtime_ns, stat.st_size) != file_version:
            return ""
        match = re.search(rb'<meta name="data-app-local-snapshot" content="(snapshot\.[a-f0-9]{64}\.json)">',
                          source.read(8192))
    return match[1].decode("ascii") if match else ""


class DashboardHandler(SimpleHTTPRequestHandler):
    timeout = 30
    protocol_version = "HTTP/1.1"

    def log_request(self, code="-", size="-"):
        if urlsplit(self.path).path.startswith("/browser"):
            self.log_message('"%s %s" %s %s', self.command, urlsplit(self.path).path, code, size)
        else:
            super().log_request(code, size)

    def accepted_encodings(self):
        quality = {}
        for header in self.headers.get_all("Accept-Encoding", []):
            for part in header.lower().split(","):
                match = re.fullmatch(r"(br|gzip|\*)(?:\s*;\s*q\s*=\s*(0(?:\.\d{0,3})?|1(?:\.0{0,3})?))?", part.strip())
                if match:
                    quality[match[1]] = float(match[2] or 1)
        preferences = [(coding, quality.get(coding, quality.get("*", 0))) for coding in ("br", "gzip")]
        return [coding for coding, weight in sorted(preferences, key=lambda item: -item[1]) if weight > 0]

    def accepts_gzip(self):
        return "gzip" in self.accepted_encodings()

    def do_GET(self):
        if urlsplit(self.path).path == "/browser":
            self.send_response(302)
            self.send_header("Location", "/browser/" + ("?" + urlsplit(self.path).query if urlsplit(self.path).query else ""))
            self.send_header("Content-Length", "0")
            self.end_headers()
        elif urlsplit(self.path).path.startswith("/browser/"):
            proxy_browser(self)
        elif urlsplit(self.path).path == "/api/search":
            self.search()
        elif urlsplit(self.path).path == "/api/library-search":
            self.library_search()
        elif urlsplit(self.path).path == "/api/reviews":
            self.reviews()
        elif urlsplit(self.path).path == "/api/review-coverage":
            self.review_coverage()
        elif urlsplit(self.path).path == "/api/keywords":
            self.paper_fields()
        elif urlsplit(self.path).path == "/api/paper-previews":
            self.paper_fields(include_abstracts=True)
        elif urlsplit(self.path).path == "/api/paper-detail":
            self.paper_detail()
        else:
            super().do_GET()

    def do_POST(self):
        if urlsplit(self.path).path in {"/api/library-search", "/api/paper-titles"}:
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length <= 6_000_000 or self.headers.get_content_type() != "application/json":
                    raise ValueError
                hidden = json.loads(self.rfile.read(length))
                if not isinstance(hidden, list) or any(not isinstance(key, str) or not re.fullmatch(
                        r"[a-z0-9-]+/20[0-9]{2}/[A-Za-z0-9_-]{1,100}", key) for key in hidden):
                    raise ValueError
            except (TypeError, ValueError):
                self.send_error(400, "Invalid exclusion list")
                return
            if urlsplit(self.path).path == "/api/paper-titles":
                if len(hidden) > 500:
                    return self.send_error(400, "Too many titles")
                try:
                    return self.json_response(paper_titles(Path(self.directory).resolve() / LIBRARY_INDEX, hidden))
                except (OSError, sqlite3.Error):
                    return self.send_error(503, "Library index unavailable")
            return self.library_search(hidden)

        if urlsplit(self.path).path != "/api/wordcloud" or urlsplit(self.path).query:
            self.send_error(404, "Not found")
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 2_000_000 or self.headers.get_content_type() != "application/json":
                raise ValueError("Invalid body")
            params = json.loads(self.rfile.read(length))
            if not isinstance(params, dict) or not {"year", "revision", "ids"} <= set(params) <= {"year", "revision", "ids", "conference", "offset", "limit", "exclude", "suggest"}:
                raise ValueError("Invalid fields")
            year, revision, ids = params["year"], params["revision"], params["ids"]
            exclude = params.get("exclude", False)
            venue = params.get("conference", "iclr")
            if not isinstance(venue, str) or not valid_dataset(venue, year) or not isinstance(revision, str) or not re.fullmatch(r"[a-f0-9]{64}", revision):
                raise ValueError("Invalid snapshot")
            # A null scope selects all records in this exact snapshot.
            if type(exclude) is not bool or (exclude and ids is None):
                raise ValueError("Invalid exclusion scope")
            if ids is not None and (not isinstance(ids, list) or len(ids) > 50_000 or any(
                    not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", value) for value in ids)):
                raise ValueError("Invalid paper IDs")
            suggest = params.get("suggest", "")
            if not isinstance(suggest, str) or len(suggest) > 200:
                raise ValueError("Invalid topic suggestion")
            offset, limit = params.get("offset", 0), params.get("limit", 60)
            if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 60:
                raise ValueError("Invalid topic page")
        except (ValueError, TypeError):
            self.send_error(400, "Invalid word cloud request")
            return
        path = Path(self.directory) / "data" / venue / str(year) / revision / "_search.sqlite3"
        if not index_available(path):
            self.send_error(409, "Snapshot unavailable; reload the page")
            return
        try:
            if suggest:
                index = topic_index(path)
                scope = index.papers.keys() if ids is None else set(ids)
                if not scope <= index.papers.keys():
                    raise ValueError("Unknown scope")
                if exclude:
                    scope = index.papers.keys() - scope
                needle = topic_key(suggest)
                variants = {needle, topic_key(normalized_query(suggest))} - {""}
                counts = {}
                for paper_id in scope:
                    for key in index.papers[paper_id]:
                        if any(term in key for term in variants):
                            counts[key] = counts.get(key, 0) + 1
                keys = sorted(counts, key=lambda k: (k not in variants, -counts[k], k))
                result = {"suggestions": [{"key": k, "label": index.labels[k], "count": counts[k]} for k in keys[:10]]}
            else:
                result = summarize_topics(path, ids, limit=limit, offset=offset, exclude=exclude)
        except (sqlite3.Error, OSError, json.JSONDecodeError):
            self.send_error(503, "Word cloud unavailable")
            return
        except ValueError:
            self.send_error(400, "Unknown paper in this snapshot")
            return
        self.json_response({"revision": revision, "offset": offset, **result})

    def paper_fields(self, include_abstracts=False):
        params = parse_qs(urlsplit(self.path).query)
        if not {"year", "revision", "ids"} <= set(params) <= {"year", "revision", "ids", "conference"} or any(len(v) != 1 for v in params.values()):
            self.send_error(400, "Invalid paper field request")
            return
        year, revision, ids = (params[k][0] for k in ["year", "revision", "ids"])
        venue = params.get("conference", ["iclr"])[0]
        ids = ids.split(",")
        if not valid_dataset(venue, year) or not re.fullmatch(r"[a-f0-9]{64}", revision) or len(ids) > 25 or any(not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", value) for value in ids):
            self.send_error(400, "Invalid paper field request")
            return
        path = Path(self.directory) / "data" / venue / year / revision / "_search.sqlite3"
        if not index_available(path):
            self.send_error(409, "Snapshot unavailable; reload the page")
            return
        try:
            with closing(open_search_index(path)) as database:
                placeholders = ",".join("?" for _ in ids)
                keywords = dict(database.execute(f"SELECT id, keywords FROM papers WHERE id IN ({placeholders})", ids))
                result = {"revision": revision, "keywords": keywords}
                if include_abstracts:
                    texts = {}
                    if database.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='abstracts'").fetchone():
                        texts = dict(database.execute(f"SELECT id, text FROM abstracts WHERE id IN ({placeholders})", ids))
                    missing = keywords.keys() - texts.keys()
                    if missing:
                        texts.update(archived_abstracts(path.parent, missing))
                        if not missing.issubset(texts):
                            self.send_error(409, "Snapshot details unavailable; reload the page")
                            return
                    result["abstracts"] = texts
        except (sqlite3.Error, OSError, ValueError):
            self.send_error(503, "Paper fields unavailable")
            return
        cache_control = "private, max-age=3600" if include_abstracts and keywords.keys() == set(ids) else "no-store"
        self.json_response(result, cache_control=cache_control)

    def review_coverage(self):
        params = parse_qs(urlsplit(self.path).query, keep_blank_values=True)
        if set(params) != {"conference", "year", "revision"} or any(len(v) != 1 for v in params.values()):
            self.send_error(400, "Invalid coverage request")
            return
        venue, year, revision = (params[key][0] for key in ("conference", "year", "revision"))
        if venue not in REVIEW_VENUES or not valid_dataset(venue, year) or not re.fullmatch(r"[a-f0-9]{64}", revision):
            self.send_error(400, "Invalid coverage request")
            return
        directory = Path(self.directory) / venue / year
        try:
            report = live_coverage(directory, venue, int(year), revision, ROOT)
        except FileNotFoundError:
            self.send_error(409, "Coverage unavailable for this snapshot")
            return
        except (OSError, sqlite3.Error, ValueError, KeyError, TypeError):
            self.send_error(503, "Coverage unavailable")
            return
        self.json_response({"revision": revision, **report})

    def paper_detail(self):
        params = parse_qs(urlsplit(self.path).query, keep_blank_values=True)
        if set(params) != {"conference", "year", "revision", "paper_id"} or any(len(v) != 1 for v in params.values()):
            self.send_error(400, "Invalid paper detail request")
            return
        venue, year, revision, paper_id = (params[key][0] for key in ("conference", "year", "revision", "paper_id"))
        if (not valid_dataset(venue, year) or not re.fullmatch(r"[a-f0-9]{64}", revision)
                or not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", paper_id)):
            self.send_error(400, "Invalid paper detail request")
            return
        path = Path(self.directory) / venue / year / "_reader.sqlite3"
        try:
            with file_lock(Path(self.directory) / "_edition-swap.lock", shared=True), \
                    closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as database:
                row = database.execute("""
                    SELECT json_extract(edition.metadata, '$.revision'), papers.payload
                    FROM edition LEFT JOIN papers ON papers.id = ?
                """, (paper_id,)).fetchone()
            if row is None or row[0] != revision:
                self.send_error(409, "Paper detail revision unavailable")
                return
            if row[1] is None:
                self.send_error(404, "Unknown paper in this snapshot")
                return
            detail = json.loads(row[1])["detail"]
        except (OSError, sqlite3.Error, ValueError, TypeError, KeyError):
            self.send_error(503, "Paper detail unavailable")
            return
        self.json_response({"revision": revision, "detail": detail}, cache_control="private, max-age=3600")

    def reviews(self):
        params = parse_qs(urlsplit(self.path).query)
        if not {"year", "revision", "paper_id"} <= set(params) <= {"year", "revision", "paper_id", "conference", "refresh"} or any(len(v) != 1 for v in params.values()) or params.get("refresh", ["0"])[0] not in ("0", "1"):
            self.send_error(400, "Invalid review request")
            return
        year, revision, paper_id = (params[k][0] for k in ["year", "revision", "paper_id"])
        venue = params.get("conference", ["iclr"])[0]
        if not valid_dataset(venue, year) or not re.fullmatch(r"[a-f0-9]{64}", revision) or not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", paper_id):
            self.send_error(400, "Invalid review request")
            return
        database_path = Path(self.directory) / "data" / venue / year / revision / "_search.sqlite3"
        if not index_available(database_path):
            self.send_error(409, "Snapshot unavailable; reload the page")
            return
        try:
            with closing(open_search_index(database_path)) as database:
                exists = database.execute("SELECT 1 FROM papers WHERE id = ?", (paper_id,)).fetchone()
            if exists and venue in REVIEW_VENUES:
                # A retained search revision can include papers removed from the current edition.
                index = Path(self.directory) / venue / year / "_reader.sqlite3"
                with file_lock(Path(self.directory) / "_edition-swap.lock", shared=True), \
                        closing(sqlite3.connect(index.as_uri() + "?mode=ro", uri=True)) as database:
                    current_paper = database.execute("""
                        SELECT json_extract(payload, '$.paper.program_type'), json_extract(payload, '$.paper.status'),
                               json_extract(payload, '$.detail.review_forum_id'), json_extract(payload, '$.detail.paper_url')
                        FROM papers WHERE id = ?
                    """, (paper_id,)).fetchone()
                exists = current_paper is not None
        except (OSError, sqlite3.Error):
            self.json_response({"status": "unavailable", "paper_id": paper_id, "reviews": [],
                                "message": "论文索引暂时不可用，请稍后重试。"}, 503)
            return
        if not exists:
            self.send_error(404, "Unknown paper in this year")
            return
        forum_id = paper_id
        if venue in REVIEW_VENUES:
            track, status, published_forum, published_url = current_paper
            if valid_forum(published_forum):
                forum_id = published_forum
            elif paper_id.isdigit() and (match := re.fullmatch(r"https://openreview\.net/forum\?id=([A-Za-z0-9_-]{10})",
                                                             published_url or "")) and valid_forum(match[1]):
                forum_id = match[1]
        if venue not in REVIEW_VENUES or (venue != "iclr" and not valid_forum(forum_id)):
            self.json_response({"status": "empty", "paper_id": paper_id, "reviews": [],
                                "message": "该本地来源尚未提供公开审稿正文，请通过论文原始页面核实。"})
            return
        options = {}
        if (venue, year) == ("neurips", "2026"):
            options["allow_neurips_archive"] = (
                paper_review_track(venue, int(year), {"program_type": track, "status": status}) == "Conference"
            )
        try:
            result, status = retrieve(int(year), forum_id, venue=venue, refresh=params.get("refresh") == ["1"],
                                      revalidate=True, **options)
            if forum_id != paper_id:
                result = {**result, "forum_id": forum_id, "paper_id": paper_id}
        except (sqlite3.Error, OSError):
            result, status = {"status": "unavailable", "reviews": [], "message": "本地评价缓存暂时不可用，请稍后重试。"}, 503
        except (ValueError, KeyError, TypeError):
            result, status = {"status": "unavailable", "reviews": [], "message": "OpenReview 返回的数据暂时无法解析。"}, 502
        self.json_response(result, status)

    def json_response(self, value, status=200, *, cache_control="no-store"):
        body = json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()
        use_gzip = self.accepts_gzip() and len(body) > 1024
        if use_gzip:
            body = gzip.compress(body, compresslevel=3)
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache_control)
        self.send_header("Vary", "Accept-Encoding")
        if use_gzip:
            self.send_header("Content-Encoding", "gzip")
        self.end_headers()
        self.wfile.write(body)

    def library_search(self, hidden=None):
        params = parse_qs(urlsplit(self.path).query, keep_blank_values=True)
        if set(params) - {"q", "venue", "year", "page", "expand", "daily", "author", "area", "method", "presentation",
                          "sort", "decision", "award", "evidence", "since", "basis"} or any(len(values) != 1 for values in params.values()):
            self.send_error(400, "Invalid search")
            return
        value = {key: items[0] for key, items in params.items()}
        query, venue, year = value.get("q", ""), value.get("venue", ""), value.get("year", "")
        page, expand = value.get("page", "1"), value.get("expand", "0")
        daily = value.get("daily")
        author = value.get("author", "0")
        area, method, presentation = (value.get(key, "") for key in ("area", "method", "presentation"))
        options = {k: value.get(k, "") for k in ("sort", "decision", "award", "evidence")}
        since = value.get("since", daily)
        if (options["sort"] not in {"", "year", "venue", "relevance"}
                or options["decision"] and options["decision"] not in DECISIONS
                or options["award"] not in {"", "award", "finalist"}
                or options["evidence"] not in {"", "primary"}
                or value.get("basis", "") not in {"", "added"}
                or since is not None and (not daily or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", since) or since > daily)
                or area and area not in OPTIONS["area"] or method and method not in OPTIONS["method"]
                or presentation and (len(presentation) > 64 or not set(presentation.split(",")) <= set(PRESENTATIONS))
                or len(query) > 240 or len(query.split()) > 16 or venue and venue not in VENUES
                or year and not valid_dataset(venue or next(iter(VENUES)), year)
                or not re.fullmatch(r"[1-9]\d{0,3}", page) or expand not in {"0", "1"} or author not in {"0", "1"}
                or daily is not None and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", daily)):
            self.send_error(400, "Invalid search")
            return
        try:
            root = Path(self.directory).resolve()
            daily_keys = None
            if daily:
                feed = json.loads((root / "daily-papers/feed.json").read_bytes())
                days = feed.get("added", []) if value.get("basis") else feed["days"]
                daily_keys = [paper["key"] for entry in days if since <= entry["date"] <= daily
                              for paper in entry["papers"]]
            result = search_library(root / LIBRARY_INDEX, query, venue=venue, year=year,
                                    page=int(page), expand=expand == "1", daily_keys=daily_keys, author_only=author == "1",
                                    area=area, method=method, presentation=presentation, hidden=hidden, **options)
        except (OSError, sqlite3.Error, json.JSONDecodeError):
            self.send_error(503, "Library index unavailable")
            return
        self.json_response(result)

    def search(self):
        params = parse_qs(urlsplit(self.path).query, keep_blank_values=True)
        required = {"conference", "year", "revision", "q"}
        valid = required <= set(params) <= required | {"keywords", "exclude", "keyword_scope", "authors", "topics", "topic_mode", "subtopics"} and all(len(v) == 1 for v in params.values())
        values = {k: v[0] for k, v in params.items()}
        scope = values.get("keyword_scope", "both")
        topic_mode = values.get("topic_mode", "all")
        if not valid or scope not in {"all", "both", "keywords", "title", "abstract"} or not valid_dataset(values["conference"], values["year"]) or not re.fullmatch(r"[a-f0-9]{64}", values["revision"]) or any(len(values.get(key, "")) > 500 for key in ["q", "keywords", "exclude", "authors"]):
            self.send_error(400, "Invalid search")
            return
        try:
            topics = json.loads(values.get("topics", "[]"))
            if values.get("subtopics", "0") not in {"0", "1"} or topic_mode not in {"all", "any"} or not isinstance(topics, list) or len(topics) > 12 or any(not isinstance(topic, str) or not topic_key(topic) or len(topic) > 200 for topic in topics):
                raise ValueError("Invalid topics")
            topics = {topic_key(topic) for topic in topics}
        except (ValueError, TypeError):
            self.send_error(400, "Invalid topics")
            return
        path = Path(self.directory) / "data" / values["conference"] / values["year"] / values["revision"] / "_search.sqlite3"
        if not index_available(path):
            self.send_error(409, "Snapshot unavailable; reload the page")
            return
        keyword_query = values.get("keywords", "").strip()
        terms = list(dict.fromkeys(normalized_query(keyword_query).split()))
        parent, extra_terms = expand_parent(normalized_query(keyword_query)) if values.get("subtopics") == "1" else (None, [])
        excluded_terms = list(dict.fromkeys(normalized_query(values.get("exclude", "")).split()))
        author_query = values.get("authors", "").strip()
        author_terms = list(dict.fromkeys(author_search_text(author_query).split()))
        query = values["q"].strip().lower()
        try:
            with closing(open_search_index(path)) as database:
                database.execute("BEGIN")
                if author_query and not database.execute("SELECT 1 FROM authors LIMIT 1").fetchone():
                    self.json_response({"status": "unavailable", "reason": "missing_public_authors",
                                        "message": "当前快照未提供正式公开作者信息，无法按作者搜索。" + ("ICLR 2027 审稿期间采用双盲，作者身份在审稿结束后公开。" if values["conference"] == "iclr" and values["year"] == "2027" else "")}, 422)
                    return
                columns = {"all": ["keyword_search", "title_search", "abstract_search"], "both": ["keyword_search", "title_search"], "keywords": ["keyword_search"], "title": ["title_search"], "abstract": ["abstract_search"]}[scope]
                if "abstract_search" in columns and (terms or excluded_terms):
                    if not database.execute("SELECT 1 FROM pragma_table_info('papers') WHERE name='abstract_search'").fetchone():
                        # Early ICLR indexes stored the title on line one and the abstract after it.
                        database.create_function("legacy_abstract", 1,
                                                 lambda text: keyword_search_text(text.partition("\n")[2]), deterministic=True)
                        columns = ["legacy_abstract(search)" if c == "abstract_search" else c for c in columns]
                match_term = "(" + " OR ".join(f"instr({column}, ?) > 0" for column in columns) + ")"
                # Fetch the scoped fields only for an explicitly expanded parent.
                fields = ", " + ", ".join(columns) if parent else ""
                required_terms = extra_terms if parent else terms
                author_only = author_terms and not (query or parent or required_terms or excluded_terms)
                condition = "instr(search, ?) > 0" if query else "search IS NOT NULL"
                if author_only:
                    # Use the covering paper ID index without reading titles and abstracts.
                    condition = "id IS NOT NULL"
                sql = f"SELECT id{fields} FROM papers WHERE {condition}" + (" AND " + match_term) * len(required_terms)
                arguments = ((query,) if query else ()) + tuple(term for term in required_terms for _ in columns)
                excluded_predicate = " AND ".join([match_term] * len(excluded_terms))
                if excluded_predicate:
                    sql += " AND NOT (" + excluded_predicate + ")"
                    arguments += tuple(term for term in excluded_terms for _ in columns)
                if author_terms:
                    latin_terms = {term for term in author_terms if re.search(r"[a-z]", term)}
                    # A full name such as Chao Dong must not match the end of Shichao.
                    needles = [" " + term if len(author_terms) > 1 and term in latin_terms else term for term in author_terms]
                    matches_author = " AND ".join("instr(' ' || authors.search, ?) > 0" for _ in needles)
                    if latin_terms:
                        # Keep the existing index path for ASCII names and fold only when needed.
                        def matches_folded_author(name):
                            folded = " " + author_search_text(name)
                            return all(needle in folded for needle in needles)

                        database.create_function("matches_folded_author", 1, matches_folded_author, deterministic=True)
                        matches_author = (f"(({matches_author}) OR (length(CAST(authors.search AS BLOB)) > "
                                          "length(authors.search) AND matches_folded_author(authors.name)))")
                    if author_only:
                        sql += f" AND id IN (SELECT paper_id FROM authors WHERE {matches_author}) ORDER BY papers.rowid"
                    else:
                        sql += f" AND EXISTS (SELECT 1 FROM authors WHERE authors.paper_id = papers.id AND {matches_author})"
                    arguments += tuple(needles)
                topic_ids, candidate_ids = None, None
                if topics:
                    index = topic_index(path)
                    topic_ids = {paper_id for paper_id in index.papers if index.matches(paper_id, topics, topic_mode)}
                    if len(topic_ids) < len(index.papers):
                        candidate_ids = topic_ids
                ids, matches = [], {}
                if (topic_ids is None or topic_ids) and not ((keyword_query and not terms) or (author_query and not author_terms)):
                    alternatives = expansion_candidates(parent) if parent else ()
                    if excluded_predicate and not (query or parent or required_terms or author_terms):
                        rows = exclude_rows(database, excluded_predicate, arguments, excluded_terms, candidate_ids=candidate_ids)
                    elif topics and not (query or parent or required_terms or author_terms):
                        rows = search_paper_ids(database)
                    else:
                        rows = search_rows(database, sql, arguments, (query, *required_terms),
                                           alternatives=alternatives, candidate_ids=None if author_only else candidate_ids)
                    for paper_id, *fields in rows:
                        if parent and not matches_parent(parent, fields):
                            direction = matched_direction(parent, fields)
                            if not direction:
                                continue
                            matches[paper_id] = direction
                        ids.append(paper_id)
            if topic_ids is not None:
                ids = [paper_id for paper_id in ids if paper_id in topic_ids]
        except (sqlite3.Error, OSError, json.JSONDecodeError):
            self.send_error(503, "Search unavailable")
            return
        response = {"revision": values["revision"], "ids": ids}
        if parent:
            response["matches"] = {key: matches[key] for key in ids if key in matches}
        self.json_response(response)

    def send_head(self):
        with file_lock(Path(self.directory) / "_edition-swap.lock", shared=True):
            return self._send_head()

    def _send_head(self):
        parts = urlsplit(self.path)
        edition = re.fullmatch(r"/([a-z0-9-]+)/(\d{4})/?", parts.path)
        query = parse_qs(parts.query, keep_blank_values=True)
        if edition and "paper" in query and valid_dataset(*edition.groups()):
            ids = query["paper"]
            if len(ids) != 1 or not re.fullmatch(r"[a-zA-Z0-9_-]{1,100}", ids[0]):
                self.send_error(400, "Invalid paper ID")
                return None
            root = Path(self.directory)
            if (root.joinpath(*edition.groups()) / "_reader.sqlite3").is_file() and (root / "_paper-reader.html").is_file():
                return self.single_paper(*edition.groups(), ids[0])
        path = Path(self.translate_path(self.path))
        if any(part.startswith("_") for part in path.relative_to(self.directory).parts) or path.suffix == ".sqlite3":
            self.send_error(404, "Not found")
            return None
        if path.is_dir():
            parts = urlsplit(self.path)
            if not parts.path.endswith("/"):
                self.send_response(301)
                redirect = "/" + parts.path.lstrip("/\\")
                if not redirect.endswith("/"):
                    redirect += "/"
                if parts.query:
                    redirect += "?" + parts.query
                self.send_header("Location", redirect)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return None
            path = path / "index.html"
        dashboard = edition and path.name == "index.html" and valid_dataset(*edition.groups())
        if dashboard:
            online = path.with_name("_dashboard.html")
            try:
                if online.stat().st_mtime_ns >= path.stat().st_mtime_ns:
                    path = online
            except FileNotFoundError:
                pass
        try:
            source_stat = path.stat()
        except FileNotFoundError:
            if DETAIL_PATH.fullmatch(path.relative_to(self.directory).as_posix()):
                return self.archived_chunk(path)
            self.send_error(404, "Not found")
            return None
        if not S_ISREG(source_stat.st_mode):
            self.send_error(404, "Not found")
            return None
        if dashboard and "dashboard" not in query and "paper" not in query:
            root = Path(self.directory)
            template = root / "_edition.html"
            if template.is_file() and (root / "edition.js").is_file() and (root / "edition.css").is_file():
                version = (source_stat.st_ino, source_stat.st_mtime_ns, source_stat.st_size)
                snapshot = dashboard_snapshot_name(path, version)
                if snapshot:
                    body = template.read_bytes().replace(b"__SNAPSHOT__", snapshot.encode("ascii"))
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Cache-Control", "no-cache")
                    self.send_header("Link", f"<{snapshot}>; rel=preload; as=fetch; crossorigin=anonymous")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    return io.BytesIO(body)
        for encoding in self.accepted_encodings():
            variant = path.with_name(path.name + (".gz" if encoding == "gzip" else ".br"))
            try:
                stream = variant.open("rb")
            except (FileNotFoundError, IsADirectoryError):
                continue
            stat = os.fstat(stream.fileno())
            if stat.st_mtime_ns >= source_stat.st_mtime_ns:
                coding = encoding
                break
            stream.close()
        else:
            try:
                stream = path.open("rb")
            except (FileNotFoundError, IsADirectoryError):
                if DETAIL_PATH.fullmatch(path.relative_to(self.directory).as_posix()):
                    return self.archived_chunk(path)
                self.send_error(404, "Not found")
                return None
            # A build can replace the file between path lookup and open.
            source_stat = stat = os.fstat(stream.fileno())
            coding = "identity"
        etag = f'"{stat.st_mtime_ns:x}-{stat.st_size:x}-{coding}"'
        immutable = re.search(r"[a-f0-9]{64}", str(path.relative_to(self.directory))) is not None
        self.send_response(304 if self.headers.get("If-None-Match") == etag else 200)
        self.send_header("ETag", etag)
        self.send_header("Vary", "Accept-Encoding")
        self.send_header("Cache-Control", "public, max-age=31536000, immutable" if immutable else "no-cache")
        if dashboard:
            version = (source_stat.st_ino, source_stat.st_mtime_ns, source_stat.st_size)
            try:
                snapshot = dashboard_snapshot_name(path, version)
            except OSError:
                snapshot = ""
            if snapshot:
                venue, year = edition.groups()
                self.send_header("Link", f"</{venue}/{year}/{snapshot}>; rel=preload; as=fetch; crossorigin=anonymous")
        if self.headers.get("If-None-Match") == etag:
            stream.close()
            self.end_headers()
            return None
        self.send_header("Content-Type", self.guess_type(str(path)))
        self.send_header("Content-Length", str(stat.st_size))
        if coding != "identity":
            self.send_header("Content-Encoding", coding)
        self.end_headers()
        return stream

    def archived_chunk(self, path):
        variant = path.with_suffix(".json.gz")
        try:
            stream = variant.open("rb")
        except (FileNotFoundError, IsADirectoryError):
            self.send_error(404, "Not found")
            return None
        stat = os.fstat(stream.fileno())
        compressed = self.accepts_gzip()
        coding = "gzip" if compressed else "archived-identity"
        etag = f'"{stat.st_mtime_ns:x}-{stat.st_size:x}-{coding}"'
        cached = self.headers.get("If-None-Match") == etag
        length = stat.st_size
        if not cached and not compressed:
            try:
                with stream:
                    body = gzip.decompress(stream.read())
            except (OSError, EOFError):
                self.send_error(503, "Snapshot detail unavailable")
                return None
            stream = io.BytesIO(body)
            length = len(body)
        self.send_response(304 if cached else 200)
        self.send_header("ETag", etag)
        self.send_header("Vary", "Accept-Encoding")
        self.send_header("Cache-Control", "public, max-age=31536000, immutable")
        if cached:
            stream.close()
            self.end_headers()
            return None
        self.send_header("Content-Type", self.guess_type(str(path)))
        self.send_header("Content-Length", str(length))
        if compressed:
            self.send_header("Content-Encoding", "gzip")
        self.end_headers()
        return stream

    def single_paper(self, venue, year, paper_id):
        root = Path(self.directory)
        index = root / venue / year / "_reader.sqlite3"
        try:
            with closing(sqlite3.connect(index.as_uri() + "?mode=ro", uri=True)) as db:
                row = db.execute("SELECT payload FROM papers WHERE id = ?", (paper_id,)).fetchone()
                if row is not None:
                    metadata = json.loads(db.execute("SELECT metadata FROM edition").fetchone()[0])
            if row is None:
                source_year, source_id = year, paper_id
                visited = {(source_year, source_id)}
                while alias := publication_exclusions(venue, source_year).get(source_id):
                    canonical = alias.get("canonical_id") or ""
                    canonical_year = str(alias.get("canonical_year", source_year))
                    key = canonical_year, canonical
                    if (key in visited or not valid_dataset(venue, canonical_year)
                            or not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", canonical)):
                        break
                    visited.add(key)
                    destination = root / venue / canonical_year / "_reader.sqlite3"
                    if destination.is_file():
                        with closing(sqlite3.connect(destination.as_uri() + "?mode=ro", uri=True)) as db:
                            exists = db.execute("SELECT 1 FROM papers WHERE id = ?", (canonical,)).fetchone()
                        if exists:
                            self.send_response(301)
                            self.send_header("Location", f"/{venue}/{canonical_year}/?paper={canonical}")
                            self.send_header("Content-Length", "0")
                            self.end_headers()
                            return None
                    source_year, source_id = key
                return self.unavailable_paper(venue, year, paper_id)
            record = json.loads(row[0])
            template = (root / "_paper-reader.html").read_text()
        except (OSError, sqlite3.Error, ValueError):
            self.send_error(503, "Paper reader temporarily unavailable")
            return None
        # Replace only placeholders from the template. Titles and imported data can contain markup.
        payload = json.dumps({**record, "metadata": metadata}, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")
        fields = {"__TITLE__": html.escape(record["paper"]["title"]), "__PAPER__": payload}
        body = re.sub(r"__TITLE__|__PAPER__", lambda match: fields[match[0]], template).encode()
        return self.paper_html(200, body)

    def unavailable_paper(self, venue, year, paper_id):
        edition = html.escape(f"{VENUES[venue][0]} {year}")
        link = verified_links(venue, year).get(paper_id, {})
        source = program_resource_url(link.get("paper_url"))
        forum = link.get("forum_id") or (paper_id if venue == "iclr" else "")
        if not source and valid_forum(forum):
            source = f"https://openreview.net/forum?id={forum}"
        source_link = f'<a href="{html.escape(source)}">在原始来源查找 ↗</a>' if source else ""
        history = historical_review_link(venue, year, paper_id, ROOT / "library/review-coverage")
        notice = "当前快照找不到这篇论文。"
        links = [f'<a href="/{venue}/{year}/">返回 {edition}</a>', '<a href="/reading-list/">待阅读</a>']
        if source_link:
            links.append(source_link)
        if history:
            archive_url, archived_at = history
            notice = f"这篇论文曾在公开投稿快照中收录。当前快照缺少这条记录，可查阅 {archived_at} 的第三方历史归档。"
            links.append(f'<a href="{archive_url}">查看历史公开归档 ↗</a>')
        body = f"""<!doctype html>
<html lang="zh-CN">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>论文暂未收录 · PaperReading</title>
<link rel="stylesheet" href="/library.css">
<header class="topbar"><a class="brand" href="/">PaperReading</a></header>
<main>
  <header class="library-intro"><div><h1>论文暂未收录</h1><p>{edition}</p></div></header>
  <section class="empty-state">
    <p>{notice}</p>
    <p>{' · '.join(links)}</p>
  </section>
</main>
</html>"""
        return self.paper_html(404, body.encode())

    def paper_html(self, status, body):
        compressed = self.accepts_gzip()
        if compressed:
            body = gzip.compress(body, compresslevel=3)
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Vary", "Accept-Encoding")
        if compressed:
            self.send_header("Content-Encoding", "gzip")
        self.end_headers()
        return io.BytesIO(body)


def warm_search_index(path):
    try:
        with search_database(path):
            pass
    except (OSError, sqlite3.Error):
        # A concurrent publication may replace the index. The next search will retry.
        return


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    directory = ROOT / "web/dist"
    if not (directory / "index.html").is_file():
        parser.error("Build the website first: python scripts/build_iclr_web.py")
    server = ThreadingHTTPServer((args.host, args.port), partial(DashboardHandler, directory=str(directory)))
    Thread(target=warm_search_index, args=(directory / LIBRARY_INDEX,),
           name="library-search-warmup", daemon=True).start()
    stop_refresh = Event()
    Thread(target=refresh_daily_feed_periodically, args=(ROOT / "library", directory, stop_refresh),
           name="daily-papers-refresh", daemon=True).start()
    print(f"PaperReading listening at http://{args.host}:{args.port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        stop_refresh.set()
        server.server_close()


if __name__ == "__main__":
    main()
