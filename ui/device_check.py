"""Keep the operator event loop alive during native device initialization."""

from multiprocessing import get_context
from time import monotonic

from PyQt6 import QtCore, QtWidgets

from stroop_efficacy.device_check import Outcome, Stage, device_check_worker

from .common import plain_label

STARTUP_SECONDS = 30
CLEANUP_SECONDS = 5
INPUT_WATCHDOG_SECONDS = 75
STAGE_TEXT = {
    Stage.STARTING: "启动检查进程",
    Stage.KEYBOARD: "初始化 PTB 键盘",
    Stage.WINDOW: "创建实验窗口",
    Stage.FIRST_FRAME: "呈现首帧并检查输入",
    Stage.READY: "等待按键与中文显示确认",
    Stage.CLEANUP: "关闭检查窗口和键盘",
}
RESULTS = {
    Outcome.PASSED: "设备检查通过。四个响应键已收到，中文显示已确认。",
    Outcome.CANCELLED: "设备检查已取消。",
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
        self.deadline = monotonic() + STARTUP_SECONDS
        self.last_stage = Stage.STARTING
        self.status = plain_label("正在启动设备检查…")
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
        if self.result_text:
            return
        self.result_text = message
        self.cancel_button.setEnabled(False)
        self.set_status(message)
        if self.process.is_alive():
            self.process.kill()

    def reject(self):
        step = STAGE_TEXT[self.stage.value]
        self.stop(f"设备检查已取消。最后到达：{step}。")

    def closeEvent(self, event):
        event.ignore()
        self.reject()

    def poll(self):
        if not self.process.is_alive():
            self.timer.stop()
            if not self.result_text:
                step = STAGE_TEXT[self.stage.value]
                self.result_text = RESULTS.get(
                    self.outcome.value if self.process.exitcode == 0 else None,
                    f"设备检查未能完成。最后到达：{step}。请重试。",
                )
            self.done(0)
            return
        if self.result_text:
            return
        stage = self.stage.value
        step = STAGE_TEXT[stage]
        self.set_status(step + "…")
        now = monotonic()
        if stage != self.last_stage:
            self.last_stage = stage
            if stage == Stage.READY:
                # Allow the full manual check plus time for the next timer tick.
                self.deadline = now + INPUT_WATCHDOG_SECONDS
            elif stage == Stage.CLEANUP:
                self.deadline = now + CLEANUP_SECONDS
        if now >= self.deadline:
            self.stop(f"设备检查无响应，已停止。最后到达：{step}。可以重试。")


def run_device_check(parent, check):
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
    try:
        dialog = DeviceCheckDialog(parent, stage, outcome, process)
        dialog.exec()
        return dialog.result_text
    finally:
        if process.is_alive():
            # A quit outside the dialog still reclaims this diagnostic process.
            process.kill()
        else:
            process.close()
