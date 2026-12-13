"""Verified, offline v7 behavioral handoff. Never copy a project directory."""

from __future__ import annotations

import csv
import hashlib
import json
import os
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime
from io import StringIO
from pathlib import Path
from tempfile import NamedTemporaryFile
from zipfile import ZIP_DEFLATED, BadZipFile, ZipFile

from .archive import (
    COLLECTION_MODE,
    archived_session,
    participant_code,
    planned_session_index,
    scan_participant_directory,
)
from .design import CFG
from .formal_progress import StageUnavailable, lock_formal_run
from .registration import history_owners
from .session_data import EXPORT_VERSION, RECOVERY_FILE, TABLE_FIELDS

SNAPSHOT_FILES = ("meta.json", *TABLE_FIELDS)
MANIFEST = "manifest.json"


# Reject metadata outside the v7 behavioral contract rather than forwarding it.
_META_FIELDS = frozenset(
    """
    session_id export_version rt_unit settings_sha256 participant_code run_mode
    session_status started_at finished_at sequence_assignment sequence_group
    scored_interval_count interrupted_interval_count completed_interval_count
    total_points mean_points_per_scored_interval mean_trials_per_scored_interval
    yoke_mean_correct_per_s main_schedule points_per_correct response_window_options_s
    main_stimulus_presented_counts main_stimulus_responded_counts app_version
    package_kind build_info code_commit entrypoint_sha256 module_sha256 settings
    keyboard_backend refresh_hz frame_period_s runtime_environment orphan_trials
    batch_id session_owner_tag plan_index stage third_practice_completed
    main_confirmed tables
    """.split()
)
_COLORS = frozenset(CFG["KEYS"])
_DIGEST_FIELDS = {"path", "sha256"}
_BUILD_FIELDS = frozenset(
    """
    schema_version bundle_version source_commit entrypoint_sha256 module_sha256
    python_version psychopy_version target_platform target_machine built_at
    package_kind pyinstaller_version
    """.split()
)


def _object(value, fields):
    return isinstance(value, dict) and value.keys() <= fields


def _scalar_fields(value, fields, *, nested=frozenset()):
    return _object(value, fields) and all(
        not isinstance(item, (dict, list))
        for key, item in value.items()
        if key not in nested
    )


def _objects(value, fields):
    return isinstance(value, list) and all(
        _scalar_fields(item, fields) for item in value
    )


def _simple_list(value):
    if isinstance(value, list):
        return all(_simple_list(item) for item in value)
    return not isinstance(value, dict)


def _eligible_metadata(meta):
    nested = {
        "main_schedule",
        "settings",
        "main_stimulus_presented_counts",
        "main_stimulus_responded_counts",
        "build_info",
        "module_sha256",
        "runtime_environment",
        "orphan_trials",
        "tables",
        "response_window_options_s",
    }
    if not _scalar_fields(meta, _META_FIELDS, nested=nested):
        return False
    settings = meta.get("settings", {})
    if not _object(settings, {field.lower() for field in CFG}):
        return False
    for key, values in settings.items():
        if key in {"keys", "word", "color_rgb"}:
            if not _object(values, _COLORS):
                return False
            if key == "color_rgb":
                if not all(_simple_list(x) for x in values.values()):
                    return False
            elif not all(isinstance(x, str) for x in values.values()):
                return False
        elif not _simple_list(values):
            return False
    for key in ("main_stimulus_presented_counts", "main_stimulus_responded_counts"):
        counts = meta.get(key, {})
        if not _object(counts, _COLORS) or not all(
            _scalar_fields(values, _COLORS) for values in counts.values()
        ):
            return False
    schedule = meta.get("main_schedule", {})
    if not _object(
        schedule,
        {
            "version",
            "source_commit",
            "sequence",
            "efficacy_probability_source",
            "response_windows_s",
            "scheduled_sources",
            "block_end_intervals",
            "probes",
        },
    ) or not all(
        _simple_list(value) for key, value in schedule.items() if key != "probes"
    ):
        return False
    if not _objects(schedule.get("probes", []), {"after_interval_index", "probe_type"}):
        return False
    build = meta.get("build_info")
    return (
        _simple_list(meta.get("response_window_options_s"))
        and (
            build is None
            or (
                _scalar_fields(build, _BUILD_FIELDS, nested={"module_sha256"})
                and _objects(build.get("module_sha256", []), _DIGEST_FIELDS)
            )
        )
        and _objects(meta.get("module_sha256", []), _DIGEST_FIELDS)
        and _scalar_fields(
            meta.get("runtime_environment", {}), {"python", "psychopy", "psychtoolbox"}
        )
        and _objects(meta.get("orphan_trials", []), set(TABLE_FIELDS["trials.csv"]))
        and _object(meta.get("tables"), {"intervals", "trials", "probes"})
        and all(
            _scalar_fields(record, {"sha256", "row_count"})
            for record in meta["tables"].values()
        )
    )


