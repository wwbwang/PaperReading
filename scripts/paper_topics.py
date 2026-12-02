"""Document-frequency topics from author keywords or locally extracted phrases."""

import gzip
import hashlib
import json
import re
import unicodedata
from collections import Counter, defaultdict
from contextlib import closing
from functools import cached_property, lru_cache
from pathlib import Path
from tempfile import NamedTemporaryFile

from scripts.snapshot_abstracts import archived_abstracts
from scripts.snapshot_indexes import open_search_index

RANKING_FILENAME = "_topic_ranking.json.gz"
MEMBERSHIP_FILENAME = "_topic_membership.json.gz"
RANKING_SIGNATURE = hashlib.sha256(
    Path(__file__).read_bytes() + Path(__file__).with_name("snapshot_abstracts.py").read_bytes()
).hexdigest()

EMPTY_KEYWORDS = {"none", "null", "nan", "n a", "na"}
TITLE_STOPWORDS = set("""
    a an and are as at be been being but by can could did do does during each
    for from had has have how i if in into is it its may more most of on only
    not or our out over per so than that the their them these they this those
    through to towards under up use used using via was we were what when
    which while who will with within without would you your
    also across against based enabling enhancing improving leveraging
    between new novel proposed propose revisiting study toward understanding where
""".split())
GENERIC_WORDS = set("""
    accuracy approach approaches benchmark benchmarks challenges framework
    frameworks data dataset datasets effect effective efficient experiments
    images image information learning method methods model modeling models
    network networks paper performance quality real results robust samples
    scene scenes system systems task tasks training vision visual world
""".split())
GENERIC_PHRASES = {
    "large scale", "high quality", "high fidelity", "unified framework",
    "real world", "two stage", "experimental results",
}
TEXT_TOKENS = re.compile(r"[a-z0-9]+|[^\s_\-‐‑‒–—]")


def topic_key(value):
    # Keep meaningful symbols: C++, C# and C are distinct topics.
    return re.sub(r"[\s_\-‐‑‒–—]+", " ", unicodedata.normalize("NFKC", value).casefold()).strip()


def text_phrases(text, vocabulary=None):
    phrases = set()
    recent = []
    for word in TEXT_TOKENS.findall(unicodedata.normalize("NFKC", text).casefold()):
        if len(word) < 2 or word.isdigit() or word in TITLE_STOPWORDS:
            recent.clear()
            continue
        recent.append(word)
        if len(recent) > 4:
            recent.pop(0)
        for size in range(1, len(recent) + 1):
            phrase = " ".join(recent[-size:])
            if vocabulary is not None:
                if phrase in vocabulary:
                    phrases.add(phrase)
            elif (size > 1 and phrase not in GENERIC_PHRASES) or (size == 1 and len(word) >= 3 and word not in GENERIC_WORDS):
                phrases.add(phrase)
    return phrases


def extract_topics(texts):
    # Establish the vocabulary once per snapshot so a topic still matches the
    # same papers after the user changes filters or clicks a word in the cloud.
    titles = {}
    title_counts = Counter()
    for paper_id, text in texts.items():
        title, _, _ = text.partition("\n")
        titles[paper_id] = text_phrases(title)
        title_counts.update(titles[paper_id])
    minimum = 2 if len(texts) > 20 else 1
    vocabulary = {phrase for phrase, count in title_counts.items()
                  if count >= minimum and (minimum == 1 or " " in phrase)}
    for paper_id, text in texts.items():
        _, _, abstract = text.partition("\n")
        topics = (titles[paper_id] & vocabulary) | text_phrases(abstract, vocabulary)
        yield paper_id, topics or {phrase for phrase in titles[paper_id] if " " not in phrase}


def topic_page(stats, ranking, limit, offset):
    words = [{"key": key, "label": label, "count": count, "percentage": 100 * count / stats["paper_count"]}
             for key, label, count in ranking[offset:offset + limit]]
    return {**stats, "words": words}


