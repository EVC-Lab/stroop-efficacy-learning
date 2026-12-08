"""用合成场次核查登记、模式隔离、场次查询和保存结果。"""

import argparse
import csv
import json
import os
import sys
from collections import Counter
from fractions import Fraction
from pathlib import Path
from shutil import copytree
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import run as launcher  # noqa: E402
from check_registration import issue_code, verify_registration  # noqa: E402
from check_timing import (
    SYNTHETIC_ARCHIVE_OWNER,
    ScriptedKeyboard,
    VirtualClock,
    VirtualStim,
)  # noqa: E402
from stroop_efficacy import archive, session_data  # noqa: E402
from stroop_efficacy import experiment as task  # noqa: E402
from stroop_efficacy import registration as registry  # noqa: E402
from stroop_efficacy.design import CFG, run_settings  # noqa: E402
from stroop_efficacy.formal_progress import (  # noqa: E402
    FormalRun,
    formal_progress,
    lock_formal_run,
    participant_progress,
)
from stroop_efficacy.rehearsal import (  # noqa: E402
    create_rehearsal,
    list_rehearsals,
    rehearsal_direction,
    require_rehearsal_owner,
)
from stroop_efficacy.runtime import DATA_DIR_ENV  # noqa: E402
from stroop_efficacy.session_data import (  # noqa: E402
    TABLE_FIELDS,
    read_session_snapshot,
    write_snapshot,
)
from ui import operator as operator_ui  # noqa: E402
from ui.session_result import performance_lines  # noqa: E402


CODE = "QA-SESSION-02"
INFO = {"被试编号": CODE, "漂移方向": "自动"}


def prepare_synthetic_archive(root, mode, code):
    subject = root / mode / code
    subject.mkdir(parents=True, exist_ok=True)
    (subject / f"{archive.ARCHIVE_OWNER_PREFIX}{SYNTHETIC_ARCHIVE_OWNER}").touch()


def verify_archive(root):
    for invalid in ("", "A/B", "..", "NUL", "姓名", "A" * 33):
        try:
            archive.participant_code(invalid)
        except ValueError:
            continue
        raise AssertionError(f"Accepted invalid code {invalid!r}")
    assert archive.participant_code(f"  {CODE.lower()}  ") == CODE
    assert archive.performance_first(CODE) and not archive.performance_first("S001")
    formal = run_settings("formal")
    assert (
        not formal["DEBUG_FAST"] and formal["FULLSCR"] and formal["N_INTERVALS"] == 288
    )
    fast = run_settings("quick")
    assert fast["DEBUG_FAST"] and not fast["FULLSCR"] and fast["N_INTERVALS"] == 12
    assert formal == CFG
    assert fast["PRAC_WINDOWS"] == (1.0, 1.0, 1.5, 2.0, 2.0, 1.5)
    assert fast["PRAC_PROBES"] == ((2, "efficacy"), (5, "reward"))
    assert fast["CALIBRATION_WINDOWS"] == (
        1.0,
        1.5,
        2.0,
        1.5,
        1.0,
        2.0,
        1.5,
        2.0,
        1.0,
        1.5,
    )
    assert launcher.start_session(INFO, "unsupported", root).status == "startup_failed"

    invalid_plan = launcher.start_session(INFO, "formal", root, plan=0, stage="prac1")
    assert invalid_plan.status == "startup_failed"
    assert "计划采集场次须为正整数" in invalid_plan.detail

    clock = VirtualClock()
    keyboard = ScriptedKeyboard(clock.getTime)
    window_sizes = []
    closed_windows = []
    startup_messages = []

    def make_text(window, text="", **settings):
        stim = VirtualStim(window, text, **settings)
        if settings.get("autoDraw"):
            startup_messages.append(stim)
        return stim

    def measure_frame_rate(*, infoMsg):
        assert infoMsg == ""
        splash = startup_messages[-1]
        assert splash.text == "正在测量屏幕刷新率，请稍候。"
        assert splash.font == CFG["FONT"] and splash.autoDraw
        return 1 / clock.frame_period

    def window_factory(**settings):
        window_sizes.append(settings["fullscr"])
        opened_at = clock.getTime()
        probe = False

        def mouse_visible(visible):
            nonlocal probe
            probe = visible

        def flip():
            nonlocal probe
            when = clock.flip()
            assert when - opened_at < 2400, "Synthetic operator run did not exit"
            if probe:
                probe = False
                keyboard.queue("right", when + 0.04)
                keyboard.queue("left", when + 0.08)
                keyboard.queue("space", when + 0.12)
            return when

        return SimpleNamespace(
            flip=flip,
            monitorFramePeriod=clock.frame_period,
            getActualFrameRate=measure_frame_rate,
            setMouseVisible=mouse_visible,
            close=lambda: closed_windows.append(True),
        )

    visual = SimpleNamespace(
        Window=window_factory,
        TextStim=make_text,
        Rect=VirtualStim,
        Line=VirtualStim,
        Circle=VirtualStim,
    )
    mouse = SimpleNamespace(getPressed=lambda: [False])

    def interrupted(exp, *_args, **_kwargs):
        exp.abort()

    def fail_on_end(_exp, message, **_kwargs):
        if message.endswith("按空格退出。"):
            raise RuntimeError("final screen failure")
        return "space"

    def fail_in_interval(exp, phase):
        exp.save()

        def respond(*_args):
            if exp.rows_trials:
                raise KeyboardInterrupt("response wait interrupted")
            clock.wait(0.10)
            return "d", clock.getTime(), None

        with patch.object(exp.timed_input, "wait_for_response", respond):
            exp.run_interval(0, 2.0, "performance", phase=phase)

    end_failure_code = "QA-END-FAIL"
    partial_codes = ("QA-PARTIAL-MAIN", "QA-PARTIAL-PRACTICE")
    for code in (CODE, *partial_codes):
        prepare_synthetic_archive(root, "formal", code)
    with (
        patch.object(task, "visual", visual),
        patch.object(task.psylog, "defaultClock", clock),
        patch.object(task.core, "getTime", clock.getTime),
        patch.object(task.core, "wait", clock.wait),
        patch.object(task, "MouseClass", return_value=mouse),
    ):
        custom_entrypoint = root / "external" / "run.py"
        with (
            patch.dict(os.environ, {DATA_DIR_ENV: ""}),
            patch.object(task, "code_version", return_value=("unknown", "", {})),
        ):
            quick_session = task.StroopEfficacyExp(
                INFO,
                keyboard=keyboard,
                entrypoint=custom_entrypoint,
                mode="quick",
            )
        assert quick_session.archive_root == custom_entrypoint.parent.resolve() / "data"
        assert quick_session.main_schedule.windows == (1.0,) * 12
        quick_session.win.close()
        with patch.object(quick_session, "save", side_effect=KeyboardInterrupt):
            try:
                quick_session.finish("completed")
            except KeyboardInterrupt:
                assert quick_session.session_status == "running"
                assert not quick_session.finished_at
            else:
                raise AssertionError("Terminal save interrupt was swallowed")
        with patch.object(task.StroopEfficacyExp, "wait_space", return_value="space"):
            result = launcher.run_registered(INFO, "quick", root, keyboard)
            assert result.status == "completed" and result.path
        with patch.object(task.StroopEfficacyExp, "wait_space", interrupted):
            result = launcher.run_registered(INFO, "quick", root, keyboard)
            assert result.status == "interrupted" and result.path
        with patch.object(
            task.StroopEfficacyExp,
            "wait_space",
            side_effect=RuntimeError("control failure"),
        ):
            result = launcher.run_registered(
                INFO,
                "formal",
                root,
                keyboard,
                formal_run=FormalRun(1, "prac1", archive_owner=SYNTHETIC_ARCHIVE_OWNER),
            )
            assert result.status == "error" and "control failure" in result.detail
        with patch.object(task.StroopEfficacyExp, "wait_space", fail_on_end):
            result = launcher.run_registered(
                {**INFO, "被试编号": end_failure_code}, "quick", root, keyboard
            )
            assert result.status == "error" and "final screen failure" in result.detail
        for code, phase in zip(partial_codes, ("main", "prac3"), strict=True):
            with patch.object(
                task.StroopEfficacyExp,
                "run",
                lambda exp, phase=phase: fail_in_interval(exp, phase),
            ):
                result = launcher.run_registered(
                    {**INFO, "被试编号": code},
                    "formal",
                    root,
                    keyboard,
                    formal_run=FormalRun(
                        1, phase, archive_owner=SYNTHETIC_ARCHIVE_OWNER
                    ),
                )
                assert (
                    result.status == "error"
                    and "response wait interrupted" in result.detail
                )
        with (
            patch.object(
                visual, "TextStim", side_effect=RuntimeError("window setup failed")
            ),
            patch.object(keyboard, "stop") as stop_keyboard,
        ):
            result = launcher.run_registered(
                INFO,
                "formal",
                root,
                keyboard,
                formal_run=FormalRun(1, "prac1", archive_owner=SYNTHETIC_ARCHIVE_OWNER),
            )
            assert result.status == "startup_failed" and result.path is None
            assert "window setup failed" in result.detail
            stop_keyboard.assert_called_once()
        assert window_sizes == [False, False, False, True, False, True, True, True]
        assert len(closed_windows) == 8
        verify_formal_protocol(root / "formal-check", keyboard)
        verify_rehearsal_protocol(root / "rehearsal-check", keyboard)
    assert all(not stim.autoDraw for stim in startup_messages)
    (end_failure,) = archive.list_sessions(root, end_failure_code)
    assert end_failure.status == "error" and end_failure.completed == 12
    for code, phase in zip(partial_codes, ("main", "prac3"), strict=True):
        (entry,) = archive.list_sessions(root, code)
        meta, recovered = read_session_snapshot(entry.path)
        assert not recovered and entry.status == "error" and entry.completed == 0
        assert meta["数据表"]["trials.csv"]["行数"] == 0
        assert meta["数据表"]["intervals.csv"]["行数"] == 0
        (unlinked,) = meta["异常未关联试次"]
        assert unlinked["阶段"] == phase and unlinked["区段"] == 1
        assert unlinked["反应键"] == "d" and unlinked["会话编号"] == entry.session_id
        for key in ("正式刺激呈现计数", "正式刺激作答计数"):
            assert sum(sum(words.values()) for words in meta[key].values()) == int(
                phase == "main"
            )
    entries = archive.list_sessions(root, CODE.lower())
    assert len({entry.session_id for entry in entries}) == 3
    assert archive.list_sessions(root, "QA-OTHER") == []
    assert sorted((entry.mode, entry.status, entry.completed) for entry in entries) == [
        ("formal", "error", 0),
        ("quick", "completed", 12),
        ("quick", "interrupted", 0),
    ]
    for entry in entries:
        assert entry.path == root / entry.mode / CODE / entry.session_id
        assert entry.started_at and entry.finished_at
        meta, recovered = read_session_snapshot(entry.path)
        assert not recovered and meta["会话编号"] == entry.session_id
        assert meta["序列分配方式"] == "auto"
        assert meta["正式调度"]["来源序列"] == "B"
        assert meta["运行参数"]["DEBUG_FAST"] == (entry.mode == "quick")
        assert not {"姓名", "性别", "年龄"} & meta.keys()
        assert (entry.path / "error.log").exists() == (entry.mode == "formal")

    other = "QA-TIMEZONE"
    session_ids = []
    for start in ("2026-11-01T01:59:00-04:00", "2026-11-01T01:00:00-05:00"):
        session_id = archive.new_session_id()
        session_ids.append(session_id)
        entry = root / "quick" / other / session_id
        entry.mkdir(parents=True)
        write_snapshot(
            entry,
            [(name, []) for name in TABLE_FIELDS],
            dict(
                会话编号=session_id,
                被试编号=other,
                运行模式="quick",
                会话开始时间=start,
            ),
        )
    assert [
        entry.session_id for entry in archive.list_sessions(root, other)
    ] == session_ids[::-1]


