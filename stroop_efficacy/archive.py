"""实验员登记和采集端场次查询所用的归档规则。"""

import json
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from .session_data import read_session_snapshot

MODES = {"formal": "正式采集", "pilot": "预测试", "quick": "快跑"}
STATUS = {
    "running": "未完成",
    "completed": "已完成",
    "interrupted": "已中断",
    "error": "异常结束",
    "recovery": "当前文件待恢复",
    "unverified": "未完成，需核对文件",
    "legacy": "旧版，状态未记录",
}
SNAPSHOT_STATUS = {
    "current": "当前快照已校验",
    "previous": "可恢复上一份快照",
    "unreadable": "无可校验快照",
    "legacy": "旧版未提供校验信息",
}
PENDING_FORMAL_PREFIX = ".pending-formal-"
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


def is_session_directory(path):
    return not path.name.startswith(PENDING_FORMAL_PREFIX) and path.is_dir()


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


def _version_label(meta):
    commit = meta.get("代码版本")
    if isinstance(commit, str) and commit and commit != "unknown":
        return commit
    return str(meta.get("版本") or "")


def describe_session(directory, code, mode):
    encoded_plan = re.fullmatch(r"p([1-9][0-9]*)-[0-9a-f]{32}", directory.name)
    directory_plan = int(encoded_plan[1]) if mode == "formal" and encoded_plan else None

    def matches_archive(meta):
        plan = meta.get("计划采集场次")
        return (
            meta.get("会话编号") == directory.name
            and meta.get("被试编号") == code
            and meta.get("运行模式") == mode
            and (
                directory_plan is None or (type(plan) is int and plan == directory_plan)
            )
        )

    meta, recovered = read_session_snapshot(directory, matches_meta=matches_archive)
    meta = meta or {}
    meta_plan = meta.get("计划采集场次")
    if type(meta_plan) is not int or meta_plan < 1:
        meta_plan = None
    status = meta.get("会话状态", "unverified")
    if not isinstance(status, str) or status not in STATUS:
        status = "unverified"
    schedule = meta.get("正式调度")
    sequence = schedule.get("来源序列") if isinstance(schedule, dict) else None
    return ArchiveEntry(
        code,
        mode,
        directory.name,
        "recovery" if recovered else status,
        meta.get("完整区段数", "—"),
        str(meta.get("会话开始时间") or ""),
        str(meta.get("会话结束时间") or "") if not recovered else "",
        directory,
        "previous" if recovered else ("current" if meta else "unreadable"),
        _version_label(meta),
        directory_plan if directory_plan is not None else meta_plan,
        str(meta.get("采集阶段") or ""),
        meta.get("第三轮练习完成") is True,
        meta.get("正式任务已确认") is True,
        status,
        sequence if sequence in ("A", "B") else "",
    )


def list_sessions(root, code=""):
    """按参与者目录缩小范围，旧目录通过旧版元数据识别。"""
    root = Path(root)
    if not root.is_dir():
        return []
    entries = []
    for directory in root.iterdir():
        if not directory.is_dir():
            continue
        mode = directory.name
        if mode in MODES:
            for subject in directory.iterdir():
                if subject.is_dir() and (
                    not code or subject.name.casefold() == code.casefold()
                ):
                    entries.extend(
                        describe_session(path, subject.name, mode)
                        for path in subject.iterdir()
                        if is_session_directory(path)
                    )
        else:
            try:
                meta = json.loads((directory / "meta.json").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if not isinstance(meta, dict):
                continue
            prior_code = str(meta.get("被试编号", ""))
            if prior_code and (not code or prior_code.casefold() == code.casefold()):
                entries.append(
                    ArchiveEntry(
                        prior_code,
                        "legacy",
                        str(meta.get("会话编号", "—")),
                        "legacy",
                        meta.get("完整区段数", "—"),
                        str(meta.get("会话开始时间") or ""),
                        str(meta.get("会话结束时间") or ""),
                        directory,
                        "legacy",
                        _version_label(meta),
                    )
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