class TopicIndex:
    def __init__(self, rows, read_texts=None):
        self.papers = {}
        self.extracted = set()
        labels = defaultdict(Counter)
        for paper_id, keywords in rows:
            topics = {}
            for label in keywords.split(";"):
                label = label.strip()
                key = topic_key(label)
                if key and len(key) <= 200 and key not in EMPTY_KEYWORDS:
                    topics.setdefault(key, label)
            self.papers[paper_id] = frozenset(topics)
            for key, label in topics.items():
                labels[key][label] += 1
        self.labels = {key: min(variants, key=lambda label: (-variants[label], label.casefold(), label))
                       for key, variants in labels.items()}
        if read_texts is not None:
            missing = [paper_id for paper_id, topics in self.papers.items() if not topics]
            for paper_id, topics in extract_topics(dict(read_texts(missing))):
                if topics:
                    self.papers[paper_id] = frozenset(topics)
                    self.extracted.add(paper_id)
                    for key in topics:
                        self.labels.setdefault(key, key)

    @classmethod
    def from_membership(cls, papers, labels, extracted):
        index = cls(())
        index.papers = {paper_id: frozenset(topics) for paper_id, topics in papers.items()}
        index.labels = labels
        index.extracted = set(extracted)
        return index

    def matches(self, paper_id, topics, mode="all"):
        paper_topics = self.papers[paper_id]
        return not paper_topics.isdisjoint(topics) if mode == "any" else paper_topics.issuperset(topics)

    def _rank(self, ids):
        counts = Counter()
        extracted = len(self.extracted.intersection(ids))
        covered = 0
        for paper_id in ids:
            topics = self.papers[paper_id]
            covered += bool(topics)
            counts.update(topics)
        ranking = [(key, self.labels[key], count)
                   for key, count in sorted(counts.items(), key=lambda item: (-item[1], item[0]))]
        keyword_papers = covered - extracted
        return {"paper_count": len(ids), "keyword_papers": keyword_papers, "missing_keywords": len(ids) - keyword_papers,
                "extracted_papers": extracted, "topic_count": len(ranking)}, ranking

    @cached_property
    def _snapshot_ranking(self):
        return self._rank(self.papers)

    def summarize(self, ids, limit=60, offset=0, *, exclude=False, snapshot=None):
        if ids is not None:
            ids = set(ids)
            if not ids.issubset(self.papers):
                raise ValueError("Unknown paper in this snapshot")
        if exclude:
            stats, ranking = snapshot if snapshot is not None else self._snapshot_ranking
            removed, removed_ranking = self._rank(ids)
            removed_counts = {key: count for key, _, count in removed_ranking}
            remaining = [(key, label, count - removed_counts.get(key, 0)) for key, label, count in ranking]
            ranking = sorted((row for row in remaining if row[2] > 0), key=lambda row: (-row[2], row[0]))
            stats = {key: value - removed[key] for key, value in stats.items()}
            stats["topic_count"] = len(ranking)
            return topic_page(stats, ranking, limit, offset)
        stats, ranking = self._snapshot_ranking if ids is None or len(ids) == len(self.papers) else self._rank(ids)
        return topic_page(stats, ranking, limit, offset)


@lru_cache(maxsize=4)
def topic_index(database_path):
    try:
        return TopicIndex.from_membership(*read_topic_membership(database_path))
    except (OSError, EOFError, ValueError, TypeError):
        return build_topic_index(database_path)


def build_topic_index(database_path):
    with closing(open_search_index(database_path)) as database:
        # Early snapshots only have the combined search text. Its first line is always the title.
        title = "substr(p.search || char(10), 1, instr(p.search || char(10), char(10)))"
        has_abstracts = database.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='abstracts'").fetchone()
        fields = title + " || coalesce(a.text, '')" if has_abstracts else title
        join = "LEFT JOIN abstracts a ON a.id = p.id" if has_abstracts else ""

        def read_texts(ids):
            originals = {} if has_abstracts else archived_abstracts(database_path.parent, ids)
            for start in range(0, len(ids), 500):
                batch = ids[start:start + 500]
                placeholders = ",".join("?" for _ in batch)
                rows = database.execute(f"SELECT p.id, {fields} FROM papers p {join} WHERE p.id IN ({placeholders})", batch)
                for paper_id, text in rows:
                    yield paper_id, text + originals.get(paper_id, "")

        return TopicIndex(database.execute("SELECT id, keywords FROM papers"), read_texts)


def read_topic_cache(database_path, filename):
    with gzip.open(database_path.with_name(filename), "rt", encoding="utf-8") as source:
        signature, revision, *payload = json.load(source)
    if signature != RANKING_SIGNATURE or revision != database_path.parent.name:
        raise ValueError("Topic data belongs to a different snapshot or calculation")
    return payload


def read_topic_membership(database_path):
    papers, labels, extracted = read_topic_cache(database_path, MEMBERSHIP_FILENAME)
    if not isinstance(papers, dict) or not isinstance(labels, dict) or not isinstance(extracted, list):
        raise ValueError("Invalid topic membership")
    return papers, labels, extracted


@lru_cache(maxsize=4)
def read_snapshot_ranking(database_path):
    stats, ranking = read_topic_cache(database_path, RANKING_FILENAME)
    return stats, ranking


def write_topic_cache(database_path, filename, *data):
    payload = json.dumps([RANKING_SIGNATURE, database_path.parent.name, *data],
                         ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    with NamedTemporaryFile(dir=database_path.parent, prefix=filename + "-", suffix=".tmp", delete=False) as stream:
        temporary = Path(stream.name)
        try:
            stream.write(gzip.compress(payload, compresslevel=3, mtime=0))
            stream.close()
            temporary.replace(database_path.with_name(filename))
        finally:
            temporary.unlink(missing_ok=True)


def prepare_snapshot_ranking(database_path):
    try:
        read_snapshot_ranking(database_path)
        read_topic_membership(database_path)
        return
    except (OSError, EOFError, ValueError, TypeError):
        pass
    index = topic_index(database_path)
    write_topic_cache(database_path, MEMBERSHIP_FILENAME,
                      {paper_id: sorted(topics) for paper_id, topics in index.papers.items()},
                      index.labels, sorted(index.extracted))
    write_topic_cache(database_path, RANKING_FILENAME, *index._snapshot_ranking)


def summarize_topics(database_path, ids, limit=60, offset=0, *, exclude=False):
    snapshot = None
    if ids is None or exclude:
        try:
            snapshot = read_snapshot_ranking(database_path)
            if ids is None:
                return topic_page(*snapshot, limit, offset)
        except (OSError, EOFError, ValueError, TypeError, KeyError):
            # A previously built edition remains usable without a prepared ranking.
            snapshot = None
    return topic_index(database_path).summarize(ids, limit, offset, exclude=exclude, snapshot=snapshot)
