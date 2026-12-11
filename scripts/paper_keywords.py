"""Preserve public authors and keywords for case-insensitive partial search."""
from html import unescape
from html.entities import html5
import json
import re
import unicodedata

AUTHOR_ENTITY = re.compile(r"&(?:amp;)*(#(?:[0-9]+|[xX][0-9a-fA-F]+);|[A-Za-z][A-Za-z0-9]*;)")
AUTHOR_FIELD_SEPARATOR = re.compile(AUTHOR_ENTITY.pattern + r"|;")
LATIN_NAME_LETTERS = str.maketrans({"ł": "l", "ø": "o", "đ": "d", "ð": "d", "þ": "th",
                                   "æ": "ae", "œ": "oe", "ı": "i", "ħ": "h"})


def keyword_search_text(value):
    text = unicodedata.normalize("NFKC", value or "").casefold()
    return re.sub(r"[\W_]+", " ", text).strip()


def public_keyword_terms(values):
    """Keep real terms and drop explicit publisher placeholders."""
    placeholders = {"", "n a", "not applicable", "not available", "no keyword", "no keywords"}
    return list(dict.fromkeys(
        term for value in values if isinstance(value, str)
        and keyword_search_text(term := value.strip()) not in placeholders))


def pdf_keyword_terms(value, document):
    """Join wrapped keyword text using complete words elsewhere in the manuscript."""
    evidence = unicodedata.normalize("NFKC", document).casefold()

    def join_word(match):
        left, right = match.groups()
        joined, hyphenated = left + right, left + "-" + right
        if (re.search(r"\b" + re.escape(joined.casefold()) + r"\b", evidence)
                and not re.search(r"\b" + re.escape(hyphenated.casefold()) + r"\b", evidence)):
            return joined
        return hyphenated

    value = re.sub(r"(\w+)-[ \t]*\n[ \t]*(\w+)", join_word, unicodedata.normalize("NFKC", value))
    terms = [term.strip() for term in re.split(r";|\s·\s|,(?![^()]*\))", " ".join(value.split()).removesuffix("."))]
    return terms if all(0 < len(term) <= 120 for term in terms) else []


def author_search_text(value):
    text = unicodedata.normalize("NFKC", value or "").casefold()
    if not text.isascii():
        # Fold accents on Latin letters while retaining names in other scripts.
        text = "".join(unicodedata.normalize("NFD", ch)[0]
                       if unicodedata.name(ch, "").startswith("LATIN ") else ch
                       for ch in text).translate(LATIN_NAME_LETTERS)
    return keyword_search_text(text)


def apply_manuscript_keywords(papers, path):
    """Replay author-supplied terms from the cited manuscript, preserving native keywords."""
    entries = {}
    if path.exists():
        with path.open() as source:
            entries = {row["id"]: row for row in map(json.loads, source)}
    changed = 0
    for paper in papers:
        managed = "keywords_url" in paper
        if paper.get("keywords") and not managed:
            continue
        entry = entries.get(paper["id"])
        titles = (paper["title"], *paper.get("title_aliases", ()))
        if (entry and keyword_search_text(entry["title"]) in map(keyword_search_text, titles)
                and (terms := ";".join(public_keyword_terms(entry["keywords"])))):
            if paper.get("keywords") != terms or paper.get("keywords_url") != entry["source_url"]:
                paper.update(keywords=terms, keywords_url=entry["source_url"])
                changed += 1
        elif managed:
            paper.pop("keywords_url")
            paper["keywords"] = ""
            changed += 1
    return changed


def _author_entity(text):
    return unescape("&" + text) if text and (text.startswith("#") or text in html5) else None


def _split_public_author_field(value):
    """Split a mirror author field without using HTML entity terminators as delimiters."""
    pieces = []
    start = 0
    for token in AUTHOR_FIELD_SEPARATOR.finditer(value):
        pieces.append(value[start:token.start()])
        start = token.end()
        entity = token.group(1)
        decoded = _author_entity(entity)
        if decoded is not None:
            pieces.append(decoded)
            continue
        if entity:
            pieces.append("&" + entity[:-1])
        yield "".join(pieces)
        pieces.clear()
    pieces.append(value[start:])
    yield "".join(pieces)


def public_author_names(value):
    if isinstance(value, str):
        values = _split_public_author_field(value)
    elif isinstance(value, list):
        values = (AUTHOR_ENTITY.sub(lambda token: _author_entity(token.group(1)) or token.group(), name)
                  for name in value if isinstance(name, str))
    else:
        return []
    placeholders = {"anonymous", "anonymous author", "anonymous authors", "unknown"}
    return [name for text in values if (name := text.strip()) and keyword_search_text(name) not in placeholders]
