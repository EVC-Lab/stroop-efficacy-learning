"""Check interval timing with a virtual clock or a real PsychoPy window.

Usage: python tests/check_timing.py [--psychopy-window | --ptb-keyboard] [--fullscreen] [--isi 0.25]
Simulated keypresses use the task's normal event and timing logic. With --psychopy-window,
flip times come from PsychoPy; the test does not measure physical display latency.
"""

import argparse
import csv
import hashlib
import json
import math
import random
import sys
from collections import Counter, deque
from contextlib import ExitStack
from fractions import Fraction
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from run import ENTRYPOINT
from stroop_efficacy import experiment as task
from stroop_efficacy import session_data
from stroop_efficacy.design import CFG, run_settings
from stroop_efficacy.formal_progress import FormalRun


SYNTHETIC_ARCHIVE_OWNER = "0" * 32


class VirtualClock:
    frame_period = 1 / 60

    def __init__(self):
        self.now = 0.0

    def getTime(self):
        return self.now

    def wait(self, seconds, **_):
        self.now += seconds

    def flip(self):
        # Compare against the frame timestamp as division can round down at a boundary.
        frame = math.floor(self.now / self.frame_period)
        timestamp = frame * self.frame_period
        while timestamp <= self.now:
            frame += 1
            timestamp = frame * self.frame_period
        self.now = timestamp
        return timestamp


class VirtualStim:
    def __init__(self, _window, text="", **settings):
        self.text = text
        self.__dict__.update(settings)

    def draw(self):
        pass

    def setColor(self, color):
        self.color = color


class ScriptedKeyboard:
    def __init__(self, now):
        self.now = now
        self.pending = []

    def getBackend(self):
        return "ptb"

    def start(self):
        pass

    def stop(self):
        pass

    def clearEvents(self):
        self.pending.clear()

    def getKeys(self, keyList=None, waitRelease=False):
        ready = [
            key
            for key, available_at in self.pending
            if available_at <= self.now()
            and (not keyList or key.name in keyList)
            and key.released == waitRelease
        ]
        self.pending = [(key, at) for key, at in self.pending if key not in ready]
        return ready

    def queue(self, name, timestamp, available_at=None, released=False):
        if available_at is None:
            available_at = timestamp
        self.pending.append(
            (
                SimpleNamespace(name=name, tDown=timestamp, released=released),
                available_at,
            )
        )


def check_virtual_flips():
    clock = VirtualClock()
    for frame in range(1, 601):
        last_flip = clock.getTime()
        assert clock.flip() > last_flip
        assert clock.getTime() == frame * clock.frame_period
    clock.wait(0.010)
    assert clock.flip() == 601 * clock.frame_period


def check_deadline_poll():
    """An on-time press can be retrieved after cutoff. A press at cutoff is excluded."""
    clock = VirtualClock()
    response_keys = ["d", "f", "escape"]
    timed_input = task.TimedInput(ScriptedKeyboard(clock.getTime))
    with patch.object(task.psylog, "defaultClock", clock):
        clock.now = 2.01
        timed_input.keyboard.queue("f", 2.003)
        timed_input.keyboard.queue("d", 1.999, available_at=2.005, released=True)
        assert timed_input.wait_for_response(response_keys, 1.0, 2.0) == (
            "d",
            1.999,
            None,
        )
        timed_input.keyboard.queue("d", 0.999)
        timed_input.keyboard.queue("d", 2.0)
        timed_input.keyboard.queue("d", 2.001)
        assert timed_input.wait_for_response(response_keys, 1.0, 2.0) == (
            "",
            None,
            None,
        )
        timed_input.keyboard.queue("space", 2.005)
        assert [key.name for key in timed_input.poll_keys(["space"])] == ["space"]
        timed_input.keyboard.queue("space", 2.005, released=True)
        assert timed_input.poll_keys(["space"]) == []
        timed_input.keyboard.queue("d", 2.006)
        timed_input.keyboard.queue("escape", 2.007)
        timed_input.keyboard.queue("f", 2.008)
        assert timed_input.wait_for_response(response_keys, 2.0, 3.0) == (
            "d",
            2.006,
            2.007,
        )


def check_feedback_deadline():
    """Invalid deadlines raise before any feedback is drawn."""
    exp = task.StroopEfficacyExp.__new__(task.StroopEfficacyExp)
    for deadline in (None, math.nan, math.inf, -math.inf):
        try:
            exp._fb_interval(0.0, "performance", deadline)
        except ValueError as exc:
            assert "截止时刻" in str(exc)
        else:
            raise AssertionError(f"Feedback accepted an invalid deadline: {deadline!r}")


def check_refresh_rate():
    assert task.resolve_frame_timing(60.0, None) == (60.0, 1 / 60)
    assert task.resolve_frame_timing(360.0, None) == (360.0, 1 / 360)
    for measured in (None, 0.0, 1.0, 5000.0, math.nan, math.inf):
        assert task.resolve_frame_timing(measured, 1 / 144) == (None, 1 / 144)
    assert task.resolve_frame_timing(math.nan, math.inf) == (None, 1 / 60)


