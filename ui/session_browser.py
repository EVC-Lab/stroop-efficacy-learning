"""按参与者编码、模式、日期和保存状态查找本地场次。"""

from PyQt6 import QtCore, QtWidgets

from stroop_efficacy.archive import (
    COLLECTION_MODE,
    MODES,
    REHEARSAL_MODE,
    SNAPSHOT_STATUS,
    STATUS,
    list_sessions,
)
from stroop_efficacy.formal_progress import STAGE_LABELS
from stroop_efficacy.registration import RegistrationError, require_registered_code

from .common import open_folder, plain_label


def browse_sessions(
    root,
    initial_code,
    parent,
    *,
    initial_mode="",
    batch=None,
    rehearsal_root=None,
    quick_root=None,
):
    mode_roots = dict.fromkeys(MODES, root) if root is not None else {}
    if rehearsal_root is not None:
        mode_roots[REHEARSAL_MODE] = rehearsal_root
        if batch is None:
            mode_roots.pop(COLLECTION_MODE, None)
        else:
            mode_roots[COLLECTION_MODE] = batch.root
    if quick_root is not None:
        mode_roots["quick"] = quick_root
    dialog = QtWidgets.QDialog(parent)
    dialog.setWindowTitle("查找场次")
    dialog.resize(860, 420)
    layout = QtWidgets.QVBoxLayout(dialog)
    search = QtWidgets.QHBoxLayout()
    label = QtWidgets.QLabel("编号")
    field = QtWidgets.QLineEdit(initial_code)
    field.setObjectName("archive_code")
    label.setBuddy(field)
    search_button = QtWidgets.QPushButton("查找")
    search_button.setDefault(True)
    search.addWidget(label)
    search.addWidget(field, 1)
    search.addWidget(search_button)
    layout.addLayout(search)
    filters = QtWidgets.QHBoxLayout()
    mode = QtWidgets.QComboBox()
    mode.setObjectName("archive_mode_filter")
    mode.addItem("全部模式", "")
    for key, name in MODES.items():
        if key in mode_roots:
            mode.addItem(name, key)
    mode.setCurrentIndex(mode.findData(initial_mode))
    saved = QtWidgets.QComboBox()
    saved.setObjectName("archive_snapshot_filter")
    saved.addItem("全部保存状态", "")
    for key, name in SNAPSHOT_STATUS.items():
        saved.addItem(name, key)
    use_date = QtWidgets.QCheckBox("按开始日期")
    use_date.setObjectName("archive_use_date")
    day = QtWidgets.QDateEdit(QtCore.QDate.currentDate())
    day.setObjectName("archive_date")
    day.setDisplayFormat("yyyy-MM-dd")
    day.setCalendarPopup(True)
    day.setEnabled(False)
    use_date.toggled.connect(day.setEnabled)
    filters.addWidget(mode)
    filters.addWidget(saved)
    filters.addWidget(use_date)
    filters.addWidget(day)
    filters.addStretch()
    layout.addLayout(filters)
    table = QtWidgets.QTableWidget(0, 6)
    table.setObjectName("archive_sessions")
    table.setHorizontalHeaderLabels(
        ["编号", "模式", "任务状态", "保存状态", "完整区段", "开始时间"]
    )
    table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
    table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
    table.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.SingleSelection)
    table.horizontalHeader().setStretchLastSection(True)
    layout.addWidget(table)
    location = plain_label("")
    layout.addWidget(location)
    buttons = QtWidgets.QHBoxLayout()
    folder = QtWidgets.QPushButton("打开场次目录")
    close = QtWidgets.QPushButton("返回登记")
    buttons.addStretch()
    buttons.addWidget(folder)
    buttons.addWidget(close)
    layout.addLayout(buttons)
    entries = []

    def select():
        row = table.currentRow()
        has_entry = 0 <= row < len(entries)
        folder.setEnabled(has_entry)
        if not has_entry:
            location.setText("没有匹配场次")
            return
        entry = entries[row]
        if entry.snapshot == "owner_unverified":
            location.setText(
                f"会话编号  {entry.session_id}\n"
                "请核对登记表与场次数据是否来自同一份备份。\n"
                f"保存位置  {entry.path}"
            )
            return
        plan = ""
        if entry.planned_session is not None:
            plan = f"计划采集场次  {entry.planned_session}"
            if entry.stage:
                plan += f" · {STAGE_LABELS.get(entry.stage, entry.stage)}"
            plan += "\n"
        location.setText(
            f"会话编号  {entry.session_id}\n"
            f"{plan}"
            f"任务版本  {entry.version or '未记录'}\n"
            f"结束时间  {entry.finished_at or '未记录'}\n"
            f"保存位置  {entry.path}"
        )

    def registered_owner(code):
        try:
            return require_registered_code(batch or root, code)
        except RegistrationError:
            return None

    def refresh():
        nonlocal entries
        mode_filter = mode.currentData()
        selected_roots = (
            {mode_filter: mode_roots[mode_filter]} if mode_filter else mode_roots
        )
        try:
            matches = list_sessions(
                root,
                field.text().strip(),
                registered_owner_for=registered_owner,
                mode_roots=selected_roots,
            )
        except OSError as exc:
            entries = []
            with QtCore.QSignalBlocker(table):
                table.setRowCount(0)
            select()
            location.setText("查询失败，请核对保存目录后重试。")
            QtWidgets.QMessageBox.warning(dialog, "无法读取场次目录", str(exc))
            return
        snapshot_filter = saved.currentData()
        date_filter = day.date().toString("yyyy-MM-dd") if use_date.isChecked() else ""
        entries = [
            entry
            for entry in matches
            if (not snapshot_filter or entry.snapshot == snapshot_filter)
            and (not date_filter or entry.started_at[:10] == date_filter)
        ]
        with QtCore.QSignalBlocker(table):
            table.setRowCount(len(entries))
            for row, entry in enumerate(entries):
                values = (
                    entry.code,
                    MODES[entry.mode],
                    "待核对"
                    if entry.status == "recovery"
                    or entry.snapshot == "owner_unverified"
                    else STATUS[entry.status],
                    SNAPSHOT_STATUS[entry.snapshot],
                    str(entry.completed),
                    entry.started_at or "—",
                )
                for column, value in enumerate(values):
                    table.setItem(row, column, QtWidgets.QTableWidgetItem(value))
            if entries:
                table.selectRow(0)
            else:
                table.setCurrentCell(-1, -1)
        table.resizeColumnsToContents()
        select()

    def open_selected():
        row = table.currentRow()
        if 0 <= row < len(entries):
            open_folder(entries[row].path, dialog)

    table.itemSelectionChanged.connect(select)
    folder.clicked.connect(open_selected)
    close.clicked.connect(dialog.accept)
    search_button.clicked.connect(refresh)
    refresh()
    dialog.exec()
