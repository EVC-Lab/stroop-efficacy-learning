"""Process-scoped locks for local archive writes."""

import errno
import os
from contextlib import contextmanager


class FileLockBusy(OSError):
    """Another process holds the requested lock."""


@contextmanager
def lock_file(path):
    with path.open("a+b") as stream:
        stream.seek(0)
        try:
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            if exc.errno in {errno.EACCES, errno.EAGAIN, errno.EDEADLK}:
                raise FileLockBusy(path) from exc
            raise
        yield