def check_formal_protocol(exp, color_keys):
    """Check both observed schedules before running them through the real task loop."""
    a_info = {"被试编号": "QA-PROTOCOL-1", "漂移方向": "自动"}
    b_info = {**a_info, "被试编号": "QA-PROTOCOL-2"}
    exp.update_info(a_info)
    schedule = exp.main_schedule
    exp.update_info(b_info)
    complement = exp.main_schedule
    assert (schedule.sequence, complement.sequence) == ("A", "B")
    assert schedule.windows == complement.windows == (2, 2, 3, 3, 4, 4) * 48
    assert schedule.block_ends == tuple(range(36, 289, 36))
    assert len(schedule.sources) == len(complement.sources) == 288
    assert schedule.sources.count("performance") == 141
    assert complement.sources.count("performance") == 147
    assert all(a != b for a, b in zip(schedule.sources, complement.sources))
    flags = "".join("1" if kind == "performance" else "0" for kind in schedule.sources)
    assert hashlib.sha256(flags.encode("ascii")).hexdigest() == (
        "4006f94d929cf76972a0874d0a98c4204c3911a9231da80dacbde69b900d8499"
    )
    for planned in (schedule, complement):
        positions = [0, *(i + 1 for i in planned.probes)]
        assert positions[-1] == 288
        assert Counter(b - a for a, b in zip(positions, positions[1:])) == {
            3: 24,
            4: 24,
            5: 24,
        }
        kinds = list(planned.probes.values())
        assert Counter(kinds) == {"efficacy": 36, "reward": 36}
        assert all(a != b for a, b in zip(kinds, kinds[1:]))

    with patch.object(exp, "settings", run_settings("quick")):
        exp.update_info(a_info)
        fast = exp.main_schedule
        assert fast.version.endswith("-fast")
        assert fast.windows == (1.0,) * 12 and fast.sources == schedule.sources[:12]
        assert fast.block_ends == (12,) and set(fast.probes.values()) == {
            "efficacy",
            "reward",
        }

    check_formal_scoring(exp, color_keys, a_info, schedule, "正向")
    check_formal_scoring(exp, color_keys, b_info, complement, "反向")


