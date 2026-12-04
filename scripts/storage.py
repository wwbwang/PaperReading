"""File publication primitives shared by the catalog and web service."""
import fcntl
from contextlib import contextmanager
from pathlib import Path
from tempfile import NamedTemporaryFile


@contextmanager
def file_lock(path, *, shared=False):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as lock:
        fcntl.flock(lock, fcntl.LOCK_SH if shared else fcntl.LOCK_EX)
        yield


@contextmanager
def atomic_text(path):
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                            prefix=path.name + ".", suffix=".tmp", delete=False) as stream:
        staged = Path(stream.name)
        try:
            yield stream
            stream.close()
            staged.replace(path)
        finally:
            staged.unlink(missing_ok=True)
