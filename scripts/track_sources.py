"""Checksums and upload dates of public, versioned raw OpenReview snapshots."""
from dataclasses import dataclass

REPOSITORY = "https://huggingface.co/datasets/latkes/ai-research-index-iclr-openreview"
REVISION = "4c9e09931a7814d7500630ffd064b74f1c01bcf3"


@dataclass(frozen=True)
class TrackArchive:
    filename: str
    venue: str
    year: int
    track: str
    maximum: int
    date: str
    sha256: str

    @property
    def url(self):
        return f"{REPOSITORY}/blob/{REVISION}/raw/{self.filename}.jsonl"


ARCHIVES = {a.filename: a for a in [
    TrackArchive("icml2026", "icml", 2026, "Conference", 6, "2026-08-09T07:07:23+00:00",
                 "66881c07526d6d3a1283f0e720df6fe5e2965502c02739ef008299aeff75bf90"),
    TrackArchive("neurips2025", "neurips", 2025, "Conference", 6, "2026-08-09T07:08:29+00:00",
                 "f7300ff0cb7b54bdb53ae1b7cb126d7ff7b91245d9367f5e9c6a5aa996c836f1"),
    TrackArchive("icmlpos2025", "icml", 2025, "Position_Paper_Track", 5, "2026-08-10T14:12:22+00:00",
                 "60689fe45be419f1539a8d94f62a7cbcb1e7eaaa2f2530720b4264effac1ae73"),
    TrackArchive("icmlpos2026", "icml", 2026, "Position_Paper_Track", 6, "2026-08-10T15:32:30+00:00",
                 "81092999f335021fe62df09144c7dd9edf84f37595b575d52b0f0cba4d7bf96c"),
    TrackArchive("neuripsdb2025", "neurips", 2025, "Datasets_and_Benchmarks_Track", 6, "2026-08-10T14:12:29+00:00",
                 "3d04c514c6e4010c4f415ffbb2b983ffa1bf6bf1d33d5b83d27441f36e6d6e16"),
    TrackArchive("neuripspos2025", "neurips", 2025, "Position_Paper_Track", 10, "2026-08-10T14:28:14+00:00",
                 "af7d70b9964504a82e63ddac1b990f0e11c2e5e2811937d86dea968fa9b13553"),
]}