def check_formal_scoring(exp, color_keys, info, schedule, group):
    """Run practice and all 288 intervals at two virtual response speeds."""
    initial_random_count = schedule.sources.index("performance")
    early_scores, early_correct = [], []
    rng = random.Random(0)
    sample = task.YokeWindow(1)
    sample.add(5, 4.0)
    assert sample.sample(3.0, rng) == 4  # 3.75 题，40 分。
    sample.add(3, 2.0)
    assert sample.sample(3.0, rng) == 5  # 4.5 题，50 分。

    def rate(row):
        return Fraction(row["正确数"]) / Fraction(str(row["窗口s"]))

    def score_for(rate_per_second, window):
        scaled = rate_per_second * Fraction(str(window))
        whole, remainder = divmod(scaled.numerator, scaled.denominator)
        return 10 * (whole + (2 * remainder >= scaled.denominator))

    for response_time in (0.3, 0.9):
        exp.update_info(info)
        assert exp.main_schedule == schedule
        # Simulate a different amount of RNG work during practice and target generation.
        for _ in range(int(response_time * 100)):
            exp.rng.random()
        exp.rows_trials, exp.rows_intervals, exp.rows_probes = [], [], []
        exp.total_score = 0.0
        exp.yoke = task.YokeWindow()
        probe_events, breaks = [], []
        screens = []
        navigation = iter(("right", "left", "space", "space"))
        clock = task.psylog.defaultClock

        def read_screen(text, *, keys=("space",), draw_extra=None, **_):
            prepare_legend.assert_called_once()
            prepare_preview.assert_called_once()
            screens.append((text, keys, draw_extra))
            key = next(navigation, "space")
            assert key in keys
            return key

        def respond(_keys, onset, deadline):
            press = onset + response_time
            clock.wait(min(press, deadline) - clock.getTime())
            if press >= deadline:
                return "", None, None
            return color_keys[tuple(exp.word.color)], press, None

        with TemporaryDirectory() as outdir, ExitStack() as patches:
            patches.enter_context(patch.object(exp, "outdir", outdir))
            draw_legend = exp._prepare_feedback_legend()
            draw_preview = exp._prepare_slider_guide()
            prepare_legend = patches.enter_context(
                patch.object(exp, "_prepare_feedback_legend", return_value=draw_legend)
            )
            prepare_preview = patches.enter_context(
                patch.object(exp, "_prepare_slider_guide", return_value=draw_preview)
            )
            patches.enter_context(
                patch.object(
                    exp,
                    "wait_space",
                    side_effect=read_screen,
                )
            )
            drawn_icons = patches.enter_context(
                patch.object(exp.feedback_icons, "draw", wraps=exp.feedback_icons.draw)
            )
            patches.enter_context(
                patch.object(
                    exp,
                    "show_break",
                    side_effect=lambda done, _total: breaks.append(done),
                )
            )
            patches.enter_context(
                patch.object(
                    exp,
                    "run_probe",
                    side_effect=lambda kind, after_interval, **kwargs: (
                        probe_events.append(
                            (after_interval, kind, kwargs.get("phase", "main"))
                        )
                    ),
                )
            )
            patches.enter_context(
                patch.object(exp.timed_input, "wait_for_response", side_effect=respond)
            )
            feedbacks = patches.enter_context(
                patch.object(exp, "_fb_interval", wraps=exp._fb_interval)
            )
            exp.practice_free_window()
            practice_history = []
            for index, row in enumerate(exp.rows_intervals):
                assert row["阶段"] == "prac3" and row["累计得分"] == 0
                if index % 2 == 0:
                    assert row["效能类型"] == "performance"
                    assert row["得分来源"] == "表现"
                    assert row["区段得分"] == row["正确数"] * 10
                    practice_history.append(rate(row))
                else:
                    assert row["效能类型"] == "random"
                    assert row["得分来源"] == "抽取"
                    assert row["区段得分"] in {
                        score_for(item, row["窗口s"]) for item in practice_history[-10:]
                    }
            assert [row["窗口s"] for row in exp.rows_intervals] == [2, 2, 3, 4, 4, 3]
            assert {row["效能类型"] for row in exp.rows_intervals} == {
                "performance",
                "random",
            }
            assert [call.args[0] for call in drawn_icons.call_args_list] == [
                row["效能类型"] for row in exp.rows_intervals
            ]
            drawn_icons.reset_mock()
            feedbacks.reset_mock()
            assert not exp.yoke.buf
            assert exp.total_score == 0
            # 第三轮练习在第 2、5 段反馈之后各练一道滑块。
            practice_events = [
                (after, kind) for after, kind, phase in probe_events if phase == "prac3"
            ]
            assert practice_events == [(1, "efficacy"), (4, "reward")]
            (
                (scoring, next_keys, legend),
                (slider, last_keys, preview),
                back,
                forward,
            ) = screens
            assert "得分下方的图标" in scoring and legend is draw_legend
            assert "每个区段的作答时间可能不同" in scoring
            assert "下图中的一道滑块题" in slider and preview is draw_preview
            assert next_keys == ("space", "right") and last_keys == ("space", "left")
            assert back == screens[0] and forward == screens[1]

            exp.run_main()
            calibration = [
                row for row in exp.rows_intervals if row["阶段"] == "calibration"
            ]
            assert [row["窗口s"] for row in calibration] == [
                2,
                3,
                4,
                3,
                2,
                4,
                3,
                4,
                2,
                3,
            ]
            assert all(
                row["区段状态"] == "completed"
                and row["累计得分"] == 0
                and row["得分来源"] == row["区段得分"] == row["效能类型"] == ""
                and row["反馈翻屏时刻s"] is None
                and row["反馈结束时刻s"] is None
                and row["作答窗用时s"] == row["窗口s"]
                for row in calibration
            )
            assert feedbacks.call_count == len(schedule.windows)
            # 下一个注视点按显示刷新衔接到作答截止。
            assert all(
                0
                <= following["注视翻屏时刻s"] - current["区段截止时刻s"]
                <= exp.frame_period + 1e-9
                for current, following in zip(calibration, calibration[1:])
            )
            prepare = screens[-2][0]
            formal = screens[-1][0]
            key_guide = exp.instructions.text("按键提示")
            assert all(
                cue in prepare
                for cue in (
                    "不计入总分",
                    "不会显示积分",
                    "尽量又快又准",
                    key_guide,
                    "「+」",
                    "按空格开始",
                )
            )
            assert "准备环节已完成" in formal
            assert all(
                cue in formal
                for cue in (
                    "正式任务",
                    key_guide,
                    "按表现计分",
                    "随机计分",
                    "滑块题",
                    "288",
                    "空格",
                )
            )
            # 检查中文长句，按键行的分隔空格不计入文字长度。
            assert all(
                len(line.replace("    ", " ")) <= 30
                for page, *_ in screens
                for line in page.splitlines()
            )
            main_events = [
                (after, kind) for after, kind, phase in probe_events if phase == "main"
            ]
            assert [call.args[0] for call in drawn_icons.call_args_list] == list(
                schedule.sources
            )
            exp.save()
            meta = json.loads((Path(outdir) / "meta.json").read_text(encoding="utf-8"))

        assert breaks == list(schedule.block_ends[:-1])
        assert main_events == list(schedule.probes.items())
        main_rows = [row for row in exp.rows_intervals if row["阶段"] == "main"]
        assert len(main_rows) == 288
        assert meta["scored_interval_count"] == 288
        assert meta["main_schedule"]["sequence"] == schedule.sequence
        assert meta["main_schedule"]["response_windows_s"] == list(schedule.windows)
        assert meta["main_schedule"]["scheduled_sources"] == list(schedule.sources)
        assert meta["main_schedule"]["probes"] == [
            {"after_interval_index": i + 1, "probe_type": k} for i, k in main_events
        ]
        history = deque((rate(row) for row in calibration), maxlen=10)
        score_rng = random.Random(f"{info['被试编号']}-{group}:score")
        cumulative = 0
        for row, window, source in zip(main_rows, schedule.windows, schedule.sources):
            assert (
                row["窗口s"] == window
                and row["效能类型"] == source
                and row["效能概率"] == ""
                and row["组别"] == group
            )
            if source == "performance":
                expected_score = row["正确数"] * 10
                history.append(rate(row))
            else:
                expected_score = score_for(score_rng.choice(list(history)), window)
            cumulative += expected_score
            assert row["区段得分"] == expected_score and row["累计得分"] == cumulative
        assert list(exp.yoke.buf) == list(history)
        assert meta["total_points"] == cumulative
        early_scores.append(
            [row["区段得分"] for row in main_rows[:initial_random_count]]
        )
        early_correct.append(
            [row["正确数"] for row in main_rows[: max(1, initial_random_count)]]
        )
    if initial_random_count:
        assert early_scores[0] != early_scores[1]
    assert early_correct[0] != early_correct[1]
    print(
        f"Sequence {schedule.sequence}: practice and 288 scored intervals verified at 0.3 s and 0.9 s."
    )


