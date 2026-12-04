"""Resolve Crossref responses by the digest in an edition manifest."""

import hashlib
import json
from pathlib import Path
import re
import tempfile


def source_candidates(directory, record):
    digest = record.get("sha256")
    if digest and not re.fullmatch(r"[a-f0-9]{64}", digest):
        return ()
    current = directory / hashlib.sha256(record["url"].encode()).hexdigest()
    return (current, directory / "versions" / digest) if digest else (current,)


def source_bytes(directory, record):
    """Read the edition's source even when its URL has since been refreshed."""
    digest = record.get("sha256")
    for path in source_candidates(directory, record):
        try:
            content = path.read_bytes()
        except FileNotFoundError:
            continue
        if not digest or hashlib.sha256(content).hexdigest() == digest:
            return content
    return None


def crossref_deposits(directory, sources, prefix, dates):
    """Find the newest archived deposit matching each paper's recorded date."""
    deposits = {}
    if not dates:
        return deposits
    for source in sources:
        if not source["url"].startswith(prefix) or not source.get("sha256"):
            continue
        content = source_bytes(directory, source)
        if content is None:
            continue
        for row in json.loads(content)["message"]["items"]:
            doi = row.get("DOI", "").casefold()
            if doi not in dates:
                continue
            date = row.get("published", row.get("issued", {})).get("date-parts", [[]])[0]
            stamp = row.get("deposited", {}).get("timestamp")
            if date and date == dates[doi] and type(stamp) is int:
                if doi not in deposits or stamp > deposits[doi][0]:
                    deposits[doi] = (stamp, source)
    return deposits


def preserve_previous_source(path, next_digest):
    """Save the previous content before replacing its URL-keyed cache entry."""
    try:
        content = path.read_bytes()
    except FileNotFoundError:
        return
    previous = hashlib.sha256(content).hexdigest()
    if previous == next_digest:
        return
    versions = path.parent / "versions"
    versions.mkdir(exist_ok=True)
    target = versions / previous
    if not target.exists():
        with tempfile.TemporaryDirectory(dir=versions) as directory:
            temporary = Path(directory) / "source"
            temporary.write_bytes(content)
            temporary.replace(target)
