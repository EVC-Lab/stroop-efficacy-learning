"""Operator-only setup for collection projects and batches."""

import os
from pathlib import Path

from PyQt6 import QtCore, QtWidgets

from stroop_efficacy.collection import PURPOSES, Batch, CollectionError, Project
from stroop_efficacy.registration import export_batch_links
from stroop_efficacy.runtime import DATA_DIR_ENV, default_archive_root

from .common import plain_label


class CollectionSettings:
    def __init__(self, protocol, *, settings=None):
        self.protocol = protocol
        self.settings = (
            settings
            if settings is not None
            else QtCore.QSettings("EVC-Lab", "StroopEfficacyLearning")
        )
        self.override = bool(os.environ.get(DATA_DIR_ENV, "").strip())
        self.suggested_root = default_archive_root()

    def restore(self):
        path = (
            self.suggested_root
            if self.override
            else self.settings.value("project_path")
        )
        if not path:
            return None, None, ""
        try:
            project = Project.open(path)
            if not self.override and project.id != self.settings.value("project_id"):
                raise CollectionError("上次的位置指向另一项目。请重新选择采集项目。")
            project.verify()
        except CollectionError as exc:
            return None, None, str(exc)
        batch_id = self.settings.value("batch_id")
        if not batch_id or project.id != self.settings.value("project_id"):
            return project, None, ""
        try:
            batch = Batch.open(project, batch_id)
            batch.verify()
        except CollectionError as exc:
            return project, None, str(exc)
        return project, batch, ""

    def remember(self, project, batch):
        self.settings.setValue("project_path", str(project.root))
        self.settings.setValue("project_id", project.id)
        self.settings.setValue("batch_id", batch.id if batch else "")
        self.settings.sync()
        if self.settings.status() != QtCore.QSettings.Status.NoError:
            raise CollectionError("无法记住本次选择。请检查系统的应用设置权限。")


def _request_batch(parent, project, protocol):
    dialog = QtWidgets.QDialog(parent)
    dialog.setWindowTitle("新建批次")
    form = QtWidgets.QFormLayout(dialog)
    label = QtWidgets.QLineEdit()
    label.setMaxLength(48)
    label.setObjectName("batch_name")
    purpose = QtWidgets.QComboBox()
    purpose.setObjectName("batch_purpose")
    for key, name in PURPOSES.items():
        purpose.addItem(name, key)
    allow = QtWidgets.QCheckBox("研究方案允许预实验参与者再次参加")
    allow.setVisible(False)
    purpose.currentIndexChanged.connect(
        lambda: allow.setVisible(purpose.currentData() == "formal")
    )
    form.addRow("批次名称", label)
    form.addRow("用途", purpose)
    form.addRow(allow)
    form.addRow("当前任务版本", plain_label(protocol.version))
    controls = QtWidgets.QDialogButtonBox(
        QtWidgets.QDialogButtonBox.StandardButton.Ok
        | QtWidgets.QDialogButtonBox.StandardButton.Cancel
    )
    controls.button(QtWidgets.QDialogButtonBox.StandardButton.Cancel).setText("取消")
    form.addRow(controls)
    controls.button(QtWidgets.QDialogButtonBox.StandardButton.Ok).setText("创建")
    controls.rejected.connect(dialog.reject)
    batch = None

    def create():
        nonlocal batch
        try:
            batch = Batch.create(
                project,
                label.text(),
                purpose.currentData(),
                protocol,
                allow_after_pilot=purpose.currentData() == "formal"
                and allow.isChecked(),
            )
        except CollectionError as exc:
            QtWidgets.QMessageBox.warning(dialog, "无法新建批次", str(exc))
            return
        dialog.accept()

    controls.accepted.connect(create)
    dialog.exec()
    return batch


