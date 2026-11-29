"""Resolve Crossref responses by the digest in an edition manifest."""

import hashlib
from pathlib import Path
import re
import tempfile


def source_bytes(directory, record):
    """Read the edition's source even when its URL has since been refreshed."""
    digest = record.get("sha256")
    if digest and not re.fullmatch(r"[a-f0-9]{64}", digest):
        return None
    current = directory / hashlib.sha256(record["url"].encode()).hexdigest()
    candidates = (current, directory / "versions" / digest) if digest else (current,)
    for path in candidates:
        try:
            content = path.read_bytes()
        except FileNotFoundError:
            continue
        if not digest or hashlib.sha256(content).hexdigest() == digest:
            return content
    return None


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
