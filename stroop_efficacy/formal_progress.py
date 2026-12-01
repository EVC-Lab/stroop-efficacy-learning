"""正式采集前置条件、归档进度与同一计划场次的运行锁。"""

import errno
import os
from collections import Counter
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

from .archive import (
    FORMAL_RUN_STAGES,
    PRACTICE_STAGES,
    describe_session,
    is_session_directory,
    participant_code,
)


PRACTICE_BUTTON_LABELS = {"prac1": "按键", "prac2": "字色", "prac3": "连续作答"}
STAGE_LABELS = {
    "prac1": "颜色与按键",
    "prac2": "判断字色",
    "prac3": "连续作答与来源反馈",
    "main": "正式任务",
}


class StageUnavailable(ValueError):
    """登记信息或已保存进度不允许启动所选阶段。"""


@dataclass(frozen=True)
class FormalRun:
    plan: int
    stage: str
    archive_owner: str | None = field(default=None, repr=False)

    def __post_init__(self):
        if type(self.plan) is not int or self.plan < 1:
            raise StageUnavailable("计划采集场次须为正整数。")
        if self.stage not in FORMAL_RUN_STAGES:
            raise StageUnavailable("请选择有效的采集阶段。")


@dataclass
class FormalProgress:
    completed: Counter = field(default_factory=Counter)
    attempted: set = field(default_factory=set)
    recovery_needed: bool = False
    third_recovery_pending: bool = False
    main_recovery_pending: bool = False
    unreadable_plan: bool = False
    confirmed_sequences: set[str] = field(default_factory=set)

    def archive_problem(self):
        if self.unreadable_plan:
            return "该计划场次有无法校验的存档。请先在「查找场次」核对。"
        if self.main_recovery_pending:
            return "任务存档只读到上一份快照，最新进度待核对。请在「查找场次」核对。"
        if self.third_recovery_pending and not self.completed["prac3"]:
            return (
                "第三轮练习存档只读到上一份快照，最新进度待核对。请在「查找场次」核对。"
            )
        return ""

    def blocked_reason(self, stage, *, sequence=None):
        archive_problem = self.archive_problem()
        if archive_problem:
            return archive_problem
        if self.completed["main"]:
            return "本计划场次的正式任务已完成。"
        if "main" in self.attempted:
            if stage == "main":
                return self.sequence_conflict(sequence)
            return "本计划场次已进入正式任务，练习阶段已结束。"
        for previous in PRACTICE_STAGES:
            if previous == stage:
                break
            if not self.completed[previous]:
                return f"请先完成「{PRACTICE_BUTTON_LABELS[previous]}」。"
        if stage == "prac3" and self.completed[stage]:
            return f"本场次已完成「{PRACTICE_BUTTON_LABELS[stage]}」。"
        if stage == "main":
            return self.sequence_conflict(sequence)
        return ""

    def sequence_conflict(self, sequence):
        if len(self.confirmed_sequences) > 1:
            return "该计划场次有不同序列的任务记录。请先在「查找场次」核对。"
        if (
            sequence
            and self.confirmed_sequences
            and sequence not in self.confirmed_sequences
        ):
            assigned = next(iter(self.confirmed_sequences))
            return f"该计划场次已用序列 {assigned} 启动。请选择序列 {assigned} 后重跑。"
        return ""

    def retry_action(self, stage):
        if (
            stage in ("prac3", "main")
            and stage in self.attempted
            and not self.completed[stage]
        ):
            return f"retry_{stage}"
        return None

    def summary(self, *, sequence=None, start_label="开始正式任务"):
        lines = []
        for stage, label in STAGE_LABELS.items():
            count = self.completed[stage]
            if stage in ("prac1", "prac2"):
                state = f"已完成 {count} 次" if count else "尚未完成"
            else:
                state = "已完成" if count else "尚未完成"
            if not count:
                if stage in ("prac1", "prac2") and "main" in self.attempted:
                    state = "完成次数待核对"
                elif stage == "prac3" and self.third_recovery_pending:
                    state = "完成状态待核对"
                elif stage in self.attempted:
                    state = "有未完成记录"
            lines.append(f"{label} · {state}")
        next_practice = next(
            (stage for stage in PRACTICE_STAGES if not self.completed[stage]), None
        )
        start_prompt = f"下一步：选择「{start_label}」"
        if self.completed["main"]:
            next_step = self.blocked_reason("main")
        elif "main" in self.attempted:
            next_step = f"{start_prompt}，核对并确认重跑。"
        elif next_practice:
            next_step = (
                f"下一步：在「练习」中选择「{PRACTICE_BUTTON_LABELS[next_practice]}」。"
            )
        else:
            next_step = f"{start_prompt}，进入正式任务确认页。"
        conflict = self.sequence_conflict(None if self.completed["main"] else sequence)
        if conflict:
            next_step = conflict
        archive_problem = self.archive_problem()
        if archive_problem:
            if conflict:
                lines.append(conflict)
            next_step = archive_problem
        if self.recovery_needed:
            lines.append("有记录使用上一份已校验快照，可在「查找场次」核对。")
        return "\n".join([*lines, next_step])


