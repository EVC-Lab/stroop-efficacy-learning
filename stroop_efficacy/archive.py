"""实验员登记和采集端场次查询所用的归档规则。"""

import csv
import hashlib
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from io import StringIO
from pathlib import Path
from uuid import uuid4

from .design import practice_probes
from .session_data import read_verified_snapshot
from .session_summary import SessionSummary, summarize_session

COLLECTION_MODE = "formal"
REHEARSAL_MODE = "rehearsal"
STAGED_MODES = (COLLECTION_MODE, REHEARSAL_MODE)
MODES = {
    COLLECTION_MODE: "参与者采集",
    REHEARSAL_MODE: "内部演练",
    "quick": "快跑",
}
PRACTICE_STAGES = ("prac1", "prac2", "prac3")
FORMAL_RUN_STAGES = (*PRACTICE_STAGES, "main")
STATUS = {
    "running": "未完成",
    "completed": "已完成",
    "interrupted": "已中断",
    "error": "异常结束",
    "recovery": "当前文件待恢复",
    "unverified": "未完成，需核对文件",
}
SNAPSHOT_STATUS = {
    "current": "当前快照已校验",
    "previous": "可恢复上一份快照",
    "unreadable": "无可校验快照",
    "owner_unverified": "归属待核对",
}
# None indicates that a registry lookup was attempted but found no verifiable owner.
_UNCHECKED_OWNER = object()
_UNSCANNED_DIRECTORY = object()
PENDING_FORMAL_PREFIX = ".pending-formal-"
ARCHIVE_OWNER_PREFIX = ".registration-owner-"
SESSION_OWNER_FIELD = "session_owner_tag"
RESERVED_CODES = {"CON", "PRN", "AUX", "NUL"} | {
    f"{prefix}{i}" for prefix in ("COM", "LPT") for i in range(1, 10)
}


def participant_code(value):
    code = str(value).strip()
    if (
        not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,31}", code)
        or code.upper() in RESERVED_CODES
    ):
        raise ValueError(
            "编码须以字母或数字开头，使用 1–32 位字母、数字、连字符或下划线。"
        )
    return code.upper()


def new_session_id(plan=None):
    suffix = uuid4().hex
    return suffix if plan is None else f"p{plan}-{suffix}"


def planned_session_index(session_id):
    """Return the plan encoded in a staged session directory name."""
    match = re.fullmatch(r"p([1-9][0-9]*)-[0-9a-f]{32}", session_id)
    return int(match[1]) if match else None


def is_session_directory(path, mode):
    if mode in STAGED_MODES:
        return planned_session_index(path.name) is not None and path.is_dir()
    return bool(re.fullmatch(r"[0-9a-f]{32}", path.name)) and path.is_dir()


def archive_owner(entries):
    """Return the token of the participant directory's unique valid marker."""
    markers = [
        entry for entry in entries if entry.name.startswith(ARCHIVE_OWNER_PREFIX)
    ]
    if not markers:
        return None
    if len(markers) == 1:
        marker = markers[0]
        token = marker.name.removeprefix(ARCHIVE_OWNER_PREFIX)
        if (
            re.fullmatch(r"[0-9a-f]{32}", token)
            and marker.is_file()
            and not marker.is_symlink()
        ):
            return token
    raise ValueError("参与者目录的归属标记无法校验。")


def _verified_directory_owner(entries):
    """Use the current scan; a missing or ambiguous owner cannot validate a save."""
    try:
        return archive_owner(entries)
    except (FileNotFoundError, ValueError):
        return None


def scan_participant_directory(directory, mode):
    """Find sessions and their shared owner in one scan, never across refreshes."""
    children = list(directory.iterdir())
    paths = [path for path in children if is_session_directory(path, mode)]
    owner = (
        _verified_directory_owner(children) if paths and mode in STAGED_MODES else None
    )
    return paths, owner


def session_owner_tag(owner, session_id):
    """Bind the snapshot to its own session without exporting the directory token."""
    return hashlib.sha256(f"{owner}:{session_id}".encode("ascii")).hexdigest()


