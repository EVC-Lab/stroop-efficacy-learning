"""Verify the device-check interaction without a physical display or keyboard."""

import subprocess
import sys
import runpy
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import run as launcher  # noqa: E402
from stroop_efficacy import device_check, startup_log, timing, window_input  # noqa: E402


class StartupLogTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def test_abrupt_exit_keeps_last_begin_without_python_cleanup(self):
        script = """
import os, sys
from pathlib import Path
from stroop_efficacy.startup_log import startup_call, startup_log

with startup_log(Path(sys.argv[1]), "quick", None, "2026.2.5"):
    startup_call("window.create", os._exit, 17)
"""
        child = subprocess.run(
            [sys.executable, "-c", script, str(self.root)],
            cwd=Path(__file__).resolve().parents[1],
            timeout=15,
        )
        self.assertEqual(child.returncode, 17)
        (path,) = self.root.glob("*.log")
        self.assertTrue(path.read_text("ascii").endswith("window.create begin\n"))

    def test_private_error_does_not_leak_or_change_exception(self):
        build = {"package_kind": "local_psychopy", "release_version": "0.1.0-beta.6"}
        error = RuntimeError("PRIVATE: S001 /name/project")
        with self.assertRaises(RuntimeError) as raised:
            with startup_log.startup_log(self.root, "formal", build, "2026.2.5"):
                startup_log.startup_call("ptb.open", Mock(side_effect=error))
        self.assertIs(raised.exception, error)
        (path,) = self.root.glob("*.log")
        log = path.read_text("ascii")
        self.assertIn("package_kind=local_psychopy release_version=0.1.0-beta.6", log)
        self.assertIn("psychopy=2026.2.5", log)
        self.assertTrue(log.endswith("ptb.open error\n"))
        self.assertNotIn("PRIVATE", log)

    def test_retention_only_removes_generated_files(self):
        other = self.root / "startup-operator-notes.log"
        other.touch()
        malformed = {"package_kind": "PRIVATE", "release_version": "/PRIVATE"}
        with patch.object(startup_log, "_KEEP", 2):
            for _ in range(4):
                with startup_log.startup_log(
                    self.root, "PRIVATE", malformed, "PRIVATE"
                ):
                    pass
        self.assertTrue(other.exists())
        self.assertEqual(len(list(self.root.iterdir())), 3)
        for path in self.root.iterdir():
            self.assertNotIn("PRIVATE", path.read_text("ascii"))

    def test_unwritable_directory_and_mid_run_failure_are_nonfatal(self):
        blocked = self.root / "not-a-directory"
        blocked.touch()
        with startup_log.startup_log(blocked, "quick", None, "2026.2.5"):
            self.assertEqual(startup_log.startup_call("ptb.open", int, "7"), 7)
        stream = Mock()
        stream.flush.side_effect = [None, OSError("disk full")]
        stream.close.side_effect = OSError("disk full")
        with patch.object(Path, "open", return_value=stream):
            with startup_log.startup_log(self.root, "quick", None, "2026.2.5"):
                self.assertEqual(startup_log.startup_call("ptb.open", int, "7"), 7)
        self.assertEqual(stream.write.call_count, 2)
        stream.close.assert_called_once()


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
    def test_owned_keyboard_is_stopped_after_window_failure(self):
        keyboard = Mock()
        keyboard.getBackend.return_value = "ptb"
        with (
            patch.object(timing, "Keyboard", return_value=keyboard),
            patch.object(
                device_check.visual,
                "Window",
                side_effect=RuntimeError("window failure"),
            ),
            self.assertRaisesRegex(RuntimeError, "window failure"),
        ):
            launcher.StroopEfficacyExp(
                {"被试编号": "QA-DEVICE", "漂移方向": "自动"},
                entrypoint=launcher.ENTRYPOINT,
                mode="quick",
            )
        keyboard.stop.assert_called_once()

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