def _eligible_tables(meta, files):
    """Keep only fixed-width rows belonging to this exact session."""
    words = set(meta.get("settings", {}).get("word", {}).values())
    for row in meta.get("orphan_trials", []):
        if (
            row.get("session_id") != meta["session_id"]
            or row.get("participant_code") != meta["participant_code"]
            or row.get("word") not in words
        ):
            return False
    for name in TABLE_FIELDS:
        with StringIO(files[name].decode("utf-8-sig"), newline="") as text:
            for row in csv.DictReader(text, strict=True):
                if (
                    None in row
                    or None in row.values()
                    or row["session_id"] != meta["session_id"]
                    or row["participant_code"] != meta["participant_code"]
                    or (
                        name == "trials.csv"
                        and row["word"] not in words | {"color_patch"}
                    )
                ):
                    return False
    return True


class HandoffError(OSError):
    """A handoff could not be prepared or verified."""


def _json_bytes(value):
    return (json.dumps(value, sort_keys=True, indent=2) + "\n").encode("utf-8")


def _digest(data):
    return hashlib.sha256(data).hexdigest()


@dataclass(frozen=True)
class HandoffSession:
    participant_code: str
    session_id: str
    stage: str
    session_status: str
    snapshot: str
    files: dict[str, bytes]

    def manifest_record(self):
        digests = {name: _digest(self.files[name]) for name in SNAPSHOT_FILES}
        return {
            "participant_code": self.participant_code,
            "session_id": self.session_id,
            "stage": self.stage,
            "session_status": self.session_status,
            "snapshot": self.snapshot,
            "snapshot_sha256": _digest(_json_bytes(digests)),
            "files_sha256": digests,
        }


@dataclass(frozen=True)
class BatchHandoff:
    source_root: Path
    batch_id: str
    day: date
    sessions: tuple[HandoffSession, ...]
    skipped: Counter[str]


def _local_day(stamp):
    try:
        value = datetime.fromisoformat(stamp)
        if value.tzinfo is not None:
            return value.astimezone().date()
    except (TypeError, ValueError, OverflowError):
        pass
    return None


def collect_handoff(batch, day):
    """Capture verified bytes while the corresponding collection lock is held."""
    batch.verify(writable=False)
    root = batch.root / COLLECTION_MODE
    owners = history_owners(batch)
    skipped = Counter()
    sessions = {}
    if root.is_symlink():
        raise HandoffError("采集目录必须是实际目录。")
    if not root.exists():
        return BatchHandoff(batch.project.root, batch.id, day, (), skipped)

    for subject in sorted(root.iterdir()):
        if not subject.is_dir() or subject.is_symlink():
            continue
        code = subject.name
        try:
            if participant_code(code) != code:
                continue
            paths, directory_owner = scan_participant_directory(
                subject, COLLECTION_MODE
            )
        except ValueError:
            continue
        except OSError:
            skipped["unreadable_directory"] += 1
            continue
        for path in sorted(paths):
            if path.is_symlink() or any(
                (path / name).is_symlink() for name in (*SNAPSHOT_FILES, RECOVERY_FILE)
            ):
                skipped["unreadable"] += 1
                continue
            if not owners.get(code) or directory_owner != owners[code]:
                skipped["owner_unverified"] += 1
                continue
            try:
                with lock_formal_run(
                    batch.root, code, planned_session_index(path.name)
                ):
                    snapshot, state, _ = archived_session(
                        path,
                        code,
                        COLLECTION_MODE,
                        registered_owner=owners[code],
                    )
            except StageUnavailable:
                skipped["busy"] += 1
                continue
            except OSError:
                skipped["unreadable"] += 1
                continue
            if snapshot is None:
                skipped[state] += 1
                continue
            meta, files = snapshot
            if meta.get("batch_id") != batch.id:
                skipped["wrong_batch"] += 1
                continue
            collected_on = _local_day(meta.get("started_at"))
            if collected_on is None:
                skipped["unknown_date"] += 1
                continue
            if collected_on != day:
                continue
            if meta["session_status"] == "running":
                skipped["unfinished"] += 1
                continue
            if not _eligible_metadata(meta) or not _eligible_tables(meta, files):
                skipped["invalid_payload"] += 1
                continue
            item = HandoffSession(
                code, path.name, meta["stage"], meta["session_status"], state, files
            )
            if path.name in sessions:
                raise HandoffError("发现重复的会话编号，未导出。请先核对批次归档。")
            sessions[path.name] = item
    return BatchHandoff(
        batch.project.root, batch.id, day, tuple(sessions.values()), skipped
    )


