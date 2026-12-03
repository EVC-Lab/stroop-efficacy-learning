"""Synthetic acceptance checks for project selection and batch enrollment."""

import csv
import json
import os
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from PyQt6 import QtCore, QtWidgets

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import run
from stroop_efficacy import registration as registry
from stroop_efficacy import runtime
from stroop_efficacy.collection import BATCH_FILE, Batch, CollectionError, Project
from stroop_efficacy.file_lock import lock_file
from stroop_efficacy.runtime import DATA_DIR_ENV
from ui import operator, rehearsal
from ui.collection import CollectionSettings, request_collection


def check_rejected(action, error, text):
    try:
        action()
    except error as exc:
        assert text in str(exc)
    else:
        raise AssertionError("Invalid collection operation was accepted.")


def button(dialog, label):
    return next(
        item
        for item in dialog.findChildren(QtWidgets.QPushButton)
        if item.text() == label
    )


def verify_picker(root, settings):
    root.mkdir()
    marker = root / "project.json"

    def stage_project_and_batch(dialog):
        button(dialog, "选择项目文件夹…").click()
        create = button(dialog, "新建批次")
        assert create.isEnabled()
        create.click()
        create.click()
        choice = dialog.findChild(QtWidgets.QComboBox, "collection_batch_choice")
        assert choice.currentText() == "第 1 批（将创建）" and choice.count() == 2
        assert not marker.exists()

    def cancel(dialog):
        stage_project_and_batch(dialog)
        button(dialog, "取消").click()

    def apply(dialog):
        stage_project_and_batch(dialog)
        button(dialog, "应用").click()

    def reopen(dialog):
        button(dialog, "选择项目文件夹…").click()
        choice = dialog.findChild(QtWidgets.QComboBox, "collection_batch_choice")
        choice.setCurrentIndex(1)
        button(dialog, "应用").click()

    assert settings.restore() == (None, None, "")
    with patch.object(
        QtWidgets.QFileDialog, "getExistingDirectory", return_value=str(root)
    ):
        with patch.object(QtWidgets.QDialog, "exec", cancel):
            assert request_collection(None, settings, None, None) is None
        assert not marker.exists() and settings.restore() == (None, None, "")
        with patch.object(QtWidgets.QDialog, "exec", apply):
            project, first = request_collection(None, settings, None, None)
        assert first.label == "第 1 批"
        assert project.batches() == (first,)
        with patch.object(QtWidgets.QDialog, "exec", reopen):
            opened, existing = request_collection(None, settings, None, None)
    assert project == opened and opened.root == root.resolve() and first == existing
    assert settings.restore() == (project, first, "")
    return project, first


def verify_second_batch(project, first, settings):
    def drive(dialog):
        button(dialog, "新建批次").click()
        button(dialog, "应用").click()

    with patch.object(QtWidgets.QDialog, "exec", drive):
        _, second = request_collection(None, settings, project, first)
    assert second.label == "第 2 批" and second.id != first.id
    assert project.batches() == (first, second)
    assert set(json.loads((second.root / BATCH_FILE).read_text(encoding="utf-8"))) == {
        "project_id",
        "id",
        "number",
        "created_at",
    }
    with lock_file(project.root / ".batch-creation.lock"):
        check_rejected(
            lambda: Batch.create(project),
            CollectionError,
            "另一个窗口正在新建批次",
        )
    return second


