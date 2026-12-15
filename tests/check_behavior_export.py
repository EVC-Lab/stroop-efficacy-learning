"""验证 PsychoPy 任务用合成输入写出的数据契约。"""

import codecs
import csv
import hashlib
import json
import math
import os
import random
import re
from collections import Counter, defaultdict
from contextlib import ExitStack
from copy import deepcopy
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
from stroop_efficacy.design import CFG, YokeWindow, make_main_schedule, run_settings
from stroop_efficacy.formal_progress import FormalRun
from stroop_efficacy.session_export import prepare_snapshot


def verify_metadata_dictionary(meta):
    """Every serialized JSON leaf has an English key and a documented path."""
    dictionary = (ENTRYPOINT.parent / "docs/behavior-data-dictionary.md").read_text(
        encoding="utf-8"
    )
    section = dictionary.split("## `meta.json` 数据字典 / Metadata dictionary", 1)[
        1
    ].split("\n## ", 1)[0]
    paths = re.findall(r"^\| `([^`]+)` \|", section, re.MULTILINE)
    orphan_prefix = "orphan_trials[]."
    assert {
        path.removeprefix(orphan_prefix)
        for path in paths
        if path.startswith(orphan_prefix)
    } == set(session_data.TABLE_FIELDS["trials.csv"])
    documented = tuple(re.escape(path).replace(r"\*", r"[^.]+") for path in paths)

    def visit(value, path=""):
        assert value != "", f"{path}: missing JSON fields must use null"
        if isinstance(value, dict):
            for key, entry in value.items():
                assert re.fullmatch(r"[a-z][a-z0-9]*(?:_[a-z0-9]+)*", key), key
                visit(entry, f"{path}.{key}" if path else key)
        elif isinstance(value, (list, tuple)) and any(
            isinstance(item, dict) for item in value
        ):
            for item in value:
                visit(item, f"{path}[]")
        elif (
            isinstance(value, (list, tuple))
            and not value
            and any(item.startswith(re.escape(f"{path}[].")) for item in documented)
        ):
            return
        else:
            assert any(re.fullmatch(item, path) for item in documented), path

    visit(meta)


def read_snapshot(directory):
    path = Path(directory)
    meta = json.loads((path / "meta.json").read_text(encoding="utf-8"))
    verify_metadata_dictionary(meta)
    assert set(meta["tables"]) == {"trials", "intervals", "probes"}
    tables = {}
    for stem, spec in meta["tables"].items():
        name = f"{stem}.csv"
        raw = (path / name).read_bytes()
        assert hashlib.sha256(raw).hexdigest() == spec["sha256"]
        assert raw.startswith(codecs.BOM_UTF8)
        reader = csv.DictReader(StringIO(raw.decode("utf-8-sig"), newline=""))
        assert reader.fieldnames == list(session_data.TABLE_FIELDS[name])
        rows = list(reader)
        assert len(rows) == spec["row_count"]
        assert all(row["session_id"] == meta["session_id"] for row in rows)
        assert meta["sequence_group"] in {"A", "B"}
        assert all(row["sequence_group"] == meta["sequence_group"] for row in rows)
        assert all(
            value.isascii()
            for row in rows
            for key, value in row.items()
            if key != "word"
        )
        if name == "trials.csv":
            for row in rows:
                if row["condition"] == "mapping":
                    assert row["word"] == "color_patch"
                else:
                    assert row["word"] in meta["settings"]["word"].values()
        tables[name] = rows
    return meta, tables