def verify_formal_protocol(root, keyboard):
    """Exercise archive checkpoints and gates through the same launcher as Qt."""
    issue_code(root, "QA-Formal-First")
    code = issue_code(root, "QA-Staged")
    interrupt_at = ""
    interval_runner = task.StroopEfficacyExp.run_interval
    original_save = task.write_snapshot
    save_session = task.StroopEfficacyExp.save
    replace_file = session_data._replace_snapshot_file
    formal_starts = 0
    practice_three_screens = 0

    def wait_space(exp, text, **kwargs):
        nonlocal practice_three_screens
        if text.startswith("请在每个区段的规定时间内连续作答。"):
            practice_three_screens += 1
            if interrupt_at == "third_intro":
                exp.abort()
        if interrupt_at == "bad_final_snapshot" and text.endswith("按空格退出。"):
            (exp.outdir / "meta.json").write_text("{", encoding="utf-8")
            raise RuntimeError("QA end screen failure with invalid completed snapshot")
        if interrupt_at == "mapping" and text.startswith("看到屏幕中央的色块后"):
            exp.abort()
        if interrupt_at == "confirmation" and len(exp.yoke.buf) == CFG["YOKE_WINDOW"]:
            assert kwargs.get("keys", ("space",)) == ("space",)
            assert exp.outdir is None and not exp._session_directory().exists()
            exp.abort()
        return "space"

    def run_interval(exp, idx, window, eff_type, phase="main", practice_yoke=None):
        nonlocal formal_starts
        if phase == "calibration" and idx == 3 and interrupt_at == "calibration":
            exp.abort()
        if (
            phase == "prac3"
            and idx == len(exp.settings["PRAC_WINDOWS"]) - 1
            and interrupt_at == "third_after_probes"
        ):
            exp.abort()
        if phase == "prac3" and idx == 1:
            input_keyboard = exp.timed_input.keyboard
            if interrupt_at == "third_fixation":
                input_keyboard.queue(
                    "escape", input_keyboard.now() + 0.1, released=True
                )
            elif interrupt_at == "third_feedback":
                feedback = exp._fb_interval

                def feedback_with_escape(score, source, deadline):
                    input_keyboard.queue("escape", deadline + 0.1, released=True)
                    return feedback(score, source, deadline)

                with patch.object(exp, "_fb_interval", feedback_with_escape):
                    return interval_runner(
                        exp, idx, window, eff_type, phase, practice_yoke
                    )
        if phase == "main" and idx == 0:
            formal_starts += 1
            assert exp.total_score == 0 and len(exp.yoke.buf) == 10
            calibration = [
                row for row in exp.rows_intervals if row["阶段"] == "calibration"
            ]
            assert list(exp.yoke.buf) == [
                Fraction(row["正确数"]) / Fraction(str(row["窗口s"]))
                for row in calibration
            ]
            if interrupt_at == "confirmed":
                exp.abort()
        return interval_runner(exp, idx, window, eff_type, phase, practice_yoke)

    def fail_confirmation_metadata(source, destination):
        if destination.name != "meta.json":
            return replace_file(source, destination)
        assert destination.parent.name.startswith(archive.PENDING_FORMAL_PREFIX)
        assert all((destination.parent / name).is_file() for name in TABLE_FIELDS)
        raise OSError("QA interrupted publication before confirmation metadata")

    def snapshot(outdir, tables, meta):
        if meta["采集阶段"] == "prac3":
            intervals = dict(tables)["intervals.csv"]
            if meta["会话状态"] == "running":
                assert len(intervals) < len(CFG["PRAC_WINDOWS"])
            if (
                interrupt_at == "third_completion_save"
                and meta["会话状态"] == "completed"
            ):
                raise OSError("QA third-practice completion save failure")
        if interrupt_at == "first_save":
            raise OSError("QA first save failure")
        if interrupt_at == "save" and meta["会话状态"] == "completed":
            raise OSError("QA completion save failure")
        if interrupt_at == "confirmation_metadata" and meta["正式任务已确认"]:
            with patch.object(
                session_data, "_replace_snapshot_file", fail_confirmation_metadata
            ):
                original_save(outdir, tables, meta)
        else:
            original_save(outdir, tables, meta)
        if interrupt_at == "published_completion" and meta["会话状态"] == "completed":
            raise KeyboardInterrupt("QA interruption after publishing completion")

    def save(exp, verbose=False):
        save_session(exp, verbose)
        if (
            interrupt_at == "published_confirmation"
            and exp.session_status == "running"
            and exp.main_confirmed
        ):
            raise OSError("QA failure after publishing confirmation")

    def start(stage, *, plan=1, retry=None, direction="自动", new_plan=False):
        return launcher.start_session(
            {"被试编号": code.lower(), "漂移方向": direction},
            "formal",
            root,
            plan=plan,
            stage=stage,
            retry=retry,
            new_plan=new_plan,
        )

    def progress(plan=1):
        return formal_progress(root, code, plan)

    for unregistered in ("S999", "QA-UNKNOWN"):
        blocked = launcher.start_session(
            {**INFO, "被试编号": unregistered}, "formal", root, plan=1, stage="prac1"
        )
        assert blocked.status == "startup_failed" and "未登记" in blocked.detail
    with patch.object(
        launcher, "open_timed_keyboard", side_effect=RuntimeError("QA startup failure")
    ):
        assert start("prac1").status == "startup_failed"
    assert not archive.list_sessions(root, code)

    with (
        patch.object(launcher, "open_timed_keyboard", return_value=keyboard) as opened,
        patch.object(task.StroopEfficacyExp, "wait_space", wait_space),
        patch.object(task.StroopEfficacyExp, "run_interval", run_interval),
        patch.object(task, "write_snapshot", snapshot),
        patch.object(task.StroopEfficacyExp, "save", save),
    ):
        participant = participant_progress(root, code)
        assert (
            participant.plan_candidates() == [1]
            and participant.next_retest_plan() is None
        )
        assert start("prac1", plan=2, new_plan=True).status == "startup_failed"
        assert start("prac2").status == start("main").status == "startup_failed"
        with lock_formal_run(root, code, 1):
            blocked = start("prac1")
            assert blocked.status == "startup_failed"
            assert "另一个窗口" in blocked.detail
        opened.assert_not_called()

        interrupt_at = "first_save"
        unsaved = start("prac1")
        assert (
            unsaved.status == "error" and unsaved.save_failed and unsaved.path is None
        )
        assert not archive.list_sessions(root, code)
        assert not progress().blocked_reason("prac1")

        interrupt_at = "mapping"
        assert start("prac1").status == "interrupted"
        assert progress().has_unfinished_attempt("prac1")
        assert start("prac2").status == "startup_failed"
        interrupt_at = "published_completion"
        saved_practice = start("prac1")
        assert saved_practice.status == "completed"
        assert "after publishing completion" in saved_practice.detail
        with (saved_practice.path / "trials.csv").open(
            encoding="utf-8-sig", newline=""
        ) as stream:
            assert Counter(row["ink_color"] for row in csv.DictReader(stream)) == {
                ink: 3 for ink in CFG["KEYS"]
            }
        assert progress().completed["prac1"] == 1
        interrupt_at = ""
        assert start("prac1").status == "completed"
        interrupt_at = "mapping"
        assert start("prac1").status == "interrupted"
        assert progress().completed["prac1"] == 2
        assert progress(2).completed["prac1"] == 0
        assert formal_progress(root, "QA-OTHER", 1).completed["prac1"] == 0
        assert start("prac2", plan=2).status == "startup_failed"

        interrupt_at = "save"
        failed = start("prac2")
        assert (
            failed.status == "error" and "QA completion save failure" in failed.detail
        )
        assert progress().has_unfinished_attempt("prac2")
        assert "请先完成「字色」。" in start("prac3").detail
        assert start("main").status == "startup_failed"
        interrupt_at = ""
        saved_practice = start("prac2")
        assert saved_practice.status == "completed"
        with (saved_practice.path / "trials.csv").open(
            encoding="utf-8-sig", newline=""
        ) as stream:
            practiced = list(csv.DictReader(stream))
        assert Counter((row["ink_color"], row["condition"]) for row in practiced) == {
            (ink, condition): 2
            for ink in CFG["KEYS"]
            for condition in ("congruent", "incongruent")
        }
        assert all(
            (row["word"] == CFG["WORD"][row["ink_color"]])
            == (row["condition"] == "congruent")
            for row in practiced
        )
        practice_meta = saved_practice.path / "meta.json"
        practice_data = practice_meta.read_bytes()
        practice_meta.write_text("{", encoding="utf-8")
        assert (
            archive.describe_session(saved_practice.path, code, "formal").snapshot
            == "previous"
        )
        assert "请先完成「字色」。" in start("main").detail
        practice_meta.write_bytes(practice_data)

        assert "请先完成「连续作答」。" in start("main").detail
        interrupt_at = "third_intro"
        before_third_trial = start("prac3")
        assert before_third_trial.status == "interrupted"
        entry = archive.describe_session(
            before_third_trial.path, code, "formal", include_summary=True
        )
        assert entry.snapshot == "current" and not entry.third_completed
        assert entry.summary is not None and not entry.summary.trials
        no_practice_responses = "连续作答与来源反馈  暂无可评估作答"
        assert no_practice_responses in performance_lines(
            entry, "prac3", completed=False
        )
        assert progress().has_unfinished_attempt("prac3")
        assert "请先完成「连续作答」。" in start("main").detail

        for interrupt_at, interrupt_phase in (
            ("third_fixation", "注视中"),
            ("third_feedback", "反馈中"),
        ):
            partial = start("prac3")
            assert partial.status == "interrupted"
            entry = archive.describe_session(partial.path, code, "formal")
            assert entry.snapshot == "current" and entry.completed == 1
            assert entry.verified_status == "interrupted" and not entry.third_completed
            meta, recovered = read_session_snapshot(partial.path)
            assert not recovered and meta["数据表"]["intervals.csv"]["行数"] == 2
            assert not meta["第三轮练习完成"] and not meta["正式任务已确认"]
            with (partial.path / "intervals.csv").open(
                encoding="utf-8-sig", newline=""
            ) as stream:
                first, second = csv.DictReader(stream)
            assert first["interval_status"] == "completed"
            assert second["interval_status"] == "interrupted"
            assert second["interruption_stage"] == interrupt_phase
            assert progress().has_unfinished_attempt("prac3")
            assert "请先完成「连续作答」。" in start("main").detail

        partial_meta = partial.path / "meta.json"
        saved_partial_meta = partial_meta.read_bytes()
        partial_meta.write_text(
            json.dumps({**meta, "第三轮练习完成": True}), encoding="utf-8"
        )
        try:
            entry = archive.describe_session(partial.path, code, "formal")
            assert entry.snapshot == "previous" and not entry.third_completed
            assert entry.completed == 1
            with patch.object(launcher, "open_timed_keyboard") as keyboard:
                result = start("main")
                assert (
                    result.status == "startup_failed"
                    and "最新进度待核对" in result.detail
                )
                keyboard.assert_not_called()

            backup = partial.path / ".previous.zip"
            saved_backup = backup.read_bytes()
            try:
                backup.write_bytes(b"invalid")
                entry = archive.describe_session(partial.path, code, "formal")
                assert entry.snapshot == "unreadable" and entry.completed == "—"
                assert "无法校验" in start("main").detail
            finally:
                backup.write_bytes(saved_backup)
        finally:
            partial_meta.write_bytes(saved_partial_meta)

        interrupt_at = "third_after_probes"
        after_probes = start("prac3")
        assert after_probes.status == "interrupted"
        meta, recovered = read_session_snapshot(after_probes.path)
        assert not recovered and not meta["第三轮练习完成"]
        assert meta["数据表"]["intervals.csv"]["行数"] == 5
        assert meta["数据表"]["probes.csv"]["行数"] == 2
        assert progress().has_unfinished_attempt("prac3")
        assert "请先完成「连续作答」。" in start("main").detail

        interrupt_at = ""
        third = start("prac3")
        assert third.status == "completed"
        meta, recovered = read_session_snapshot(third.path)
        assert not recovered and meta["采集阶段"] == "prac3"
        assert meta["数据表"]["intervals.csv"]["行数"] == len(CFG["PRAC_WINDOWS"])
        assert meta["第三轮练习完成"] and not meta["正式任务已确认"]
        listed_third = next(
            entry
            for entry in archive.list_sessions(root, code)
            if entry.path == third.path
        )
        assert listed_third.completed == len(CFG["PRAC_WINDOWS"])
        assert not progress().has_unfinished_attempt("prac3")

        third_meta = third.path / "meta.json"
        saved_third_meta = third_meta.read_bytes()
        third_meta.write_text("{", encoding="utf-8")
        try:
            recovered_third = archive.describe_session(third.path, code, "formal")
            assert recovered_third.snapshot == "previous"
            assert recovered_third.verified_status == "running"
            assert (
                recovered_third.completed == 5 and not recovered_third.third_completed
            )
            pending = progress()
            assert "连续作答与来源反馈 · 完成状态待核对" in pending.summary()
            with patch.object(launcher, "open_timed_keyboard") as mock_keyboard:
                result = start("main")
                assert result.status == "startup_failed"
                assert "第三轮练习存档" in result.detail
                assert "最新进度待核对" in result.detail
                mock_keyboard.assert_not_called()
            assert "下一步：在「练习」中选择「连续作答」。" in pending.summary()
            repeated = start("prac3")
            assert repeated.status == "completed" and repeated.path != third.path
            assert not progress().blocked_reason("main")
            assert third_meta.read_text(encoding="utf-8") == "{"
            assert (
                archive.describe_session(third.path, code, "formal").snapshot
                == "previous"
            )
        finally:
            third_meta.write_bytes(saved_third_meta)

        repeat_meta, recovered = read_session_snapshot(repeated.path)
        assert not recovered and repeat_meta["采集阶段"] == "prac3"
        assert repeat_meta["数据表"]["intervals.csv"]["行数"] == len(
            CFG["PRAC_WINDOWS"]
        )
        assert repeat_meta["第三轮练习完成"]

        interrupt_at = "calibration"
        partial_calibration = start("main", direction="正向")
        assert partial_calibration.status == "interrupted"
        meta, recovered = read_session_snapshot(partial_calibration.path)
        assert not recovered and not meta["正式任务已确认"] and meta["总分"] == 0
        assert meta["完整区段数"] == 0 and meta["数据表"]["intervals.csv"]["行数"] == 3
        assert not progress().has_unfinished_attempt("main") and formal_starts == 0

        interrupt_at = "confirmation"
        before_main = start("main", direction="正向")
        assert before_main.status == "interrupted" and before_main.path != third.path
        meta, recovered = read_session_snapshot(before_main.path)
        assert not recovered and meta["采集阶段"] == "main"
        assert meta["数据表"]["intervals.csv"]["行数"] == 10
        assert meta["数据表"]["trials.csv"]["行数"] > 0
        assert meta["完整区段数"] == 0 and meta["总分"] == 0
        assert meta["第三轮练习完成"] and not meta["正式任务已确认"]
        assert not progress().has_unfinished_attempt("main") and formal_starts == 0
        assert practice_three_screens == 6

        interrupt_at = "confirmation_metadata"
        unpublished_confirmation = start("main", direction="正向")
        assert unpublished_confirmation.status == "error"
        assert "before confirmation metadata" in unpublished_confirmation.detail
        assert not unpublished_confirmation.save_failed
        meta, recovered = read_session_snapshot(unpublished_confirmation.path)
        assert not recovered and meta["会话状态"] == "error"
        assert not meta["正式任务已确认"] and meta["完整区段数"] == 0
        assert meta["数据表"]["intervals.csv"]["行数"] == 10
        assert not progress().archive_problem()
        assert not progress().has_unfinished_attempt("main") and formal_starts == 0

        interrupt_at = "published_confirmation"
        failed_confirmation = start("main")
        assert failed_confirmation.status == "error"
        assert "after publishing confirmation" in failed_confirmation.detail
        meta, recovered = read_session_snapshot(failed_confirmation.path)
        assert not recovered and meta["正式任务已确认"] and formal_starts == 0
        assert progress().has_unfinished_attempt("main")
        assert progress().confirmed_sequences == {"B"}

        interrupt_at = "confirmed"
        after_confirm = start("main", retry="retry_main")
        assert after_confirm.status == "interrupted"
        entry = archive.describe_session(
            after_confirm.path, code, "formal", include_summary=True
        )
        assert entry.snapshot == "current" and entry.third_completed
        assert entry.summary is not None and not entry.summary.trials
        assert no_practice_responses not in performance_lines(
            entry, "main", completed=False
        )
        assert progress().has_unfinished_attempt("main") and formal_starts == 1
        assert progress().confirmed_sequences == {"B"}
        practice_meta.write_text("{", encoding="utf-8")
        damaged_practice = progress()
        assert (
            damaged_practice.completed["prac2"] == 0
            and damaged_practice.recovery_needed
        )
        assert "判断字色 · 完成次数待核对" in damaged_practice.summary(sequence="B")
        assert "确认重跑" in damaged_practice.summary(sequence="B")
        assert "练习阶段已结束" in start("prac2").detail
        assert "练习阶段已结束" in start("prac3").detail
        assert "请核对进度并确认重跑" in start("main").detail
        wrong_sequence = start("main", retry="retry_main", direction="正向")
        assert wrong_sequence.status == "startup_failed"
        assert "请选择序列 B" in wrong_sequence.detail and formal_starts == 1
        interrupt_at = "published_completion"
        final = start("main", retry="retry_main")
        assert final.status == "completed" and formal_starts == 2
        assert "after publishing completion" in final.detail
        assert progress().completed["main"] == 1 and progress().completed["prac2"] == 0
        practice_meta.write_bytes(practice_data)
        assert progress().completed == {"prac1": 2, "prac2": 1, "prac3": 1, "main": 1}
        assert start("main", retry="retry_main").status == "startup_failed"

        participant = participant_progress(root, code)
        assert (
            participant.plan_candidates() == [1] and participant.next_retest_plan() == 2
        )
        interrupt_at = ""
        assert start("prac1", plan=2, new_plan=True).status == "completed"
        stale_retest = start("prac1", plan=2, new_plan=True)
        assert (
            stale_retest.status == "startup_failed"
            and "场次进度已更新" in stale_retest.detail
        )
        participant = participant_progress(root, code)
        assert (
            participant.plan_candidates() == [2]
            and participant.next_retest_plan() is None
        )
        assert start("prac2", plan=2).status == "completed"
        assert "请先完成「连续作答」。" in start("main", plan=2).detail
        interrupt_at = "third_completion_save"
        recovered_third = start("prac3", plan=2)
        assert recovered_third.status == "error"
        assert "third-practice completion save failure" in recovered_third.detail
        meta, recovered = read_session_snapshot(recovered_third.path)
        assert not recovered and meta["会话状态"] == "error"
        assert meta["数据表"]["intervals.csv"]["行数"] == len(CFG["PRAC_WINDOWS"])
        assert meta["第三轮练习完成"]
        assert progress(2).completed["prac3"] == 1
        assert not progress(2).blocked_reason("main")
        interrupt_at = "bad_final_snapshot"
        damaged_completion = start("main", plan=2)
        assert damaged_completion.status == "error" and damaged_completion.save_failed
        assert "无法核验" in damaged_completion.detail
        assert (damaged_completion.path / "meta.json").read_text(
            encoding="utf-8"
        ) == "{"
        assert (damaged_completion.path / "error.log").is_file()
        entry = archive.describe_session(damaged_completion.path, code, "formal")
        assert entry.snapshot == "previous" and entry.verified_status != "completed"
        assert "最新进度待核对" in start("main", plan=2).detail

        assert participant_progress(root, code).plan_candidates() == [2]

    entries = [
        entry
        for entry in archive.list_sessions(root, code)
        if entry.planned_session == 1
    ]
    assert all(
        entry.planned_session == 1 and entry.session_id.startswith("p1-")
        for entry in entries
    )
    assert len({entry.session_id for entry in entries}) == len(entries)
    meta, recovered = read_session_snapshot(final.path)
    assert not recovered and meta["正式任务已确认"] and meta["第三轮练习完成"]
    assert "预实验" not in meta
    assert meta["完整区段数"] == 288
    assert meta["数据表"]["intervals.csv"]["行数"] == 298
    assert meta["正式调度"]["来源序列"] == "B"
    assert len(meta["正式调度"]["探测题"]) == 72
    assert not ({"姓名", "性别", "出生日期"} & meta.keys())
    for file in final.path.glob("*.csv"):
        text = file.read_text(encoding="utf-8-sig")
        assert "QA-Staged" not in text and "2001-02-03" not in text
    meta, recovered = read_session_snapshot(after_confirm.path)
    assert not recovered and meta["数据表"]["intervals.csv"]["行数"] == 10
    assert meta["完整区段数"] == 0

    print(
        "Formal stage gates, archive reload, retries, and separate 288-interval runs passed."
    )