def check_interface_keys(exp):
    """Exercise instructions and the probe through the PTB input path."""
    original_flip = exp.win.flip

    def on_flip(*events):
        queued = list(events)

        def flip():
            timestamp = float(original_flip())
            if queued:
                for key, delay in queued:
                    exp.timed_input.keyboard.queue(
                        key, timestamp + delay, released=True
                    )
                queued.clear()
            return timestamp

        return patch.object(exp.win, "flip", flip)

    with on_flip(("space", 0.020)):
        exp.wait_space("用空格继续")

    start = random.Random(f"{exp.session_id}:probe-start").randrange(101)
    direction = "left" if start == 100 else "right"
    stimulus_state, score_state = exp.rng.getstate(), exp.score_rng.getstate()
    mouse = SimpleNamespace(getPressed=lambda: [False])
    with (
        patch.object(task, "MouseClass", lambda **_: mouse),
        on_flip((direction, 0.010), ("space", 0.030)),
    ):
        exp.run_probe("efficacy", after_interval=0)
    assert exp.rows_probes[-1]["滑块起点"] == start
    assert exp.rows_probes[-1]["评价值"] != start
    assert exp.rows_probes[-1]["阶段"] == "main"
    assert exp.rng.getstate() == stimulus_state
    assert exp.score_rng.getstate() == score_state

    # 练习滑块与正式滑块共用题干和作答操作，但阶段与组块按练习区段记账。
    with (
        patch.object(task, "MouseClass", lambda **_: mouse),
        patch.object(exp.probe_start_rng, "randrange", return_value=50),
        on_flip(("right", 0.010), ("space", 0.030)),
    ):
        exp.run_probe("reward", after_interval=1, phase="prac3")
    practice_probe = exp.rows_probes[-1]
    assert (practice_probe["阶段"], practice_probe["组块"], practice_probe["区段"]) == (
        "prac3",
        "",
        2,
    )
    assert practice_probe["探针类型"] == "reward"
    assert practice_probe["滑块起点"] == 50 and practice_probe["评价值"] > 50

    for pressed in (False, True):
        assert (
            task.mouse_left_pressed(SimpleNamespace(getPressed=lambda: [pressed]))
            is pressed
        )
        assert (
            task.mouse_left_pressed(
                SimpleNamespace(getLeftButtonPressed=lambda: pressed)
            )
            is pressed
        )