@dataclass
class ParticipantProgress:
    plans: dict[int, FormalProgress] = field(default_factory=dict)

    def for_plan(self, plan):
        return self.plans.get(plan, FormalProgress())

    def _pending_plans(self):
        return sorted(
            number
            for number, progress in self.plans.items()
            if not progress.completed["main"]
            or progress.archive_problem()
            or progress.sequence_conflict(None)
        )

    def plan_candidates(self):
        return self._pending_plans() or [max(self.plans, default=1)]

    def next_retest_plan(self):
        if not self.plans or self._pending_plans():
            return None
        return max(self.plans) + 1


def participant_progress(root, code, *, mode="formal"):
    """Read the participant's verified saves for plans in one collection mode."""
    participant = ParticipantProgress()
    normalized = participant_code(code)
    directory = Path(root) / mode / normalized
    if not directory.exists():
        return participant
    for path in directory.iterdir():
        if not is_session_directory(path, mode):
            continue
        entry = describe_session(path, normalized, mode)
        progress = participant.plans.setdefault(entry.planned_session, FormalProgress())
        if entry.snapshot == "unreadable":
            progress.unreadable_plan = True
            continue
        main_completed = (
            entry.stage == "main"
            and entry.verified_status == "completed"
            and entry.third_completed
            and entry.main_confirmed
        )
        if entry.snapshot == "previous":
            progress.recovery_needed = True
            if entry.stage == "main" and not main_completed:
                progress.main_recovery_pending = True
            elif entry.stage == "prac3" and not entry.third_completed:
                progress.third_recovery_pending = True
        if entry.stage in PRACTICE_STAGES:
            progress.attempted.add(entry.stage)
            if entry.verified_status == "completed":
                if entry.stage == "prac3":
                    progress.completed["prac3"] = 1
                else:
                    progress.completed[entry.stage] += 1
        elif entry.stage == "main":
            if entry.third_completed:
                progress.completed["prac3"] = 1
            elif not entry.main_confirmed:
                progress.attempted.add("prac3")
            if entry.main_confirmed:
                progress.attempted.add("main")
                if entry.sequence:
                    progress.confirmed_sequences.add(entry.sequence)
            if main_completed:
                progress.completed["main"] = 1
    return participant


def formal_progress(root, code, plan, *, mode="formal"):
    return participant_progress(root, code, mode=mode).for_plan(plan)


@contextmanager
def lock_formal_run(root, code, plan, *, mode="formal"):
    """由操作系统持锁，窗口退出或进程中止时随文件关闭释放。"""
    directory = Path(root) / f".{mode}-locks" / participant_code(code)
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / f"{plan}.lock").open("a+b") as lock:
        lock.seek(0)
        try:
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            if exc.errno in {errno.EACCES, errno.EAGAIN, errno.EDEADLK}:
                raise StageUnavailable(
                    "该被试的计划场次正在另一个窗口中运行。"
                ) from exc
            raise
        yield
