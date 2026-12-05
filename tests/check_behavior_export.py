"""验证 PsychoPy 任务用合成输入写出的数据契约。"""

import csv
import hashlib
import json
import math
import os
import random
from collections import Counter, defaultdict
from contextlib import ExitStack
from datetime import datetime
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch
from zipfile import ZipFile

from check_timing import (
    SYNTHETIC_ARCHIVE_OWNER,
    ScriptedKeyboard,
    VirtualClock,
    VirtualStim,
    task,
)
from run import ENTRYPOINT
from stroop_efficacy import archive, session_data
from stroop_efficacy.archive import SESSION_OWNER_FIELD
from stroop_efficacy.design import CFG
from stroop_efficacy.formal_progress import FormalRun


def read_snapshot(directory):
    path = Path(directory)
    meta = json.loads((path / "meta.json").read_text(encoding="utf-8"))
    assert set(meta["数据表"]) == {"trials.csv", "intervals.csv", "probes.csv"}
    tables = {}
    for name, spec in meta["数据表"].items():
        raw = (path / name).read_bytes()
        assert hashlib.sha256(raw).hexdigest() == spec["SHA256"]
        reader = csv.DictReader(StringIO(raw.decode("utf-8-sig"), newline=""))
        assert reader.fieldnames == list(session_data.TABLE_FIELDS[name])
        rows = list(reader)
        assert len(rows) == spec["行数"]
        assert all(row["会话编号"] == meta["会话编号"] for row in rows)
        tables[name] = rows
    return meta, tables


def check_joins(meta, tables, expected_starts=None):
    def interval_key(row):
        return row["会话编号"], row["阶段"], row["区段"]

    intervals = {interval_key(row): row for row in tables["intervals.csv"]}
    assert len(intervals) == len(tables["intervals.csv"])
    trials_by_interval = defaultdict(list)
    for i, row in enumerate(tables["trials.csv"], start=1):
        assert int(row["试次编号"]) == i
        if row["阶段"] in {"main", "prac3"}:
            key = interval_key(row)
            assert row["组块"] == intervals[key]["组块"]
            trials_by_interval[key].append(row)
        else:
            assert row["阶段"] in {"prac1", "prac2"} and row["区段"] == ""
        if row["作答状态"] == "responded":
            rt = float(row["反应时"])
            assert 0 <= rt < float(row["可作答时长s"])
            assert row["反应键"] and row["按键时刻s"]
            assert int(row["过快"]) == int(rt < 0.25)
        else:
            assert row["反应键"] == row["反应时"] == row["过快"] == ""
            assert row["正确"] == ("0" if row["作答状态"] == "timeout" else "")
    for key, interval in intervals.items():
        trials = trials_by_interval[key]
        statuses = Counter(row["作答状态"] for row in trials)
        assert len(trials) == int(interval["试次数"])
        assert sum(row["正确"] == "1" for row in trials) == int(interval["正确数"])
        assert statuses["responded"] == int(interval["作答数"])
        assert statuses["timeout"] == int(interval["截止未答数"])
    starts = random.Random(f"{meta['会话编号']}:probe-start")
    for i, probe in enumerate(tables["probes.csv"], start=1):
        interval = intervals[interval_key(probe)]
        assert probe["区段"] == probe["插入位置"] and probe["组块"] == interval["组块"]
        assert int(probe["探测编号"]) == i
        # 测试固定了滑块起点时按给定序列核对，否则沿用会话随机流。
        expected = (
            expected_starts[i - 1]
            if expected_starts is not None
            else starts.randrange(101)
        )
        assert int(probe["滑块起点"]) == expected
        assert 0 <= float(probe["评价值"]) <= 100
    assert meta["参数SHA256"] == session_data.parameter_hash(meta["运行参数"])


def virtual_display(clock):
    """Return a window namespace and the visual module that builds it."""
    window = SimpleNamespace(
        flip=clock.flip,
        monitorFramePeriod=clock.frame_period,
        getActualFrameRate=lambda **_: 1 / clock.frame_period,
        setMouseVisible=lambda _state: None,
        close=lambda: None,
    )
    visual = SimpleNamespace(
        Window=lambda **_: window,
        TextStim=VirtualStim,
        Rect=VirtualStim,
        Line=VirtualStim,
        Circle=VirtualStim,
    )
    return visual, window