def check_joins(meta, tables, expected_starts=None):
    def interval_key(row):
        return row["session_id"], row["phase"], row["interval_index"]

    intervals = {interval_key(row): row for row in tables["intervals.csv"]}
    assert len(intervals) == len(tables["intervals.csv"])
    trials_by_interval = defaultdict(list)
    for i, row in enumerate(tables["trials.csv"], start=1):
        assert int(row["trial_index"]) == i
        if row["phase"] in {"main", "prac3", "calibration"}:
            key = interval_key(row)
            assert row["block_index"] == intervals[key]["block_index"]
            trials_by_interval[key].append(row)
        else:
            assert row["phase"] in {"prac1", "prac2"} and row["interval_index"] == ""
        if row["response_status"] == "responded":
            rt = float(row["rt_s"])
            assert 0 <= rt < float(row["available_response_time_s"])
            assert row["response_key"] and row["key_press_time_s"]
            assert int(row["too_fast"]) == int(rt < 0.25)
        else:
            assert row["response_key"] == row["rt_s"] == row["too_fast"] == ""
            assert row["correct"] == (
                "0" if row["response_status"] == "timeout" else ""
            )
    for key, interval in intervals.items():
        trials = trials_by_interval[key]
        statuses = Counter(row["response_status"] for row in trials)
        assert len(trials) == int(interval["trial_count"])
        assert sum(row["correct"] == "1" for row in trials) == int(
            interval["correct_count"]
        )
        assert statuses["responded"] == int(interval["response_count"])
        assert statuses["timeout"] == int(interval["timeout_count"])
    starts = random.Random(f"{meta['session_id']}:probe-start")
    for i, probe in enumerate(tables["probes.csv"], start=1):
        interval = intervals[interval_key(probe)]
        assert (
            probe["interval_index"] == probe["after_interval_index"]
            and probe["block_index"] == interval["block_index"]
        )
        assert int(probe["probe_index"]) == i
        # 测试固定了滑块起点时按给定序列核对，否则沿用会话随机流。
        expected = (
            expected_starts[i - 1]
            if expected_starts is not None
            else starts.randrange(101)
        )
        assert int(probe["slider_start"]) == expected
        assert 0 <= float(probe["rating"]) <= 100
    assert meta["settings_sha256"] == session_data.parameter_hash(meta["settings"])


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


