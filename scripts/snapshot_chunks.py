"""Reuse byte-identical, immutable detail chunks without retiring snapshot URLs."""

import argparse
from collections import defaultdict
import errno
import gzip
import hashlib
import os
from pathlib import Path
import re
from stat import S_ISREG
from uuid import uuid4


REVISION = re.compile(r"[0-9a-f]{64}")
CHUNK = re.compile(r"[0-9a-f]{1,2}\.json(?:\.gz)?")
RAW_CHUNK = re.compile(r"[0-9a-f]{1,2}\.json")


def revision_directories(edition):
    if edition.is_dir():
        return [p for p in edition.iterdir() if REVISION.fullmatch(p.name) and p.is_dir() and not p.is_symlink()]
    return []


def file_version(stat):
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns


def replace_with_link(source, dest, source_stat, dest_stat):
    """Stage the replacement on the same filesystem and keep the destination name."""
    stage = dest.with_name(f".chunk-link-{uuid4().hex}.tmp")
    try:
        os.link(source, stage, follow_symlinks=False)
        if file_version(stage.lstat()) != file_version(source_stat) or file_version(dest.lstat()) != file_version(dest_stat):
            return False
        stage.replace(dest)
        return True
    except OSError as exc:
        if exc.errno in {errno.ENOENT, errno.EMLINK, errno.EXDEV, errno.EOPNOTSUPP}:
            return False
        raise
    finally:
        stage.unlink(missing_ok=True)


def deduplicate_chunks(revisions, *, apply=False, targets=None):
    groups = defaultdict(list)
    chunks = {}
    for revision in revisions:
        for path in revision.iterdir():
            if CHUNK.fullmatch(path.name) and S_ISREG((stat := path.lstat()).st_mode):
                chunks[path] = stat
    mtimes = {path: stat.st_mtime_ns for path, stat in chunks.items()}
    for path, stat in chunks.items():
        raw = path.with_suffix("") if path.suffix == ".gz" else path
        zipped_mtime = mtimes.get(raw.with_suffix(".json.gz"))
        # Keep a stale variant stale until the builder regenerates it from its raw file.
        if raw in mtimes and zipped_mtime is not None and zipped_mtime < mtimes[raw]:
            continue
        groups[path.name, stat.st_dev, stat.st_size].append((path, stat))
    files = saved = 0
    for (name, _, _), group in sorted(groups.items()):
        if len(group) < 2:
            continue
        canonical = {}
        fingerprints = {}
        # Older raw files and newer compressed files keep valid gzip variants valid.
        mtime_order = -1 if name.endswith(".gz") else 1
        for path, stat in sorted(group, key=lambda item: (targets is not None and item[0].parent in targets,
                                                          mtime_order * item[1].st_mtime_ns)):
            version = file_version(stat)
            try:
                if version not in fingerprints:
                    with path.open("rb") as stream:
                        if file_version(os.fstat(stream.fileno())) != version:
                            continue
                        fingerprints[version] = hashlib.sha256(stream.read()).digest()
            except FileNotFoundError:
                continue
            digest = fingerprints[version]
            source, source_stat = canonical.setdefault(digest, (path, stat))
            if file_version(source_stat) == version or (targets is not None and path.parent not in targets):
                continue
            if name.endswith(".gz") and source_stat.st_mtime_ns < mtimes.get(path.with_suffix(""), 0):
                continue
            if not apply or replace_with_link(source, path, source_stat, stat):
                mtimes[path] = source_stat.st_mtime_ns
                files += 1
                if stat.st_nlink == 1:
                    saved += stat.st_blocks * 512
    return files, saved


def reuse_latest_chunks(assets, edition):
    revisions = revision_directories(edition)
    if revisions:
        latest = max(revisions, key=lambda path: path.stat().st_mtime_ns)
        deduplicate_chunks([latest, assets], apply=True, targets={assets})


def archive_chunks(revision, *, apply=False):
    """Drop redundant raw files only after verifying their gzip representation."""
    archived = saved = 0
    for path in revision.iterdir():
        if not RAW_CHUNK.fullmatch(path.name) or path.is_symlink():
            continue
        zipped = path.with_suffix(".json.gz")
        if zipped.is_symlink():
            continue
        try:
            with path.open("rb") as raw, zipped.open("rb") as compressed:
                source = os.fstat(raw.fileno())
                variant = os.fstat(compressed.fileno())
                with gzip.GzipFile(fileobj=compressed) as decoded:
                    if hashlib.file_digest(raw, "sha256").digest() != hashlib.file_digest(decoded, "sha256").digest():
                        continue
            if file_version(path.lstat()) != file_version(source) or file_version(zipped.lstat()) != file_version(variant):
                continue
            if apply:
                path.unlink()
            archived += 1
            if source.st_nlink == 1:
                saved += source.st_blocks * 512
        except (FileNotFoundError, IsADirectoryError, EOFError, gzip.BadGzipFile):
            continue
    return archived, saved


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=Path(__file__).resolve().parents[1] / "web/dist/data")
    parser.add_argument("--edition", nargs="+", metavar="VENUE/YEAR")
    parser.add_argument("--apply", action="store_true", help="Share storage for identical files in place")
    args = parser.parse_args()
    if args.edition and any(not re.fullmatch(r"[a-z0-9-]+/20\d{2}", key) for key in args.edition):
        parser.error("Invalid edition")
    editions = [args.data / key for key in args.edition] if args.edition else sorted(args.data.glob("*/20[0-9][0-9]"))
    total = files = 0
    for edition in editions:
        count, size = deduplicate_chunks(revision_directories(edition), apply=args.apply)
        if count:
            print(f"{edition.parent.name}/{edition.name}: {count:,} chunks, {size / 2**20:,.1f} MiB", flush=True)
        total += size
        files += count
    print(f"{'Shared' if args.apply else 'Eligible'}: {files:,} chunks, {total / 2**20:,.1f} MiB", flush=True)


if __name__ == "__main__":
    main()
