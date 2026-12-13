"""Operator dialog for a confirmed offline USB handoff."""

from datetime import date
from pathlib import Path

from PyQt6 import QtCore, QtWidgets

from stroop_efficacy.usb_export import (
    collect_handoff,
    destination_identity,
    write_handoff,
)

from .common import confirm_action, plain_label

_SKIP_LABELS = {
    "busy": "采集中或场次锁占用",
    "unfinished": "仍标记为未结束",
    "owner_unverified": "归属待核对",
    "unreadable": "无可校验快照",
    "unreadable_directory": "无法读取参与者目录",
    "unknown_date": "无法确定日期",
    "wrong_batch": "批次不符",
    "invalid_payload": "不符合行为导出字段规范",
}


def _summary(handoff):
    sessions = handoff.sessions
    rows = [
        f"本次可导出：{len(sessions)} 场（中断或异常 "
        f"{sum(item.session_status != 'completed' for item in sessions)} 场，"
        f"使用上一份快照 {sum(item.snapshot == 'previous' for item in sessions)} 场）。"
    ]
    if handoff.skipped:
        rows.append("跳过记录（无法核实日期的记录也在此列出）：")
        rows.extend(
            f"• {_SKIP_LABELS.get(reason, reason)}：{count}"
            for reason, count in sorted(handoff.skipped.items())
        )
    return "\n".join(rows)


def request_usb_export(parent, batch):
    """Prompt for the date and an explicit destination before writing files."""
    dialog = QtWidgets.QDialog(parent)
    dialog.setWindowTitle("导出到 U 盘")
    layout = QtWidgets.QFormLayout(dialog)
    day = QtWidgets.QDateEdit(QtCore.QDate.currentDate(), dialog)
    day.setObjectName("handoff_date")
    day.setCalendarPopup(True)
    day.setDisplayFormat("yyyy-MM-dd")
    layout.addRow("采集批次", plain_label(batch.label))
    layout.addRow("开始日期（本机时间）", day)
    layout.addRow(
        plain_label(
            "只打包行为数据，不含身份登记库。请使用实验室批准的 U 盘，优先使用加密盘。"
        )
    )
    note = plain_label("")
    note.setObjectName("handoff_summary")
    layout.addRow(note)
    actions = QtWidgets.QDialogButtonBox(
        QtWidgets.QDialogButtonBox.StandardButton.Close, parent=dialog
    )
    begin = actions.addButton(
        "核对并选择 U 盘…", QtWidgets.QDialogButtonBox.ButtonRole.ActionRole
    )
    begin.setAutoDefault(False)
    actions.rejected.connect(dialog.reject)
    layout.addRow(actions)

    def export():
        selection = day.date()
        chosen = date(selection.year(), selection.month(), selection.day())
        try:
            handoff = collect_handoff(batch, chosen)
            summary = _summary(handoff)
            note.setText(summary)
            if not handoff.sessions:
                return
            destination = QtWidgets.QFileDialog.getExistingDirectory(
                dialog, "请选择实验室批准的 U 盘目录"
            )
            if not destination:
                return
            destination = Path(destination).resolve(strict=True)
            identity = destination_identity(destination)
            if not confirm_action(
                dialog,
                "确认导出到 U 盘",
                f"{batch.label} · {chosen.isoformat()} · {len(handoff.sessions)} 场",
                f"{summary}\n\n目标目录：{destination}\n请核对这是实验室批准使用的 U 盘。",
                "确认复制",
                back_label="取消",
            ):
                return
            path, reused = write_handoff(
                handoff, destination, expected_identity=identity
            )
        except OSError as exc:
            note.setText("未完成导出，可以在检查目录和 U 盘后重试。")
            QtWidgets.QMessageBox.warning(dialog, "未完成导出", str(exc))
            return
        action = "已有相同包，并通过回读核验" if reused else "已复制并通过回读核验"
        QtWidgets.QMessageBox.information(
            dialog,
            "U 盘导出完成",
            f"{action}：{len(handoff.sessions)} 场。\n{path}\n请通过系统安全弹出 U 盘。",
        )
        dialog.accept()

    begin.clicked.connect(export)
    dialog.exec()
