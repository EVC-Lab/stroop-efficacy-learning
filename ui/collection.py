"""Operator-only setup for collection projects and batches."""

import os
from pathlib import Path

from PyQt6 import QtCore, QtWidgets

from stroop_efficacy.collection import Batch, CollectionError, Project
from stroop_efficacy.registration import export_batch_links
from stroop_efficacy.runtime import DATA_DIR_ENV, default_archive_root

from .common import ElidedValue, plain_label


_PENDING_FIRST_BATCH = "new-project-first-batch"


class CollectionSettings:
    def __init__(self, *, settings=None):
        self.settings = (
            settings
            if settings is not None
            else QtCore.QSettings("EVC-Lab", "StroopEfficacyLearning")
        )
        override = os.environ.get(DATA_DIR_ENV, "").strip()
        self.override = bool(override)
        self.suggested_root = (
            Path(override).expanduser().resolve()
            if override
            else default_archive_root()
        )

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


def request_collection(parent, settings, project, batch):
    dialog = QtWidgets.QDialog(parent)
    dialog.setWindowTitle("采集设置")
    dialog.setMinimumWidth(480)
    form = QtWidgets.QFormLayout(dialog)
    form.setFieldGrowthPolicy(
        QtWidgets.QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow
    )
    path = ElidedValue("尚未选择")
    path.setObjectName("collection_project_path")
    pending_note = plain_label("将在此建立采集项目。")
    pick = QtWidgets.QPushButton("选择项目文件夹…")
    pick.setAutoDefault(False)
    form.addRow("项目文件夹", path)
    source = plain_label(f"项目文件夹由环境变量 {DATA_DIR_ENV} 指定。")
    source.setObjectName("collection_project_source")
    form.addRow(source)
    source.setVisible(settings.override)
    form.addRow(pending_note)
    form.addRow(pick)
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

    controls = QtWidgets.QDialogButtonBox(
        QtWidgets.QDialogButtonBox.StandardButton.Ok
        | QtWidgets.QDialogButtonBox.StandardButton.Cancel
    )
    controls.button(QtWidgets.QDialogButtonBox.StandardButton.Cancel).setText("取消")
    form.addRow(controls)
    apply = controls.button(QtWidgets.QDialogButtonBox.StandardButton.Ok)
    apply.setText("应用")
    selection = None
    pending_path = None

    def refresh(selected=None):
        root = pending_path or (project.root if project else None)
        path.set_value(str(root) if root else "尚未选择")
        pending_note.setVisible(pending_path is not None)
        batches.clear()
        batches.addItem("未选择批次", None)
        apply.setEnabled(project is not None or pending_path is not None)
        new_batch.setEnabled(project is not None or pending_path is not None)
        if project is None:
            return
        try:
            for item in project.batches():
                batches.addItem(item.description, item.id)
        except CollectionError as exc:
            apply.setEnabled(False)
            new_batch.setEnabled(False)
            QtWidgets.QMessageBox.warning(dialog, "无法读取批次", str(exc))
            return
        if selected is not None:
            batches.setCurrentIndex(max(0, batches.findData(selected.id)))

    def choose():
        nonlocal project, pending_path
        if settings.override:
            chosen = settings.suggested_root
        else:
            initial = pending_path or (
                project.root if project else settings.suggested_root
            )
            try:
                while not initial.is_dir() and initial != initial.parent:
                    initial = initial.parent
            except OSError:
                initial = Path.home()
            folder = QtWidgets.QFileDialog.getExistingDirectory(
                dialog, "选择项目文件夹", str(initial)
            )
            if not folder:
                return
            chosen = Path(folder)
        try:
            root, candidate = Project.inspect(chosen)
        except CollectionError as exc:
            QtWidgets.QMessageBox.warning(dialog, "无法使用项目", str(exc))
            return
        project = candidate
        pending_path = root if candidate is None else None
        refresh(batch if batch is not None and batch.project == candidate else None)

    def create_batch():
        if pending_path is not None:
            index = batches.findData(_PENDING_FIRST_BATCH)
            if index < 0:
                batches.addItem("第 1 批（将创建）", _PENDING_FIRST_BATCH)
                index = batches.count() - 1
            batches.setCurrentIndex(index)
            return
        try:
            created = Batch.create(project)
        except CollectionError as exc:
            QtWidgets.QMessageBox.warning(dialog, "无法新建批次", str(exc))
            return
        refresh(created)

    def export_links():
        try:
            current = Batch.open(project, batches.currentData())
            others = {
                item.description: item
                for item in project.batches()
                if item.id != current.id
            }
            if not others:
                raise CollectionError("项目中需要有两个批次才能导出编号对照。")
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
                str(project.root / "batch_code_mapping.csv"),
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
        nonlocal selection, project, pending_path
        batch_id = batches.currentData()
        try:
            if pending_path is not None:
                project = Project.create(pending_path)
                pending_path = None
                refresh()
            if batch_id == _PENDING_FIRST_BATCH:
                current = Batch.create(project)
                refresh(current)
            else:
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

    pick.clicked.connect(choose)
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