def verify_export(tmpdir):
    clock = VirtualClock()
    visual, window = virtual_display(clock)
    keyboard = ScriptedKeyboard(clock.getTime)
    info = {"被试编号": "QA-EXPORT-01", "姓名": "合成"}
    with ExitStack() as mocks:
        mocks.enter_context(patch.object(task, "visual", visual))
        mocks.enter_context(patch.object(task.psylog, "defaultClock", clock))
        mocks.enter_context(patch.object(task.core, "wait", clock.wait))
        mocks.enter_context(
            patch.dict(
                CFG,
                {
                    "DEBUG_FAST": False,
                    "N_INTERVALS": 288,
                    "BREAK_EVERY": 36,
                    "WINDOW_CHOICES": (2.0, 3.0, 4.0),
                    "FIX_CHOICES": (0.08,),
                },
            )
        )
        fixed_time = datetime(2026, 1, 1)
        mocks.enter_context(
            patch.object(task, "datetime", SimpleNamespace(now=lambda: fixed_time))
        )
        root = tmpdir / "data"
        batch_id = "a" * 32
        exp = task.StroopEfficacyExp(
            info,
            keyboard=keyboard,
            entrypoint=ENTRYPOINT,
            mode="formal",
            archive_root=root,
            formal_run=FormalRun(
                1, "main", archive_owner=SYNTHETIC_ARCHIVE_OWNER, batch_id=batch_id
            ),
        )
        rerun = task.StroopEfficacyExp(
            info,
            keyboard=ScriptedKeyboard(clock.getTime),
            entrypoint=ENTRYPOINT,
            mode="formal",
            archive_root=root,
            formal_run=FormalRun(
                1, "main", archive_owner=SYNTHETIC_ARCHIVE_OWNER, batch_id=batch_id
            ),
        )
        exp.save()
        rerun.save()
        first_meta, empty = read_snapshot(exp.outdir)
        rerun_meta, _ = read_snapshot(rerun.outdir)
        assert not any(empty.values())
        assert (
            exp.outdir != rerun.outdir
            and first_meta["会话编号"] != rerun_meta["会话编号"]
        )
        assert first_meta["导出版本"] == 4 and first_meta["RT单位"] == "s"
        assert first_meta["批次ID"] == batch_id
        assert "批次用途" not in first_meta and "person_id" not in first_meta
        assert first_meta["会话开始时间"] == rerun_meta["会话开始时间"]
        assert first_meta[SESSION_OWNER_FIELD] != rerun_meta[SESSION_OWNER_FIELD]
        assert SYNTHETIC_ARCHIVE_OWNER not in first_meta[SESSION_OWNER_FIELD]
        assert "姓名" not in first_meta and "合成" not in str(exp.outdir)
        assert (
            exp.outdir.parent == rerun.outdir.parent == root / "formal" / "QA-EXPORT-01"
        )
        assert (
            first_meta["脚本SHA256"]
            == hashlib.sha256(ENTRYPOINT.read_bytes()).hexdigest()
        )
        for filename in ("stroop_efficacy/experiment.py", "ui/operator.py"):
            assert (
                first_meta["模块SHA256"][filename]
                == hashlib.sha256(
                    (ENTRYPOINT.parent / filename).read_bytes()
                ).hexdigest()
            )
        assert first_meta["正式调度"]["版本"]

        present = exp._present_target

        def scripted_targets(*presses):
            pending = iter(presses)

            def show(ink, word):
                onset = present(ink, word)
                if press := next(pending, None):
                    key, delay = press
                    keyboard.queue(key, onset + delay)
                return onset

            return patch.object(exp, "_present_target", show)

        with scripted_targets(("d", 0.3123456789)):
            exp._practice_trial("red", "", with_fb=False, phase="prac1")
        with scripted_targets(("f", 0.32)):
            exp._practice_trial("red", "绿", with_fb=False, phase="prac2")
        with (
            scripted_targets(),
            patch.object(
                exp, "make_trial_content", return_value=("red", "绿", "incongruent")
            ),
        ):
            exp.run_interval(
                0,
                1.0,
                "performance",
                phase="prac3",
                practice_yoke=task.YokeWindow(init=[]),
            )
        with (
            scripted_targets(("d", 0.3123456789), ("f", 0.26)),
            patch.object(
                exp,
                "make_trial_content",
                return_value=("red", "绿", "incongruent"),
            ),
        ):
            exp.run_interval(0, 2.0, "performance")
        probe_start = random.Random(f"{exp.session_id}:probe-start").randrange(101)
        played_probe = False

        def flip_probe():
            nonlocal played_probe
            onset = clock.flip()
            if not played_probe:
                keyboard.queue("left" if probe_start == 100 else "right", onset + 0.01)
                keyboard.queue("space", onset + 0.03)
                played_probe = True
            return onset

        mouse = SimpleNamespace(getPressed=lambda: [False])
        with (
            patch.object(window, "flip", flip_probe),
            patch.object(task, "MouseClass", return_value=mouse),
        ):
            exp.run_probe("efficacy", after_interval=0)
        previous_manifest = (Path(exp.outdir) / "meta.json").read_bytes()
        replace = os.replace

        def stop_mid_publish(src, dst):
            if Path(dst).name == "trials.csv":
                raise OSError("simulated interrupted publication")
            replace(src, dst)

        with patch.object(session_data.os, "replace", stop_mid_publish):
            try:
                exp.save()
            except OSError as exc:
                assert str(exc) == "simulated interrupted publication"
            else:
                raise AssertionError("Simulated failure did not interrupt publication")
        assert (Path(exp.outdir) / "meta.json").read_bytes() == previous_manifest
        interval_bytes = (Path(exp.outdir) / "intervals.csv").read_bytes()
        assert (
            hashlib.sha256(interval_bytes).hexdigest()
            != first_meta["数据表"]["intervals.csv"]["SHA256"]
        )
        assert session_data.read_session_snapshot(Path(exp.outdir)) == (
            first_meta,
            True,
        )
        exp.save()
        check_joins(*read_snapshot(exp.outdir))

        manifest = Path(exp.outdir) / "meta.json"
        valid_manifest = manifest.read_bytes()
        wrong_rows = json.loads(valid_manifest)
        wrong_rows["数据表"]["trials.csv"]["行数"] += 1
        manifest.write_text(json.dumps(wrong_rows), encoding="utf-8")
        assert session_data.read_session_snapshot(Path(exp.outdir)) == (
            first_meta,
            True,
        )
        manifest.write_bytes(valid_manifest)

        with (
            scripted_targets(("escape", 0.30)),
        ):
            try:
                exp.run_interval(36, exp.main_schedule.windows[36], "performance")
            except task.SessionInterrupted:
                pass
            else:
                raise AssertionError(
                    "Synthetic Escape did not interrupt the main interval"
                )
        meta, tables = read_snapshot(exp.outdir)
        check_joins(meta, tables)
        assert (
            meta["会话编号"] == first_meta["会话编号"]
            and meta["完整区段数"] == meta["中断区段数"] == 1
        )
        assert [row["区段状态"] for row in tables["intervals.csv"]] == [
            "completed",
            "completed",
            "interrupted",
        ]
        assert [row["组块"] for row in tables["intervals.csv"]] == ["", "1", "2"]
        assert tables["trials.csv"][-1]["作答状态"] == "interrupted"
        formal_first = next(
            row for row in tables["trials.csv"] if row["阶段"] == "main"
        )
        assert math.isclose(
            float(formal_first["反应时"]), 0.3123456789, rel_tol=0, abs_tol=1e-10
        )
        assert tables["intervals.csv"][1]["作答数"] == "2"
        assert tables["intervals.csv"][1]["截止未答数"] == "1"
        probe = tables["probes.csv"][0]
        assert probe["探针类型"] == "efficacy"
        assert float(probe["评价值"]) != int(probe["滑块起点"])


