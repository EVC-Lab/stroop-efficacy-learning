"""会话文件的写入、刺激计数和代码版本记录。"""

import csv
import hashlib
import json
import os
import subprocess
from collections import Counter
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from time import sleep
from zipfile import BadZipFile, ZipFile


from .instructions import INSTRUCTIONS_RESOURCE, verify_instruction_digest


EXPORT_VERSION = 8
RECOVERY_FILE = ".previous.zip"

# Map runtime row keys to the ordered English CSV headers.
_CSV_COLUMNS = {
    "trials.csv": {
        "被试": "participant_code",
        "组别": "sequence_group",
        "阶段": "phase",
        "区段": "interval_index",
        "区段内序号": "trial_index_in_interval",
        "窗口s": "response_window_s",
        "区段内开始时刻s": "trial_onset_in_interval_s",
        "目标翻屏时刻s": "trial_onset_s",
        "作答截止时刻s": "response_deadline_s",
        "按键时刻s": "key_press_time_s",
        "条件": "condition",
        "词": "word",
        "墨色": "ink_color",
        "正确键": "correct_key",
        "反应键": "response_key",
        "正确": "correct",
        "试次中断": "trial_interrupted",
        "反应时": "rt_s",
        "过快": "too_fast",
        "会话编号": "session_id",
        "组块": "block_index",
        "试次编号": "trial_index",
        "作答状态": "response_status",
        "可作答时长s": "available_response_time_s",
    },
    "intervals.csv": {
        "被试": "participant_code",
        "组别": "sequence_group",
        "阶段": "phase",
        "区段": "interval_index",
        "窗口s": "response_window_s",
        "作答窗用时s": "response_window_elapsed_s",
        "注视翻屏时刻s": "fixation_onset_s",
        "区段开始时刻s": "interval_onset_s",
        "区段截止时刻s": "interval_deadline_s",
        "反馈翻屏时刻s": "feedback_onset_s",
        "反馈结束时刻s": "feedback_offset_s",
        "反馈延迟s": "feedback_delay_s",
        "反馈时长s": "feedback_duration_s",
        "中断阶段": "interruption_stage",
        "中断时刻s": "interruption_time_s",
        "反馈中断": "feedback_interrupted",
        "试次数": "trial_count",
        "正确数": "correct_count",
        "正确率": "accuracy",
        "一致比例": "congruent_proportion",
        "效能概率": "efficacy_probability",
        "效能类型": "scheduled_source",
        "得分来源": "reward_source",
        "区段得分": "interval_points",
        "累计得分": "cumulative_points",
        "会话编号": "session_id",
        "组块": "block_index",
        "区段状态": "interval_status",
        "作答数": "response_count",
        "截止未答数": "timeout_count",
    },
    "probes.csv": {
        "被试": "participant_code",
        "组别": "sequence_group",
        "探针类型": "probe_type",
        "插入位置": "after_interval_index",
        "滑块起点": "slider_start",
        "评价值": "rating",
        "用时s": "probe_duration_s",
        "累计得分": "cumulative_points",
        "会话编号": "session_id",
        "阶段": "phase",
        "组块": "block_index",
        "区段": "interval_index",
        "探测编号": "probe_index",
    },
}
TABLE_FIELDS = {name: tuple(columns.values()) for name, columns in _CSV_COLUMNS.items()}


def trial_response_fields(response, pressed_at, onset, deadline, interrupted):
    """保留按键时间差的秒制精度，并标记缺失的原因。"""
    rt = None if pressed_at is None else pressed_at - onset
    if onset >= deadline:
        status = "late_onset"
    else:
        status = (
            "responded" if response else ("interrupted" if interrupted else "timeout")
        )
    return dict(
        按键时刻s=("" if pressed_at is None else pressed_at),
        反应键=response,
        反应时=("" if rt is None else rt),
        过快=("" if rt is None else int(rt < 0.25)),
        作答状态=status,
        可作答时长s=max(0.0, deadline - onset),
    )


