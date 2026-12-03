"""Archive inactive search indexes and detail chunks without expiring snapshot URLs."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, closing
import fcntl
import gzip
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import sys
from tempfile import NamedTemporaryFile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.snapshot_chunks import REVISION, archive_chunks, revision_directories

INDEX_NAME = "_search.sqlite3"


@contextmanager
def edition_publication(dist, venue, year):
    edition = dist / "data" / venue / str(year)
    edition.mkdir(parents=True, exist_ok=True)
    with (edition / "_publication.lock").open("ab") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield edition


def archive_path(path):
    return path.with_suffix(".sqlite3.gz")


def index_available(path):
    return path.is_file() or archive_path(path).is_file()


@contextmanager
def index_lock(path):
    with path.with_name("_search-index.lock").open("ab") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def restore_index(path):
    with index_lock(path):
        if path.is_file():
            return
        with NamedTemporaryFile(prefix="_search-restore-", dir=path.parent) as target:
            try:
                with gzip.open(archive_path(path), "rb") as archived:
                    shutil.copyfileobj(archived, target, length=2**20)
            except EOFError as exc:
                raise OSError(f"Incomplete search archive: {path}") from exc
            target.flush()
            # Link only after the gzip stream has passed its integrity check.
            path.hardlink_to(target.name)


def open_search_index(path):
    uri = path.as_uri() + "?mode=ro"
    try:
        return sqlite3.connect(uri, uri=True)
    except sqlite3.OperationalError:
        if not archive_path(path).is_file():
            raise
        restore_index(path)
        return sqlite3.connect(uri, uri=True)


def archive_index(path):
    with index_lock(path):
        if not path.is_file() or path.is_symlink() or any(path.with_name(path.name + suffix).exists()
                                                          for suffix in ("-wal", "-journal")):
            return 0
        archive = archive_path(path)
        with NamedTemporaryFile(prefix="_search-archive-", dir=path.parent, delete=False) as temporary:
            stage = Path(temporary.name)
            try:
                digest = hashlib.sha256()
                with (path.open("rb") as source,
                      gzip.GzipFile(filename="", fileobj=temporary, mode="wb", compresslevel=3, mtime=0) as target):
                    for block in iter(lambda: source.read(2**20), b""):
                        target.write(block)
                        digest.update(block)
                temporary.flush()
                with gzip.open(stage, "rb") as saved:
                    if hashlib.file_digest(saved, "sha256").digest() != digest.digest():
                        raise ValueError(f"Search archive failed verification: {path}")
                savings = (path.stat().st_blocks - stage.stat().st_blocks) * 512
                if savings > 0:
                    os.fsync(temporary.fileno())
                    stage.replace(archive)
                    path.unlink()
                return max(0, savings)
            finally:
                stage.unlink(missing_ok=True)


def retained_revisions(dist, edition):
    delivered = dist / edition.parent.name / edition.name
    try:
        stamp = json.loads((delivered / "authored-build.json").read_text())
        active = {Path(name).parent.name for name in stamp["requiredFiles"]
                  if (dist / name).parent.parent == edition and Path(name).name == INDEX_NAME}
        if len(active) != 1:
            return None
        for bootstrap in delivered.glob("snapshot.*.json"):
            metadata = json.loads(bootstrap.read_text())["iclr"]
            active.add(metadata["revision"])
        return active if all(REVISION.fullmatch(revision) for revision in active) else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


def compact_edition(dist, edition, *, apply=False):
    active = retained_revisions(dist, edition)
    if not active:
        return 0, 0, 0
    indexes = chunks = savings = 0
    for revision in revision_directories(edition):
        if revision.name in active:
            continue
        search = revision / INDEX_NAME
        if search.is_file():
            size = archive_index(search) if apply else search.stat().st_blocks * 512
            indexes += size > 0
            savings += size
        count, size = archive_chunks(revision, apply=apply)
        chunks += count
        savings += size
    return indexes, chunks, savings


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dist", type=Path, default=ROOT / "web/dist")
    parser.add_argument("--apply", action="store_true", help="Verify and archive inactive indexes and detail chunks")
    args = parser.parse_args()
    dist = args.dist.resolve()
    def compact(edition):
        with edition_publication(dist, edition.parent.name, edition.name):
            return compact_edition(dist, edition, apply=args.apply)

    editions = sorted(path for path in (dist / "data").glob("*/20[0-9][0-9]") if path.is_dir())
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(compact, editions))
    indexes, chunks, savings = (sum(row[column] for row in results) for column in range(3))
    if args.apply:
        print(f"Archived {indexes:,} indexes and {chunks:,} detail chunks, saved {savings / 2**30:.2f} GiB")
    else:
        print(f"Eligible: {indexes:,} indexes and {chunks:,} detail chunks, up to {savings / 2**30:.2f} GiB before compression")


if __name__ == "__main__":
    main()