def verify_third_practice(tmpdir, *, interrupt_at=None):
    """第三轮练习须完成四段和两道滑块，才在存档里记为完成。"""
    clock = VirtualClock()
    visual, window = virtual_display(clock)
    keyboard = ScriptedKeyboard(clock.getTime)
    info = {"被试编号": "QA-EXPORT-03", "姓名": "合成"}
    color_keys = {CFG["COLOR_RGB"][ink]: key for ink, key in CFG["KEYS"].items()}
    with ExitStack() as mocks:
        mocks.enter_context(patch.object(task, "visual", visual))
        mocks.enter_context(patch.object(task.psylog, "defaultClock", clock))
        mocks.enter_context(patch.object(task.core, "wait", clock.wait))
        owner = SYNTHETIC_ARCHIVE_OWNER
        exp = task.StroopEfficacyExp(
            info,
            keyboard=keyboard,
            entrypoint=ENTRYPOINT,
            mode="formal",
            archive_root=tmpdir / "data",
            formal_run=FormalRun(1, "prac3", archive_owner=owner),
        )
        mouse = SimpleNamespace(getPressed=lambda: [False])
        mocks.enter_context(patch.object(task, "MouseClass", return_value=mouse))
        # 第一道滑块从上界 100 起，必须向左移动；第二道沿用会话随机流。
        forced_starts = [
            100,
            random.Random(f"{exp.session_id}:probe-start").randrange(101),
        ]
        starts = iter(forced_starts)
        planned_intervals = (interval for interval, _ in CFG["PRAC_PROBES"])
        moves = ("left" if start == 100 else "right" for start in forced_starts)
        probe_inputs = zip(planned_intervals, moves, strict=True)
        mocks.enter_context(
            patch.object(
                exp,
                "probe_start_rng",
                SimpleNamespace(randrange=lambda _n: next(starts)),
            )
        )
        mocks.enter_context(patch.object(exp, "wait_space", return_value="space"))
        original_clear = exp._clear_response_buffer

        def armed_clear():
            # 滑块首帧后再模拟移动和确认。
            original_clear()
            armed.append(True)

        armed = []
        mocks.enter_context(
            patch.object(exp, "_clear_response_buffer", side_effect=armed_clear)
        )

        def respond(_keys, onset, _deadline):
            press = onset + 0.3
            clock.wait(press - clock.getTime())
            return color_keys[tuple(exp.word.color)], press, None

        mocks.enter_context(
            patch.object(exp.timed_input, "wait_for_response", side_effect=respond)
        )

        def flip():
            timestamp = clock.flip()
            if armed:
                armed.clear()
                interval, move = next(probe_inputs)
                if interval == interrupt_at:
                    keyboard.queue("escape", timestamp + 0.01)
                else:
                    keyboard.queue(move, timestamp + 0.01)
                    keyboard.queue("space", timestamp + 0.03)
            return timestamp

        mocks.enter_context(patch.object(window, "flip", flip))
        try:
            exp.practice_free_window()
        except task.SessionInterrupted:
            assert interrupt_at is not None
        else:
            assert interrupt_at is None
            exp.finish("completed")

        completed = interrupt_at is None
        expected_intervals = CFG["N_PRAC3"] if completed else interrupt_at
        expected_probes = [
            ("prac3", str(interval), str(interval), kind)
            for interval, kind in ((2, "efficacy"), (4, "reward"))
            if completed or interval < interrupt_at
        ]
        meta, tables = read_snapshot(exp.outdir)
        check_joins(meta, tables, expected_starts=forced_starts)
        assert meta["采集阶段"] == "prac3"
        assert meta["会话状态"] == ("completed" if completed else "interrupted")
        assert meta["第三轮练习完成"] is completed
        assert len(tables["intervals.csv"]) == expected_intervals
        assert [
            (row["阶段"], row["区段"], row["插入位置"], row["探针类型"])
            for row in tables["probes.csv"]
        ] == expected_probes
        if expected_probes:
            first_probe = tables["probes.csv"][0]
            assert int(first_probe["滑块起点"]) == 100
            assert float(first_probe["评价值"]) != 100

        (exp.outdir.parent / f".registration-owner-{owner}").write_text(
            "", encoding="utf-8"
        )
        entry = archive.describe_session(
            exp.outdir, "QA-EXPORT-03", "formal", registered_owner=owner
        )
        assert entry.snapshot == "current" and entry.third_completed is completed
        assert entry.completed == expected_intervals


