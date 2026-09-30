import fcntl
from contextlib import contextmanager


@contextmanager
def inference_owner(archive):
    with (archive.root / "inference.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError("Another inference controller owns this archive") from None
        try:
            yield
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)