def check_interval_interruptions(exp):
    original_flip = exp.win.flip
    original_draw = exp.feedback_icons.draw
    original_target = exp._present_target

    cases = (
        ("注视中", "注视中"),
        ("作答中", "作答中"),
        ("题间空屏", "题间空屏"),
        ("反馈前", "反馈前"),
        ("翻屏前按下但翻屏后读取", "反馈前"),
        ("反馈翻屏时按下", "反馈中"),
        ("反馈中", "反馈中"),
        ("短练习区段尾部", "作答中"),
    )
    for index, (case, stage) in enumerate(cases):
        calibration = case == "短练习区段尾部"
        n_flips = 0
        n_targets = 0
        pending_feedback = False

        def present_with_response(ink, word):
            nonlocal n_targets
            onset = original_target(ink, word)
            n_targets += 1
            if stage == "作答中" and n_targets == 2:
                exp.timed_input.keyboard.queue("escape", onset + 0.075, released=True)
            else:
                exp.timed_input.keyboard.queue(CFG["KEYS"][ink], onset + 0.12)
            if calibration:
                exp.timed_input.keyboard.queue("escape", onset + 0.30, released=True)
            return onset

        def feedback_draw(source):
            nonlocal pending_feedback
            original_draw(source)
            if case in ("翻屏前按下但翻屏后读取", "反馈翻屏时按下", "反馈中"):
                pending_feedback = True
            elif case == "反馈前":
                stop_at = float(task.psylog.defaultClock.getTime()) + 0.075
                exp.timed_input.keyboard.queue("escape", stop_at, released=True)

        def flip():
            nonlocal n_flips, pending_feedback
            before_flip = task.psylog.defaultClock.getTime()
            timestamp = float(original_flip())
            n_flips += 1
            if pending_feedback:
                stop_at = timestamp
                if case == "翻屏前按下但翻屏后读取":
                    stop_at = (before_flip + timestamp) / 2
                elif case == "反馈中":
                    stop_at += 0.075
                exp.timed_input.keyboard.queue(
                    "escape",
                    stop_at,
                    available_at=max(stop_at, timestamp),
                    released=True,
                )
                pending_feedback = False
            elif (stage == "注视中" and n_flips == 1) or (
                stage == "题间空屏" and n_flips == 3
            ):
                stop_delay = 0.025 if stage == "注视中" else 0.075
                exp.timed_input.keyboard.queue(
                    "escape", timestamp + stop_delay, released=True
                )
            return timestamp

        before_total = exp.total_score
        before_history = list(exp.yoke.buf)
        before_intervals = len(exp.rows_intervals)
        before_trials = len(exp.rows_trials)
        duration = 1.4 if stage in ("作答中", "题间空屏") and not calibration else 0.6
        with TemporaryDirectory() as directory:
            exp.outdir = directory
            with (
                patch.object(exp.feedback_icons, "draw", feedback_draw),
                patch.object(
                    exp,
                    "make_trial_content",
                    side_effect=[
                        ("red", "红", "congruent"),
                        ("red", "绿", "incongruent"),
                    ],
                ),
                patch.object(exp, "_present_target", present_with_response),
                patch.object(exp.win, "flip", flip),
                patch.object(exp, "session_status", "running"),
                patch.object(exp, "finished_at", ""),
                patch.dict(exp.settings, {"ISI_BETWEEN": 0.25}),
            ):
                try:
                    if calibration:
                        exp.run_interval(0, duration, "", phase="calibration")
                    else:
                        exp.run_interval(36 + index, duration, "performance")
                except task.SessionInterrupted:
                    assert exp.session_status == "interrupted" and exp.finished_at
                else:
                    raise AssertionError(f"Esc did not interrupt during {case}")

            assert len(exp.rows_intervals) == before_intervals + 1
            row = exp.rows_intervals[-1]
            with (Path(directory) / "intervals.csv").open(
                encoding="utf-8-sig", newline=""
            ) as stream:
                intervals = list(csv.DictReader(stream))
            saved = intervals[-1]
            with (Path(directory) / "trials.csv").open(
                encoding="utf-8-sig", newline=""
            ) as stream:
                trials = list(csv.DictReader(stream))
            meta = json.loads(
                (Path(directory) / "meta.json").read_text(encoding="utf-8")
            )
            assert len(trials) == before_trials + row["试次数"]
            assert all(
                r["interval_index"] == saved["interval_index"]
                for r in trials[before_trials:]
            )
            assert (
                saved["interruption_stage"]
                == {
                    "注视中": "fixation",
                    "作答中": "response",
                    "题间空屏": "inter_trial_blank",
                    "反馈前": "pre_feedback",
                    "反馈中": "feedback",
                }[stage]
            ), (
                case,
                saved["interruption_stage"],
            )
            assert float(saved["interruption_time_s"]) >= float(
                saved["fixation_onset_s"]
            )
            assert row["反馈中断"] == int(stage == "反馈中")
            assert meta["refresh_hz"] == exp.refresh_hz
            assert meta["frame_period_s"] == exp.frame_period
            assert meta["total_points"] == float(saved["cumulative_points"])
            assert meta["total_points"] == sum(
                float(r["interval_points"])
                for r in intervals
                if r["phase"] == "main" and r["interval_points"] != ""
            )
            assert meta["interrupted_interval_count"] == sum(
                bool(r["interruption_stage"]) for r in intervals if r["phase"] == "main"
            )
            if stage == "注视中":
                assert row["试次数"] == row["正确数"] == 0
                assert (
                    saved["interval_onset_s"]
                    == saved["interval_deadline_s"]
                    == saved["response_window_elapsed_s"]
                    == ""
                )
            else:
                assert row["试次数"] == (
                    2 if stage == "作答中" and not calibration else 1
                )
                assert row["正确数"] == 1 and row["正确率"] == 1
                assert row["作答窗用时s"] > 0
            if calibration:
                assert saved["phase"] == "calibration"
                assert row["作答窗用时s"] == 0.30
                assert trials[-1]["response_status"] == "responded"
            elif stage == "作答中":
                assert float(saved["congruent_proportion"]) == 0.5
                assert float(saved["accuracy"]) == 1.0
                assert trials[-1]["trial_interrupted"] == "1"
                assert trials[-1]["correct"] == trials[-1]["key_press_time_s"] == ""
            if stage == "反馈中":
                minimum_display = 0 if case == "反馈翻屏时按下" else 0.075
                assert minimum_display <= row["反馈时长s"] < 0.250
                assert row["反馈延迟s"] >= 0
                assert saved["feedback_offset_s"] == f"{row['反馈结束时刻s']:.6f}"
                assert row["作答窗用时s"] == duration
                assert exp.total_score == before_total + 10
                assert exp.yoke.buf[-1] == Fraction(1) / Fraction(str(duration))
                if case == "反馈翻屏时按下":
                    assert row["中断时刻s"] == row["反馈翻屏时刻s"]
            else:
                assert saved["interval_points"] == saved["reward_source"] == ""
                assert exp.total_score == before_total
                assert list(exp.yoke.buf) == before_history
                if case == "翻屏前按下但翻屏后读取":
                    assert (
                        row["区段截止时刻s"] <= row["中断时刻s"] < row["反馈翻屏时刻s"]
                    )
                    assert row["反馈结束时刻s"] > row["反馈翻屏时刻s"]
                    assert 0 < float(saved["feedback_duration_s"]) < 0.250
                    assert saved["feedback_onset_s"] == f"{row['反馈翻屏时刻s']:.6f}"
                else:
                    assert saved["feedback_onset_s"] == ""

    finish_calls = []
    finished = SimpleNamespace(
        session_status="completed",
        finish=lambda *_args: finish_calls.append(True),
    )
    try:
        task.StroopEfficacyExp.abort(finished)
    except task.SessionInterrupted:
        pass
    else:
        raise AssertionError("Escape did not interrupt after the terminal state.")
    assert not finish_calls, "Abort overwrote a terminal session state."

    print(
        "UI input, both mouse APIs, and eight abort scenarios including the feedback flip boundary passed."
    )


def check_intertrial_wait_overshoot(exp, clock):
    """A delayed blank-screen wait must not start a trial too near the cutoff."""
    present = exp._present_target
    wait = exp.timed_input.wait_until_or_escape
    first_onset = None
    waits = 0
    before = len(exp.rows_trials)
    previous_score = exp.total_score

    def present_with_response(ink, word):
        nonlocal first_onset
        onset = present(ink, word)
        if first_onset is None:
            first_onset = onset
        exp.timed_input.keyboard.queue(CFG["KEYS"][ink], onset + 0.1)
        return onset

    def delayed_wait(until):
        nonlocal waits
        result = wait(until)
        waits += 1
        if waits == 2:
            clock.now = first_onset + 2.0 - exp.frame_period
        return result

    with (
        patch.object(exp, "_present_target", side_effect=present_with_response),
        patch.object(exp.timed_input, "wait_until_or_escape", side_effect=delayed_wait),
        patch.dict(exp.settings, {"ISI_BETWEEN": 0.25}),
    ):
        row = exp.run_interval(
            None, 2.0, "performance", phase="prac3", practice_yoke=task.YokeWindow()
        )
    assert waits >= 2
    assert len(exp.rows_trials) == before + 1
    assert row["试次数"] == row["正确数"] == 1
    assert row["区段截止时刻s"] == first_onset + 2.0
    assert row["反馈翻屏时刻s"] >= row["区段截止时刻s"]
    assert row["区段得分"] == 10 and exp.total_score == previous_score