def verify_rehearsal_protocol(root, keyboard):
    """Exercise the real launcher and exports with synthetic timed input."""
    mode = archive.REHEARSAL_MODE
    pilot_batch, formal_batch = root / "pilot-01", root / "formal-01"
    assert not list_rehearsals(pilot_batch)
    try:
        create_rehearsal(pilot_batch, "auto")
    except ValueError as exc:
        assert "A 或 B" in str(exc)
    else:
        raise AssertionError("Accepted an invalid rehearsal sequence.")
    code = create_rehearsal(pilot_batch, "A")
    assert code.endswith("-A") and rehearsal_direction(code) == "正向"
    (pilot_batch / mode / "R-20010101-000000-00000000").touch()
    (pilot_batch / mode / ".pending-rehearsal").mkdir()
    assert list_rehearsals(pilot_batch) == [code]
    interrupt_main = True
    interval_runner = task.StroopEfficacyExp.run_interval

    def run_interval(exp, idx, window, eff_type, phase="main", practice_yoke=None):
        if phase == "main" and idx == 1 and interrupt_main:
            exp.abort()
        return interval_runner(exp, idx, window, eff_type, phase, practice_yoke)

    def start(
        stage, *, retry=None, plan=1, value=code, new_plan=False, direction="自动"
    ):
        return launcher.start_session(
            {"被试编号": value, "漂移方向": direction},
            mode,
            pilot_batch,
            plan=plan,
            stage=stage,
            retry=retry,
            new_plan=new_plan,
        )

    with (
        patch.object(launcher, "open_timed_keyboard", return_value=keyboard),
        patch.object(task.StroopEfficacyExp, "wait_space", return_value="space"),
        patch.object(task.StroopEfficacyExp, "run_interval", run_interval),
    ):
        assert "新建演练" in start("prac1", value="R-NOT-CREATED").detail
        assert (
            "无法核对该演练记录"
            in start("prac1", value="R-20010101-000000-00000001").detail
        )
        assert "新建演练" in start("prac1", plan=2, new_plan=True).detail
        with lock_formal_run(pilot_batch, code, 1, mode=mode):
            assert "另一个窗口" in start("prac1").detail
        with patch.object(
            task, "write_snapshot", side_effect=OSError("QA rehearsal save failure")
        ):
            unsaved = start("prac1")
        assert (
            unsaved.status == "error" and unsaved.save_failed and unsaved.path is None
        )
        assert not archive.list_sessions(pilot_batch, code)
        for stage, label in zip(
            archive.PRACTICE_STAGES, ("按键", "字色", "连续作答"), strict=True
        ):
            assert f"请先完成「{label}」" in start("main").detail
            assert start(stage).status == "completed"

        partial = start("main", direction="反向")
        assert partial.status == "interrupted"
        partial_meta, recovered = read_session_snapshot(partial.path)
        assert not recovered and partial_meta["正式任务已确认"]
        assert partial_meta["正式调度"]["来源序列"] == "A"
        assert partial_meta["序列分配方式"] == "manual"
        assert partial_meta["完整区段数"] == 1
        assert "确认重跑" in start("main").detail
        interrupt_main = False
        complete = start("main", retry="retry_main")
        assert complete.status == "completed" and complete.path != partial.path
        assert complete.path.parent == pilot_batch / mode / code
        assert not (pilot_batch / registry.REGISTRY_DIRECTORY).exists()

        meta, recovered = read_session_snapshot(complete.path)
        assert not recovered and meta["运行模式"] == mode and "预实验" not in meta
        assert meta["正式任务已确认"] and meta["第三轮练习完成"]
        assert meta["完整区段数"] == 288
        assert meta["数据表"]["probes.csv"]["行数"] == 72
        assert meta["运行参数"] == json.loads(json.dumps(run_settings("formal")))
        assert meta["正式调度"]["来源序列"] == partial_meta["正式调度"]["来源序列"]
        with (complete.path / "intervals.csv").open(encoding="utf-8-sig") as stream:
            intervals = list(csv.DictReader(stream))
        calibration, main = intervals[:10], intervals[10:]
        assert [row["phase"] for row in calibration] == ["calibration"] * 10
        assert [row["phase"] for row in main] == ["main"] * 288
        assert all(
            row["interval_points"] == row["reward_source"] == "" for row in calibration
        )
        assert {row["reward_source"] for row in main} == {"表现", "抽取"}
        with (complete.path / "probes.csv").open(encoding="utf-8-sig") as stream:
            probes = list(csv.DictReader(stream))
        assert {row["probe_type"] for row in probes} == {"efficacy", "reward"}
        assert [int(row["after_interval_index"]) for row in probes] == [
            probe["区段"] for probe in meta["正式调度"]["探测题"]
        ]
        assert [row["probe_type"] for row in probes] == [
            probe["类型"] for probe in meta["正式调度"]["探测题"]
        ]
        assert all(
            0 <= int(row["slider_start"]) <= 100 and 0 <= float(row["rating"]) <= 100
            for row in probes
        )

        fresh = create_rehearsal(pilot_batch, "B")
        assert fresh != code and set(list_rehearsals(pilot_batch)) == {code, fresh}
        assert fresh.endswith("-B") and rehearsal_direction(fresh) == "反向"
        assert "请先完成「按键」" in start("main", value=fresh).detail
        first_practice = start("prac1", value=fresh, direction="正向")
        assert first_practice.status == "completed"
        fresh_meta, recovered = read_session_snapshot(first_practice.path)
        assert not recovered and fresh_meta["正式调度"]["来源序列"] == "B"
        assert fresh_meta["序列分配方式"] == "manual"

        auto_code = "R-20010101-000000-00000006"
        prepare_synthetic_archive(pilot_batch, mode, auto_code)
        automatic = start("prac1", value=auto_code, direction="正向")
        assert automatic.status == "completed"
        auto_meta, recovered = read_session_snapshot(automatic.path)
        assert not recovered and auto_meta["正式调度"]["来源序列"] == "B"
        assert auto_meta["序列分配方式"] == "auto"
        assert formal_progress(pilot_batch, code, 1, mode=mode).completed["main"]

        for batch in (pilot_batch, formal_batch):
            assert issue_code(batch, "QA-Batch") == "S001"
            result = launcher.start_session(
                {"被试编号": "S001"}, "formal", batch, plan=1, stage="prac1"
            )
            assert (
                result.status == "completed"
                and result.path.parent == batch / "formal" / "S001"
            )
            meta, recovered = read_session_snapshot(result.path)
            assert (
                not recovered and meta["运行模式"] == "formal" and "预实验" not in meta
            )


