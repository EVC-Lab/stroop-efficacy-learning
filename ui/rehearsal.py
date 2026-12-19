"""实验员的内部演练入口。"""

from PyQt6 import QtCore, QtWidgets

from stroop_efficacy.archive import REHEARSAL_MODE
from stroop_efficacy.formal_progress import formal_progress
from stroop_efficacy.rehearsal import (
    create_rehearsal,
    list_rehearsals,
    rehearsal_direction,
    require_rehearsal_owner,
)

from .common import AdaptiveRow, compact_combo, open_folder, plain_label


class RehearsalControls(QtWidgets.QWidget):
    status_changed = QtCore.pyqtSignal()

    def __init__(self, root, run_stage):
        super().__init__()
        self.root = root
        self.run_stage = run_stage
        self.setObjectName("rehearsal_controls")
        controls = QtWidgets.QVBoxLayout(self)
        controls.setContentsMargins(16, 0, 0, 0)

        records = AdaptiveRow()
        self.records = QtWidgets.QComboBox()
        self.records.setObjectName("rehearsal_record")
        self.records.setAccessibleName("演练记录")
        compact_combo(self.records)
        records.addWidget(self.records, 1)
        create = QtWidgets.QPushButton("新建演练")
        create.setAutoDefault(False)
        records.addWidget(create)
        folder = QtWidgets.QPushButton("打开演练目录")
        folder.setAutoDefault(False)
        folder.clicked.connect(self.open_archive)
        records.addWidget(folder)
        controls.addLayout(records)

        self.status = plain_label("")
        self.status.setObjectName("rehearsal_progress")
        controls.addWidget(self.status)

        actions = AdaptiveRow()
        self.practice = QtWidgets.QPushButton("练习检测")
        self.start = QtWidgets.QPushButton("任务检测")
        for button in (self.practice, self.start):
            button.setAutoDefault(False)
            actions.addWidget(button)
        actions.addStretch(1)
        controls.addLayout(actions)
        self.adaptive_rows = records, actions
        create.clicked.connect(self.new_record)
        self.records.currentIndexChanged.connect(self.update_progress)
        self.practice.clicked.connect(lambda: self.launch(choose_stage=True))
        self.start.clicked.connect(lambda: self.launch(choose_stage=False))

    def fit_width(self, width):
        margins = self.layout().contentsMargins()
        for row in self.adaptive_rows:
            row.fit_width(width - margins.left() - margins.right())

    def reload(self, *, select=None):
        selected = select or self.records.currentData()
        try:
            codes = list_rehearsals(self.root)
        except OSError:
            self.show_unavailable("无法读取演练记录。请检查保存目录。")
            return
        with QtCore.QSignalBlocker(self.records):
            self.records.clear()
            if codes:
                for code in codes:
                    self.records.addItem(code, code)
                if selected in codes:
                    self.records.setCurrentIndex(self.records.findData(selected))
            else:
                self.records.addItem("尚无演练记录")
        self.records.setToolTip(self.records.currentText())
        self.update_progress()

    def open_archive(self):
        directory = self.root / REHEARSAL_MODE
        try:
            directory.mkdir(parents=True, exist_ok=True)
        except OSError:
            self.set_status("无法打开演练目录。请检查保存位置。")
            return
        open_folder(directory, self)

    def new_record(self):
        options = {"A · 首段随机计分": "A", "B · 首段按表现计分": "B"}
        choice, accepted = QtWidgets.QInputDialog.getItem(
            self,
            "新建演练",
            "请选择效能序列",
            list(options),
            editable=False,
        )
        if not accepted:
            return
        try:
            code = create_rehearsal(self.root, options[choice])
        except OSError:
            self.set_status("无法新建演练。请检查保存目录后重试。")
            return
        self.reload(select=code)

    def set_status(self, text):
        self.status.setText(text)
        self.layout().invalidate()
        self.updateGeometry()
        self.status_changed.emit()

    def show_unavailable(self, message):
        self.practice.setEnabled(False)
        self.start.setEnabled(False)
        self.set_status(message)

    def update_progress(self):
        code = self.records.currentData()
        if code is None:
            self.show_unavailable("点击「新建演练」开始检查流程和保存记录。")
            return None
        try:
            require_rehearsal_owner(self.root, code)
            progress = formal_progress(self.root, code, 1, mode=REHEARSAL_MODE)
        except (OSError, ValueError):
            self.show_unavailable("无法核对演练记录。请检查保存目录。")
            return None
        sequence = code[-1]
        self.set_status(
            f"效能序列 {sequence}\n"
            + progress.summary(
                sequence=sequence,
                practice_label=self.practice.text(),
                start_label=self.start.text(),
            )
        )
        self.practice.setEnabled(not progress.blocked_reason("prac1"))
        self.start.setEnabled(not progress.blocked_reason("main", sequence=sequence))
        return progress

    def launch(self, *, choose_stage):
        progress = self.update_progress()
        if progress is None:
            return
        code = self.records.currentData()
        info = {"被试编号": code, "漂移方向": rehearsal_direction(code)}
        self.run_stage(info, progress, choose_stage)
        self.update_progress()
