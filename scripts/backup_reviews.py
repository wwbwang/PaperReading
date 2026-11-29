"""Create or restore a portable backup of PaperReading's local public review caches."""

import argparse
from contextlib import closing
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import re
import sqlite3
import sys
import tarfile
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.openreview_tracks import REVIEW_VENUES
from scripts.review_text import review_directory, timestamp

DATABASE = "review_text.sqlite3"
MANIFEST = "manifest.json"
LEGACY = re.compile(r"review_text/[A-Za-z0-9_-]{1,100}\.json")


def cache_dirs(root):
    for year in range(2000, 2100):
        for venue in REVIEW_VENUES:
            yield review_directory(root, venue, year)


def copy_and_hash(source, output):
    digest = sha256()
    for block in iter(lambda: source.read(1 << 20), b""):
        digest.update(block)
        if output is not None:
            output.write(block)
    return digest.hexdigest()


def add_bytes(archive, name, content):
    info = tarfile.TarInfo(name)
    info.size = len(content)
    archive.addfile(info, BytesIO(content))
    return sha256(content).hexdigest()


def check_database(file):
    with closing(sqlite3.connect(file.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
        if db.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
            raise ValueError(f"Invalid SQLite database: {file.name}")
        return db.execute("SELECT count(*) FROM reviews").fetchone()[0]


def backup(root, output):
    output.parent.mkdir(parents=True, exist_ok=True)
    manifest = {"version": 1, "created_at": timestamp(), "files": {}, "sqlite_rows": {}}
    with tempfile.TemporaryDirectory(dir=output.parent, prefix=".review-backup-") as directory:
        stage = Path(directory)
        with tarfile.open(stage / "backup.tar.gz", "w:gz", compresslevel=3) as archive:
            for folder in cache_dirs(root):
                database = folder / DATABASE
                if database.is_file():
                    name = database.relative_to(root).as_posix()
                    copy = stage / DATABASE
                    # SQLite's backup API includes committed WAL pages while the service is running.
                    with (closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as source,
                          closing(sqlite3.connect(copy)) as target):
                        source.backup(target, pages=4096)
                    manifest["sqlite_rows"][name] = check_database(copy)
                    with copy.open("rb") as stream:
                        manifest["files"][name] = copy_and_hash(stream, None)
                    archive.add(copy, arcname=name, recursive=False)
                    copy.unlink()
                for path in sorted((folder / "review_text").glob("*.json")):
                    name = path.relative_to(root).as_posix()
                    if LEGACY.fullmatch(path.relative_to(folder).as_posix()):
                        manifest["files"][name] = add_bytes(archive, name, path.read_bytes())
            if not manifest["files"]:
                raise ValueError("No local review caches found")
            add_bytes(archive, MANIFEST, json.dumps(manifest, ensure_ascii=False, indent=2).encode())
        (stage / "backup.tar.gz").replace(output)
    return manifest


def restore(source, destination):
    if destination.exists() or destination.is_symlink():
        raise FileExistsError(f"Restore destination already exists: {destination}")
    allowed = {path.relative_to(destination).as_posix() for path in cache_dirs(destination)}
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination.parent, prefix=".review-restore-") as directory:
        stage = Path(directory) / "restored"
        stage.mkdir()
        hashes, counts = {}, {}
        manifest = None
        with tarfile.open(source, "r|gz") as archive:
            for member in archive:
                if not member.isfile() or manifest is not None or member.name in hashes:
                    raise ValueError(f"Unexpected backup member: {member.name}")
                with archive.extractfile(member) as stream:
                    if member.name == MANIFEST:
                        manifest = json.load(stream)
                        continue
                    path = Path(member.name)
                    parent = path.parent.as_posix()
                    database = path.name == DATABASE and parent in allowed and path.as_posix() == member.name
                    legacy = (path.parent.parent.as_posix() in allowed
                              and LEGACY.fullmatch(f"{path.parent.name}/{path.name}")
                              and path.as_posix() == member.name)
                    if not (database or legacy):
                        raise ValueError(f"Unexpected review cache path: {member.name}")
                    dest = stage / path
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    with dest.open("xb") as output:
                        hashes[member.name] = copy_and_hash(stream, output)
                    if database:
                        counts[member.name] = check_database(dest)
        if (not isinstance(manifest, dict) or manifest.get("version") != 1 or not hashes
                or hashes != manifest.get("files") or counts != manifest.get("sqlite_rows")):
            raise ValueError("Review backup failed manifest verification")
        stage.rename(destination)
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT, help="Repository containing review caches")
    commands = parser.add_subparsers(dest="command", required=True)
    create = commands.add_parser("create")
    create.add_argument("archive", type=Path)
    recover = commands.add_parser("restore")
    recover.add_argument("archive", type=Path)
    recover.add_argument("destination", type=Path, help="New directory to restore into")
    args = parser.parse_args()
    if args.command == "create":
        manifest = backup(args.root.resolve(), args.archive.resolve())
    else:
        manifest = restore(args.archive.resolve(), args.destination.absolute())
    print(f'{len(manifest["files"])} files; {len(manifest["sqlite_rows"])} SQLite databases; '
          f'{sum(manifest["sqlite_rows"].values()):,} SQLite review cache entries', flush=True)


if __name__ == "__main__":
    main()