def performance_first(code, direction="自动"):
    if direction.startswith("自动"):
        digits = re.findall(r"\d", code)
        return bool(digits) and int(digits[-1]) % 2 == 0
    return direction == "反向"


@dataclass(frozen=True)
class ArchiveEntry:
    code: str
    mode: str
    session_id: str
    status: str
    completed: int | str
    started_at: str
    finished_at: str
    path: Path
    snapshot: str
    version: str
    planned_session: int | None = None
    stage: str = ""
    third_completed: bool = False
    main_confirmed: bool = False
    verified_status: str = ""
    sequence: str = ""
    summary: SessionSummary | None = None


def _version_label(meta):
    commit = meta.get("code_commit")
    if isinstance(commit, str) and commit and commit != "unknown":
        return commit
    return str(meta.get("app_version") or "")


def _sequence_label(meta):
    schedule = meta.get("main_schedule")
    sequence = schedule.get("sequence") if isinstance(schedule, dict) else None
    return sequence if sequence in ("A", "B") else ""


def _valid_formal_lifecycle(meta):
    stage = meta.get("stage")
    status = meta.get("session_status")
    third_completed = meta.get("third_practice_completed")
    confirmed = meta.get("main_confirmed")
    if (
        stage not in FORMAL_RUN_STAGES
        or status not in ("running", "completed", "interrupted", "error")
        or type(third_completed) is not bool
        or type(confirmed) is not bool
    ):
        return False
    if stage == "prac3":
        return not confirmed and (third_completed or status != "completed")
    if stage != "main":
        return not (third_completed or confirmed)
    if confirmed:
        return third_completed and bool(_sequence_label(meta))
    return status != "completed"


def _third_practice_probe_count(planned, probe_data, *, started, completed):
    """核对第三轮练习的滑块记录，返回已确认条数。

    已确认的记录须是计划的前若干道。只有区段完成后才能确认该题，
    若已开始后续区段，前一道计划中的题必须已经确认。
    """
    found = []
    with StringIO(probe_data.decode("utf-8-sig"), newline="") as stream:
        for row in csv.DictReader(stream):
            if row["phase"] == "prac3":
                found.append(
                    (
                        row["interval_index"],
                        row["after_interval_index"],
                        row["probe_type"],
                    )
                )
    expected = [(str(interval), str(interval), kind) for interval, kind in planned]
    required = sum(interval < started for interval, _ in planned)
    reachable = sum(interval <= completed for interval, _ in planned)
    if not required <= len(found) <= reachable or found != expected[: len(found)]:
        return None
    return len(found)


def _third_practice_interval_count(meta, interval_data, probe_data):
    settings = meta.get("settings")
    if not isinstance(settings, dict):
        return None
    try:
        planned = practice_probes(
            {
                "PRAC_WINDOWS": settings.get("prac_windows"),
                "PRAC_PROBES": settings.get("prac_probes"),
            }
        )
    except ValueError:
        return None
    expected = len(settings["prac_windows"])

    started = completed = 0
    with StringIO(interval_data.decode("utf-8-sig"), newline="") as stream:
        for started, row in enumerate(csv.DictReader(stream), start=1):
            if (
                started > expected
                or started != completed + 1
                or row["phase"] != "prac3"
                or row["interval_index"] != str(started)
                or row["interval_status"] not in ("completed", "interrupted")
            ):
                return None
            completed += row["interval_status"] == "completed"

    confirmed = _third_practice_probe_count(
        planned, probe_data, started=started, completed=completed
    )
    if confirmed is None:
        return None
    if meta["third_practice_completed"] != (
        completed == expected and confirmed == len(planned)
    ):
        return None
    return completed


