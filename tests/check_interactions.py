"""Verify practice feedback and subjective probe input with virtual devices."""

import runpy
import sys
import random
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from stroop_efficacy import design, experiment, instructions, timing  # noqa: E402
from stroop_efficacy.formal_progress import FormalRun  # noqa: E402


class ExperimentInteractionTests(unittest.TestCase):
    def test_invalid_experiment_setup_is_rejected_before_window_creation(self):
        cases = (
            ("invalid", None, "运行模式"),
            ("formal", None, "场次和阶段"),
            ("formal", FormalRun(1, "main"), "归档归属"),
        )
        for mode, formal_run, message in cases:
            with self.subTest(mode=mode, formal_run=formal_run):
                with self.assertRaisesRegex(ValueError, message):
                    experiment.StroopEfficacyExp(
                        {}, entrypoint=ROOT / "run.py", mode=mode, formal_run=formal_run
                    )

    def test_initialization_failure_releases_owned_keyboard_and_window(self):
        from stroop_efficacy import runtime

        keyboard, window = Mock(), Mock()
        with (
            patch.object(runtime, "bundled_build_info", return_value=None),
            patch.object(
                experiment, "code_version", return_value=("commit", "hash", {})
            ),
            patch.object(experiment, "open_timed_keyboard", return_value=keyboard),
            patch.object(experiment, "open_task_window", return_value=window),
            patch.object(
                experiment.StroopEfficacyExp,
                "_initialize_window",
                side_effect=RuntimeError("display failed"),
            ),
        ):
            with self.assertRaisesRegex(RuntimeError, "display failed"):
                experiment.StroopEfficacyExp(
                    {"被试编号": "QA-01"},
                    entrypoint=ROOT / "run.py",
                    mode="quick",
                )
        keyboard.stop.assert_called_once()
        window.close.assert_called_once()

    def test_experiment_import_uses_hardware_mouse_if_old_api_is_missing(self):
        import psychopy
        import psychopy.hardware

        mouse = SimpleNamespace(Mouse=Mock())
        with (
            patch.object(psychopy, "event", SimpleNamespace()),
            patch.object(psychopy.hardware, "mouse", mouse, create=True),
        ):
            module = runpy.run_module(
                "stroop_efficacy.experiment",
                run_name="stroop_efficacy._mouse_fallback_test",
            )
        self.assertIs(module["MouseClass"], mouse.Mouse)

    def test_mouse_api_fallback_when_old_interface_fails(self):
        mouse = SimpleNamespace(
            getPressed=Mock(side_effect=RuntimeError("unavailable")),
            getLeftButtonPressed=Mock(return_value=True),
        )
        self.assertTrue(experiment.mouse_left_pressed(mouse))
        mouse.getLeftButtonPressed.assert_called_once()
        self.assertFalse(experiment.mouse_left_pressed(SimpleNamespace()))

    def test_ui_escape_has_priority_over_other_keys(self):
        timed = timing.TimedInput(Mock())
        presses = [
            SimpleNamespace(name="space", tDown=1.1),
            SimpleNamespace(name="escape", tDown=1.2),
        ]
        with patch.object(timed, "poll_keys", return_value=presses):
            self.assertEqual(timed.wait_for_ui_key(1.0, ["space"]), "escape")

    def test_ui_ignores_press_before_screen_onset(self):
        timed = timing.TimedInput(Mock())
        early = SimpleNamespace(name="space", tDown=0.999)
        on_time = SimpleNamespace(name="space", tDown=1.1)
        with (
            patch.object(timed, "poll_keys", side_effect=[[early], [on_time]]) as poll,
            patch.object(timing.core, "wait") as wait,
        ):
            self.assertEqual(timed.wait_for_ui_key(1.0, ["space"]), "space")
        self.assertEqual(poll.call_count, 2)
        wait.assert_called_once()

    def test_response_poll_overruns_cutoff_but_preserves_on_time_press(self):
        for timestamp, expected in (
            (1.999, ("d", 1.999, None)),
            (2.0, ("", None, None)),
        ):
            with self.subTest(timestamp=timestamp):
                timed = timing.TimedInput(Mock())
                press = SimpleNamespace(name="d", tDown=timestamp)
                clock = SimpleNamespace(getTime=Mock(side_effect=[1.997, 2.001, 2.001]))
                with (
                    patch.object(timing.psylog, "defaultClock", clock),
                    patch.object(timed, "poll_keys", side_effect=[[], [press]]) as poll,
                    patch.object(timing.core, "wait") as wait,
                ):
                    self.assertEqual(
                        timed.wait_for_response(["d", "escape"], 1.0, 2.0), expected
                    )
                self.assertEqual(poll.call_count, 2)
                wait.assert_not_called()

    def test_escape_poll_aborts_task(self):
        trial = SimpleNamespace(
            timed_input=SimpleNamespace(
                poll_keys=Mock(return_value=[SimpleNamespace(name="escape")])
            ),
            abort=Mock(),
        )
        experiment.StroopEfficacyExp.check_escape(trial)
        trial.abort.assert_called_once()

    def test_practice_legend_draws_both_scoring_sources(self):
        icons = Mock()
        trial = SimpleNamespace(
            win=Mock(),
            settings={"FONT": "synthetic", "POINT_PER_CORRECT": 15},
            feedback_icons=icons,
            instructions=instructions.load_instructions(),
        )
        with patch.object(experiment.visual, "TextStim") as text:
            draw = experiment.StroopEfficacyExp._prepare_feedback_legend(trial)
            icons.draw.assert_not_called()
            draw()
        self.assertEqual(
            icons.draw.call_args_list,
            [
                unittest.mock.call("performance", center=(-0.28, -0.045)),
                unittest.mock.call("random", center=(0.28, -0.045)),
            ],
        )
        self.assertEqual(
            [call.args[1] for call in text.call_args_list],
            [
                "按表现计分",
                "每答对一题得 15 分",
                "随机计分",
                "系统随机给分，与本段作答无关",
                "按 → 或空格查看下一页指导语。",
            ],
        )

    def test_slider_guide_draws_both_questions_with_their_endpoints(self):
        trial = SimpleNamespace(
            win=Mock(),
            settings={"FONT": "synthetic"},
            instructions=instructions.load_instructions(),
        )
        with (
            patch.object(experiment.visual, "TextStim") as text,
            patch.object(experiment.visual, "Line") as line,
            patch.object(experiment.visual, "Circle") as circle,
        ):
            draw = experiment.StroopEfficacyExp._prepare_slider_guide(trial)
            text.return_value.draw.assert_not_called()
            draw()
            draw()

        self.assertEqual(text.call_count, 8)
        labels = [call.args[1] for call in text.call_args_list]
        self.assertEqual(
            labels[:6],
            [
                label
                for kind in ("efficacy", "reward")
                for label in trial.instructions.text(
                    instructions.PROBE_PAGES[kind]
                ).splitlines()
            ],
        )
        self.assertIn("用鼠标拖动圆点，也可以按 ← 或 → 调整位置。", labels[6])
        self.assertIn("先移开再移回", labels[6])
        self.assertEqual(labels[7], "按 ← 查看上一页指导语　　按空格开始练习")
        self.assertEqual(line.call_count, 3)
        self.assertEqual(circle.call_count, 2)
        self.assertEqual(line.return_value.draw.call_count, 6)
        self.assertEqual(circle.return_value.draw.call_count, 4)

    def test_markdown_instructions_preserve_lines_and_paragraphs(self):
        original = instructions.load_instructions()
        name = "正式任务 · 准备环节"
        source = (ROOT / instructions.INSTRUCTIONS_RESOURCE).read_text(encoding="utf-8")
        heading = f"## {name}\n\n```text\n"
        addition = "第一行\n第二行\n\n"
        edited = source.replace(heading, heading + addition, 1)
        with TemporaryDirectory() as directory:
            path = Path(directory) / "instructions.md"
            path.write_text(source, encoding="utf-8")
            first = instructions.load_instructions(path)
            path.write_bytes(edited.replace("\n", "\r\n").encode("utf-8-sig"))
            second = instructions.load_instructions(path)
            self.assertEqual(first.text(name), original.text(name))
            self.assertEqual(second.text(name), addition + first.text(name))
            self.assertNotEqual(first.sha256, second.sha256)

    def test_malformed_instructions_report_section_before_opening_window(self):
        pages = instructions.load_instructions().pages

        def chapter(name, body):
            return f"## {name}\n\n```text\n{body}\n```"

        source = "\n\n".join(chapter(name, body) for name, body in pages.items())

        def edit(name, body):
            return source.replace(chapter(name, pages[name]), chapter(name, body), 1)

        cases = (
            (source.replace("```\n\n## 练习一", "\n\n## 练习一", 1), "按键提示.*完整"),
            (source + "\n\n" + chapter("按键提示", "键位"), "章节重复"),
            (
                source.replace("## 练习三 · 上一页或开始", "## 其他", 1),
                "缺少章节.*上一页",
            ),
            (edit("练习三 · 下一页", ""), "下一页.*为空"),
            (edit("练习三 · 随机计分图例", "名称"), "随机计分图例.*2 行"),
            (edit("练习三 · 随机计分图例", "名称\n解释\n第三行"), "随机计分图例.*2 行"),
            (edit("效能题 · 题干和端点", "问题\n端点"), "效能题.*3 行"),
            (edit("练习三 · 表现计分图例", "名称\n{积分} 分"), "表现计分图例.*占位符"),
            (
                edit("练习三 · 表现计分图例", "名称\n{每题积分 分"),
                "表现计分图例.*大括号",
            ),
        )
        with TemporaryDirectory() as directory:
            path = Path(directory) / "instructions.md"
            for content, expected in cases:
                path.write_text(content, encoding="utf-8")
                with (
                    self.subTest(expected=expected),
                    patch.object(experiment, "open_task_window") as window,
                    patch.object(
                        experiment,
                        "load_instructions",
                        side_effect=lambda: instructions.load_instructions(path),
                    ),
                    self.assertRaisesRegex(ValueError, expected),
                ):
                    experiment.StroopEfficacyExp(
                        {"被试编号": "QA-01"},
                        entrypoint=ROOT / "run.py",
                        mode="quick",
                    )
                window.assert_not_called()
            path.write_bytes(b"\xff")
            with self.assertRaisesRegex(ValueError, "无法读取 UTF-8 指导语文件"):
                instructions.load_instructions(path)

    def test_instruction_screen_draws_extra_and_escape_interrupts(self):
        trial = SimpleNamespace(
            win=SimpleNamespace(flip=Mock(return_value=10.0)),
            settings={"FONT": "synthetic"},
            _clear_response_buffer=Mock(),
            timed_input=SimpleNamespace(wait_for_ui_key=Mock(return_value="escape")),
            abort=Mock(side_effect=experiment.SessionInterrupted),
        )
        draw_extra = Mock()
        with (
            patch.object(experiment.visual, "TextStim"),
            self.assertRaises(experiment.SessionInterrupted),
        ):
            experiment.StroopEfficacyExp.wait_space(
                trial, "instructions", draw_extra=draw_extra
            )
        draw_extra.assert_called_once()
        trial.timed_input.wait_for_ui_key.assert_called_once_with(10.0, ("space",))

    def test_refresh_estimate_warning_precedes_practice_without_changing_timing(self):
        for measured in (None, 75.0):
            with self.subTest(measured=measured):
                trial = Mock(
                    formal_run=SimpleNamespace(stage="prac1"),
                    refresh_hz=measured,
                    frame_period=1 / 75,
                )
                experiment.StroopEfficacyExp.run(trial)
                if measured is None:
                    text = trial.wait_space.call_args.args[0]
                    self.assertIn("估算值 75 Hz", text)
                    self.assertIn("Esc", text)
                    self.assertEqual(trial.mock_calls[0][0], "wait_space")
                else:
                    trial.wait_space.assert_not_called()
                trial.practice_mapping.assert_called_once()
                trial.finish.assert_called_once_with("completed")
                self.assertEqual(trial.frame_period, 1 / 75)

    def test_local_psychopy_session_metadata_records_actual_environment(self):
        import platform

        import psychopy
        import psychtoolbox

        settings = design.run_settings("quick")
        trial = SimpleNamespace(
            outdir=ROOT / "synthetic-output",
            formal_run=None,
            rows_trials=[],
            rows_intervals=[],
            rows_probes=[],
            session_status="running",
            settings=settings,
            build_info={"package_kind": "local_psychopy", "release_version": "1.2.3"},
            session_id="session",
            subj="QA-01",
            mode="quick",
            started_at="start",
            finished_at="",
            assignment="auto",
            group="A",
            total_score=0,
            yoke=design.YokeWindow(),
            main_schedule=design.make_main_schedule(False, random.Random(1), settings),
            code_commit="commit",
            script_hash="hash",
            module_hashes={},
            timed_input=SimpleNamespace(
                keyboard=SimpleNamespace(getBackend=lambda: "ptb")
            ),
            refresh_hz=60.0,
            frame_period=1 / 60,
        )
        with patch.object(experiment, "write_snapshot") as write:
            experiment.StroopEfficacyExp.save(trial)
        metadata = write.call_args.args[2]
        self.assertIsNone(metadata["yoke_mean_correct_per_s"])
        self.assertEqual(metadata["package_kind"], "local_psychopy")
        self.assertEqual(metadata["build_info"]["package_kind"], "local_psychopy")
        self.assertEqual(
            metadata["app_version"], "stroop-efficacy-local_psychopy-1.2.3"
        )
        self.assertEqual(
            metadata["runtime_environment"]["python"], platform.python_version()
        )
        self.assertEqual(
            metadata["runtime_environment"]["psychopy"], psychopy.__version__
        )
        self.assertEqual(
            metadata["runtime_environment"]["psychtoolbox"],
            getattr(psychtoolbox, "__version__", "unknown"),
        )

    def practice(self, response, word="红"):
        trial = SimpleNamespace(
            settings={"PRAC_TIMEOUT": 2.0, "KEYS": {"red": "d"}, "WORD": {"red": "红"}},
            fix=Mock(),
            win=Mock(),
            rng=SimpleNamespace(uniform=lambda *_: 0.5),
            _present_target=Mock(return_value=10.0),
            response_keys=["d", "f", "escape"],
            timed_input=SimpleNamespace(wait_for_response=Mock(return_value=response)),
            rows_trials=[],
            subj="QA-01",
            group="A",
            session_id="session",
            fb_acc=Mock(),
            check_escape=Mock(),
            abort=Mock(side_effect=experiment.SessionInterrupted),
        )
        return trial, lambda: experiment.StroopEfficacyExp._practice_trial(
            trial, "red", word
        )

    def test_practice_feedback_and_trial_records(self):
        for response, text, correct, status in (
            (("d", 10.4, None), "正确", 1, "responded"),
            (("f", 10.4, None), "错误", 0, "responded"),
            (("", None, None), "超时", 0, "timeout"),
        ):
            with self.subTest(text=text), patch.object(experiment.core, "wait"):
                trial, run = self.practice(response)
                self.assertEqual(run(), correct)
                self.assertEqual(trial.fb_acc.text, text)
                self.assertEqual(trial.rows_trials[0]["作答状态"], status)
                self.assertEqual(trial.rows_trials[0]["正确"], correct)
                trial.check_escape.assert_called_once()

    def test_practice_interruption_is_saved_without_feedback(self):
        trial, run = self.practice(("", None, 10.3), word="")
        with (
            patch.object(experiment.core, "wait"),
            self.assertRaises(experiment.SessionInterrupted),
        ):
            run()
        self.assertEqual(trial.rows_trials[0]["作答状态"], "interrupted")
        self.assertEqual(trial.rows_trials[0]["正确"], "")
        self.assertEqual(trial.rows_trials[0]["条件"], "mapping")
        trial.fb_acc.draw.assert_not_called()

    def probe(self, polls, mouse, *, start=50):
        def stim():
            return SimpleNamespace(text="", draw=Mock(), pos=None)

        probe_start_rng = Mock()
        probe_start_rng.randrange.return_value = start
        trial = SimpleNamespace(
            instructions=instructions.load_instructions(),
            main_schedule=SimpleNamespace(block_number=lambda _: 1),
            probe_start_rng=probe_start_rng,
            probe_q=stim(),
            probe_lab_l=stim(),
            probe_lab_r=stim(),
            probe_line=stim(),
            probe_hint=stim(),
            probe_mark=stim(),
            probe_num=stim(),
            win=Mock(),
            settings={"SHOW_VAS_NUMBER": True},
            _clear_response_buffer=Mock(),
            timed_input=SimpleNamespace(
                poll_keys=Mock(
                    side_effect=[
                        [SimpleNamespace(name=name) for name in keys] for keys in polls
                    ]
                )
            ),
            abort=Mock(side_effect=experiment.SessionInterrupted),
            rows_probes=[],
            subj="QA-01",
            group="A",
            session_id="session",
            total_score=30,
        )
        return trial, (
            patch.object(experiment, "MouseClass", return_value=mouse),
            patch.object(experiment.core, "getTime", side_effect=[10.0, 11.0]),
            patch.object(experiment.core, "wait"),
        )

    def test_probe_ignores_initial_confirmation_and_records_keyboard_rating(self):
        mouse = SimpleNamespace(getPressed=lambda: [False])
        trial, patches = self.probe([["space"], ["left"], ["space"]], mouse)
        with patches[0], patches[1], patches[2]:
            experiment.StroopEfficacyExp.run_probe(trial, "efficacy", 0)
        self.assertEqual(trial.timed_input.poll_keys.call_count, 3)
        trial.probe_start_rng.randrange.assert_called_once_with(101)
        self.assertEqual(trial.rows_probes[0]["滑块起点"], 50)
        self.assertEqual(trial.rows_probes[0]["评价值"], 46.67)
        self.assertEqual(trial.rows_probes[0]["区段"], 1)
        self.assertEqual(trial.rows_probes[0]["用时s"], 1.0)
        self.assertEqual(trial.probe_num.text, "47")
        trial.win.setMouseVisible.assert_any_call(False)

    def test_probe_endpoint_requires_movement_and_can_return_to_start(self):
        mouse = SimpleNamespace(getPressed=lambda: [False])
        for start, position, outward, inward in (
            (0, -0.30, "left", "right"),
            (100, 0.30, "right", "left"),
        ):
            with self.subTest(start=start):
                trial, patches = self.probe(
                    [[outward, "space"], [inward], [outward], ["space"]],
                    mouse,
                    start=start,
                )
                positions = []
                trial.win.flip.side_effect = lambda: positions.append(
                    trial.probe_mark.pos[0]
                )
                with patches[0], patches[1], patches[2]:
                    experiment.StroopEfficacyExp.run_probe(trial, "reward", 3)
                self.assertEqual(positions[0], position)
                self.assertEqual(trial.timed_input.poll_keys.call_count, 4)
                self.assertEqual(trial.rows_probes[0]["滑块起点"], start)
                self.assertEqual(trial.rows_probes[0]["评价值"], start)
                self.assertEqual(
                    trial.probe_q.text, "你觉得自己目前获得积分的频率有多高？"
                )
                self.assertEqual(
                    (trial.probe_lab_l.text, trial.probe_lab_r.text),
                    ("从不获得积分", "每段都获得积分"),
                )

    def test_probe_ignores_outside_and_unchanged_mouse_clicks(self):
        mouse = SimpleNamespace(
            getPressed=Mock(side_effect=[[True], [True], [False]]),
            getPos=Mock(side_effect=[(0.25, 0.3), (0.0, -0.04)]),
        )
        trial, patches = self.probe([["space"], ["space"], ["right", "space"]], mouse)
        with patches[0], patches[1], patches[2]:
            experiment.StroopEfficacyExp.run_probe(trial, "efficacy", 0)
        self.assertEqual(trial.timed_input.poll_keys.call_count, 3)
        self.assertEqual(mouse.getPos.call_count, 2)
        self.assertEqual(trial.rows_probes[0]["评价值"], 53.33)

    def test_practice_probe_uses_shared_wording_and_own_stage(self):
        mouse = SimpleNamespace(getPressed=lambda: [False])
        trial, patches = self.probe([["right"], ["space"]], mouse)
        with patches[0], patches[1], patches[2]:
            experiment.StroopEfficacyExp.run_probe(trial, "efficacy", 3, phase="prac3")
        row = trial.rows_probes[0]
        self.assertEqual((row["阶段"], row["组块"], row["区段"]), ("prac3", "", 4))
        question, left, right = trial.instructions.text(
            instructions.PROBE_PAGES["efficacy"]
        ).splitlines()
        self.assertEqual(trial.probe_q.text, question)
        self.assertEqual(
            (trial.probe_lab_l.text, trial.probe_lab_r.text), (left, right)
        )
        self.assertEqual(row["探针类型"], "efficacy")

        unknown, patches = self.probe([["space"]], mouse)
        with (
            patches[0],
            patches[1],
            patches[2],
            self.assertRaises(ValueError),
        ):
            experiment.StroopEfficacyExp.run_probe(unknown, "score", 0)
        self.assertEqual(unknown.rows_probes, [])

    def test_probe_clamps_mouse_rating_and_allows_escape(self):
        mouse = SimpleNamespace(getPressed=lambda: [True], getPos=lambda: (1.0, -0.04))
        trial, patches = self.probe([["space"]], mouse)
        with patches[0], patches[1], patches[2]:
            experiment.StroopEfficacyExp.run_probe(trial, "reward", None)
        self.assertEqual(trial.rows_probes[0]["评价值"], 100)
        self.assertEqual(trial.rows_probes[0]["区段"], "")
        self.assertEqual(trial.rows_probes[0]["阶段"], "main")
        self.assertEqual(trial.rows_probes[0]["探针类型"], "reward")

        trial, patches = self.probe(
            [["escape"]], SimpleNamespace(getPressed=lambda: [False])
        )
        with (
            patches[0],
            patches[1],
            patches[2],
            self.assertRaises(experiment.SessionInterrupted),
        ):
            experiment.StroopEfficacyExp.run_probe(trial, "efficacy", 0)
        self.assertEqual(trial.rows_probes, [])


if __name__ == "__main__":
    unittest.main()
