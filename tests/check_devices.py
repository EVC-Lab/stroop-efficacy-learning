"""Verify the device-check interaction without a physical display or keyboard."""

import sys
import runpy
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import run as launcher  # noqa: E402
from stroop_efficacy import device_check, timing, window_input  # noqa: E402


class DeviceCheckTests(unittest.TestCase):
    def run_check(self, presses, advance=1, window_error=None):
        clock = [0]
        keyboard = Mock()
        window = Mock()
        window.flip.side_effect = lambda: clock.__setitem__(0, clock[0] + advance)
        message = SimpleNamespace(text="", draw=Mock())
        polls = Mock(
            side_effect=[
                [SimpleNamespace(name=name) for name in batch] for batch in presses
            ]
        )
        with (
            patch.object(device_check, "open_timed_keyboard", return_value=keyboard),
            patch.object(
                device_check,
                "open_task_window",
                side_effect=window_error or (lambda _: window),
            ),
            patch.object(
                device_check,
                "TimedInput",
                return_value=SimpleNamespace(poll_keys=polls),
            ),
            patch.object(device_check.visual, "TextStim", return_value=message),
            patch.object(device_check.core, "getTime", side_effect=lambda: clock[0]),
        ):
            if window_error:
                with self.assertRaisesRegex(RuntimeError, "window failure"):
                    device_check.check_devices()
                keyboard.stop.assert_called_once()
                return
            result = device_check.check_devices()
        keyboard.start.assert_called_once()
        keyboard.clearEvents.assert_called_once()
        keyboard.stop.assert_called_once()
        window.close.assert_called_once()
        return result, message, polls

    def test_confirm_requires_all_response_keys(self):
        result, message, polls = self.run_check(
            [["space", "d", "f"], ["j", "k", "space"], ["space"]]
        )
        self.assertIn("设备检查通过", result)
        self.assertIn("响应键均已收到", message.text)
        self.assertEqual(polls.call_count, 3)

    def test_cancel_and_timeout(self):
        result, _, _ = self.run_check([["escape"]])
        self.assertIn("已取消", result)
        result, message, polls = self.run_check([[], ["escape"]])
        self.assertIn("已取消", result)
        self.assertEqual(polls.call_count, 2)
        self.assertEqual(message.draw.call_count, 2)
        result, _, _ = self.run_check([[]], advance=60)
        self.assertIn("已超时", result)

    def test_keyboard_stops_when_window_creation_fails(self):
        self.run_check([], window_error=RuntimeError("window failure"))


class InputDeviceTests(unittest.TestCase):
    def test_keyboard_requires_ptb_backend(self):
        keyboard = Mock()
        with patch.object(timing, "Keyboard", return_value=keyboard) as constructor:
            keyboard.getBackend.return_value = "ptb"
            self.assertIs(timing.open_timed_keyboard(), keyboard)
            constructor.assert_called_once_with(backend="ptb", waitForStart=True)
            keyboard.getBackend.return_value = "other"
            with self.assertRaisesRegex(RuntimeError, "Psychtoolbox"):
                timing.open_timed_keyboard()

    def test_window_ime_detaches_root_and_children_or_warns(self):
        if sys.platform != "win32":
            self.skipTest("IME integration is specific to Windows")
        ancestor = Mock(return_value=123)
        associate = Mock(side_effect=[True, True])
        libraries = SimpleNamespace(
            user32=SimpleNamespace(GetAncestor=ancestor),
            imm32=SimpleNamespace(ImmAssociateContextEx=associate),
        )
        with (
            patch.object(window_input.ctypes, "windll", libraries),
            patch.object(window_input.logging, "warning") as warning,
        ):
            window_input.disable_window_ime(SimpleNamespace())
            ancestor.assert_not_called()
            window_input.disable_window_ime(SimpleNamespace(_hw_handle=456))
            ancestor.assert_called_once_with(456, window_input.GA_ROOT)
            self.assertEqual(
                associate.call_args_list,
                [
                    unittest.mock.call(123, None, 0),
                    unittest.mock.call(123, None, window_input.IACE_CHILDREN),
                ],
            )
            warning.assert_not_called()

            ancestor.return_value = 0
            window_input.disable_window_ime(SimpleNamespace(_hw_handle=456))
            warning.assert_called_once()
            warning.reset_mock()
            ancestor.return_value = 123
            associate.side_effect = [True, False]
            window_input.disable_window_ime(SimpleNamespace(_hw_handle=456))
            warning.assert_called_once()


