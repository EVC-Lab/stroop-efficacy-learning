"""Best-effort startup breadcrumbs, isolated from participant/session files."""

import re
from contextlib import contextmanager, suppress
from contextvars import ContextVar
from datetime import datetime, timezone
from platform import python_version
from uuid import uuid4

_CURRENT = ContextVar("startup_log", default=None)
_KEEP = 20
_LOG_NAME = re.compile(r"startup-[0-9]{8}T[0-9]{12}Z-[0-9a-f]{32}\.log")


def _version(value):
    if isinstance(value, str) and re.fullmatch(
        r"[0-9]+\.[0-9]+\.[0-9]+(?:-[A-Za-z0-9.-]+)?", value
    ):
        return value
    return "unknown"


def _write(event):
    stream = _CURRENT.get()
    if stream is not None:
        try:
            now = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
            stream.write(f"{now} {event}\n")
            # A blocked native call may never return or run Python cleanup.
            stream.flush()
        except OSError:
            _CURRENT.set(None)


@contextmanager
def startup_log(folder, mode, build, psychopy_version):
    """One file per operator action, including actions without a session."""
    try:
        folder.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        path = folder / f"startup-{stamp}-{uuid4().hex}.log"
        stream = path.open("x", encoding="ascii")
    except OSError:
        stream = None

    token = _CURRENT.set(stream)
    try:
        if stream is not None:
            kind = build["package_kind"] if build else "source"
            if kind not in ("source", "bundle", "local_psychopy"):
                kind = "unknown"
            if mode not in ("device_check", "formal", "rehearsal", "quick"):
                mode = "unknown"
            release = _version(build.get("release_version")) if build else "unpackaged"
            _write(
                f"mode={mode} package_kind={kind} release_version={release} "
                f"python={python_version()} psychopy={_version(psychopy_version)}"
            )
            with suppress(OSError):
                older = sorted(
                    (
                        entry
                        for entry in folder.iterdir()
                        if entry != path and _LOG_NAME.fullmatch(entry.name)
                    ),
                    reverse=True,
                )
                for old in older[_KEEP - 1 :]:
                    with suppress(OSError):
                        old.unlink()
        yield
    finally:
        _CURRENT.reset(token)
        if stream is not None:
            with suppress(OSError):
                stream.close()


@contextmanager
def startup_stage(name):
    """Use literal stage names only; never log arguments, results or exceptions."""
    _write(f"{name} begin")
    try:
        yield
    except BaseException:
        _write(f"{name} error")
        raise
    _write(f"{name} end")


def startup_call(name, function, *args, **kwargs):
    with startup_stage(name):
        return function(*args, **kwargs)