def check_late_target_flip(exp, clock):
    """Preserve the stimulus record without counting it as a missed response."""
    original_target = exp._present_target
    for delay in (0.0, 0.5):
        first_onset = None
        before = len(exp.rows_trials)

        def present_with_stalled_flip(ink, word):
            nonlocal first_onset
            if first_onset is None:
                first_onset = original_target(ink, word)
                exp.timed_input.keyboard.queue(CFG["KEYS"][ink], first_onset + 0.1)
                return first_onset

            def stalled_flip():
                clock.now = first_onset + 2.0 + delay
                return clock.now

            with patch.object(exp.win, "flip", stalled_flip):
                return original_target(ink, word)

        with (
            patch.object(exp, "_present_target", present_with_stalled_flip),
            patch.dict(exp.settings, {"ISI_BETWEEN": 0.25}),
        ):
            row = exp.run_interval(
                0, 2.0, "performance", phase="prac3", practice_yoke=task.YokeWindow()
            )
        assert len(exp.rows_trials) == before + 2
        trial = session_data.export_orphan_trial(exp.rows_trials[-1])
        assert trial["trial_onset_s"] == row["区段截止时刻s"] + delay
        assert trial["response_status"] == "late_onset", trial
        assert trial["available_response_time_s"] == 0
        assert trial["correct"] is None and trial["rt_s"] is None
        assert trial["trial_interrupted"] == 0
        assert row["试次数"] == 2
        assert row["作答数"] == row["正确数"] == 1
        assert row["正确率"] == 1 and row["截止未答数"] == 0
        assert row["区段状态"] == "completed" and row["区段得分"] == 10
        assert row["反馈翻屏时刻s"] > trial["trial_onset_s"]


def check_failed_save(exp):
    """A partial write in staging cannot damage the previously published files."""

    def fail_after_partial_write(_meta, stream, **_):
        stream.write("{")
        raise OSError("simulated write failure")

    with TemporaryDirectory() as directory, patch.object(exp, "outdir", directory):
        exp.save()
        before = {path.name: path.read_bytes() for path in Path(directory).iterdir()}
        assert set(before) == {"trials.csv", "intervals.csv", "probes.csv", "meta.json"}
        with (
            patch.object(exp, "rows_intervals", exp.rows_intervals[:-1]),
            patch.object(session_data.json, "dump", fail_after_partial_write),
        ):
            try:
                exp.save()
            except OSError as exc:
                assert str(exc) == "simulated write failure"
            else:
                raise AssertionError("The simulated write failure did not reach save()")
        assert {
            path.name: path.read_bytes() for path in Path(directory).iterdir()
        } == before
    print("A failed staged save left all four previous files intact.")


def check_ptb_clock(keyboard):
    """Check the PsychoPy PTB conversion using its native clock and a constructed event."""
    from psychopy.hardware.keyboard import keyNames
    from psychtoolbox import GetSecs

    code = next(code for code, name in keyNames.items() if name == "d")
    device = keyboard.device
    before = task.psylog.defaultClock.getTime()
    ptb_time = GetSecs()
    down = device.parseMessage({"down": True, "keycode": code, "time": ptb_time})
    after = task.psylog.defaultClock.getTime()
    device.parseMessage({"down": False, "keycode": code, "time": ptb_time + 0.05})
    assert before - 0.001 <= down.tDown <= after + 0.001, (before, down.tDown, after)
    assert down.name == "d" and math.isclose(down.duration, 0.05, abs_tol=0.000001)
    timed_input = task.TimedInput(keyboard)
    device.responses.append(down)
    assert timed_input.poll_keys(["d"]) == [down]
    assert timed_input.poll_keys(["d"]) == []

    ptb_time = GetSecs()
    held = device.parseMessage({"down": True, "keycode": code, "time": ptb_time})
    device.responses.append(held)
    assert timed_input.poll_keys(["d"]) == [held]
    released = device.parseMessage(
        {"down": False, "keycode": code, "time": ptb_time + 0.05}
    )
    assert released is held
    device.responses.append(released)
    assert timed_input.poll_keys(["d"]) == []
    print(
        "Native PTB clock conversion and de-duplication passed with constructed device events."
    )


