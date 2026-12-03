"""Optional trigram candidates for literal search over large snapshots."""

import json
import sqlite3
from contextlib import closing

INDEX_VERSION = 1
MIN_INDEXED_PAPERS = 5_000


def has_search_index(database):
    if not database.execute("SELECT 1 FROM sqlite_schema WHERE name = 'search_index_version'").fetchone():
        return False
    return database.execute("SELECT version FROM search_index_version").fetchone() == (INDEX_VERSION,)


def prepare_search_index(path):
    try:
        with closing(sqlite3.connect(path)) as database, database:
            if has_search_index(database):
                return True
            database.execute("BEGIN IMMEDIATE")
            database.execute("DROP TABLE IF EXISTS search_candidates")
            database.execute("CREATE VIRTUAL TABLE search_candidates USING fts5("
                             "body, content='', detail=none, tokenize='trigram case_sensitive 1')")
            database.execute("INSERT INTO search_candidates(rowid, body) "
                             "SELECT rowid, coalesce(search, '') || char(10) || coalesce(keyword_search, '') || "
                             "char(10) || coalesce(title_search, '') || char(10) || coalesce(abstract_search, '') "
                             "FROM papers")
            database.execute("CREATE TABLE IF NOT EXISTS search_index_version (version INTEGER NOT NULL)")
            database.execute("DELETE FROM search_index_version")
            database.execute("INSERT INTO search_index_version VALUES (?)", (INDEX_VERSION,))
            # An edited snapshot falls back to literal search until its candidates are rebuilt.
            for event in ("INSERT", "UPDATE", "DELETE"):
                database.execute(f"CREATE TRIGGER IF NOT EXISTS invalidate_search_{event.lower()} "
                                 f"AFTER {event} ON papers BEGIN DELETE FROM search_index_version; END")
    except sqlite3.OperationalError as error:
        if str(error) in {"no such module: fts5", "no such tokenizer: trigram"}:
            return False
        raise
    return True


def candidate_query(terms):
    grams = dict.fromkeys(term[i:i + 3] for term in terms for i in range(len(term) - 2)
                          if "\x00" not in term[i:i + 3])
    return " AND ".join('"' + gram.replace('"', '""') + '"' for gram in list(grams)[:16])


def search_rows(database, sql, arguments, terms, *, alternatives=(), candidate_ids=None):
    order = ""
    if candidate_ids is not None:
        # Resolve topic IDs through the covering index before reading any paper text.
        sql += (" AND papers.rowid IN (SELECT scoped.rowid FROM json_each(?) AS topic "
                "JOIN papers AS scoped ON scoped.id = topic.value)")
        arguments += (json.dumps(sorted(candidate_ids), separators=(",", ":")),)
        order = " ORDER BY papers.rowid"
    query = candidate_query(terms)
    branches = [candidate_query([term]) for term in alternatives]
    if branches and all(branches):
        either = "(" + " OR ".join(f"({branch})" for branch in branches) + ")"
        query = f"{query} AND {either}" if query else either
    if query:
        try:
            if has_search_index(database):
                # MATCH only narrows candidates. The original instr predicates decide what matches.
                indexed_sql = sql + (" AND papers.rowid IN (SELECT rowid FROM search_candidates "
                                     "WHERE search_candidates MATCH ?) ORDER BY papers.rowid")
                return database.execute(indexed_sql, (*arguments, query)).fetchall()
        except sqlite3.Error:
            pass
    return database.execute(sql + order, arguments)


def _covering_paper_ids(database, excluded=()):
    # Read the narrow ID index and restore the paper table's row order.
    return [(paper_id,) for rowid, paper_id in sorted(database.execute(
        "SELECT rowid, id FROM papers ORDER BY id")) if rowid not in excluded]


def search_paper_ids(database):
    if database.execute("""
        SELECT 1 FROM pragma_table_info('papers') WHERE name = 'search' AND "notnull"
    """).fetchone():
        return _covering_paper_ids(database)
    return database.execute("SELECT id FROM papers WHERE search IS NOT NULL")


def exclude_rows(database, predicate, arguments, terms, *, candidate_ids=None):
    """Use the ID index for the complement when there are no positive search conditions."""
    if candidate_query(terms) and has_search_index(database) and database.execute("""
        SELECT count(*) FROM pragma_table_info('papers')
        WHERE name IN ('search', 'keyword_search', 'title_search', 'abstract_search') AND "notnull"
    """).fetchone() == (4,):
        excluded = {rowid for rowid, in search_rows(
            database, "SELECT rowid FROM papers WHERE " + predicate, arguments, terms, candidate_ids=candidate_ids)}
        return _covering_paper_ids(database, excluded)
    return search_rows(database, "SELECT id FROM papers WHERE search IS NOT NULL AND NOT (" + predicate + ")",
                       arguments, (), candidate_ids=candidate_ids)