class EntrypointTests(unittest.TestCase):
    def test_script_entrypoint_dispatches_smoke_check(self):
        from stroop_efficacy import runtime

        with (
            patch.object(sys, "argv", ["run.py", "--bundle-smoke-test"]),
            patch.object(runtime, "bundle_smoke_test") as smoke,
        ):
            runpy.run_path(
                str(Path(__file__).resolve().parents[1] / "run.py"), run_name="__main__"
            )
        smoke.assert_called_once()

    def test_main_dispatches_smoke_check_and_experiment(self):
        from stroop_efficacy import runtime

        with (
            patch.object(launcher, "launch_experiment") as launch,
            patch.object(runtime, "bundle_smoke_test") as smoke,
            patch.object(sys, "argv", ["run.py", "--bundle-smoke-test"]),
        ):
            launcher.main()
            smoke.assert_called_once()
            launch.assert_not_called()
        with patch.object(launcher, "launch_experiment") as launch:
            with patch.object(sys, "argv", ["run.py"]):
                launcher.main()
            launch.assert_called_once()

    def test_frozen_launch_requires_valid_bundle_metadata(self):
        from PyQt6 import QtWidgets
        from psychopy.gui import qtgui

        from stroop_efficacy import runtime

        with (
            patch.object(sys, "argv", ["run.py"]),
            patch.object(runtime, "is_frozen", return_value=True),
            patch.object(runtime, "bundled_build_info") as info,
            patch.object(qtgui, "ensureQtApp") as qt,
            patch.object(QtWidgets.QMessageBox, "critical") as notice,
            patch.object(launcher, "launch_experiment") as launch,
        ):
            info.side_effect = RuntimeError("invalid metadata")
            with self.assertRaises(SystemExit) as error:
                launcher.main()
            self.assertEqual(error.exception.code, 1)
            qt.assert_called_once()
            notice.assert_called_once()
            self.assertIn("构建清单", notice.call_args.args[2])
            self.assertIn("重新下载", notice.call_args.args[2])
            launch.assert_not_called()
            info.side_effect = None
            launcher.main()
            info.assert_called_with(required=True)
            launch.assert_called_once()

    def test_invalid_mode_returns_startup_error(self):
        result = launcher.start_session({}, "invalid", Path("."))
        self.assertEqual(result.status, "startup_failed")
        self.assertIn("有效", result.detail)

    def test_error_log_write_failure_preserves_experiment_result(self):
        with TemporaryDirectory() as directory:
            keyboard = Mock()
            window = Mock()
            experiment = SimpleNamespace(
                win=window,
                run=Mock(side_effect=RuntimeError("test failure")),
                finish=Mock(),
                outdir=Path(directory),
                session_status="error",
            )
            with (
                patch.object(launcher, "StroopEfficacyExp", return_value=experiment),
                patch.object(
                    Path, "write_text", side_effect=OSError("cannot write log")
                ),
                patch.object(launcher.traceback, "print_exc") as log_error,
            ):
                result = launcher.run_registered({}, "quick", Path(directory), keyboard)
            self.assertEqual(result.status, "error")
            self.assertIn("test failure", result.detail)
            experiment.finish.assert_called_once_with("error")
            keyboard.stop.assert_called_once()
            window.close.assert_called_once()
            self.assertEqual(log_error.call_count, 2)


if __name__ == "__main__":
    unittest.main()