def verify_error_snapshot():
    """计分后区段落表前出错，区段分和刺激数使用不同的统计范围。"""
    settings = run_settings("formal")
    session = SimpleNamespace(
        session_id="p1-" + "1" * 32,
        subj="QA-ERROR",
        mode="formal",
        session_status="error",
        started_at="start",
        finished_at="end",
        assignment="auto",
        group="正向",
        formal_run=FormalRun(1, "main", archive_owner=SYNTHETIC_ARCHIVE_OWNER),
        main_confirmed=True,
        settings=settings,
        main_schedule=make_main_schedule(False, random.Random(1), settings),
        yoke=YokeWindow(),
        total_score=30,
        build_info={
            "schema_version": 2,
            "package_kind": "bundle",
            "release_version": "1.2.3",
            "module_sha256": {"stroop_efficacy/experiment.py": "test-digest"},
        },
        code_commit="commit",
        script_hash="hash",
        module_hashes={},
        refresh_hz=60,
        frame_period=1 / 60,
        rows_intervals=[
            dict(阶段="calibration", 区段=3),
            dict(
                阶段="main",
                区段=1,
                区段得分=10,
                试次数=1,
                区段状态="completed",
                中断阶段="",
            ),
            dict(
                阶段="main",
                区段=2,
                区段得分=0,
                试次数=1,
                区段状态="completed",
                中断阶段="",
            ),
        ],
        rows_trials=[
            dict(阶段="prac1", 区段=""),
            dict(阶段="calibration", 区段=3),
            dict(阶段="main", 区段=1, 墨色="red", 词="绿", 反应键="d"),
            dict(阶段="main", 区段=2, 墨色="red", 词="绿", 反应键=""),
            dict(阶段="main", 区段=3, 墨色="red", 词="绿", 反应键="d"),
            dict(阶段="main", 区段=3, 墨色="red", 词="绿", 反应键="d"),
        ],
        rows_probes=[],
    )
    before = deepcopy(vars(session))
    tables, meta = prepare_snapshot(session, keyboard_backend="ptb")
    assert tuple(name for name, _ in tables) == (
        "intervals.csv",
        "trials.csv",
        "probes.csv",
    )
    verify_metadata_dictionary(meta)
    assert meta["package_kind"] == meta["build_info"]["package_kind"] == "bundle"
    assert meta["build_info"]["release_version"] == "1.2.3"
    assert meta["build_info"]["module_sha256"] == [
        {"path": "stroop_efficacy/experiment.py", "sha256": "test-digest"}
    ]
    assert dict(tables)["trials.csv"] == before["rows_trials"][:4]
    assert (
        meta["orphan_trials"]
        == [
            dict(
                phase="main",
                interval_index=3,
                ink_color="red",
                word="绿",
                response_key="d",
            )
        ]
        * 2
    )
    assert (
        meta["scored_interval_count"] == 2
        and meta["total_points"] == 10
        and meta["mean_points_per_scored_interval"] == 5
    )
    assert meta["main_stimulus_presented_counts"]["red"]["green"] == 4
    assert meta["main_stimulus_responded_counts"]["red"]["green"] == 3
    assert (
        meta["app_version"] == "stroop-efficacy-bundle-1.2.3"
        and "runtime_environment" not in meta
    )
    for key in (
        "rows_intervals",
        "rows_trials",
        "rows_probes",
        "settings",
        "build_info",
        "total_score",
    ):
        assert getattr(session, key) == before[key]

    session.finished_at = ""
    session.build_info = {}
    session.refresh_hz = None
    session.rows_intervals = []
    session.rows_trials = [
        dict(
            阶段="main",
            区段=1,
            墨色="red",
            词="绿",
            反应键="",
            按键时刻s="",
            反应时="",
            过快="",
            正确=0,
            试次中断=0,
            作答状态="timeout",
        )
    ]
    _, metadata = prepare_snapshot(session, keyboard_backend="ptb")
    decoded = json.loads(json.dumps(metadata))
    verify_metadata_dictionary(decoded)
    for key in (
        "finished_at",
        "build_info",
        "refresh_hz",
        "mean_points_per_scored_interval",
        "mean_trials_per_scored_interval",
        "yoke_mean_correct_per_s",
    ):
        assert decoded[key] is None
    (orphan,) = decoded["orphan_trials"]
    for key in ("key_press_time_s", "response_key", "rt_s", "too_fast"):
        assert orphan[key] is None
    assert orphan["correct"] == orphan["trial_interrupted"] == 0
    assert orphan["word"] == "绿"
    assert decoded["total_points"] == 0
    assert "runtime_environment" not in decoded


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
            and first_meta["session_id"] != rerun_meta["session_id"]
        )
        assert first_meta["export_version"] == 8 and first_meta["rt_unit"] == "s"

        trials_file = Path(exp.outdir) / "trials.csv"
        trials_data = trials_file.read_bytes()
        wrong_header = trials_data.replace(b"participant_code", b"participant_id", 1)
        bad_meta = json.loads((trials_file.parent / "meta.json").read_bytes())
        bad_meta["tables"]["trials"]["sha256"] = hashlib.sha256(
            wrong_header
        ).hexdigest()
        files = {
            name: (trials_file.parent / name).read_bytes()
            for name in session_data.TABLE_FIELDS
        }
        files["trials.csv"] = wrong_header
        files["meta.json"] = json.dumps(bad_meta).encode("utf-8")
        assert session_data.checked_snapshot(files.__getitem__) is None
        assert first_meta["batch_id"] == batch_id
        assert "批次用途" not in first_meta and "person_id" not in first_meta
        assert first_meta["started_at"] == rerun_meta["started_at"]
        assert first_meta[SESSION_OWNER_FIELD] != rerun_meta[SESSION_OWNER_FIELD]
        assert SYNTHETIC_ARCHIVE_OWNER not in first_meta[SESSION_OWNER_FIELD]
        assert "姓名" not in first_meta and "合成" not in str(exp.outdir)
        assert (
            exp.outdir.parent == rerun.outdir.parent == root / "formal" / "QA-EXPORT-01"
        )
        assert (
            first_meta["entrypoint_sha256"]
            == hashlib.sha256(ENTRYPOINT.read_bytes()).hexdigest()
        )
        module_digests = {
            item["path"]: item["sha256"] for item in first_meta["module_sha256"]
        }
        for filename in ("stroop_efficacy/experiment.py", "ui/operator.py"):
            assert (
                module_digests[filename]
                == hashlib.sha256(
                    (ENTRYPOINT.parent / filename).read_bytes()
                ).hexdigest()
            )
        assert first_meta["main_schedule"]["version"]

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
                practice_yoke=task.YokeWindow(),
            )
        with (
            scripted_targets(("d", 0.32)),
            patch.object(
                exp, "make_trial_content", return_value=("red", "绿", "incongruent")
            ),
        ):
            exp.run_interval(0, 3.0, "", phase="calibration")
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
            != first_meta["tables"]["intervals"]["sha256"]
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
        wrong_rows["tables"]["trials"]["row_count"] += 1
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
            meta["session_id"] == first_meta["session_id"]
            and meta["completed_interval_count"]
            == meta["interrupted_interval_count"]
            == 1
        )
        assert [row["interval_status"] for row in tables["intervals.csv"]] == [
            "completed",
            "completed",
            "completed",
            "interrupted",
        ]
        assert [row["block_index"] for row in tables["intervals.csv"]] == [
            "",
            "",
            "1",
            "2",
        ]
        calibration = tables["intervals.csv"][1]
        assert (
            calibration["phase"] == "calibration"
            and calibration["correct_count"] == "1"
        )
        assert all(
            calibration[key] == ""
            for key in (
                "scheduled_source",
                "reward_source",
                "interval_points",
                "feedback_onset_s",
                "feedback_offset_s",
                "feedback_delay_s",
                "feedback_duration_s",
            )
        )
        assert tables["trials.csv"][-1]["response_status"] == "interrupted"
        formal_first = next(
            row for row in tables["trials.csv"] if row["phase"] == "main"
        )
        assert math.isclose(
            float(formal_first["rt_s"]), 0.3123456789, rel_tol=0, abs_tol=1e-10
        )
        assert tables["intervals.csv"][2]["response_count"] == "2"
        assert tables["intervals.csv"][2]["timeout_count"] == "1"
        probe = tables["probes.csv"][0]
        assert probe["probe_type"] == "efficacy"
        assert float(probe["rating"]) != int(probe["slider_start"])