def verify_snapshot_states(root):
    code = "QA-SNAPSHOT-STATES"
    prepare_synthetic_archive(root, "formal", code)
    path = root / "formal" / code / archive.new_session_id(1)
    path.mkdir(parents=True)
    meta = {
        "会话编号": path.name,
        "被试编号": code,
        "运行模式": "formal",
        "会话状态": "running",
        "完整区段数": 0,
        "代码版本": "qa-code-version",
        archive.SESSION_OWNER_FIELD: archive.session_owner_tag(
            SYNTHETIC_ARCHIVE_OWNER, path.name
        ),
        "计划采集场次": 1,
        "采集阶段": "main",
        "第三轮练习完成": True,
        "正式任务已确认": True,
        "正式调度": {"来源序列": "A"},
        "会话开始时间": "2026-11-28T12:00:00+08:00",
    }

    def tables(points):
        return {
            "trials.csv": [
                dict(阶段="prac3", 作答状态="responded", 正确=1, 反应时=0.36),
                dict(阶段="main", 作答状态="responded", 正确=1, 反应时=0.42),
            ],
            "intervals.csv": [
                dict(阶段="prac3", 区段得分=90),
                dict(阶段="main", 区段得分=points),
                dict(阶段="main", 区段得分=0),
                dict(阶段="main", 区段得分=""),
            ],
            "probes.csv": [],
        }.items()

    write_snapshot(path, tables(20), meta)
    write_snapshot(
        path,
        tables(40),
        {**meta, "会话状态": "completed", "会话结束时间": "2026-11-28T12:30:00+08:00"},
    )
    current = archive.describe_session(path, code, "formal")
    assert current.snapshot == "current" and current.status == "completed"
    assert current.version == "qa-code-version" and current.finished_at
    assert current.summary is None  # History does not compute display metrics.
    current = archive.describe_session(path, code, "formal", include_summary=True)
    lines = performance_lines(current, "main", completed=True)
    assert any(
        line.startswith("连续作答与来源反馈  正确率 100.0%（1/1）") for line in lines
    )
    assert any(line.startswith("任务作答  正确率 100.0%（1/1）") for line in lines)
    assert "总积分  40 分 · 已结算区段 2" in lines
    assert "已保存积分  40 分 · 已结算区段 2" in performance_lines(
        current, "main", completed=False
    )
    (path / "trials.csv").write_text("damaged", encoding="utf-8")
    previous = archive.describe_session(path, code, "formal", include_summary=True)
    assert previous.snapshot == "previous" and previous.status == "recovery"
    assert not previous.finished_at and previous.version == current.version
    lines = performance_lines(previous, "main", completed=True)
    assert "下方指标来自上一份可恢复快照。" in lines
    assert "已保存积分  20 分 · 已结算区段 2" in lines
    assert not any(line.startswith("总积分") for line in lines)
    (path / ".previous.zip").unlink()
    unreadable = archive.describe_session(path, code, "formal", include_summary=True)
    assert unreadable.snapshot == "unreadable" and not unreadable.version
    assert not performance_lines(unreadable, "main", completed=True)


def synthetic_third_practice_tables(stage, status):
    if stage != "prac3" or status != "completed":
        return {"intervals.csv": [], "probes.csv": []}
    return {
        "intervals.csv": [
            dict(阶段="prac3", 区段=number, 区段状态="completed")
            for number in range(1, len(CFG["PRAC_WINDOWS"]) + 1)
        ],
        "probes.csv": [
            dict(阶段="prac3", 区段=interval, 插入位置=interval, 探针类型=kind)
            for interval, kind in CFG["PRAC_PROBES"]
        ],
    }