def check_native_keyboard():
    """Observe a live PTB press and one tap released before either poll."""
    exp = task.StroopEfficacyExp(
        {"被试编号": "QA-PTB", "漂移方向": "正向"},
        entrypoint=ENTRYPOINT,
        mode="formal",
        formal_run=FormalRun(1, "main", archive_owner=SYNTHETIC_ARCHIVE_OWNER),
    )
    view = task.visual.TextStim(exp.win, font=CFG["FONT"], height=0.04)
    exp.win.winHandle.set_caption("PsychoPy PTB test")
    try:
        exp.timed_input.keyboard.clearEvents()
        view.text = "PTB 键盘检查 1 / 2\n\n请轻按一次 D 并松开。"
        view.draw()
        onset = float(exp.win.flip())
        key, t_down, escape_at = exp.timed_input.wait_for_response(
            exp.response_keys, onset, onset + 60
        )
        assert key == "d" and escape_at is None, "PTB did not capture the first D press"
        observed = task.psylog.defaultClock.getTime()
        tolerance = max(2 * exp.frame_period, 0.025)
        assert onset <= t_down <= observed and observed - t_down < tolerance
        task.core.wait(0.3, hogCPUperiod=0.001)
        assert exp.timed_input.poll_keys(["d"]) == [], (
            "D release counted as a second press"
        )
        print(f"PTB first D poll lag: {(observed - t_down) * 1000:.2f} ms.", flush=True)

        exp.timed_input.keyboard.clearEvents()
        view.text = "PTB 键盘检查 2 / 2\n\n请在 30 秒内轻按一次 J 并松开。"
        view.draw()
        onset = float(exp.win.flip())
        task.core.wait(30.0, hogCPUperiod=0.001)
        keys = exp.timed_input.poll_keys(["j"])
        assert len(keys) == 1, f"Expected one completed J press, got {len(keys)}"
        assert onset <= keys[0].tDown < onset + 30.0
        assert keys[0].duration is not None and keys[0].duration > 0
        assert exp.timed_input.poll_keys(["j"]) == [], (
            "Completed J press was returned twice"
        )
        print(
            "Live PTB press and completed tap, timestamps and de-duplication passed.",
            flush=True,
        )
    finally:
        exp.timed_input.keyboard.stop()
        exp.win.close()


def run_intervals(args):
    if args.psychopy_window:
        exp = task.StroopEfficacyExp(
            {"被试编号": "QA-TIMING", "漂移方向": "正向"},
            entrypoint=ENTRYPOINT,
            mode="formal",
            formal_run=FormalRun(1, "main", archive_owner=SYNTHETIC_ARCHIVE_OWNER),
        )
        assert exp.timed_input.keyboard.getBackend() == "ptb"
        check_ptb_clock(exp.timed_input.keyboard)
        exp.timed_input.keyboard.stop()
        window = exp.win
    else:
        clock = task.psylog.defaultClock
        window = SimpleNamespace(
            flip=clock.flip,
            monitorFramePeriod=clock.frame_period,
            getActualFrameRate=lambda **_: 1 / clock.frame_period,
            setMouseVisible=lambda _visible: None,
            close=lambda: None,
        )
        virtual_visual = SimpleNamespace(
            Window=lambda **_settings: window,
            TextStim=VirtualStim,
            Rect=VirtualStim,
            Line=VirtualStim,
            Circle=VirtualStim,
        )
        with patch.object(task, "visual", virtual_visual):
            exp = task.StroopEfficacyExp(
                {"被试编号": "QA-TIMING", "漂移方向": "正向"},
                keyboard=ScriptedKeyboard(clock.getTime),
                entrypoint=ENTRYPOINT,
                mode="formal",
                formal_run=FormalRun(1, "main", archive_owner=SYNTHETIC_ARCHIVE_OWNER),
            )

    exp.timed_input.keyboard = ScriptedKeyboard(task.psylog.defaultClock.getTime)
    real_flip = window.flip
    real_draw = exp.word.draw
    real_feedback = exp._fb_interval
    color_keys = {tuple(CFG["COLOR_RGB"][ink]): k for ink, k in CFG["KEYS"].items()}
    pending_target = False
    first_on = None
    end = None
    duration = None
    scenario = None
    target_count = 0
    reports = []
    feedback_entered = None

    def draw():
        nonlocal pending_target
        real_draw()
        pending_target = True

    def flip():
        nonlocal pending_target, first_on, end, target_count
        timestamp = float(real_flip())
        if not pending_target:
            return timestamp
        pending_target = False
        target_count += 1
        if first_on is None:
            first_on = timestamp
            end = first_on + duration
        color = tuple(float(channel) for channel in exp.word.color)
        key = next(
            (
                key
                for rgb, key in color_keys.items()
                if len(color) == len(rgb)
                and all(math.isclose(a, b, abs_tol=1e-5) for a, b in zip(color, rgb))
            ),
            None,
        )
        if key is None:
            raise AssertionError(f"Unexpected stimulus color {color!r}")
        if scenario == "normal" and timestamp + 0.27 < end:
            exp.timed_input.keyboard.queue(key, timestamp + 0.27)
        elif target_count == 1:
            if scenario == "before":
                exp.timed_input.keyboard.queue(key, end - 0.005, available_at=end)
            elif scenario == "at":
                exp.timed_input.keyboard.queue(key, end)
            elif scenario == "after":
                exp.timed_input.keyboard.queue(key, end + 0.002)
        return timestamp

    def time_feedback(score, eff_type, deadline):
        nonlocal feedback_entered
        assert deadline == end
        feedback_entered = task.psylog.defaultClock.getTime()
        return real_feedback(score, eff_type, deadline)

    exp._fb_interval = time_feedback
    exp.word.draw = draw
    window.flip = flip
    try:
        for duration in (2.0, 3.0, 4.0):
            scenarios = ("normal", "before", "at", "after", "none")
            if duration == 2.0:
                scenarios += ("practice_timeout",)
            for scenario in scenarios:
                first_on = end = None
                target_count = 0
                n = len(exp.rows_trials)
                practice = scenario == "practice_timeout"
                previous_total = exp.total_score
                if practice:
                    practice_yoke = task.YokeWindow()
                    practice_yoke.add(3, 2.0)
                    interval = exp.run_interval(
                        None,
                        duration,
                        "random",
                        phase="prac3",
                        practice_yoke=practice_yoke,
                    )
                else:
                    interval = exp.run_interval(len(reports), duration, "performance")
                trials = exp.rows_trials[n:]
                feedback_delay = interval["反馈翻屏时刻s"] - end
                feedback_duration = (
                    interval["反馈结束时刻s"] - interval["反馈翻屏时刻s"]
                )
                assert interval["区段开始时刻s"] == first_on
                assert interval["区段截止时刻s"] == end
                assert interval["作答窗用时s"] == duration
                assert math.isclose(
                    interval["反馈延迟s"], feedback_delay, abs_tol=0.00000051
                )
                assert math.isclose(
                    interval["反馈时长s"], feedback_duration, abs_tol=0.00000051
                )
                assert math.isclose(end - first_on, duration, abs_tol=1e-9)
                tolerance = max(2 * exp.frame_period, 0.025)
                within_tolerance = (
                    -1e-9 <= feedback_delay <= tolerance
                    and CFG["FB_DUR"] - 1e-9
                    <= feedback_duration
                    <= CFG["FB_DUR"] + tolerance
                )
                if practice:
                    assert (
                        interval["区段得分"] == 30 and exp.total_score == previous_total
                    )
                else:
                    assert interval["区段得分"] == 10 * sum(r["正确"] for r in trials)
                for row in trials:
                    assert row["作答截止时刻s"] == end
                    assert row["目标翻屏时刻s"] < end
                    if row["反应键"]:
                        onset = row["目标翻屏时刻s"]
                        press = row["按键时刻s"]
                        assert onset <= press < end
                        assert abs(row["反应时"] - (press - onset)) <= 0.000051
                    else:
                        assert row["反应时"] == row["按键时刻s"] == ""
                if scenario == "normal":
                    assert interval["正确数"] >= 2
                    for earlier, following in zip(trials, trials[1:]):
                        assert (
                            following["目标翻屏时刻s"] - earlier["按键时刻s"]
                            >= args.isi - 1e-9
                        )
                else:
                    assert len(trials) == 1
                    assert bool(trials[0]["反应键"]) == (scenario == "before")
                reports.append(
                    {
                        "window_s": duration,
                        "case": scenario,
                        "feedback_delay_ms": round(1000 * feedback_delay, 2),
                        "feedback_duration_s": round(feedback_duration, 4),
                        "finalization_ms_from_cutoff": round(
                            1000 * (feedback_entered - end), 2
                        ),
                        "within_flip_tolerance": within_tolerance,
                        "trials": len(trials),
                        "points": interval["区段得分"],
                    }
                )
        window.flip = real_flip
        exp.word.draw = real_draw
        exp._fb_interval = real_feedback
        text_stim = task.visual.TextStim if args.psychopy_window else VirtualStim
        with patch.object(task.visual, "TextStim", text_stim):
            check_interface_keys(exp)
        check_interval_interruptions(exp)
        check_failed_save(exp)
        if not args.psychopy_window:
            check_intertrial_wait_overshoot(exp, task.psylog.defaultClock)
            check_late_target_flip(exp, task.psylog.defaultClock)
            with patch.object(task, "visual", virtual_visual):
                check_formal_protocol(exp, color_keys)
    finally:
        window.close()

    return reports