def verify_snapshot_retries(directory):
    directory.mkdir()
    tables = [(name, []) for name in session_data.TABLE_FIELDS]
    session_data.write_snapshot(directory, tables, {"会话状态": "running"})
    replace = os.replace
    errors = {session_data.RECOVERY_FILE: 5, "trials.csv": 32, "meta.json": 33}

    def replace_busy(source, target):
        if target.name in errors:
            failure = PermissionError("QA busy file")
            failure.winerror = errors.pop(target.name)
            raise failure
        replace(source, target)

    with (
        patch.object(session_data.os, "replace", side_effect=replace_busy),
        patch.object(session_data, "sleep") as wait,
    ):
        session_data.write_snapshot(directory, tables, {"会话状态": "completed"})
        assert not errors and wait.call_count == 3

    current, recovered = session_data.read_session_snapshot(directory)
    assert not recovered and current["会话状态"] == "completed"
    with ZipFile(directory / session_data.RECOVERY_FILE) as backup:
        previous, _ = session_data.checked_snapshot(backup.read)
    assert previous["会话状态"] == "running"

    for winerror, attempts in ((5, 6), (None, 1)):
        failure = PermissionError("QA persistent failure")
        if winerror is not None:
            failure.winerror = winerror
        with (
            patch.object(session_data.os, "replace", side_effect=failure) as busy,
            patch.object(session_data, "sleep") as wait,
        ):
            try:
                session_data.write_snapshot(directory, tables, {"会话状态": "error"})
            except PermissionError as exc:
                assert exc is failure
            else:
                raise AssertionError("A persistently busy archive was treated as saved")
            assert busy.call_count == attempts and wait.call_count == attempts - 1
    assert session_data.read_session_snapshot(directory) == (current, False)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError(
            "Run without Python optimization so export assertions remain enabled."
        )
    with TemporaryDirectory() as directory:
        verify_export(Path(directory))
        verify_third_practice(Path(directory) / "third-practice")
        for interval, _ in CFG["PRAC_PROBES"]:
            verify_third_practice(
                Path(directory) / f"interrupt-practice-{interval}",
                interrupt_at=interval,
            )
        verify_snapshot_retries(Path(directory) / "snapshot-retries")
    print(
        "Behavior exports passed: reruns, joins, third-practice probes, missing responses,"
        " interrupted publication, and bounded retries."
    )