def parameter_hash(settings):
    """对完整运行参数的规范 JSON 生成可复核摘要。"""
    encoded = json.dumps(
        settings, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def code_version(entrypoint, *, git_timeout=2, instruction_sha256=None):
    """记录入口、模块和指导语的摘要，离开 Git 仓库也可核对运行版本。"""
    from .runtime import bundled_build_info, is_frozen

    build_info = bundled_build_info()
    if build_info is not None and is_frozen():
        if instruction_sha256 is not None:
            verify_instruction_digest(build_info["module_sha256"], instruction_sha256)
        return (
            build_info["source_commit"],
            build_info["entrypoint_sha256"],
            build_info["module_sha256"],
        )

    path = Path(entrypoint).resolve()
    task_directory = Path(__file__).resolve().parent
    project_root = task_directory.parent
    entrypoint_key = path.relative_to(project_root).as_posix()
    modules = sorted(
        module
        for directory in (task_directory, project_root / "ui")
        for module in directory.glob("*.py")
    )
    source_paths = [path, *modules]
    hashes = {
        p.relative_to(project_root).as_posix(): hashlib.sha256(
            p.read_bytes()
        ).hexdigest()
        for p in source_paths
    }
    source_hash = hashes.pop(entrypoint_key)
    hashes[INSTRUCTIONS_RESOURCE] = (
        instruction_sha256
        if instruction_sha256 is not None
        else hashlib.sha256(
            (project_root / INSTRUCTIONS_RESOURCE).read_bytes()
        ).hexdigest()
    )
    if build_info is not None:
        commit = build_info["source_commit"]
        if (
            source_hash != build_info["entrypoint_sha256"]
            or hashes != build_info["module_sha256"]
        ):
            commit += "-dirty"
        return commit, source_hash, hashes

    relative_paths = [entrypoint_key, *hashes]

    def git(*args):
        return subprocess.check_output(
            ["git", *args],
            cwd=project_root,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=git_timeout,
            env={**os.environ, "GIT_CONFIG_COUNT": "0"},
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ).strip()

    try:
        git("ls-files", "--error-unmatch", "--", *relative_paths)
        commit = git("rev-parse", "HEAD")
        if git("status", "--porcelain", "--", *relative_paths):
            commit += "-dirty"
    except (OSError, subprocess.SubprocessError):
        commit = "unknown"
    return commit, source_hash, hashes


_EXPORT_ENUMS = {
    "组别": {"正向": "A", "反向": "B"},
    "中断阶段": {
        "": "",
        "注视中": "fixation",
        "作答中": "response",
        "题间空屏": "inter_trial_blank",
        "反馈前": "pre_feedback",
        "反馈中": "feedback",
    },
    "得分来源": {"": "", "表现": "performance", "抽取": "random"},
}


def _export_value(field, value, row):
    if field in _EXPORT_ENUMS:
        return _EXPORT_ENUMS[field][value]
    if field == "词" and row.get("条件") == "mapping" and value == "色块":
        return "color_patch"
    return value


def _export_row(row, columns, *, csv_output=False):
    record = {}
    for field, value in row.items():
        value = _export_value(field, value, row)
        if csv_output and field.endswith("时刻s") and isinstance(value, float):
            value = f"{value:.6f}"
        record[columns[field]] = value
    return record


def export_orphan_trial(row):
    """Use JSON null for missing trial values without rounding timestamps."""
    record = _export_row(row, _CSV_COLUMNS["trials.csv"])
    return {field: None if value == "" else value for field, value in record.items()}


def stimulus_counts(rows, inks, words):
    """Count all configured ink/word combinations using color IDs as keys."""
    counts = Counter((r["墨色"], r["词"]) for r in rows)
    return {
        ink: {color: counts[ink, word] for color, word in words.items()} for ink in inks
    }


def checked_snapshot(read_file):
    """Validate the export version and each CSV digest, header, and row count."""
    try:
        files = {"meta.json": read_file("meta.json")}
        meta = json.loads(files["meta.json"])
        if not isinstance(meta, dict) or (
            type(meta.get("export_version")) is not int
            or meta["export_version"] != EXPORT_VERSION
        ):
            return None
        for name, fields in TABLE_FIELDS.items():
            contents = read_file(name)
            summary = meta["tables"][Path(name).stem]
            if hashlib.sha256(contents).hexdigest() != summary["sha256"]:
                return None
            with StringIO(contents.decode("utf-8-sig"), newline="") as stream:
                reader = csv.reader(stream, strict=True)
                if (
                    tuple(next(reader, ())) != fields
                    or sum(1 for _ in reader) != summary["row_count"]
                ):
                    return None
            files[name] = contents
        return meta, files
    except (
        OSError,
        ValueError,
        TypeError,
        KeyError,
        RuntimeError,
        BadZipFile,
        csv.Error,
    ):
        return None


def read_verified_snapshot(directory, *, matches_snapshot=None):
    """Return validated metadata and the CSV bytes from a single snapshot."""
    current = checked_snapshot(lambda name: (directory / name).read_bytes())
    if current and (matches_snapshot is None or matches_snapshot(*current)):
        return current, False
    try:
        with ZipFile(directory / RECOVERY_FILE) as archive:
            previous = checked_snapshot(archive.read)
    except (OSError, BadZipFile):
        previous = None
    if previous and (matches_snapshot is None or matches_snapshot(*previous)):
        return previous, True
    return None, False


def read_session_snapshot(directory, *, matches_meta=None):
    """先查当前快照，校验或身份核对失败时查上一份。"""
    snapshot, recovered = read_verified_snapshot(
        directory,
        matches_snapshot=(lambda meta, _: matches_meta(meta))
        if matches_meta is not None
        else None,
    )
    return (snapshot[0] if snapshot is not None else None), recovered


def _replace_snapshot_file(source, destination):
    # MoveFileEx can report access denied as well as a sharing violation if a
    # Windows reader temporarily holds the target without delete sharing.
    for delay in (0.01, 0.02, 0.04, 0.08, 0.16):
        try:
            os.replace(source, destination)
        except PermissionError as exc:
            if getattr(exc, "winerror", None) not in (5, 32, 33):
                raise
            sleep(delay)
        else:
            return
    os.replace(source, destination)


def write_snapshot(outdir, tables, meta):
    # 各文件写完整后逐个替换，最后发布元数据供读者校验同一快照。
    outdir = Path(outdir)
    with TemporaryDirectory(prefix=".save-", dir=outdir) as staging:
        staged_files = []
        summaries = {}
        for fname, rows in tables:
            columns = _CSV_COLUMNS[fname]
            staged = Path(staging) / fname
            with staged.open("w", newline="", encoding="utf-8-sig") as fh:
                writer = csv.DictWriter(fh, fieldnames=TABLE_FIELDS[fname])
                writer.writeheader()
                writer.writerows(
                    _export_row(row, columns, csv_output=True) for row in rows
                )
                fh.flush()
                os.fsync(fh.fileno())
            staged_files.append(staged)
            summaries[Path(fname).stem] = {
                "row_count": len(rows),
                "sha256": hashlib.sha256(staged.read_bytes()).hexdigest(),
            }

        staged_meta = Path(staging) / "meta.json"
        with staged_meta.open("w", encoding="utf-8") as fh:
            json.dump(
                {**meta, "export_version": EXPORT_VERSION, "tables": summaries},
                fh,
                ensure_ascii=False,
                indent=2,
            )
            fh.flush()
            os.fsync(fh.fileno())

        # 先发布上一份完整快照。即使进程在逐表替换期间退出，仍可校验并读取它。
        current = checked_snapshot(lambda name: (outdir / name).read_bytes())
        if current:
            backup = Path(staging) / RECOVERY_FILE
            with backup.open("w+b") as fh:
                with ZipFile(fh, "w") as archive:
                    for name, contents in current[1].items():
                        archive.writestr(name, contents)
                fh.flush()
                os.fsync(fh.fileno())
            _replace_snapshot_file(backup, outdir / RECOVERY_FILE)
        for staged in (*staged_files, staged_meta):
            _replace_snapshot_file(staged, outdir / staged.name)
