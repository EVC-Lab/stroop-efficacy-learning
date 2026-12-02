"""Verify the device-check interaction without a physical display or keyboard."""

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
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


if __name__ == "__main__":
    unittest.main()