def main():
    parser = argparse.ArgumentParser()
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument(
        "--psychopy-window",
        action="store_true",
        help="Use real flips in a PsychoPy window.",
    )
    modes.add_argument(
        "--ptb-keyboard",
        action="store_true",
        help="Check the native PTB queue with two live keypresses.",
    )
    parser.add_argument(
        "--fullscreen",
        action="store_true",
        help="Use the full-screen acquisition mode.",
    )
    parser.add_argument(
        "--isi", type=float, default=0.25, help="Blank interval in seconds."
    )
    args = parser.parse_args()
    if not __debug__:
        parser.error(
            "Run without Python optimization so timing assertions remain enabled"
        )
    if args.fullscreen and not (args.psychopy_window or args.ptb_keyboard):
        parser.error("--fullscreen requires --psychopy-window or --ptb-keyboard")
    if args.ptb_keyboard:
        with patch.dict(CFG, {"FULLSCR": args.fullscreen}):
            check_native_keyboard()
        return
    if not math.isfinite(args.isi) or args.isi < 0:
        parser.error("--isi must be a finite, non-negative duration")
    check_virtual_flips()
    check_deadline_poll()
    check_feedback_deadline()
    check_refresh_rate()

    # 区段编号及组块检查使用正式调度。临时覆盖实验员保存的快跑设置。
    settings = {
        "DEBUG_FAST": False,
        "N_INTERVALS": 288,
        "BREAK_EVERY": 36,
        "WINDOW_CHOICES": (2.0, 3.0, 4.0),
        "FB_DUR": 1.5,
        "FULLSCR": args.fullscreen,
        "FIX_CHOICES": (0.08,),
        "ISI_BETWEEN": args.isi,
    }
    with patch.dict(CFG, settings):
        if args.psychopy_window:
            results = run_intervals(args)
        else:
            virtual = VirtualClock()
            # Keep getTime, waits and flips on the same clock in the simulated run.
            with (
                patch.object(task.psylog, "defaultClock", virtual),
                patch.object(task.core, "wait", virtual.wait),
            ):
                results = run_intervals(args)
    print(
        json.dumps(
            {
                "psychopy_window": args.psychopy_window,
                "fullscreen": args.fullscreen,
                "isi_s": args.isi,
                "intervals": results,
            },
            indent=2,
        ),
        flush=True,
    )
    if not all(row["within_flip_tolerance"] for row in results):
        sys.exit("Feedback timing exceeded the tolerance of two refresh periods.")


if __name__ == "__main__":
    main()
