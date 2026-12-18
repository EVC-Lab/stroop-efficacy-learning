"""在不创建场次的情况下检查全屏中文和响应键。"""

from contextlib import ExitStack
from enum import IntEnum

from psychopy import core, visual

from .design import run_settings
from .experiment import open_task_window
from .timing import TimedInput, open_timed_keyboard


class Stage(IntEnum):
    STARTING = 0
    KEYBOARD = 1
    WINDOW = 2
    FIRST_FRAME = 3
    READY = 4
    CLEANUP = 5


class Outcome(IntEnum):
    PENDING = 0
    PASSED = 1
    CANCELLED = 2
    INPUT_TIMEOUT = 3
    FAILED = 4
    OPENGL = 5


def _ignore_stage(stage):
    pass


def check_devices(report=_ignore_stage):
    phase = Stage.STARTING
    failed_at = None

    def step(value):
        nonlocal phase
        phase = value
        report(value)

    try:
        with ExitStack() as cleanup:
            try:
                return _exercise_devices(cleanup, step)
            except (Exception, KeyboardInterrupt):
                failed_at = phase
                raise
            finally:
                step(Stage.CLEANUP)
    except (Exception, KeyboardInterrupt):
        if failed_at is not None:
            report(failed_at)
        raise


def _exercise_devices(cleanup, report):
    outcome = Outcome.INPUT_TIMEOUT
    settings = run_settings("formal")
    keys = tuple(settings["KEYS"].values())
    seen = set()
    report(Stage.KEYBOARD)
    keyboard = open_timed_keyboard()
    cleanup.callback(keyboard.stop)
    report(Stage.WINDOW)
    window = open_task_window(settings)
    cleanup.callback(window.close)
    window.setMouseVisible(False)
    report(Stage.KEYBOARD)
    keyboard.start()
    keyboard.clearEvents()
    timed_input = TimedInput(keyboard)
    report(Stage.FIRST_FRAME)
    message = visual.TextStim(
        window, font=settings["FONT"], height=0.043, wrapWidth=1.15, autoLog=False
    )
    deadline = None
    while deadline is None or core.getTime() < deadline:
        missing = "  ".join(key.upper() for key in keys if key not in seen)
        if missing:
            instructions = f"请按以下响应键  {missing}"
        else:
            instructions = "响应键均已收到。中文清晰时按空格确认。"
        text = f"设备检查\n\n中文样字  红  绿  蓝  黄\n\n{instructions}\n\n按 Esc 返回"
        if message.text != text:
            message.text = text
        message.draw()
        window.flip()
        presses = timed_input.poll_keys([*keys, "space", "escape"])
        if deadline is None:
            deadline = core.getTime() + 60
            report(Stage.READY)

        for press in presses:
            if press.name == "escape":
                outcome = Outcome.CANCELLED
                break
            if press.name == "space" and not missing:
                outcome = Outcome.PASSED
                break
            if press.name in keys:
                seen.add(press.name)
        if outcome != Outcome.INPUT_TIMEOUT:
            break
    return outcome


def device_check_worker(check, stage, outcome):
    """Report fixed status codes through lock-free, one-byte shared values."""

    def report(value):
        stage.value = value

    try:
        outcome.value = check(report)
    except (Exception, KeyboardInterrupt) as exc:
        explicit_opengl = (
            stage.value == Stage.WINDOW
            and isinstance(exc, RuntimeError)
            and "opengl version 2.0 or higher is required" in str(exc).lower()
        )
        outcome.value = Outcome.OPENGL if explicit_opengl else Outcome.FAILED
