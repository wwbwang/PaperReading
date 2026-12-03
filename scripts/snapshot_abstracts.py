"""Read original abstracts from an edition's immutable detail files."""
from collections import defaultdict
from functools import lru_cache
import gzip
import hashlib
import json


@lru_cache(maxsize=8)
def _chunk_abstracts(path):
    try:
        source = path.open()
    except FileNotFoundError:
        source = gzip.open(path.with_suffix(".json.gz"), "rt", encoding="utf-8")
    with source:
        rows = json.load(source)
    return {paper_id: row.get("abstract") or row.get("preprint_abstract") or ""
            for paper_id, row in rows.items()}


def archived_abstracts(directory, ids):
    # ICLR's two original large datasets use 256 detail files. Other editions use 16.
    width = 2 if directory.parent.parent.name == "iclr" and directory.parent.name in {"2026", "2027"} else 1
    groups = defaultdict(list)
    for paper_id in ids:
        groups[hashlib.sha256(paper_id.encode()).hexdigest()[:width]].append(paper_id)
    result = {}
    for chunk, paper_ids in groups.items():
        try:
            texts = _chunk_abstracts(directory / f"{chunk}.json")
        except FileNotFoundError:
            continue
        result.update((paper_id, texts[paper_id]) for paper_id in paper_ids if paper_id in texts)
    return result