def verify_formal_archive_warnings(root):
    issue_code(root, "QA-Archive-First")
    code = issue_code(root, "QA-Archive-Second")
    info = {**INFO, "被试编号": code}
    subject = root / "formal" / code
    owner = registry.require_registered_code(root, code, prepare_archive=True)
    tables = [(name, []) for name in TABLE_FIELDS]

    def record(plan, stage, *, sequence="B", status="completed", confirmed=True):
        path = subject / archive.new_session_id(plan)
        path.mkdir(parents=True)
        meta = {
            "会话编号": path.name,
            "被试编号": code,
            "运行模式": "formal",
            "会话状态": status,
            "计划采集场次": plan,
            "采集阶段": stage,
            "第三轮练习完成": stage == "main"
            or stage == "prac3"
            and status == "completed",
            "正式任务已确认": stage == "main" and confirmed,
            "正式调度": {"来源序列": sequence},
            "运行参数": {
                "PRAC_WINDOWS": CFG["PRAC_WINDOWS"],
                "PRAC_PROBES": CFG["PRAC_PROBES"],
            },
            archive.SESSION_OWNER_FIELD: archive.session_owner_tag(owner, path.name),
        }
        saved_tables = dict(tables)
        saved_tables.update(synthetic_third_practice_tables(stage, status))
        write_snapshot(path, saved_tables.items(), meta)
        return path, meta

    def progress(plan):
        return formal_progress(root, code, plan)

    for plan in (1, 2, 3, 5):
        for stage in ("prac1", "prac2", "prac3"):
            record(plan, stage)

    record(1, "main")
    assert "正式任务 · 已完成" in progress(1).summary(sequence="A")
    assert "请选择序列" not in progress(1).summary(sequence="A")
    record(1, "main", sequence="A", status="interrupted")
    conflict = progress(1).summary(sequence="B")
    assert "正式任务 · 已完成" in conflict and "有不同序列的任务记录" in conflict
    assert progress(1).blocked_reason("main", sequence="B")

    damaged, damaged_meta = record(2, "main")
    write_snapshot(damaged, tables, damaged_meta)  # Preserve a valid previous snapshot.
    (damaged / "trials.csv").write_text("damaged", encoding="utf-8")
    assert archive.describe_session(damaged, code, "formal").snapshot == "previous"
    assert progress(2).completed["main"] and progress(2).recovery_needed
    backup = damaged / ".previous.zip"
    good_backup = backup.read_bytes()
    backup.write_bytes(b"damaged")
    entry = archive.describe_session(damaged, code, "formal")
    assert entry.snapshot == "unreadable" and entry.planned_session == 2
    affected = progress(2)
    assert not affected.completed["main"] and affected.unreadable_plan
    assert "该计划场次有无法校验的存档" in affected.summary()
    assert not progress(3).blocked_reason("main")

    # A plan copied into meta.json cannot move a run to a different planned session.
    unrelated, _ = record(4, "main")
    meta_file = unrelated / "meta.json"
    checked_meta = json.loads(meta_file.read_text(encoding="utf-8"))
    checked_meta["计划采集场次"] = 3
    meta_file.write_text(json.dumps(checked_meta), encoding="utf-8")
    entry = archive.describe_session(unrelated, code, "formal")
    assert entry.planned_session == 4 and entry.snapshot == "unreadable"
    assert progress(4).unreadable_plan and not progress(3).blocked_reason("main")

    pending = subject / f"{archive.PENDING_FORMAL_PREFIX}qa"
    pending.mkdir()
    assert all(entry.path != pending for entry in archive.list_sessions(root, code))
    assert not progress(3).blocked_reason("main")

    with patch.object(launcher, "open_timed_keyboard") as keyboard:
        result = launcher.start_session(info, "formal", root, plan=2, stage="main")
        assert result.status == "startup_failed" and "无法校验" in result.detail
        keyboard.assert_not_called()

    backup.write_bytes(good_backup)
    assert progress(2).completed["main"] and not progress(2).unreadable_plan

    stale, pre_confirmation = record(5, "main", status="running", confirmed=False)
    write_snapshot(stale, tables, {**pre_confirmation, "正式任务已确认": True})
    assert progress(5).has_unfinished_attempt("main")
    current = stale / "meta.json"
    confirmed = current.read_bytes()
    current.write_text("{", encoding="utf-8")
    assert archive.describe_session(stale, code, "formal").snapshot == "previous"
    assert "最新进度待核对" in progress(5).summary(sequence="A")
    assert not progress(3).blocked_reason("main")
    with patch.object(launcher, "open_timed_keyboard") as keyboard:
        result = launcher.start_session(
            {**info, "漂移方向": "正向"}, "formal", root, plan=5, stage="main"
        )
        assert result.status == "startup_failed" and "最新进度待核对" in result.detail
        keyboard.assert_not_called()
    current.write_bytes(confirmed)
    assert "请选择序列 B" in progress(5).blocked_reason("main", sequence="A")

    malformed_fields = (
        {"采集阶段": "unknown"},
        {"正式调度": {}},
        {"正式调度": {"来源序列": "C"}},
        {"正式任务已确认": False},
        {"第三轮练习完成": "true"},
    )
    for plan, changes in enumerate(malformed_fields, start=6):
        for stage in ("prac1", "prac2"):
            record(plan, stage)
        malformed, _ = record(plan, "main")
        meta_path = malformed / "meta.json"
        archived = json.loads(meta_path.read_text(encoding="utf-8"))
        meta_path.write_text(json.dumps({**archived, **changes}), encoding="utf-8")
        entry = archive.describe_session(malformed, code, "formal")
        assert entry.snapshot == "unreadable" and entry.planned_session == plan
        assert "无法校验" in progress(plan).blocked_reason("main", sequence="A")
        assert not progress(3).blocked_reason("main")
        with patch.object(launcher, "open_timed_keyboard") as keyboard:
            result = launcher.start_session(
                info, "formal", root, plan=plan, stage="main"
            )
            assert result.status == "startup_failed" and "无法校验" in result.detail
            keyboard.assert_not_called()

    for stage in ("prac1", "prac2"):
        record(11, stage)
    # An earlier ambiguous attempt cannot erase independently verified completion.
    incomplete, incomplete_meta = record(11, "prac3", status="running")
    write_snapshot(incomplete, tables, incomplete_meta)
    (incomplete / "meta.json").write_text("{", encoding="utf-8")
    complete, complete_meta = record(11, "prac3")
    complete_tables = dict(tables)
    complete_tables.update(synthetic_third_practice_tables("prac3", "completed"))
    write_snapshot(complete, complete_tables.items(), complete_meta)
    (complete / "meta.json").write_text("{", encoding="utf-8")
    previous_complete = archive.describe_session(complete, code, "formal")
    assert previous_complete.snapshot == "previous"
    assert previous_complete.completed == len(CFG["PRAC_WINDOWS"])
    recovered = progress(11)
    assert recovered.recovery_needed and recovered.completed["prac3"] == 1
    assert not recovered.blocked_reason("prac3")
    assert not recovered.blocked_reason("main") and not recovered.archive_problem()

    unknown = subject / archive.new_session_id()
    unknown.mkdir()
    (unknown / "meta.json").write_text("{", encoding="utf-8")
    assert not progress(3).blocked_reason("main")
    assert all(entry.path != unknown for entry in archive.list_sessions(root, code))


def verify_startup_checks(root):
    alternate = root / "explicit data"
    with (
        patch.dict(os.environ, {DATA_DIR_ENV: str(alternate)}),
        patch.object(launcher, "run_operator_panel") as panel,
    ):
        launcher.launch_experiment()
    assert panel.call_args.args == (None,)
    settings = panel.call_args.kwargs["collection"]
    assert settings.override and settings.suggested_root == alternate.resolve()
    assert panel.call_args.kwargs["start_session"] is launcher.start_session

    blocked = root / "blocked"
    blocked.write_text("This is a file.", encoding="utf-8")
    with patch.object(launcher, "open_timed_keyboard") as open_keyboard:
        result = launcher.start_session(INFO, "quick", blocked)
        assert result.status == "startup_failed" and "保存位置不可写" in result.detail
        open_keyboard.assert_not_called()
    path = root / "preflight"
    with patch.object(
        launcher, "open_timed_keyboard", side_effect=RuntimeError("PTB unavailable")
    ):
        result = launcher.start_session(INFO, "quick", path)
        assert result.status == "startup_failed" and "PTB unavailable" in result.detail
        assert not list((path / "quick" / CODE).iterdir())


