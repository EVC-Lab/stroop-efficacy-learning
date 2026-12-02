"""Verify practice feedback and subjective probe input with virtual devices."""

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from stroop_efficacy import experiment  # noqa: E402


class ExperimentInteractionTests(unittest.TestCase):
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
            (("", None, None), "太慢", 0, "timeout"),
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

    def probe(self, polls, mouse):
        stim = lambda: SimpleNamespace(text="", draw=Mock(), pos=None)
        trial = SimpleNamespace(
            main_schedule=SimpleNamespace(block_number=lambda _: 1),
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
        self.assertEqual(trial.rows_probes[0]["评价值"], 46.67)
        self.assertEqual(trial.rows_probes[0]["区段"], 1)
        self.assertEqual(trial.rows_probes[0]["用时s"], 1.0)
        self.assertEqual(trial.probe_num.text, "47")
        trial.win.setMouseVisible.assert_any_call(False)

    def test_probe_clamps_mouse_rating_and_allows_escape(self):
        mouse = SimpleNamespace(getPressed=lambda: [True], getPos=lambda: (1.0, -0.04))
        trial, patches = self.probe([["space"]], mouse)
        with patches[0], patches[1], patches[2]:
            experiment.StroopEfficacyExp.run_probe(trial, "score", None)
        self.assertEqual(trial.rows_probes[0]["评价值"], 100)
        self.assertEqual(trial.rows_probes[0]["区段"], "")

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