def _check_archive(path, expected_digests):
    with ZipFile(path) as archive:
        names = archive.namelist()
        if len(names) != len(expected_digests) or set(names) != set(expected_digests):
            raise HandoffError("U 盘回读校验失败：文件清单不一致。")
        for name, expected in expected_digests.items():
            with archive.open(name) as stream:
                if hashlib.file_digest(stream, "sha256").hexdigest() != expected:
                    raise HandoffError("U 盘回读校验失败：文件摘要不一致。")


def destination_identity(destination):
    """Capture the selected directory identity across confirmation and copying."""
    stat = Path(destination).stat()
    return stat.st_dev, stat.st_ino


def write_handoff(handoff, destination, *, expected_identity=None):
    """Publish a verified ZIP without replacing any existing package."""
    if not handoff.sessions:
        raise HandoffError("当前选择没有可导出的场次。")
    destination = Path(destination).resolve(strict=True)
    if not destination.is_dir() or destination.is_relative_to(
        handoff.source_root.resolve()
    ):
        raise HandoffError("请选择采集项目之外的 U 盘目录。")

    identity = destination_identity(destination)
    if expected_identity is not None and identity != expected_identity:
        raise HandoffError("目标目录已变化。请重新选择 U 盘并确认。")

    records = [session.manifest_record() for session in handoff.sessions]
    manifest = {
        "handoff_version": 1,
        "export_version": EXPORT_VERSION,
        "batch_id": handoff.batch_id,
        "local_date": handoff.day.isoformat(),
        "sessions": records,
    }
    manifest_bytes = _json_bytes(manifest)
    payload = {MANIFEST: manifest_bytes}
    for session in handoff.sessions:
        for name in SNAPSHOT_FILES:
            payload[f"{session.session_id}/{name}"] = session.files[name]
    digests = {name: _digest(data) for name, data in payload.items()}

    # Reserving a new folder is atomic on FAT as well as local file systems.
    package = destination / (
        f"stroop_{handoff.batch_id[:8]}_{handoff.day.isoformat()}_{digests[MANIFEST][:12]}"
    )
    final = package / "behavior.zip"
    try:
        package.mkdir()
    except FileExistsError:
        try:
            _check_archive(final, digests)
            if destination_identity(destination) != identity:
                raise HandoffError("目标目录已变化。")
        except (OSError, BadZipFile, RuntimeError, EOFError, ValueError) as exc:
            raise HandoffError(
                "目标已有同名目录，但 ZIP 未通过校验。请保留原包，选择另一个 U 盘目录后重试。"
            ) from exc
        return final, True

    temporary = None
    try:
        with NamedTemporaryFile(suffix=".partial", dir=package, delete=False) as stream:
            temporary = Path(stream.name)
            with ZipFile(stream, "w", compression=ZIP_DEFLATED) as archive:
                for name, data in payload.items():
                    archive.writestr(name, data)
            stream.flush()
            os.fsync(stream.fileno())
        _check_archive(temporary, digests)
        if destination_identity(destination) != identity:
            raise HandoffError("目标目录已变化。")
        if final.exists() or final.is_symlink():
            raise HandoffError("目标文件已存在，未覆盖。")
        temporary.rename(final)
    except (OSError, BadZipFile, RuntimeError, EOFError, ValueError) as exc:
        try:
            if destination_identity(destination) == identity:
                if temporary is not None:
                    temporary.unlink(missing_ok=True)
                package.rmdir()
        except OSError:
            pass
        raise HandoffError(
            "U 盘未完成写入或回读。请检查连接、写保护和剩余空间后重试。"
        ) from exc
    return final, False
