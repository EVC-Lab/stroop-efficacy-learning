"""Keep the operator event loop alive during native device initialization."""

from multiprocessing import get_context
from time import monotonic

from PyQt6 import QtCore, QtWidgets

from stroop_efficacy.device_check import Outcome, Stage, device_check_worker

from .common import plain_label

STARTUP_SECONDS = 30
CLEANUP_SECONDS = 5
INPUT_WATCHDOG_SECONDS = 75
TERMINATION_SECONDS = 3
DEVICE_STILL_ACTIVE = (
    "上一次设备检查尚未退出。可以继续使用主界面，暂不能再次检查或启动任务。"
    "如果持续如此，请重启程序。"
)
STAGE_TEXT = {
    Stage.STARTING: "启动检查进程",
    Stage.KEYBOARD: "初始化 PTB 键盘",
    Stage.WINDOW: "创建实验窗口",
    Stage.FIRST_FRAME: "呈现首帧并检查输入",
    Stage.READY: "等待按键与中文显示确认",
    Stage.CLEANUP: "关闭检查窗口和键盘",
}
DEVICE_CHECK_CANCELLED = "设备检查已取消。"

RESULTS = {
    Outcome.PASSED: "设备检查通过。四个响应键已收到，中文显示已确认。",
    Outcome.CANCELLED: DEVICE_CHECK_CANCELLED,
    Outcome.INPUT_TIMEOUT: "按键确认已超时。请检查显示和键盘后重试。",
    Outcome.OPENGL: (
        "设备检查未能创建实验窗口：当前图形环境未提供 OpenGL 2.0 或更高版本。"
        "在 Windows 上请查看「设备管理器 → 显示适配器」；如显示"
        "「Microsoft 基本显示适配器」或有警告，请联系管理员核对显卡驱动。"
    ),
}


class DeviceCheckDialog(QtWidgets.QDialog):
    def __init__(self, parent, stage, outcome, process):
        super().__init__(parent)
        self.setWindowTitle("设备检查")
        self.stage = stage
        self.outcome = outcome
        self.process = process
        self.result_text = ""
        self.stop_deadline = None
        self.deadline = monotonic() + STARTUP_SECONDS
        self.last_stage = Stage.STARTING
        self.status = plain_label(STAGE_TEXT[Stage.STARTING] + "…")
        self.cancel_button = QtWidgets.QPushButton("取消检查")
        self.cancel_button.clicked.connect(self.reject)
        layout = QtWidgets.QVBoxLayout(self)
        layout.addWidget(self.status)
        layout.addWidget(
            self.cancel_button, alignment=QtCore.Qt.AlignmentFlag.AlignRight
        )
        self.setMinimumWidth(min(240, self.screen().availableGeometry().width() - 32))
        self.set_status(self.status.text())
        self.resize(self.minimumWidth(), self.sizeHint().height())
        self.timer = QtCore.QTimer(self)
        self.timer.setInterval(50)
        self.timer.timeout.connect(self.poll)
        self.timer.start()

    def set_status(self, message):
        self.status.setText(message)
        # Qt's minimum size hint can omit extra lines after the text changes.
        margins = self.layout().contentsMargins()
        width = self.minimumWidth() - margins.left() - margins.right()
        self.status.setMinimumHeight(self.status.heightForWidth(max(1, width)))

    def stop(self, message):
        if self.stop_deadline is not None:
            return
        self.result_text = message
        self.stop_deadline = monotonic() + TERMINATION_SECONDS
        self.cancel_button.setEnabled(False)
        self.set_status("正在结束设备检查，请稍候…")
        request_stop(self.process)

    def reject(self):
        step = STAGE_TEXT[self.stage.value]
        self.stop(f"{DEVICE_CHECK_CANCELLED}最后到达：{step}。")

    def closeEvent(self, event):
        event.ignore()
        self.reject()

    def poll(self):
        if not self.process.is_alive():
            if not self.result_text:
                step = STAGE_TEXT[self.stage.value]
                self.result_text = RESULTS.get(
                    self.outcome.value if self.process.exitcode == 0 else None,
                    f"设备检查未能完成。最后到达：{step}。请重试。",
                )
            self.finish()
            return
        now = monotonic()
        if self.stop_deadline is not None:
            if now >= self.stop_deadline:
                step = STAGE_TEXT[self.stage.value]
                self.result_text = (
                    f"未能确认设备检查已退出。最后到达：{step}。{DEVICE_STILL_ACTIVE}"
                )
                self.finish()
            return
        stage = self.stage.value
        step = STAGE_TEXT[stage]
        if stage != self.last_stage:
            self.last_stage = stage
            self.set_status(step + "…")
            if stage == Stage.READY:
                # Allow the full manual check plus time for the next timer tick.
                self.deadline = now + INPUT_WATCHDOG_SECONDS
            elif stage == Stage.CLEANUP:
                self.deadline = now + CLEANUP_SECONDS
        if now >= self.deadline:
            self.stop(f"设备检查无响应，已停止。最后到达：{step}。可以重试。")

    def finish(self):
        self.timer.stop()
        self.done(0)


def request_stop(process):
    try:
        if process.is_alive():
            process.kill()
    except OSError:
        # A failed termination request is not proof of exit. Poll until the
        # deadline, and keep the process handle if it is still running.
        pass


def device_check_pending(parent):
    process = getattr(parent, "_device_check_process", None)
    if process is None:
        return False
    if process.is_alive():
        return True
    process.close()
    parent._device_check_process = None
    return False


def run_device_check(parent, check):
    if device_check_pending(parent):
        return DEVICE_STILL_ACTIVE
    context = get_context("spawn")
    try:
        stage = context.RawValue("B", Stage.STARTING)
        outcome = context.RawValue("B", Outcome.PENDING)
        process = context.Process(
            target=device_check_worker, args=(check, stage, outcome), daemon=True
        )
        process.start()
    except (OSError, RuntimeError):
        return "设备检查未能启动独立进程。请重新打开程序后重试。"
    parent._device_check_process = process
    dialog = None
    try:
        dialog = DeviceCheckDialog(parent, stage, outcome, process)
        dialog.exec()
        return dialog.result_text
    finally:
        if dialog is None or dialog.stop_deadline is None:
            # Also handle a quit outside the progress dialog.
            request_stop(process)
        if dialog is not None:
            dialog.timer.stop()
            dialog.deleteLater()
        device_check_pending(parent)