def verify_third_practice(tmpdir, *, interrupt_at=None):
    """第三轮练习须完成六段和两道滑块，才在存档里记为完成。"""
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
        expected_windows = (2, 2, 3, 4, 4, 3)
        expected_intervals = len(expected_windows) if completed else interrupt_at
        expected_probes = [
            ("prac3", str(interval), str(interval), kind)
            for interval, kind in ((2, "efficacy"), (5, "reward"))
            if completed or interval < interrupt_at
        ]
        meta, tables = read_snapshot(exp.outdir)
        check_joins(meta, tables, expected_starts=forced_starts)
        assert meta["stage"] == "prac3"
        assert meta["session_status"] == ("completed" if completed else "interrupted")
        assert meta["third_practice_completed"] is completed
        assert (
            tuple(float(row["response_window_s"]) for row in tables["intervals.csv"])
            == expected_windows[:expected_intervals]
        )
        assert [
            (
                row["phase"],
                row["interval_index"],
                row["after_interval_index"],
                row["probe_type"],
            )
            for row in tables["probes.csv"]
        ] == expected_probes
        if expected_probes:
            first_probe = tables["probes.csv"][0]
            assert int(first_probe["slider_start"]) == 100
            assert float(first_probe["rating"]) != 100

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
    session_data.write_snapshot(directory, tables, {"session_status": "running"})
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
        session_data.write_snapshot(directory, tables, {"session_status": "completed"})
        assert not errors and wait.call_count == 3

    current, recovered = session_data.read_session_snapshot(directory)
    assert not recovered and current["session_status"] == "completed"
    with ZipFile(directory / session_data.RECOVERY_FILE) as backup:
        previous, _ = session_data.checked_snapshot(backup.read)
    assert previous["session_status"] == "running"

    manifest = directory / "meta.json"
    backup_file = directory / session_data.RECOVERY_FILE
    original = manifest.read_bytes()
    for invalid in (
        {**current, "export_version": session_data.EXPORT_VERSION - 1},
        [],
        None,
        {**current, "export_version": 8.0},
    ):
        manifest.write_text(json.dumps(invalid), encoding="utf-8")
        assert session_data.read_session_snapshot(directory) == (previous, True)
    with ZipFile(backup_file) as backup:
        files = {name: backup.read(name) for name in backup.namelist()}
    files["meta.json"] = json.dumps(
        {**previous, "export_version": session_data.EXPORT_VERSION - 1}
    ).encode()
    with ZipFile(backup_file, "w") as backup:
        for name, contents in files.items():
            backup.writestr(name, contents)
    assert session_data.read_session_snapshot(directory) == (None, False)
    manifest.write_bytes(original)

    for winerror, attempts in ((5, 6), (None, 1)):
        failure = PermissionError("QA persistent failure")
        if winerror is not None:
            failure.winerror = winerror
        with (
            patch.object(session_data.os, "replace", side_effect=failure) as busy,
            patch.object(session_data, "sleep") as wait,
        ):
            try:
                session_data.write_snapshot(
                    directory, tables, {"session_status": "error"}
                )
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
    verify_error_snapshot()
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
