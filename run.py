"""使用 PsychoPy 启动色词 Stroop 行为任务。"""

import traceback
from contextlib import ExitStack, nullcontext
from dataclasses import dataclass, replace
from pathlib import Path
from tempfile import TemporaryFile

from stroop_efficacy.archive import (
    MODES,
    REHEARSAL_MODE,
    participant_code,
    performance_first,
)
from stroop_efficacy.collection import project_change
from stroop_efficacy.device_check import check_devices
from stroop_efficacy.experiment import SessionInterrupted, StroopEfficacyExp
from stroop_efficacy.formal_progress import (
    FormalRun,
    lock_formal_run,
    participant_progress,
)
from stroop_efficacy.registration import require_registered_code
from stroop_efficacy.rehearsal import rehearsal_direction, require_rehearsal_owner
from stroop_efficacy.startup_log import startup_call
from stroop_efficacy.timing import open_timed_keyboard
from ui.collection import CollectionSettings
from ui.operator import run_operator_panel

ENTRYPOINT = Path(__file__).resolve()


@dataclass(frozen=True)
class SessionResult:
    status: str
    path: Path | None = None
    detail: str = ""
    save_failed: bool = False


def run_registered(info, mode, archive_root, keyboard, *, formal_run=None):
    """运行一场实验，收回设备并返回任务结果。"""
    exp = None
    detail = ""
    save_failed = False
    verified_completion = False
    try:
        with ExitStack() as cleanup:
            cleanup.callback(startup_call, "ptb.stop", keyboard.stop)
            exp = startup_call(
                "task.prepare",
                StroopEfficacyExp,
                info,
                keyboard=keyboard,
                entrypoint=ENTRYPOINT,
                mode=mode,
                archive_root=archive_root,
                formal_run=formal_run,
            )
            cleanup.callback(startup_call, "window.close", exp.win.close)
            exp.run()
    except SessionInterrupted:
        pass
    except (Exception, KeyboardInterrupt) as exc:
        traceback.print_exc()
        detail = f"{type(exc).__name__}：{exc}"
        if exp is None:
            return SessionResult("startup_failed", detail=f"无法启动实验窗口。{detail}")
        try:
            archive_status = (
                exp.restore_published_formal_state() if formal_run is not None else None
            )
            verified_completion = archive_status == "completed"
            if archive_status == "unverified":
                save_failed = True
                detail += "\n当前存档无法核验，已保留原始快照供核对。"
            elif not verified_completion:
                exp.finish("error")
        except (Exception, KeyboardInterrupt):
            save_failed = True
            traceback.print_exc()
        if exp.outdir is not None:
            try:
                log = "".join(traceback.format_exception(exc))
                (exp.outdir / "error.log").write_text(log, encoding="utf-8")
            except OSError:
                traceback.print_exc()
    status = "error" if detail and not verified_completion else exp.session_status
    return SessionResult(status, exp.outdir, detail, save_failed)


def start_session(
    info,
    mode,
    archive_root,
    *,
    plan=None,
    stage=None,
    retry=None,
    new_plan=False,
    batch=None,
):
    """登记页的启动入口。在打开实验窗前重新检查存档与前置条件。"""
    if mode not in MODES:
        return SessionResult("startup_failed", detail="请选择有效的运行模式。")
    try:
        code = participant_code(info.get("被试编号", ""))
        info = {**info, "被试编号": code}
        if mode == "quick":
            return _start_registered(info, mode, archive_root)
        request = FormalRun(plan, stage)
        if mode == REHEARSAL_MODE:
            if request.plan != 1 or new_plan:
                raise ValueError(
                    "每次内部演练只有一个计划场次。请通过「新建演练」另开。"
                )
            owner = require_rehearsal_owner(archive_root, code)
            info["漂移方向"] = rehearsal_direction(code)
        else:
            if batch is not None:
                archive_root = batch.root
            owner = require_registered_code(batch or archive_root, code)
        with ExitStack() as active:
            gate = project_change(batch.project) if batch is not None else nullcontext()
            with gate:
                active.enter_context(
                    lock_formal_run(archive_root, code, request.plan, mode=mode)
                )
            participant = participant_progress(archive_root, code, mode=mode)
            if new_plan and (
                stage != "prac1" or participant.next_retest_plan() != plan
            ):
                return SessionResult(
                    "startup_failed",
                    detail="场次进度已更新。请先核对登记页，再安排复测。",
                )
            progress = participant.for_plan(request.plan)
            direction = str(info.get("漂移方向", "自动")).strip()
            sequence = "B" if performance_first(code, direction) else "A"
            reason = progress.blocked_reason(request.stage, sequence=sequence)
            if reason:
                return SessionResult("startup_failed", detail=reason)
            if (
                stage == "main"
                and progress.has_unfinished_attempt(stage)
                and retry != "retry_main"
            ):
                return SessionResult(
                    "startup_failed",
                    detail="该任务已有中断记录，请核对进度并确认重跑后再启动。",
                )
            if mode != REHEARSAL_MODE:
                owner = require_registered_code(
                    batch or archive_root, code, prepare_archive=True
                )
            return _start_registered(
                info,
                mode,
                archive_root,
                formal_run=replace(
                    request,
                    archive_owner=owner,
                    batch_id=batch.id if batch else None,
                ),
            )
    except (OSError, ValueError) as exc:
        return SessionResult("startup_failed", detail=f"无法开始该阶段。{exc}")


def _start_registered(info, mode, archive_root, *, formal_run=None):
    destination = archive_root / mode / info["被试编号"]
    try:
        destination.mkdir(parents=True, exist_ok=True)
        with TemporaryFile(dir=destination) as probe:
            probe.write(b"ok")
            probe.flush()
    except OSError as exc:
        return SessionResult(
            "startup_failed",
            detail=f"保存位置不可写。请检查磁盘空间和目录权限后重试。\n{destination}\n{exc}",
        )
    try:
        keyboard = open_timed_keyboard()
    except (ImportError, OSError, RuntimeError) as exc:
        return SessionResult(
            "startup_failed",
            detail=f"无法初始化 PTB 键盘。请检查当前 PsychoPy 环境后重试。\n{exc}",
        )
    return run_registered(info, mode, archive_root, keyboard, formal_run=formal_run)


def launch_experiment():
    """保持实验员窗口开启，直至实验员关闭。"""
    from stroop_efficacy.runtime import display_version

    run_operator_panel(
        None,
        start_session=start_session,
        collection=CollectionSettings(),
        check_devices=check_devices,
        version=display_version(ENTRYPOINT),
    )


def main():
    import sys

    if "--bundle-smoke-test" in sys.argv:
        from stroop_efficacy.runtime import bundle_smoke_test

        bundle_smoke_test()
        return

    from stroop_efficacy.runtime import bundled_build_info, is_frozen

    if is_frozen():
        try:
            bundled_build_info(required=True)
        except RuntimeError:
            from PyQt6 import QtWidgets
            from psychopy.gui.qtgui import ensureQtApp

            ensureQtApp()
            QtWidgets.QMessageBox.critical(
                None,
                "完整 Bundle 无法启动",
                "程序包构建清单缺失或无效。请重新下载并完整解压发行包。",
            )
            raise SystemExit(1) from None
    launch_experiment()


if __name__ == "__main__":
    main()