def request_collection(parent, settings, project, batch):
    dialog = QtWidgets.QDialog(parent)
    dialog.setWindowTitle("采集设置")
    dialog.setMinimumWidth(480)
    form = QtWidgets.QFormLayout(dialog)
    path = plain_label("")
    project_buttons = QtWidgets.QHBoxLayout()
    open_project = QtWidgets.QPushButton("打开项目")
    new_project = QtWidgets.QPushButton("新建项目")
    for button in (open_project, new_project):
        button.setAutoDefault(False)
        project_buttons.addWidget(button)
    form.addRow("项目文件夹", path)
    form.addRow(project_buttons)
    batches = QtWidgets.QComboBox()
    batches.setObjectName("collection_batch_choice")
    new_batch = QtWidgets.QPushButton("新建批次")
    new_batch.setAutoDefault(False)
    batch_row = QtWidgets.QHBoxLayout()
    batch_row.addWidget(batches, 1)
    batch_row.addWidget(new_batch)
    form.addRow("采集批次", batch_row)
    links = QtWidgets.QPushButton("导出跨批编号对照")
    links.setAutoDefault(False)
    form.addRow(links)
    form.addRow(plain_label("只做内部演练时，可以暂不选择采集批次。"))
    controls = QtWidgets.QDialogButtonBox(
        QtWidgets.QDialogButtonBox.StandardButton.Ok
        | QtWidgets.QDialogButtonBox.StandardButton.Cancel
    )
    controls.button(QtWidgets.QDialogButtonBox.StandardButton.Cancel).setText("取消")
    form.addRow(controls)
    apply = controls.button(QtWidgets.QDialogButtonBox.StandardButton.Ok)
    apply.setText("应用")
    selection = None

    def refresh(selected=None):
        path.setText(
            (str(project.root) if project else "尚未选择")
            + (f" · 来自 {DATA_DIR_ENV}" if settings.override else "")
        )
        batches.clear()
        batches.addItem("未选择批次", None)
        apply.setEnabled(project is not None)
        new_batch.setEnabled(project is not None)
        if project is None:
            return
        try:
            for item in project.batches():
                batches.addItem(item.description, item.id)
        except CollectionError as exc:
            QtWidgets.QMessageBox.warning(dialog, "无法读取批次", str(exc))
            return
        if selected is not None:
            batches.setCurrentIndex(max(0, batches.findData(selected.id)))

    def choose(*, create=False):
        nonlocal project
        if settings.override:
            chosen = settings.suggested_root
        else:
            initial = project.root if project else settings.suggested_root
            while not initial.is_dir() and initial != initial.parent:
                initial = initial.parent
            folder = QtWidgets.QFileDialog.getExistingDirectory(
                dialog, "选择空项目文件夹" if create else "打开采集项目", str(initial)
            )
            if not folder:
                return
            chosen = Path(folder)
        try:
            candidate = Project.create(chosen) if create else Project.open(chosen)
            candidate.verify()
        except CollectionError as exc:
            QtWidgets.QMessageBox.warning(dialog, "无法使用项目", str(exc))
            return
        project = candidate
        refresh()

    def create_batch():
        created = _request_batch(dialog, project, settings.protocol)
        if created is not None:
            refresh(created)

    def export_links():
        try:
            current = Batch.open(project, batches.currentData())
            others = {
                item.description: item
                for item in project.batches()
                if item.id != current.id
            }
            choice, accepted = QtWidgets.QInputDialog.getItem(
                dialog,
                "导出跨批编号对照",
                "请选择对照批次（仅供授权人员配对分析）",
                list(others),
                editable=False,
            )
            if not accepted:
                return
            filename, _ = QtWidgets.QFileDialog.getSaveFileName(
                dialog,
                "保存跨批编号对照",
                str(project.root / "批次编号对照.csv"),
                "CSV (*.csv)",
                options=QtWidgets.QFileDialog.Option.DontConfirmOverwrite,
            )
            if not filename:
                return
            count = export_batch_links(current, others[choice], filename)
        except FileExistsError:
            QtWidgets.QMessageBox.warning(
                dialog, "无法保存对照", "文件已存在。请使用新的文件名。"
            )
            return
        except OSError as exc:
            QtWidgets.QMessageBox.warning(dialog, "无法导出对照", str(exc))
            return
        QtWidgets.QMessageBox.information(
            dialog, "已保存编号对照", f"已导出 {count} 条跨批编号对照。"
        )

    def accept():
        nonlocal selection
        batch_id = batches.currentData()
        try:
            current = Batch.open(project, batch_id) if batch_id else None
            if current is None:
                project.verify()
            else:
                current.verify()
            settings.remember(project, current)
        except CollectionError as exc:
            QtWidgets.QMessageBox.warning(dialog, "无法使用采集设置", str(exc))
            return
        selection = project, current
        dialog.accept()

    open_project.clicked.connect(lambda: choose())
    new_project.clicked.connect(lambda: choose(create=True))
    new_batch.clicked.connect(create_batch)
    batches.currentIndexChanged.connect(
        lambda: links.setEnabled(
            batches.currentData() is not None and batches.count() > 2
        )
    )
    links.setEnabled(False)
    links.clicked.connect(export_links)
    controls.accepted.connect(accept)
    controls.rejected.connect(dialog.reject)
    refresh(batch)
    dialog.exec()
    return selection