def verify_registration(project, first, allowed):
    identity = registry.Identity("合成参与者", "其他", "2000-01-01")
    first_code = registry.register_participant(first, identity, reviewed=())
    pilot_owner = registry.require_registered_code(
        first, first_code, prepare_archive=True
    )
    pilot_matches = registry.find_registrations(first, identity)
    assert (
        registry.register_participant(
            first, identity, reviewed=pilot_matches, selected=pilot_matches[0]
        )
        == first_code
    )

    other = registry.Identity("另一位合成参与者", "女", "2000-02-02")
    other_code = registry.register_participant(allowed, other, reviewed=())
    assert other_code == first_code == "S001"
    matches = registry.find_registrations(allowed, identity)
    assert matches[0].code is None
    assert matches[0].other_batches == ((first.label, first_code),)
    second_code = registry.register_participant(
        allowed, identity, reviewed=matches, selected=matches[0]
    )
    assert second_code == "S002"
    assert registry.require_registered_code(allowed, second_code) != pilot_owner
    original = registry.get_registration_by_code(allowed, second_code)
    assert original.person_id == pilot_matches[0].person_id
    corrected = registry.Identity("更正后的合成参与者", "其他", "2000-01-01")
    registry.correct_registration(allowed, original, corrected, reviewed=())
    assert registry.get_registration_by_code(first, first_code).identity == corrected
    assert not (allowed.root / "formal").exists()
    assert (
        project.root / registry.REGISTRY_DIRECTORY / registry.REGISTRY_FILENAME
    ).is_file()
    destination = project.root / "paired.csv"
    assert registry.export_batch_links(first, allowed, destination) == 1
    with destination.open(encoding="utf-8-sig", newline="") as stream:
        columns, pair = csv.reader(stream)
    assert columns == ["批次ID1", "参与者编号1", "批次ID2", "参与者编号2"]
    assert pair == [first.id, first_code, allowed.id, second_code]
    check_rejected(
        lambda: registry.export_batch_links(first, allowed, destination),
        FileExistsError,
        "paired.csv",
    )
    return first_code


def verify_link_dialog(project, first, second, settings):
    output = project.root / "dialog-links.csv"

    def drive(dialog):
        export = button(dialog, "导出跨批编号对照")
        assert export.isEnabled()
        export.click()

    with (
        patch.object(QtWidgets.QDialog, "exec", drive),
        patch.object(
            QtWidgets.QInputDialog, "getItem", return_value=(second.description, True)
        ),
        patch.object(
            QtWidgets.QFileDialog, "getSaveFileName", return_value=(str(output), "CSV")
        ),
        patch.object(QtWidgets.QMessageBox, "information") as message,
    ):
        assert request_collection(None, settings, project, first) is None
    assert output.is_file()
    assert "1 条" in message.call_args.args[2]


def verify_launch(batch, code):
    info = {"被试编号": code, "漂移方向": "自动"}
    with patch.object(
        run, "_start_registered", return_value=run.SessionResult("completed")
    ) as start:
        result = run.start_session(
            info, "formal", batch.project.root, plan=1, stage="prac1", batch=batch
        )
        assert result.status == "completed"
    assert start.call_args.args[2] == batch.root
    session = start.call_args.kwargs["formal_run"]
    assert session.batch_id == batch.id


def verify_operator(settings, project, first, second, code):
    settings.remember(project, first)

    def drive(dialog):
        button(dialog, "登记参与者").click()
        field = dialog.findChild(QtWidgets.QLineEdit, "participant_code")
        assert field.text() == code
        button(dialog, "采集设置").click()
        assert field.text() == ""
        active = dialog.findChild(QtWidgets.QLabel, "active_batch")
        path = dialog.findChild(QtWidgets.QLabel, "archive_path")
        assert second.description in active.text()
        assert str(second.root) == path.text()
        assert not button(dialog, "练习").isEnabled()

    with (
        patch.object(operator.OperatorDialog, "exec", drive),
        patch.object(
            operator, "request_registration", return_value=(code, False)
        ) as registration,
        patch.object(operator, "request_collection", return_value=(project, second)),
    ):
        operator.run_operator_panel(
            None,
            start_session=run.start_session,
            check_devices=run.check_devices,
            version="验证",
            collection=settings,
        )
    assert registration.call_args.args[1] == first