def archived_session(
    directory,
    code,
    mode,
    *,
    registered_owner=_UNCHECKED_OWNER,
    directory_owner=_UNSCANNED_DIRECTORY,
):
    """Read one archive with its original ownership and lifecycle checks."""
    directory_plan = (
        planned_session_index(directory.name) if mode in STAGED_MODES else None
    )
    owner = owner_tag = None
    if directory_plan is not None:
        owner = directory_owner
        if owner is _UNSCANNED_DIRECTORY:
            try:
                owner = _verified_directory_owner(directory.parent.iterdir())
            except FileNotFoundError:
                owner = None
        if owner is not None:
            owner_tag = session_owner_tag(owner, directory.name)

    practice_intervals = None

    def matches_archive(meta, files):
        nonlocal practice_intervals
        if (
            meta.get("session_id") != directory.name
            or meta.get("participant_code") != code
            or meta.get("run_mode") != mode
        ):
            return False
        if mode not in STAGED_MODES:
            return True
        plan = meta.get("plan_index")
        if not (
            owner_tag is not None
            and meta.get(SESSION_OWNER_FIELD) == owner_tag
            and type(plan) is int
            and plan == directory_plan
            and _valid_formal_lifecycle(meta)
        ):
            return False
        if meta["stage"] == "prac3":
            practice_intervals = _third_practice_interval_count(
                meta, files["intervals.csv"], files["probes.csv"]
            )
            return practice_intervals is not None
        return True

    owner_unverified = registered_owner is not _UNCHECKED_OWNER and (
        registered_owner is None or owner != registered_owner
    )
    if owner_unverified:
        snapshot, recovered = None, False
        snapshot_status = "owner_unverified"
    else:
        snapshot, recovered = read_verified_snapshot(
            directory, matches_snapshot=matches_archive
        )
        snapshot_status = (
            "previous"
            if recovered
            else "current"
            if snapshot is not None
            else "unreadable"
        )
    return snapshot, snapshot_status, practice_intervals


def describe_session(
    directory,
    code,
    mode,
    *,
    include_summary=False,
    registered_owner=_UNCHECKED_OWNER,
    directory_owner=_UNSCANNED_DIRECTORY,
):
    snapshot, snapshot_status, practice_intervals = archived_session(
        directory,
        code,
        mode,
        registered_owner=registered_owner,
        directory_owner=directory_owner,
    )
    recovered = snapshot_status == "previous"
    directory_plan = (
        planned_session_index(directory.name) if mode in STAGED_MODES else None
    )
    meta, files = snapshot if snapshot is not None else ({}, {})
    status = meta.get("session_status", "unverified")
    if not isinstance(status, str) or status not in STATUS:
        status = "unverified"
    return ArchiveEntry(
        code,
        mode,
        directory.name,
        "recovery" if recovered else status,
        practice_intervals
        if practice_intervals is not None
        else meta.get("completed_interval_count", "—"),
        str(meta.get("started_at") or ""),
        str(meta.get("finished_at") or "") if not recovered else "",
        directory,
        snapshot_status,
        _version_label(meta),
        directory_plan,
        str(meta.get("stage") or ""),
        meta.get("third_practice_completed") is True,
        meta.get("main_confirmed") is True,
        status,
        _sequence_label(meta),
        summarize_session(files) if include_summary and snapshot is not None else None,
    )


def list_sessions(
    root,
    code="",
    *,
    registered_owner_for=None,
    mode_roots=None,
):
    """List archives, optionally checking staged ownership against the registry."""
    roots = dict.fromkeys(MODES, root) if mode_roots is None else mode_roots
    entries = []
    for mode, base in roots.items():
        directory = Path(base) / mode
        if not directory.is_dir():
            continue
        for subject in directory.iterdir():
            if subject.is_dir() and (
                not code or subject.name.casefold() == code.casefold()
            ):
                paths, directory_owner = scan_participant_directory(subject, mode)
                if not paths:
                    continue
                registered_owner = (
                    registered_owner_for(subject.name)
                    if registered_owner_for is not None and mode == COLLECTION_MODE
                    else _UNCHECKED_OWNER
                )
                entries.extend(
                    describe_session(
                        path,
                        subject.name,
                        mode,
                        registered_owner=registered_owner,
                        directory_owner=directory_owner,
                    )
                    for path in paths
                )

    def chronological_key(entry):
        try:
            stamp = datetime.fromisoformat(entry.started_at)
            if stamp.tzinfo is not None:
                return stamp.astimezone(timezone.utc), entry.session_id
        except (ValueError, TypeError, OverflowError):
            pass
        return datetime.min.replace(tzinfo=timezone.utc), entry.session_id

    return sorted(entries, key=chronological_key, reverse=True)
