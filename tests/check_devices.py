"""Verify the device-check interaction without a physical display or keyboard."""

import multiprocessing
import os
import sys
import time
import runpy
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt6 import QtCore, QtGui, QtWidgets  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import run as launcher  # noqa: E402
from stroop_efficacy import device_check, timing, window_input  # noqa: E402


from ui import device_check as device_ui  # noqa: E402
from ui import operator as operator_ui  # noqa: E402


class DeviceCheckTests(unittest.TestCase):
    def run_check(self, presses, advance=1, window_error=None, on_close=None):
        clock = [0]
        keyboard = Mock()
        window = Mock()
        window.close.side_effect = on_close
        window.flip.side_effect = lambda: clock.__setitem__(0, clock[0] + advance)
        message = SimpleNamespace(text="", draw=Mock())
        polls = Mock(
            side_effect=[
                [SimpleNamespace(name=name) for name in batch] for batch in presses
            ]
        )
        stages = []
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
                    device_check.check_devices(stages.append)
                keyboard.stop.assert_called_once()
                return
            result = device_check.check_devices(stages.append)
        keyboard.start.assert_called_once()
        keyboard.clearEvents.assert_called_once()
        keyboard.stop.assert_called_once()
        window.close.assert_called_once()
        return result, message, polls

    def test_confirm_requires_all_response_keys(self):
        result, message, polls = self.run_check(
            [["space", "d", "f"], ["j", "k", "space"], ["space"]]
        )
        self.assertEqual(result, device_check.Outcome.PASSED)
        self.assertIn("响应键均已收到", message.text)
        self.assertEqual(polls.call_count, 3)

    def test_cancel_and_timeout(self):
        result, _, _ = self.run_check([["escape"]])
        self.assertEqual(result, device_check.Outcome.CANCELLED)
        result, message, polls = self.run_check([[], ["escape"]])
        self.assertEqual(result, device_check.Outcome.CANCELLED)
        self.assertEqual(polls.call_count, 2)
        self.assertEqual(message.draw.call_count, 2)
        result, _, _ = self.run_check([[], []], advance=60)
        self.assertEqual(result, device_check.Outcome.INPUT_TIMEOUT)

    def test_slow_first_frame_does_not_spend_confirmation_time(self):
        result, _, polls = self.run_check([[], ["escape"]], advance=60)
        self.assertEqual(result, device_check.Outcome.CANCELLED)
        self.assertEqual(polls.call_count, 2)

    def test_worker_reports_cleanup_before_releasing_after_failure(self):
        stage = SimpleNamespace(value=device_check.Stage.STARTING)
        outcome = SimpleNamespace(value=device_check.Outcome.PENDING)
        keyboard, window = Mock(), Mock()
        window.close.side_effect = lambda: self.assertEqual(
            stage.value, device_check.Stage.CLEANUP
        )

        def fail_poll(keys):
            raise RuntimeError("poll failed")

        with (
            patch.object(device_check, "open_timed_keyboard", return_value=keyboard),
            patch.object(device_check, "open_task_window", return_value=window),
            patch.object(
                device_check,
                "TimedInput",
                return_value=SimpleNamespace(poll_keys=fail_poll),
            ),
            patch.object(device_check.visual, "TextStim", return_value=Mock()),
        ):
            device_check.device_check_worker(device_check.check_devices, stage, outcome)

        window.close.assert_called_once()
        keyboard.stop.assert_called_once()
        self.assertEqual(outcome.value, device_check.Outcome.FAILED)
        self.assertEqual(stage.value, device_check.Stage.FIRST_FRAME)

    def test_cleanup_exception_is_not_mislabeled_as_startup_failure(self):
        def fail_close():
            raise RuntimeError("close failed")

        with self.assertRaisesRegex(RuntimeError, "close failed"):
            self.run_check([["escape"]], on_close=fail_close)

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


def wait_in_check(report):
    report(device_check.Stage.WINDOW)
    time.sleep(60)


def ready_then_wait(report):
    report(device_check.Stage.READY)
    time.sleep(60)


def completed_check(report):
    report(device_check.Stage.READY)
    return device_check.Outcome.PASSED


def opengl_error(report):
    report(device_check.Stage.WINDOW)
    raise RuntimeError("OpenGL version 2.0 or higher is required!")


class DeviceCheckProcessTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_small_dialog_fits_updated_status_with_large_font(self):
        stage = SimpleNamespace(value=device_check.Stage.STARTING)
        outcome = SimpleNamespace(value=device_check.Outcome.PENDING)
        process = Mock()
        dialog = device_ui.DeviceCheckDialog(None, stage, outcome, process)
        font = QtGui.QFont(dialog.font())
        font.setPointSize(24)
        dialog.setFont(font)
        dialog.timer.stop()
        dialog.show()
        try:
            stage.value = device_check.Stage.FIRST_FRAME
            dialog.poll()
            self.app.processEvents()
            self.assertIn("首帧", dialog.status.text())
            self.assertLessEqual(dialog.width(), 240)
            self.assertLess(dialog.cancel_button.width(), dialog.status.width())
            self.assertGreaterEqual(
                dialog.status.height(),
                dialog.status.heightForWidth(dialog.status.width()),
            )

            dialog.deadline = 0
            dialog.poll()
            process.is_alive.return_value = False
            dialog.poll()
            self.app.processEvents()
            self.assertIn("可以重试", dialog.result_text)
            self.assertGreater(
                dialog.status.heightForWidth(dialog.status.width()),
                dialog.status.fontMetrics().lineSpacing(),
            )
            self.assertGreaterEqual(
                dialog.status.height(),
                dialog.status.heightForWidth(dialog.status.width()),
            )
            self.assertTrue(dialog.rect().contains(dialog.cancel_button.geometry()))
        finally:
            dialog.hide()

    def test_operator_button_recovers_from_startup_hang(self):
        errors = []
        probe = QtCore.QTimer()
        probe.setInterval(20)
        observed = []

        def simulate_deadline():
            dialog = self.app.activeModalWidget()
            if isinstance(dialog, device_ui.DeviceCheckDialog):
                if dialog.stage.value == device_check.Stage.WINDOW:
                    observed.append(dialog.stage.value)
                    dialog.deadline = 0

        def click_devices():
            panel = self.app.activeModalWidget()
            button = next(
                child
                for child in panel.findChildren(QtWidgets.QPushButton)
                if child.text() == "设备检查"
            )
            try:
                button.click()
                self.assertTrue(observed)
                self.assertTrue(button.isEnabled())
                self.assertTrue(
                    any(
                        "最后到达：创建实验窗口" in label.text()
                        for label in panel.findChildren(QtWidgets.QLabel)
                    )
                )
                self.assertEqual(multiprocessing.active_children(), [])
                self.assertIn(
                    "设备检查通过", device_ui.run_device_check(panel, completed_check)
                )
            except BaseException as error:
                errors.append(error)
            finally:
                panel.accept()

        with TemporaryDirectory() as path:
            probe.timeout.connect(simulate_deadline)
            probe.start()
            QtCore.QTimer.singleShot(0, click_devices)
            try:
                operator_ui.run_operator_panel(
                    Path(path),
                    start_session=Mock(),
                    check_devices=wait_in_check,
                    version="QA",
                )
            finally:
                probe.stop()
        if errors:
            raise errors[0]

    def test_ui_timer_and_cancel_still_work_during_manual_check(self):
        panel = QtWidgets.QWidget()
        timer = QtCore.QTimer()
        timer.setInterval(20)
        ticks = []

        def cancel_when_ready():
            dialog = self.app.activeModalWidget()
            ticks.append(None)
            if isinstance(dialog, device_ui.DeviceCheckDialog):
                if dialog.stage.value == device_check.Stage.READY:
                    dialog.cancel_button.click()

        timer.timeout.connect(cancel_when_ready)
        timer.start()
        try:
            with patch.object(device_ui, "INPUT_WATCHDOG_SECONDS", 5):
                result = device_ui.run_device_check(panel, ready_then_wait)
        finally:
            timer.stop()
        self.assertIn("已取消", result)
        self.assertIn("最后到达：等待按键与中文显示确认", result)
        self.assertGreater(len(ticks), 1)
        self.assertEqual(multiprocessing.active_children(), [])

    def test_visible_opengl_message(self):
        panel = QtWidgets.QWidget()
        self.assertIn(
            "Microsoft 基本显示适配器", device_ui.run_device_check(panel, opengl_error)
        )

    def test_worker_classifies_only_explicit_opengl_window_failure(self):
        stage = SimpleNamespace(value=device_check.Stage.STARTING)
        outcome = SimpleNamespace(value=device_check.Outcome.PENDING)
        device_check.device_check_worker(opengl_error, stage, outcome)
        self.assertEqual(outcome.value, device_check.Outcome.OPENGL)
        for step, error in (
            (
                device_check.Stage.KEYBOARD,
                RuntimeError("OpenGL version 2.0 or higher is required!"),
            ),
            (device_check.Stage.WINDOW, RuntimeError("generic failure")),
            (
                device_check.Stage.WINDOW,
                ValueError("OpenGL version 2.0 or higher is required!"),
            ),
        ):

            def fail(report):
                report(step)
                raise error

            device_check.device_check_worker(fail, stage, outcome)
            self.assertEqual(outcome.value, device_check.Outcome.FAILED)

    def test_cleanup_deadline_and_unexpected_worker_exit(self):
        panel = QtWidgets.QWidget()
        process = Mock()
        process.is_alive.return_value = True
        stage = SimpleNamespace(value=device_check.Stage.CLEANUP)
        outcome = SimpleNamespace(value=device_check.Outcome.PENDING)
        with patch.object(device_ui, "monotonic", side_effect=[10, 11, 17, 17, 18]):
            dialog = device_ui.DeviceCheckDialog(panel, stage, outcome, process)
            dialog.poll()
            self.assertEqual(dialog.deadline, 11 + device_ui.CLEANUP_SECONDS)
            dialog.poll()
            dialog.poll()  # Another timer tick before the OS acknowledges termination.
        process.kill.assert_called_once()
        dialog.timer.stop()

        process.is_alive.return_value = False
        process.exitcode = 1
        stage.value = device_check.Stage.WINDOW

        def exited_during_poll():
            stage.value = device_check.Stage.FIRST_FRAME
            return False

        process.is_alive.side_effect = exited_during_poll
        dialog = device_ui.DeviceCheckDialog(panel, stage, outcome, process)
        dialog.poll()
        self.assertIn("设备检查未能完成", dialog.result_text)
        self.assertIn("呈现首帧", dialog.result_text)
        self.assertFalse(dialog.timer.isActive())

    def test_close_requests_cancel_and_last_cleanup_kills_active_process(self):
        panel = QtWidgets.QWidget()
        stage = SimpleNamespace(value=device_check.Stage.READY)
        outcome = SimpleNamespace(value=device_check.Outcome.PENDING)
        process = Mock()
        process.is_alive.return_value = False
        dialog = device_ui.DeviceCheckDialog(panel, stage, outcome, process)
        event = QtGui.QCloseEvent()
        dialog.closeEvent(event)
        dialog.reject()
        dialog.poll()
        self.assertFalse(event.isAccepted())
        self.assertIn("已取消", dialog.result_text)
        process.kill.assert_not_called()

        with (
            patch.object(device_ui, "get_context") as context,
            patch.object(device_ui, "DeviceCheckDialog") as display,
        ):
            process = context.return_value.Process.return_value
            process.is_alive.return_value = True
            context.return_value.RawValue.side_effect = [stage, outcome]
            display.return_value.result_text = ""
            display.return_value.stop_deadline = None
            self.assertEqual(device_ui.run_device_check(panel, completed_check), "")
            process.kill.assert_called_once()

    def test_termination_failure_returns_control_and_prevents_second_worker(self):
        panel = QtWidgets.QWidget()
        stage = SimpleNamespace(value=device_check.Stage.WINDOW)
        outcome = SimpleNamespace(value=device_check.Outcome.PENDING)
        process = Mock()
        process.is_alive.return_value = True
        process.kill.side_effect = PermissionError("termination denied")

        def cancel(dialog):
            dialog.reject()
            dialog.poll()
            self.assertTrue(dialog.timer.isActive())
            clock.return_value += device_ui.TERMINATION_SECONDS
            dialog.poll()
            self.assertFalse(dialog.timer.isActive())

        with (
            patch.object(device_ui, "get_context") as context,
            patch.object(device_ui, "monotonic") as clock,
            patch.object(device_ui.DeviceCheckDialog, "exec", cancel),
        ):
            clock.return_value = 10
            context.return_value.Process.return_value = process
            context.return_value.RawValue.side_effect = [stage, outcome]
            result = device_ui.run_device_check(panel, completed_check)
            self.assertIn("未能确认设备检查已退出", result)
            self.assertIn("创建实验窗口", result)
            self.assertIn(
                "尚未退出", device_ui.run_device_check(panel, completed_check)
            )
            context.return_value.Process.assert_called_once()
        process.kill.assert_called_once()
        process.close.assert_not_called()
        process.is_alive.return_value = False
        self.assertFalse(device_ui.device_check_pending(panel))
        process.close.assert_called_once()
        self.assertFalse(device_ui.device_check_pending(panel))

    def test_unchanged_stage_does_not_redraw_status(self):
        stage = SimpleNamespace(value=device_check.Stage.WINDOW)
        outcome = SimpleNamespace(value=device_check.Outcome.PENDING)
        dialog = device_ui.DeviceCheckDialog(None, stage, outcome, Mock())
        dialog.timer.stop()
        with patch.object(dialog, "set_status") as status:
            dialog.poll()
            dialog.poll()
        status.assert_called_once()

    def test_unavailable_spawn(self):
        panel = QtWidgets.QWidget()
        with patch.object(device_ui, "get_context") as context:
            context.return_value.Process.return_value.start.side_effect = OSError(
                "cannot start"
            )
            self.assertIn(
                "未能启动独立进程", device_ui.run_device_check(panel, completed_check)
            )

    def test_dialog_construction_failure_requests_cleanup(self):
        panel = QtWidgets.QWidget()
        with (
            patch.object(device_ui, "get_context") as context,
            patch.object(
                device_ui, "DeviceCheckDialog", side_effect=RuntimeError("no dialog")
            ),
        ):
            process = context.return_value.Process.return_value
            process.is_alive.side_effect = [True, False]
            with self.assertRaisesRegex(RuntimeError, "no dialog"):
                device_ui.run_device_check(panel, completed_check)
        process.kill.assert_called_once()
        process.close.assert_called_once()


if __name__ == "__main__":
    unittest.main()