def verify_project_access(root, project, first, settings):
    other = root / "non-project"
    other.mkdir()
    (other / "example.txt").write_text("example", encoding="utf-8")
    check_rejected(lambda: Project.inspect(other), CollectionError, "已有其他文件")
    (other / "project.json").write_text("{", encoding="utf-8")
    check_rejected(lambda: Project.inspect(other), CollectionError, "找不到有效")

    installation = root / "Program"
    target = installation / "project"
    bundled_project = Project.create(target)
    with (
        patch.object(runtime, "is_frozen", return_value=True),
        patch.object(runtime, "executable_root", return_value=installation.resolve()),
    ):
        check_rejected(
            lambda: Project.create(installation / "empty"),
            CollectionError,
            "程序目录内",
        )
        check_rejected(
            lambda: Project.inspect(bundled_project.root), CollectionError, "程序目录内"
        )
        check_rejected(bundled_project.verify, CollectionError, "程序目录内")
    assert not (installation / "empty").exists()

    iterdir = Path.iterdir

    def reject_batch_listing(path):
        if path == project.batches_dir:
            raise PermissionError("synthetic denied")
        return iterdir(path)

    def check_settings(dialog):
        assert not button(dialog, "应用").isEnabled()
        assert not button(dialog, "新建批次").isEnabled()

    with (
        patch.object(Path, "iterdir", reject_batch_listing),
        patch.object(QtWidgets.QDialog, "exec", check_settings),
        patch.object(QtWidgets.QMessageBox, "warning") as warning,
    ):
        check_rejected(project.batches, CollectionError, "读取权限")
        assert request_collection(None, settings, project, first) is None
    assert "读取权限" in warning.call_args.args[2]


def verify_rehearsal_without_project(settings, root):
    assert settings.restore() == (None, None, "")

    def drive(dialog):
        dialog.findChild(QtWidgets.QToolButton, "rehearsal_toggle").click()
        button(dialog, "新建演练").click()
        records = dialog.findChild(QtWidgets.QComboBox, "rehearsal_record")
        assert records.currentData().startswith("R-")
        button(dialog, "打开演练目录").click()
        button(dialog, "练习检测").click()
        button(dialog, "查找场次").click()
        assert not button(dialog, "登记参与者").isEnabled()

    with (
        patch.object(operator.OperatorDialog, "exec", drive),
        patch.object(operator, "app_data_root", return_value=root),
        patch.object(operator, "choose_practice", return_value="prac1"),
        patch.object(operator, "browse_sessions") as history,
        patch.object(rehearsal, "open_folder") as folder,
        patch.object(
            run, "start_session", return_value=run.SessionResult("interrupted")
        ) as start,
    ):
        operator.run_operator_panel(
            None,
            start_session=run.start_session,
            check_devices=run.check_devices,
            version="验证",
            collection=settings,
        )
    assert start.call_args.args[1] == "rehearsal"
    assert start.call_args.kwargs["archive_root"] == root
    assert folder.call_args.args[0] == root / "rehearsal"
    assert history.call_args.args[0] is None
    assert history.call_args.kwargs["rehearsal_root"] == root


if __name__ == "__main__":
    operator.ensureQtApp()
    with TemporaryDirectory() as directory, patch.dict(os.environ, {DATA_DIR_ENV: ""}):
        root = Path(directory)
        store = QtCore.QSettings(
            str(root / "local.ini"), QtCore.QSettings.Format.IniFormat
        )
        settings = CollectionSettings(settings=store)
        verify_rehearsal_without_project(settings, root / "machine")
        project, first = verify_picker(root / "project", settings)
        second = verify_second_batch(project, first, settings)
        verify_project_access(root, project, first, settings)
        code = verify_registration(project, first, second)
        verify_link_dialog(project, first, second, settings)
        verify_launch(first, code)
        verify_launch(second, code)
        verify_operator(settings, project, first, second, code)
        check_rejected(
            lambda: Project.create(project.root), CollectionError, "空文件夹"
        )
        project.root.rename(root / "moved")
        assert "重新定位" in settings.restore()[2]
        assert Project.open(root / "moved").id == project.id
    print("Collection projects, enrollment, launch and operator switching passed.")
