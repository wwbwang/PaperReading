"""Back up normalized PaperReading data and the raw inputs needed to rebuild the site."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import sys
import tarfile
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.backup_reviews import add_bytes, copy_and_hash
from scripts.paper_venues import valid_dataset
from scripts.raw_sources import source_bytes

CATALOG = "library/catalog.json"
RECEIPT = "paperreading-snapshot-backup.json"
DATA_FILE = re.compile(r"manifest\.json|papers\.jsonl|raw/(?:versions/)?[a-f0-9]{64}")
ICLR_FILE = re.compile(r"iclr202[67]/(?:manifest\.json|papers\.jsonl|papers\.csv|reviews\.csv|raw/papercopilot\.json)")


def paper_member(name):
    if name == CATALOG or ICLR_FILE.fullmatch(name):
        return True
    fields = name.split("/", 3)
    return (len(fields) == 4 and fields[0] == "library" and valid_dataset(*fields[1:3])
            and bool(DATA_FILE.fullmatch(fields[3])))


def read_checked(path, expected):
    content = path.read_bytes()
    if sha256(content).hexdigest() != expected:
        raise ValueError(f"Snapshot checksum mismatch: {path}")
    return content


def snapshot_members(root):
    """Read only files declared by the local catalog, using their original source digests."""
    catalog = (root / CATALOG).read_bytes()
    yield CATALOG, catalog
    for entry in json.loads(catalog)["datasets"]:
        venue, year = entry["venue"], entry["year"]
        if not valid_dataset(venue, year):
            raise ValueError(f"Invalid catalog edition: {venue}/{year}")
        directory = Path("library") / venue / str(year)
        mpath = directory / "manifest.json"
        manifest = read_checked(root / mpath, entry["manifest_sha256"])
        yield mpath.as_posix(), manifest
        info = json.loads(manifest)
        if info["status"] == "existing":
            native = Path(f"iclr{year}")
            if venue != "iclr" or year not in (2026, 2027) or info["local_path"] != native.name:
                raise ValueError("Unexpected native snapshot")
            raw_native = (root / native / "manifest.json").read_bytes()
            yield (native / "manifest.json").as_posix(), raw_native
            native_meta = json.loads(raw_native)
            for file in ("papers.jsonl", "papers.csv", "reviews.csv"):
                path = native / file
                yield path.as_posix(), read_checked(root / path, native_meta["output_sha256"][file])
            provenance = native_meta["provenance"]
            if provenance["source"] == "papercopilot":
                path = native / "raw/papercopilot.json"
                yield path.as_posix(), read_checked(root / path, provenance["sha256"])
        elif info["status"] == "available":
            path = directory / "papers.jsonl"
            yield path.as_posix(), read_checked(root / path, info["sha256"])
        for source in info.get("sources", []):
            if source["url"].startswith("https://api.crossref.org/"):
                path = directory / "raw" / sha256(source["url"].encode()).hexdigest()
                content = source_bytes(root / directory / "raw", source)
                if content is None:
                    raise ValueError(f"Crossref source missing for {venue}/{year}: {source['url']}")
                yield path.as_posix(), content
        versions = {}
        for source in info.get("retained_publication_sources", []):
            versions[source["sha256"]] = source
        for digest, source in versions.items():
            content = source_bytes(root / directory / "raw", source)
            if content is None:
                raise ValueError(f"Retained Crossref source missing for {venue}/{year}: {source['url']}")
            yield (directory / "raw" / "versions" / digest).as_posix(), content


def backup(root, output):
    output.parent.mkdir(parents=True, exist_ok=True)
    files = {}
    with tempfile.TemporaryDirectory(prefix=".paper-backup-", dir=output.parent) as temp:
        staged = Path(temp) / "snapshot.tar.gz"
        with tarfile.open(staged, "w:gz", compresslevel=3) as archive:
            for name, content in snapshot_members(root):
                if name in files or not paper_member(name):
                    raise ValueError(f"Unexpected snapshot path: {name}")
                files[name] = add_bytes(archive, name, content)
            if not any(name.endswith("papers.jsonl") for name in files):
                raise ValueError("No paper snapshots found")
            if sha256((root / CATALOG).read_bytes()).hexdigest() != files[CATALOG]:
                raise ValueError("Catalog changed during backup")
            add_bytes(archive, RECEIPT, json.dumps({"version": 1, "files": files}, indent=2).encode())
        staged.replace(output)
    return len(files)


def restore(source, destination):
    if destination.exists() or destination.is_symlink():
        raise FileExistsError(f"Restore destination already exists: {destination}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".paper-restore-", dir=destination.parent) as temp:
        staged = Path(temp) / "snapshot"
        staged.mkdir()
        files, receipt = {}, None
        with tarfile.open(source, "r|gz") as archive:
            for member in archive:
                if not member.isfile() or receipt is not None or member.name in files:
                    raise ValueError(f"Unexpected archive member: {member.name}")
                with archive.extractfile(member) as stream:
                    if member.name == RECEIPT:
                        receipt = json.load(stream)
                    elif paper_member(member.name):
                        target = staged / member.name
                        target.parent.mkdir(parents=True, exist_ok=True)
                        with target.open("xb") as output:
                            files[member.name] = copy_and_hash(stream, output)
                    else:
                        raise ValueError(f"Unexpected snapshot path: {member.name}")
        if not isinstance(receipt, dict) or receipt.get("version") != 1 or receipt.get("files") != files:
            raise ValueError("Paper archive failed receipt verification")
        expected = {name for name, _ in snapshot_members(staged)}
        if expected != files.keys() or not any(name.endswith("papers.jsonl") for name in expected):
            raise ValueError("Paper archive does not match the edition catalog")
        staged.rename(destination)
    return len(files)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    commands = parser.add_subparsers(dest="command", required=True)
    create = commands.add_parser("create")
    create.add_argument("archive", type=Path)
    recover = commands.add_parser("restore")
    recover.add_argument("archive", type=Path)
    recover.add_argument("destination", type=Path)
    args = parser.parse_args()
    if args.command == "create":
        count = backup(args.root.resolve(), args.archive.absolute())
    else:
        count = restore(args.archive.resolve(), args.destination.absolute())
    print(f"{count} snapshot and source files verified", flush=True)


if __name__ == "__main__":
    main()