def verify_studio_dialogs(root, first_code):
    """在真实 Qt 事件循环中验证同一窗口连续开场、失败后重试与关闭。"""
    from PyQt6 import QtCore, QtTest, QtWidgets

    operator_ui.ensureQtApp()
    app = QtWidgets.QApplication.instance()
    entries = archive.list_sessions(root, CODE)
    completed = next(entry for entry in entries if entry.status == "completed")
    cases = iter(("startup_failed", "interrupted", "completed", "completed"))
    formal_code = issue_code(root, "QA-UI-Formal")
    repair_code = issue_code(root, "QA-UI-Repair")
    registered_in_ui = f"S{int(repair_code[1:]) + 1:03d}"
    identity_before = registry.Identity("合成界面登记 Junior", "其他", "2000-02-29")
    identity_after = registry.Identity("合成更正", "女", "2000-03-01")
    actions = iter(
        [
            ("实验员登记", "new_registration"),
            ("参与者登记", "registration_fill"),
            ("实验员登记", "registration_created"),
            ("参与者资料", "profile_readonly"),
            ("参与者资料", "registration_correct"),
            ("核对全部资料更正", "确认更正"),
            ("参与者资料", "registration_stale"),
            ("核对更新后的原登记", "确认原登记"),
            ("参与者资料", "registration_retry"),
            ("核对更正后的匹配记录", "返回更正"),
            ("参与者资料", "registration_confirm"),
            ("核对更正后的匹配记录", "确认是不同参与者"),
            ("实验员登记", "profile_saved"),
            ("参与者资料", "profile_updated"),
            ("实验员登记", "formal_initial"),
            ("选择练习", "mapping_retry"),
            ("实验员登记", "formal_second"),
            ("选择练习", "字色"),
            ("实验员登记", "formal_before_third"),
            ("选择练习", "连续作答"),
            ("实验员登记", "formal_third_interrupted"),
            ("选择练习", "third_retry"),
            ("实验员登记", "formal_third_complete"),
            ("选择练习", "连续作答"),
            ("实验员登记", "formal_ready"),
            ("实验员登记", "formal_resume"),
            ("实验员登记", "formal_retry"),
            ("确认重跑", "返回修改"),
            ("实验员登记", "formal_completed"),
            ("确认安排复测", "确认并开始练习"),
            ("实验员登记", "formal_retest"),
            ("实验员登记", "formal_ambiguous"),
            ("实验员登记", "formal_damaged"),
            ("查找场次", "repair_snapshot"),
            ("实验员登记", "formal_repaired"),
            ("实验员登记", "rehearsal_new"),
            ("选择练习", "mapping_only"),
            ("实验员登记", "rehearsal_resume"),
            ("实验员登记", "rehearsal_task"),
            ("实验员登记", "rehearsal_history"),
            ("查找场次", "rehearsal_records"),
            ("实验员登记", "expand_development"),
            ("实验员登记", "device"),
            ("实验员登记", "history"),
            ("查找场次", "filter"),
            ("实验员登记", "quick_cancel"),
            ("确认启动", "返回修改"),
            ("实验员登记", "启动快跑"),
            ("确认启动", "确认启动"),
            ("实验员登记", "failed"),
            ("确认启动", "确认启动"),
            ("实验员登记", "interrupted"),
            ("确认启动", "确认启动"),
            ("实验员登记", "next"),
            ("确认启动", "确认启动"),
            ("实验员登记", "close"),
        ]
    )
    pending = next(actions)
    errors = []
    launches = []
    quick_confirmations = []
    quick_paths = []
    panel = None
    rehearsal_code = None

    formal_launches = []
    third_attempts = iter(("interrupted", "completed", "interrupted"))

    def record_formal(
        plan,
        stage,
        status,
        *,
        confirmed=False,
        code=formal_code,
        mode="formal",
        trials=(),
    ):
        if mode == archive.REHEARSAL_MODE:
            owner = require_rehearsal_owner(root, code)
            direction = rehearsal_direction(code)
        else:
            owner = registry.require_registered_code(root, code, prepare_archive=True)
            direction = "自动"
        path = root / mode / code / archive.new_session_id(plan)
        path.mkdir(parents=True)
        saved_tables = {name: [] for name in TABLE_FIELDS}
        saved_tables["trials.csv"] = trials
        saved_tables.update(synthetic_third_practice_tables(stage, status))
        write_snapshot(
            path,
            saved_tables.items(),
            {
                "会话编号": path.name,
                "被试编号": code,
                "运行模式": mode,
                "会话状态": status,
                "计划采集场次": plan,
                "采集阶段": stage,
                archive.SESSION_OWNER_FIELD: archive.session_owner_tag(
                    owner, path.name
                ),
                "第三轮练习完成": stage == "main"
                or stage == "prac3"
                and status == "completed",
                "正式任务已确认": confirmed,
                "运行参数": {
                    "PRAC_WINDOWS": CFG["PRAC_WINDOWS"],
                    "PRAC_PROBES": CFG["PRAC_PROBES"],
                },
                "正式调度": {
                    "来源序列": "B"
                    if archive.performance_first(code, direction)
                    else "A"
                },
            },
        )
        return path

    record_formal(1, "prac1", "completed", code=repair_code)
    repair_meta = record_formal(1, "prac2", "completed", code=repair_code) / "meta.json"
    repair_data = repair_meta.read_bytes()
    record_formal(1, "prac3", "completed", code=repair_code)
    repair_meta.write_text("{", encoding="utf-8")

    def start_session(info, mode, **kwargs):
        if mode == "quick":
            quick_archive = kwargs["archive_root"]
            assert quick_archive.parent == root / "temp"
            launches.append((info, mode))
            status = next(cases)
            if status == "startup_failed":
                return launcher.SessionResult(status, detail="PTB unavailable")
            code = info["被试编号"]
            path = quick_archive / "quick" / code / archive.new_session_id()
            path.mkdir(parents=True)
            write_snapshot(
                path,
                [(name, []) for name in TABLE_FIELDS],
                {
                    "会话编号": path.name,
                    "被试编号": code,
                    "运行模式": mode,
                    "会话状态": status,
                    "完整区段数": 12 if status == "completed" else 0,
                },
            )
            quick_paths.append(path)
            return launcher.SessionResult(status, path)
        formal_launches.append((info, mode, kwargs))
        stage = kwargs["stage"]
        status = "interrupted" if stage == "main" else "completed"
        if stage == "prac3":
            status = next(third_attempts)
        early_practice_exit = stage == "prac3" and status == "interrupted"
        path = record_formal(
            kwargs["plan"],
            stage,
            status,
            code=info["被试编号"],
            mode=mode,
            trials=[
                dict(阶段=stage, 作答状态=response, 正确=correct, 反应时=rt)
                for response, correct, rt in (
                    ("responded", 1, 0.3),
                    ("responded", 1, 0.5),
                    ("responded", 0, 0.6),
                    ("timeout", 0, ""),
                    ("interrupted", "", ""),
                )
                if not early_practice_exit
            ],
        )
        return launcher.SessionResult(status, path)

    def button(widget, text):
        return next(
            child
            for child in widget.findChildren(QtWidgets.QPushButton)
            if child.text().replace("&", "") == text
        )

    def close_all():
        for dialog in app.topLevelWidgets():
            dialog.close()

    def select_registered_code(panel, code, *, check_unknown=False):
        selection_errors = []

        def select():
            dialog = app.activeModalWidget()
            try:
                assert dialog.windowTitle() == "参与者登记"
                search = dialog.findChild(
                    QtWidgets.QLineEdit, "registration_code_search"
                )
                candidates = dialog.findChild(
                    QtWidgets.QListWidget, "registration_candidates"
                )
                if check_unknown:
                    for unknown in ("S999", "QA-UNKNOWN"):
                        search.setText(unknown)
                        button(dialog, "查找编号").click()
                        assert candidates.count() == 0
                        assert not button(dialog, "使用所选登记").isVisible()
                search.setText(code.lower())
                search.setFocus()
                QtTest.QTest.keyClick(search, QtCore.Qt.Key.Key_Return)
                assert candidates.count() == 1 and code in candidates.item(0).text()
                button(dialog, "使用所选登记").click()
            except Exception as exc:
                selection_errors.append(exc)
                if dialog is not None:
                    dialog.reject()

        QtCore.QTimer.singleShot(0, select)
        button(panel, "登记参与者").click()
        if selection_errors:
            raise selection_errors[0]
        assert panel.findChild(QtWidgets.QLineEdit, "participant_code").text() == code

    def tick():
        nonlocal pending, panel, rehearsal_code
        title, action = pending
        widget = app.activeModalWidget()
        if widget is None or title not in widget.windowTitle():
            QtCore.QTimer.singleShot(40, tick)
            return
        try:
            if title == "实验员登记":
                if panel is None:
                    panel = widget
                assert widget is panel and not widget.isMinimized()
                field = widget.findChild(QtWidgets.QLineEdit, "participant_code")
                assert (
                    widget.findChild(QtWidgets.QTabBar, "collection_mode_tabs") is None
                )
                quick_start = button(widget, "启动快跑")
                result = widget.findChild(QtWidgets.QTextEdit, "session_result")
                if action in {
                    "new_registration",
                    "registration_created",
                    "profile_saved",
                }:
                    direction = widget.findChild(
                        QtWidgets.QComboBox, "sequence_assignment"
                    )
                    profile = button(widget, "查看资料")
                    if action == "new_registration":
                        assert field.isReadOnly() and not profile.isEnabled()
                        QtTest.QTest.keyClicks(field, registered_in_ui.lower())
                        assert (
                            not field.text() and not button(widget, "练习").isEnabled()
                        )
                        direction.setCurrentIndex(direction.findData("反向"))
                        action = "登记参与者"
                    elif action == "registration_created":
                        assert field.text() == registered_in_ui
                        assert direction.currentData() == "自动"
                        assert (
                            button(widget, "练习").isEnabled() and profile.isEnabled()
                        )
                        QtTest.QTest.keyClicks(field, "S999")
                        assert field.text() == registered_in_ui
                        direction.setCurrentIndex(direction.findData("反向"))
                        action = "查看资料"
                    else:
                        assert field.text() == registered_in_ui and profile.isEnabled()
                        assert direction.currentData() == "反向"
                        action = "查看资料"
                elif action.startswith("formal_"):
                    plan_choice = widget.findChild(
                        QtWidgets.QComboBox, "formal_plan_choice"
                    )
                    stage_view = widget.findChild(QtWidgets.QWidget, "formal_progress")
                    formal_start = button(widget, "开始任务")
                    retest = button(widget, "安排复测")

                    def progress_text():
                        return "\n".join(
                            label.text()
                            for label in stage_view.findChildren(QtWidgets.QLabel)
                            if not label.isHidden()
                        )

                    def refresh_code():
                        select_registered_code(widget, first_code)
                        assert not formal_start.isEnabled()
                        select_registered_code(widget, formal_code)

                    if action == "formal_initial":
                        assert field.text() == registered_in_ui
                        direction = widget.findChild(
                            QtWidgets.QComboBox, "sequence_assignment"
                        )
                        assert direction.currentData() == "反向"
                        direction.setCurrentIndex(direction.findData("自动"))
                        updated_records = registry.find_registrations(
                            root, identity_after
                        )
                        assert {record.code for record in updated_records} == {
                            registered_in_ui,
                            f"S{int(registered_in_ui[1:]) + 1:03d}",
                        }
                        assert all(
                            record.identity == identity_after
                            for record in updated_records
                        )
                        assert widget.findChild(
                            QtWidgets.QTextEdit, "archive_path"
                        ).toPlainText() == str(root)
                        toggle = widget.findChild(
                            QtWidgets.QToolButton, "development_toggle"
                        )
                        devices = button(widget, "设备检查")
                        assert toggle.isVisible() and not toggle.isChecked()
                        assert toggle.y() > devices.y()
                        assert not quick_start.isVisible()
                        record_formal(1, "prac1", "interrupted")
                        select_registered_code(widget, formal_code, check_unknown=True)
                        app.processEvents()
                        widget.resize(widget.width(), widget.height() + 40)
                        upper_controls = (
                            field,
                            stage_view,
                            formal_start,
                            devices,
                            toggle,
                        )

                        def registration_geometry():
                            return [
                                QtCore.QRect(
                                    control.mapTo(widget, QtCore.QPoint()),
                                    control.size(),
                                )
                                for control in upper_controls
                            ]

                        upper_geometry = registration_geometry()
                        collapsed_height = widget.height()
                        app.setActiveWindow(widget)
                        devices.setFocus()
                        QtTest.QTest.keyClick(devices, QtCore.Qt.Key.Key_Tab)
                        rehearsal_toggle = widget.findChild(
                            QtWidgets.QToolButton, "rehearsal_toggle"
                        )
                        assert (
                            rehearsal_toggle.hasFocus()
                            and not rehearsal_toggle.isChecked()
                        )
                        QtTest.QTest.keyClick(rehearsal_toggle, QtCore.Qt.Key.Key_Tab)
                        assert toggle.hasFocus()
                        QtTest.QTest.keyClick(toggle, QtCore.Qt.Key.Key_Space)
                        expanded_height = widget.height()
                        assert toggle.isChecked() and quick_start.isVisible()
                        assert expanded_height > collapsed_height
                        assert registration_geometry() == upper_geometry
                        toggle.click()
                        assert (
                            not quick_start.isVisible()
                            and widget.height() == collapsed_height
                        )
                        assert registration_geometry() == upper_geometry
                        assert field.text() == formal_code
                        assert (
                            "第 1 场" in progress_text()
                            and "在「练习」中选择「按键」" in progress_text()
                        )
                        assert not plan_choice.isVisible() and not retest.isVisible()
                        assert not formal_start.isEnabled()
                        action = "练习"
                    elif action == "formal_second":
                        assert "颜色与按键 · 已完成 1 次" in progress_text()
                        assert (
                            "颜色与按键  正确率 50.0%（2/4） · 错答 1 · 超时未答 1"
                            " · 正确反应时中位数 400 ms" in result.toPlainText()
                        )
                        assert "完整区段数" not in result.toPlainText()
                        assert (
                            not formal_start.isEnabled() and not plan_choice.isVisible()
                        )
                        action = "练习"
                    elif action == "formal_before_third":
                        refresh_code()
                        assert not formal_start.isEnabled()
                        assert "判断字色 · 已完成 1 次" in progress_text()
                        assert "在「练习」中选择「连续作答」" in progress_text()
                        assert not plan_choice.isVisible()
                        action = "练习"
                    elif action == "formal_third_interrupted":
                        assert not formal_start.isEnabled()
                        assert "连续作答与来源反馈 · 有未完成记录" in progress_text()
                        assert (
                            "连续作答与来源反馈  暂无可评估作答" in result.toPlainText()
                        )
                        action = "练习"
                    elif action == "formal_third_complete":
                        assert formal_start.isEnabled()
                        assert "连续作答与来源反馈 · 已完成" in progress_text()
                        assert (
                            "连续作答与来源反馈  正确率 50.0%" in result.toPlainText()
                        )
                        action = "练习"
                    elif action == "formal_ready":
                        assert "已中断" in result.toPlainText()
                        assert "连续作答与来源反馈 · 已完成" in progress_text()
                        assert formal_start.isEnabled()
                        action = "开始任务"
                    elif action == "formal_resume":
                        assert "第 1 场" in progress_text()
                        assert (
                            "进入正式任务确认页" in progress_text()
                            and formal_start.isEnabled()
                        )
                        action = "开始任务"
                    elif action == "formal_retry":
                        record_formal(1, "main", "interrupted", confirmed=True)
                        direction = widget.findChild(
                            QtWidgets.QComboBox, "sequence_assignment"
                        )
                        direction.setCurrentIndex(direction.findData("正向"))
                        assert (
                            not formal_start.isEnabled()
                            and "请选择序列 B" in progress_text()
                        )
                        direction.setCurrentIndex(direction.findData("自动"))
                        assert formal_start.isEnabled()
                        action = "开始任务"
                    elif action == "formal_completed":
                        record_formal(1, "main", "completed", confirmed=True)
                        refresh_code()
                        assert "正式任务 · 已完成" in progress_text()
                        assert retest.isVisible() and not formal_start.isEnabled()
                        assert not plan_choice.isVisible()
                        action = "安排复测"
                    elif action == "formal_retest":
                        assert "第 2 场" in progress_text()
                        assert "颜色与按键 · 已完成 1 次" in progress_text()
                        assert not retest.isVisible() and not plan_choice.isVisible()
                        action = None
                    elif action == "formal_ambiguous":
                        record_formal(3, "prac1", "completed")
                        refresh_code()
                        assert (
                            plan_choice.isVisible()
                            and plan_choice.currentData() is None
                        )
                        assert "有多个场次待处理" in progress_text()
                        assert (
                            not button(widget, "练习").isEnabled()
                            and not formal_start.isEnabled()
                        )
                        plan_choice.setCurrentIndex(plan_choice.findData(3))
                        assert "第 3 场" in progress_text()
                        assert (
                            button(widget, "练习").isEnabled()
                            and not formal_start.isEnabled()
                        )
                        action = None
                    elif action == "formal_damaged":
                        select_registered_code(widget, repair_code)
                        assert "无法校验" in progress_text()
                        assert (
                            not formal_start.isEnabled()
                            and not button(widget, "练习").isEnabled()
                        )
                        action = "查找场次"
                    elif action == "formal_repaired":
                        assert field.text() == repair_code
                        assert "判断字色 · 已完成 1 次" in progress_text()
                        assert (
                            formal_start.isEnabled()
                            and button(widget, "练习").isEnabled()
                        )
                        action = None
                elif action.startswith("rehearsal_"):
                    controls = widget.findChild(QtWidgets.QWidget, "rehearsal_controls")
                    disclosure = widget.findChild(
                        QtWidgets.QToolButton, "rehearsal_toggle"
                    )
                    records = controls.findChild(
                        QtWidgets.QComboBox, "rehearsal_record"
                    )
                    progress = controls.findChild(
                        QtWidgets.QLabel, "rehearsal_progress"
                    )
                    practice_check = button(controls, "练习检测")
                    task_check = button(controls, "任务检测")
                    assert field.text() == repair_code
                    if action == "rehearsal_new":
                        assert not controls.isVisible() and not disclosure.isChecked()
                        disclosure.click()
                        assert controls.isVisible() and not quick_start.isVisible()
                        assert (
                            not practice_check.isEnabled()
                            and not task_check.isEnabled()
                        )
                        with patch.object(
                            QtWidgets.QInputDialog, "getItem", return_value=("", False)
                        ):
                            button(controls, "新建演练").click()
                        assert records.currentData() is None
                        with patch.object(
                            QtWidgets.QInputDialog,
                            "getItem",
                            return_value=("A · 首段随机计分", True),
                        ):
                            button(controls, "新建演练").click()
                        rehearsal_code = records.currentData()
                        assert "效能序列 A" in progress.text()
                        assert rehearsal_code and rehearsal_code.startswith("R-")
                        assert practice_check.isEnabled() and not task_check.isEnabled()
                        action = "练习检测"
                    elif action == "rehearsal_resume":
                        assert "内部演练 · 已完成" in result.toPlainText()
                        assert "颜色与按键 · 已完成 1 次" in progress.text()
                        existing_progress = progress.text()
                        record_count = records.count()
                        with patch.object(
                            QtWidgets.QInputDialog, "getItem", return_value=("", False)
                        ):
                            button(controls, "新建演练").click()
                        assert records.currentData() == rehearsal_code
                        assert progress.text() == existing_progress
                        assert records.count() == record_count
                        area = widget.work_area()
                        area.setHeight(350)
                        folder = button(widget, "打开场次目录")
                        scroller = widget.findChild(QtWidgets.QScrollArea)
                        with patch.object(widget, "work_area", return_value=area):
                            widget.fit_content()
                            app.processEvents()
                            assert area.contains(widget.frameGeometry())
                            assert scroller.verticalScrollBar().maximum() > 0
                            assert scroller.horizontalScrollBar().maximum() == 0
                            scroller.ensureWidgetVisible(folder)
                            viewport = scroller.viewport()
                            assert viewport.rect().contains(
                                QtCore.QRect(
                                    folder.mapTo(viewport, QtCore.QPoint()),
                                    folder.size(),
                                )
                            )
                        widget.fit_content()
                        app.processEvents()
                        with patch.object(
                            QtWidgets.QInputDialog,
                            "getItem",
                            return_value=("B · 首段按表现计分", True),
                        ):
                            button(controls, "新建演练").click()
                        assert records.currentData() != rehearsal_code
                        assert "效能序列 B" in progress.text()
                        assert "颜色与按键 · 尚未完成" in progress.text()
                        disclosure.click()
                        assert not controls.isVisible()
                        disclosure.click()
                        records.setCurrentIndex(records.findData(rehearsal_code))
                        assert "颜色与按键 · 已完成 1 次" in progress.text()
                        reopened = operator_ui.RehearsalControls(root, None)
                        reopened.reload(select=rehearsal_code)
                        assert "效能序列 A" in reopened.status.text()
                        assert "颜色与按键 · 已完成 1 次" in reopened.status.text()
                        action = None
                    elif action == "rehearsal_task":
                        for stage in ("prac2", "prac3"):
                            record_formal(
                                1,
                                stage,
                                "completed",
                                code=rehearsal_code,
                                mode=archive.REHEARSAL_MODE,
                            )
                        controls.update_progress()
                        assert task_check.isEnabled()
                        action = "任务检测"
                    else:
                        assert "内部演练 · 已中断" in result.toPlainText()
                        disclosure.click()
                        assert not controls.isVisible()
                        action = "查找场次"
                elif action == "expand_development":
                    assert button(widget, "练习").isVisible()
                    select_registered_code(widget, first_code)
                    assert not button(widget, "开始任务").isEnabled()
                    toggle = widget.findChild(
                        QtWidgets.QToolButton, "development_toggle"
                    )
                    assert not quick_start.isVisible()
                    toggle.click()
                    assert quick_start.isVisible() and quick_start.isEnabled()
                    action = None
                elif action == "device":
                    action = "设备检查"
                elif action == "history":
                    path = widget.findChild(
                        QtWidgets.QTextEdit, "development_archive_path"
                    )
                    quick_root = Path(path.toPlainText())
                    assert (
                        quick_root.name == "quick"
                        and quick_root.parent.parent == root / "temp"
                    )
                    copytree(root / "quick" / CODE, quick_root / CODE)
                    action = "查找场次"
                elif action == "quick_cancel":
                    assert field.text() == first_code
                    action = "启动快跑"
                elif action == "failed":
                    assert (
                        "启动失败" in result.toPlainText()
                        and "PTB unavailable" in result.toPlainText()
                    )
                    assert field.text() == first_code
                    select_registered_code(widget, formal_code)
                    direction = widget.findChild(
                        QtWidgets.QComboBox, "sequence_assignment"
                    )
                    direction.setCurrentIndex(direction.findData("正向"))
                    action = "启动快跑"
                elif action == "interrupted":
                    assert (
                        "已中断" in result.toPlainText() and field.text() == formal_code
                    )
                    assert "当前快照已校验" in result.toPlainText()
                    action = "启动快跑"
                elif action in {"next", "close"}:
                    assert (
                        "已完成" in result.toPlainText()
                        and "当前快照已校验" in result.toPlainText()
                    )
                    assert (
                        "完整区段数  12" in result.toPlainText()
                        and field.text() == formal_code
                    )
                    assert str(quick_paths[-1]) in result.toPlainText()
                    direction = widget.findChild(
                        QtWidgets.QComboBox, "sequence_assignment"
                    )
                    assert direction.currentData() == "正向"
                    if action == "next":
                        button(widget, "打开场次目录").click()
                        action = "启动快跑"
                    else:
                        QtTest.QTest.keyClick(widget, QtCore.Qt.Key.Key_Escape)
                        assert widget.isVisible()
            if title in ("参与者登记", "参与者资料"):
                name = widget.findChild(QtWidgets.QLineEdit, "registration_name")
                sex = widget.findChild(QtWidgets.QComboBox, "registration_sex")
                birth = widget.findChild(QtWidgets.QLineEdit, "registration_birthday")
                status = widget.findChild(QtWidgets.QLabel, "registration_status")
                if action in {"profile_readonly", "profile_updated"}:
                    record = (
                        identity_before
                        if action == "profile_readonly"
                        else identity_after
                    )
                    assert (
                        name.isReadOnly() and birth.isReadOnly() and not sex.isEnabled()
                    )
                    assert (name.text(), sex.currentData(), birth.text()) == (
                        record.name,
                        record.sex,
                        record.birthday,
                    )
                    assert registered_in_ui in status.text()
                    action = "更正资料" if action == "profile_readonly" else "关闭"
                elif action in {
                    "registration_stale",
                    "registration_retry",
                    "registration_confirm",
                }:
                    assert (name.text(), sex.currentData(), birth.text()) == (
                        identity_after.name,
                        identity_after.sex,
                        identity_after.birthday,
                    )
                    if action == "registration_stale":
                        assert not button(widget, "保存更正").isEnabled()
                        action = "重新核对原登记"
                    else:
                        assert button(widget, "保存更正").isEnabled()
                        if action == "registration_retry":
                            registry.register_participant(
                                root, identity_after, reviewed=()
                            )
                        action = "保存更正"
                elif action == "registration_correct":
                    assert registered_in_ui in status.text()
                    assert name.text() == identity_before.name
                    name.setText(identity_after.name)
                    sex.setCurrentIndex(sex.findData(identity_after.sex))
                    birth.setText(identity_after.birthday)
                    existing = registry.find_registrations(root, identity_before)
                    registry.correct_registration(
                        root,
                        existing[0],
                        registry.Identity(
                            identity_before.name, identity_before.sex, "2000-02-28"
                        ),
                        reviewed=(),
                    )
                    action = "保存更正"
                else:
                    name.setFocus()
                    QtTest.QTest.keyClick(name, QtCore.Qt.Key.Key_Return)
                    assert "请输入姓名" in status.text()
                    sex.setCurrentIndex(sex.findData(identity_before.sex))
                    birth.setText(identity_before.birthday)
                    assert action == "registration_fill"
                    name.setText("合" * 65)
                    button(widget, "核对登记").click()
                    assert "最多 64 字" in status.text()
                    name.setText(identity_before.name.replace(" ", " " * 70))
                    birth.setFocus()
                    QtTest.QTest.keyClick(birth, QtCore.Qt.Key.Key_Return)
                    assert button(widget, "登记并发号").isVisible()
                    action = "登记并发号"
            if title == "核对更新后的原登记":
                assert (
                    registered_in_ui in widget.text() and "2000-02-28" in widget.text()
                )
            if title in ("核对更正后的匹配记录", "核对全部资料更正"):
                assert identity_before.name in widget.informativeText()
                assert identity_after.name in widget.informativeText()
                assert registered_in_ui in widget.informativeText()
            if title == "选择练习":
                assert button(widget, "返回").isEnabled()
                assert button(widget, "按键").isEnabled()
                mapping_only = action in ("mapping_only", "mapping_retry")
                assert button(widget, "字色").isEnabled() == (not mapping_only)
                retrying = action == "third_retry"
                assert button(widget, "连续作答").isEnabled() == (
                    action in ("连续作答", "third_retry")
                )
                hints = [
                    label.text() for label in widget.findChildren(QtWidgets.QLabel)
                ]
                expected_hints = {
                    "mapping_only": ["请先完成「按键」。"],
                    "mapping_retry": ["「按键」上次未完成，本次从头开始。"],
                    "字色": ["请先完成「字色」。"],
                    "连续作答": [],
                    "third_retry": ["「连续作答」上次未完成，本次从头开始。"],
                }
                assert hints == expected_hints[action]
                if mapping_only:
                    action = "按键"
                elif retrying:
                    action = "连续作答"
            if title == "确认重跑":
                assert f"{formal_code} · 第 1 场" in widget.text()
                assert "从首段重新开始" in widget.informativeText()
            if title == "确认安排复测":
                assert f"{formal_code} · 新建第 2 场" in widget.text()
                assert "从练习 1" in widget.informativeText()
            if title == "查找场次" and action == "repair_snapshot":
                table = widget.findChild(QtWidgets.QTableWidget, "archive_sessions")
                assert {
                    table.item(row, 3).text() for row in range(table.rowCount())
                } == {"当前快照已校验", "无可校验快照"}
                repair_meta.write_bytes(repair_data)
                button(widget, "查找").click()
                action = "返回登记"
            elif title == "查找场次" and action == "rehearsal_records":
                search = widget.findChild(QtWidgets.QLineEdit, "archive_code")
                search.setText(rehearsal_code)
                mode = widget.findChild(QtWidgets.QComboBox, "archive_mode_filter")
                mode.setCurrentIndex(mode.findData(archive.REHEARSAL_MODE))
                button(widget, "查找").click()
                table = widget.findChild(QtWidgets.QTableWidget, "archive_sessions")
                assert table.rowCount() == 4
                assert all(
                    table.item(row, 1).text() == "内部演练"
                    and table.item(row, 3).text() == "当前快照已校验"
                    for row in range(table.rowCount())
                )
                action = "返回登记"
            elif title == "查找场次":
                search = widget.findChild(QtWidgets.QLineEdit, "archive_code")
                search.setText(CODE.lower())
                button(widget, "查找").click()
                table = widget.findChild(QtWidgets.QTableWidget, "archive_sessions")
                assert table.rowCount() == len(entries) == 3
                mode = widget.findChild(QtWidgets.QComboBox, "archive_mode_filter")
                mode.setCurrentIndex(mode.findData("formal"))
                button(widget, "查找").click()
                assert table.rowCount() == 1 and table.item(0, 1).text() == "参与者采集"
                assert table.item(0, 3).text() == "归属待核对"
                assert table.item(0, 4).text() == "—"
                assert any(
                    "请核对登记表与场次数据是否来自同一份备份。" in label.text()
                    for label in widget.findChildren(QtWidgets.QLabel)
                )
                assert button(widget, "打开场次目录").isEnabled()
                saved = widget.findChild(QtWidgets.QComboBox, "archive_snapshot_filter")
                saved.setCurrentIndex(saved.findData("owner_unverified"))
                button(widget, "查找").click()
                assert table.rowCount() == 1
                mode.setCurrentIndex(mode.findData("quick"))
                saved.setCurrentIndex(saved.findData("current"))
                date = widget.findChild(QtWidgets.QDateEdit, "archive_date")
                widget.findChild(QtWidgets.QCheckBox, "archive_use_date").setChecked(
                    True
                )
                date.setDate(
                    QtCore.QDate.fromString(completed.started_at[:10], "yyyy-MM-dd")
                )
                button(widget, "查找").click()
                assert table.rowCount() >= 1 and table.item(0, 1).text() == "快跑"
                saved.setCurrentIndex(saved.findData("unreadable"))
                button(widget, "查找").click()
                assert table.rowCount() == 0
                action = "返回登记"
            if title == "确认启动":
                quick_code = widget.text().split(" · ", 1)[0]
                assert (
                    quick_code.startswith("QA-")
                    and archive.participant_code(quick_code) == quick_code
                )
                quick_confirmations.append(quick_code)
                direction = panel.findChild(
                    QtWidgets.QComboBox, "sequence_assignment"
                ).currentData()
                sequence = (
                    "B" if archive.performance_first(quick_code, direction) else "A"
                )
                assert f"效能序列 {sequence}" in widget.text()
                temporary_path = panel.findChild(
                    QtWidgets.QTextEdit, "development_archive_path"
                )
                assert str(Path(temporary_path.toPlainText()) / quick_code) in (
                    widget.informativeText()
                )
                assert "快跑" in widget.text()
                assert "12 个区段，仅供检查流程" in widget.informativeText()
            pending = next(actions, None)
            if pending:
                QtCore.QTimer.singleShot(40, tick)
            if action == "close":
                widget.close()
            elif action:
                button(widget, action).click()
        except Exception as exc:
            errors.append(exc)
            close_all()

    def close_stalled_dialogs():
        errors.append(RuntimeError(f"Timed out waiting for {pending}"))
        close_all()

    watchdog = QtCore.QTimer()
    watchdog.setSingleShot(True)
    watchdog.timeout.connect(close_stalled_dialogs)
    watchdog.start(10000)
    QtCore.QTimer.singleShot(40, tick)
    with (
        patch.object(operator_ui, "open_folder") as open_folder,
        patch.object(operator_ui, "gettempdir", return_value=str(root / "temp")),
        patch.object(launcher, "check_devices", return_value="设备检查通过。") as check,
    ):
        operator_ui.run_operator_panel(
            root, start_session=start_session, check_devices=check, version="QA-version"
        )
        watchdog.stop()
        if errors:
            raise errors[0]
        assert pending is None
        assert len(quick_confirmations) == len(set(quick_confirmations)) == 5
        assert not (quick_paths[0].parents[1] / quick_confirmations[0]).exists()
        assert launches == [
            ({"被试编号": code, "漂移方向": direction}, "quick")
            for code, direction in zip(
                quick_confirmations[1:], ("自动", "正向", "正向", "正向"), strict=True
            )
        ]
        assert formal_launches[:-2] == [
            (
                {**INFO, "被试编号": formal_code},
                "formal",
                {"plan": plan, "stage": stage, "retry": retry, "new_plan": new_plan},
            )
            for plan, stage, retry, new_plan in (
                (1, "prac1", None, False),
                (1, "prac2", None, False),
                (1, "prac3", None, False),
                (1, "prac3", None, False),
                (1, "prac3", None, False),
                (1, "main", None, False),
                (1, "main", None, False),
                (2, "prac1", None, True),
            )
        ]
        assert formal_launches[-2:] == [
            (
                {"被试编号": rehearsal_code, "漂移方向": "正向"},
                archive.REHEARSAL_MODE,
                {"plan": 1, "stage": stage, "retry": None, "new_plan": False},
            )
            for stage in ("prac1", "main")
        ]
        check.assert_called_once()
        assert open_folder.call_args.args[0] == quick_paths[-2]


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Run without Python optimization.")
    parser = argparse.ArgumentParser()
    parser.add_argument("--studio-ui", action="store_true")
    arguments = parser.parse_args()
    with TemporaryDirectory(prefix="stroop-operator-archive-") as directory:
        root = Path(directory)
        verify_registration(root / "registration-qa")
        root = root / "operator-data"
        first_code = issue_code(root, "QA-UI-First")
        verify_archive(root)
        verify_snapshot_states(root)
        verify_formal_archive_warnings(root / "archive-warnings")
        verify_startup_checks(root)
        if arguments.studio_ui:
            verify_studio_dialogs(root, first_code)
    print("Operator checks passed.")
