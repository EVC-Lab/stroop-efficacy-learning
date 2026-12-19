"""Synthetic acceptance checks for project selection and batch enrollment."""

import csv
import json
import os
import sqlite3
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from PyQt6 import QtCore, QtWidgets

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import run
from stroop_efficacy import registration as registry
from stroop_efficacy import runtime
from stroop_efficacy.collection import (
    BATCH_FILE,
    Batch,
    CollectionError,
    Project,
    project_change,
)
from stroop_efficacy.file_lock import lock_file
from stroop_efficacy.runtime import DATA_DIR_ENV
from ui import operator, rehearsal, session_browser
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


def verify_settings_recovery(root, project, first, settings):
    settings.remember(project, None)
    assert settings.restore() == (project, None, "")
    settings.settings.setValue("project_id", "0" * 32)
    assert "另一项目" in settings.restore()[2]
    settings.remember(project, first)
    settings.settings.setValue("batch_id", "0" * 32)
    restored, batch, notice = settings.restore()
    assert restored == project and batch is None and "批次缺失" in notice
    with patch.object(
        settings.settings, "status", return_value=QtCore.QSettings.Status.AccessError
    ):
        check_rejected(
            lambda: settings.remember(project, first), CollectionError, "无法记住"
        )

    other = Project.create(root / "override-project")
    with patch.dict(os.environ, {DATA_DIR_ENV: str(other.root)}):
        overridden = CollectionSettings(settings=settings.settings)

    def choose_override(dialog):
        button(dialog, "选择项目文件夹…").click()
        button(dialog, "应用").click()

    assert overridden.restore() == (other, None, "")
    with (
        patch.object(QtWidgets.QDialog, "exec", choose_override),
        patch.object(QtWidgets.QFileDialog, "getExistingDirectory") as picker,
    ):
        assert request_collection(None, overridden, None, None) == (other, None)
    picker.assert_not_called()
    settings.remember(project, first)


def verify_folder_choice_recovery(root, project, first, settings):
    occupied = root / "occupied-choice"
    occupied.mkdir()
    (occupied / "other-data.txt").touch()
    empty = root / "new-choice"
    empty.mkdir()

    def drive(dialog):
        pick = button(dialog, "选择项目文件夹…")
        choice = dialog.findChild(QtWidgets.QComboBox, "collection_batch_choice")
        with patch.object(Path, "is_dir", side_effect=PermissionError):
            pick.click()
        assert choice.currentData() == first.id
        pick.click()
        assert choice.currentData() == first.id
        pick.click()
        assert choice.currentData() is None
        button(dialog, "应用").click()

    with (
        patch.object(QtWidgets.QDialog, "exec", drive),
        patch.object(
            QtWidgets.QFileDialog,
            "getExistingDirectory",
            side_effect=["", str(occupied), str(empty)],
        ) as picker,
        patch.object(QtWidgets.QMessageBox, "warning") as warning,
    ):
        created, batch = request_collection(None, settings, project, first)
    assert picker.call_args_list[0].args[2] == str(Path.home())
    assert "已有其他文件" in warning.call_args.args[2]
    assert created.root == empty.resolve() and batch is None
    assert settings.restore() == (created, None, "")
    assert not created.batches()
    settings.remember(project, first)


def verify_retry_after_first_batch_failure(root, settings):
    location = root / "retry-project"
    location.mkdir()

    def drive(dialog):
        button(dialog, "选择项目文件夹…").click()
        create = button(dialog, "新建批次")
        apply = button(dialog, "应用")
        create.click()
        with patch.object(Batch, "create", side_effect=CollectionError("模拟暂不可写")):
            apply.click()
        project = Project.open(location)
        assert not project.batches()
        assert create.isEnabled() and apply.isEnabled()
        with lock_file(project.root / ".batch-creation.lock"):
            create.click()
        assert not project.batches()
        create.click()
        apply.click()

    with (
        patch.object(QtWidgets.QDialog, "exec", drive),
        patch.object(
            QtWidgets.QFileDialog, "getExistingDirectory", return_value=str(location)
        ),
        patch.object(QtWidgets.QMessageBox, "warning") as warning,
    ):
        created, batch = request_collection(None, settings, None, None)
    assert [call.args[1] for call in warning.call_args_list] == [
        "无法使用采集设置",
        "无法新建批次",
    ]
    assert created.batches() == (batch,) and batch.number == 1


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
    with patch("stroop_efficacy.collection.lock_file", side_effect=PermissionError):
        check_rejected(
            lambda: registry.register_participant(first, identity, reviewed=()),
            registry.RegistrationError,
            "无法锁定采集项目",
        )

    def fail_after_lock():
        with project_change(project):
            raise PermissionError("operation failed")

    check_rejected(fail_after_lock, PermissionError, "operation failed")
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
    assert columns == [
        "batch_id_1",
        "participant_code_1",
        "batch_id_2",
        "participant_code_2",
    ]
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
    original = output.read_bytes()

    with (
        patch.object(QtWidgets.QDialog, "exec", drive),
        patch.object(
            QtWidgets.QInputDialog,
            "getItem",
            side_effect=[("", False)] + [(second.description, True)] * 3,
        ),
        patch.object(
            QtWidgets.QFileDialog,
            "getSaveFileName",
            side_effect=[
                ("", ""),
                (str(output), "CSV"),
                (str(project.root / "missing-parent" / "links.csv"), "CSV"),
            ],
        ) as save,
        patch.object(QtWidgets.QMessageBox, "warning") as warning,
    ):
        for _ in range(4):
            assert request_collection(None, settings, project, first) is None
    assert save.call_count == 3
    assert output.read_bytes() == original
    assert [call.args[1] for call in warning.call_args_list] == [
        "无法保存对照",
        "无法导出对照",
    ]

    def drive_with_missing_peer(dialog):
        with patch.object(Project, "batches", return_value=(first,)):
            drive(dialog)

    with (
        patch.object(QtWidgets.QDialog, "exec", drive_with_missing_peer),
        patch.object(QtWidgets.QInputDialog, "getItem") as pick_peer,
        patch.object(QtWidgets.QMessageBox, "warning") as warning,
    ):
        request_collection(None, settings, project, first)
    pick_peer.assert_not_called()
    assert "两个批次" in warning.call_args.args[2]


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
    with patch.dict(os.environ, {DATA_DIR_ENV: str(project.root)}):
        overridden = CollectionSettings(settings=settings.settings)

    def verify_override_source(dialog):
        source = dialog.findChild(QtWidgets.QLabel, "collection_project_source")
        assert DATA_DIR_ENV in source.text() and not source.isHidden()

    with patch.object(QtWidgets.QDialog, "exec", verify_override_source):
        assert request_collection(None, overridden, project, first) is None

    project_verify = Project.verify
    temp_root = project.root.parent / "operator-temp"
    disconnect_on_practice = False
    project_available = True

    def verify(current, *, writable=True):
        if not project_available:
            raise CollectionError("保存位置已断开")
        project_verify(current, writable=writable)

    def choose_stage(*_args):
        nonlocal project_available
        project_available = not disconnect_on_practice
        return "prac1"

    def drive(dialog):
        nonlocal disconnect_on_practice, project_available
        direction = dialog.findChild(QtWidgets.QComboBox, "sequence_assignment")
        direction.setCurrentIndex(direction.findData("反向"))
        assert direction.toolTip() == direction.currentText()
        button(dialog, "登记参与者").click()
        assert direction.currentData() == "自动"
        assert direction.toolTip() == direction.currentText()
        field = dialog.findChild(QtWidgets.QLineEdit, "participant_code")
        path = dialog.findChild(QtWidgets.QLabel, "archive_path")
        caption = next(
            label
            for label in dialog.findChildren(QtWidgets.QLabel)
            if label.buddy() is path
        )
        assert (
            field.text() == code
            and "环境变量" in caption.text()
            and not caption.isHidden()
        )
        assert path.text() == str(first.root)

        settings_button = button(dialog, "采集设置")
        for _ in range(2):
            settings_button.click()
            assert field.text() == code

        button(dialog, "练习").click()
        assert start.call_args.args[1] == "formal"
        assert start.call_args.kwargs["batch"] == first
        assert start.call_args.kwargs["archive_root"] == project.root

        disconnect_on_practice = True
        button(dialog, "练习").click()
        assert start.call_count == 1
        assert any(
            "保存位置已断开" in label.text()
            for label in dialog.findChildren(QtWidgets.QLabel)
        )

        dialog.findChild(QtWidgets.QToolButton, "development_toggle").click()
        quick = button(dialog, "启动快跑")
        quick.click()
        assert start.call_count == 2 and not project_available
        assert start.call_args.args[1] == "quick"
        quick_archive = start.call_args.kwargs["archive_root"]
        assert quick_archive.parent == temp_root
        project_available = True

        direction.setCurrentIndex(direction.findData("反向"))
        assert direction.toolTip() == direction.currentText()
        settings_button.click()
        assert field.text() == ""
        assert direction.currentData() == "自动"
        assert direction.toolTip() == direction.currentText()
        active = dialog.findChild(QtWidgets.QLabel, "active_batch")
        assert second.description in active.text()
        assert str(second.root) in path.text()
        assert not button(dialog, "练习").isEnabled()
        path = dialog.findChild(QtWidgets.QLabel, "development_archive_path")
        assert path.text() == str(quick_archive / "quick")

    with (
        patch.object(operator.OperatorDialog, "exec", drive),
        patch.object(operator, "gettempdir", return_value=str(temp_root)),
        patch.object(
            operator, "request_registration", return_value=(code, False)
        ) as registration,
        patch.object(
            operator,
            "request_collection",
            side_effect=[None, (project, first), (project, second)],
        ),
        patch.object(operator, "choose_practice", side_effect=choose_stage),
        patch.object(operator, "confirm_action", return_value=True),
        patch.object(Project, "verify", verify),
        patch.object(
            run, "start_session", return_value=run.SessionResult("interrupted")
        ) as start,
    ):
        operator.run_operator_panel(
            None,
            start_session=run.start_session,
            check_devices=run.check_devices,
            version="验证",
            collection=overridden,
        )
    assert registration.call_args.args[1] == first


def verify_history_scope(project, first, rehearsal_root):
    quick_root = rehearsal_root.parent / "quick-temp"

    def inspect(dialog):
        options = dialog.findChild(QtWidgets.QComboBox, "archive_mode_filter")
        choices = {options.itemData(i) for i in range(options.count())}
        assert choices == expected | {""}

    for root, batch, expected in (
        (None, None, {"rehearsal", "quick"}),
        (project.root, None, {"rehearsal", "quick"}),
        (project.root, first, {"rehearsal", "quick", "formal"}),
    ):
        with (
            patch.object(QtWidgets.QDialog, "exec", inspect),
            patch.object(
                session_browser, "list_sessions", wraps=session_browser.list_sessions
            ) as sessions,
        ):
            session_browser.browse_sessions(
                root,
                "",
                None,
                batch=batch,
                rehearsal_root=rehearsal_root,
                quick_root=quick_root,
            )
        mode_roots = sessions.call_args.kwargs["mode_roots"]
        assert set(mode_roots) == expected and mode_roots["rehearsal"] == rehearsal_root
        assert mode_roots["quick"] == quick_root
        if batch is not None:
            assert mode_roots["formal"] == batch.root


def verify_history_registry_reads(batch):
    """A refresh checks all formal owners at once, without probing for writes."""
    for code in ("S001", "S002"):
        registry.require_registered_code(batch, code, prepare_archive=True)
        # Empty synthetic session: verified owner, but no readable snapshot.
        (batch.root / "formal" / code / ("p1-" + "a" * 32)).mkdir()

    def inspect(dialog):
        table = dialog.findChild(QtWidgets.QTableWidget, "archive_sessions")
        search = button(dialog, "查找")
        assert table.rowCount() == 2
        assert {table.item(i, 3).text() for i in range(2)} == {"无可校验快照"}
        assert connect.call_count == 1
        assert "mode=ro" in connect.call_args.args[0]

        # A failed registry read must not reuse prior owners or skip matching.
        with patch.object(sqlite3, "connect", side_effect=sqlite3.OperationalError):
            search.click()
        assert {table.item(i, 3).text() for i in range(2)} == {"归属待核对"}

        mode = dialog.findChild(QtWidgets.QComboBox, "archive_mode_filter")
        for key in ("quick", "rehearsal"):
            mode.setCurrentIndex(mode.findData(key))
            search.click()
        assert connect.call_count == 1
        mode.setCurrentIndex(mode.findData("formal"))
        search.click()
        assert connect.call_count == 2
        assert {table.item(i, 3).text() for i in range(2)} == {"无可校验快照"}

        # Missing and conflicting markers remain unverified after a refresh.
        archive = batch.root / "formal"
        prefix = registry.ARCHIVE_OWNER_PREFIX
        (marker,) = (archive / "S001").glob(f"{prefix}*")
        marker.unlink()
        (archive / "S002" / (prefix + "f" * 32)).touch()
        search.click()
        assert {table.item(i, 3).text() for i in range(2)} == {"归属待核对"}

    with (
        patch.object(QtWidgets.QDialog, "exec", inspect),
        patch.object(sqlite3, "connect", wraps=sqlite3.connect) as connect,
        patch("stroop_efficacy.collection.check_writable") as probe,
    ):
        session_browser.browse_sessions(
            batch.project.root,
            "",
            None,
            batch=batch,
            rehearsal_root=batch.project.root / "machine",
            initial_mode="formal",
        )
        probe.assert_not_called()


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


def verify_local_modes_without_project(settings, root):
    assert settings.restore() == (None, None, "")

    def drive(dialog):
        dialog.findChild(QtWidgets.QToolButton, "rehearsal_toggle").click()
        with patch.object(
            QtWidgets.QInputDialog, "getItem", return_value=("A · 首段随机计分", True)
        ):
            button(dialog, "新建演练").click()
        records = dialog.findChild(QtWidgets.QComboBox, "rehearsal_record")
        assert records.currentData().startswith("R-")
        directory_button = button(dialog, "打开演练目录")
        with patch.object(Path, "mkdir", side_effect=OSError):
            directory_button.click()
        folder.assert_not_called()
        status = dialog.findChild(QtWidgets.QLabel, "rehearsal_progress")
        assert "无法打开演练目录" in status.text()
        directory_button.click()
        button(dialog, "练习检测").click()
        dialog.findChild(QtWidgets.QToolButton, "development_toggle").click()
        quick = button(dialog, "启动快跑")
        assert quick.isEnabled()
        quick.click()
        button(dialog, "查找场次").click()
        assert not button(dialog, "登记参与者").isEnabled()

    with (
        patch.object(operator.OperatorDialog, "exec", drive),
        patch.object(operator, "app_data_root", return_value=root),
        patch.object(operator, "gettempdir", return_value=str(root.parent / "temp")),
        patch.object(operator, "choose_practice", return_value="prac1"),
        patch.object(operator, "confirm_action", return_value=True),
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
    rehearse, quick = start.call_args_list
    assert rehearse.args[1] == "rehearsal" and rehearse.kwargs["archive_root"] == root
    assert quick.args[1] == "quick" and quick.args[0]["被试编号"].startswith("QA-")
    quick_archive = quick.kwargs["archive_root"]
    assert quick_archive.parent == root.parent / "temp"
    assert folder.call_args.args[0] == root / "rehearsal"
    assert history.call_args.args[0] is None
    assert history.call_args.kwargs["rehearsal_root"] == root
    assert history.call_args.kwargs["quick_root"] == quick_archive


def verify_local_environment(root):
    shown = []

    def show(dialog):
        shown.append((dialog.textFormat(), dialog.text(), dialog.informativeText()))
        return 0

    def drive(dialog):
        warning = dialog.findChild(QtWidgets.QLabel, "local_environment_warning")
        if covered:
            assert warning is None
        else:
            assert warning is not None and not warning.isHidden()
            assert "兼容性未确认" in warning.text() and "可继续使用" in warning.text()
            assert "Python" in warning.text() and "PsychoPy" in warning.text()
            assert button(dialog, "设备检查").isEnabled()
            button(dialog, "本机环境…").click()
        return 0

    with (
        patch.object(QtWidgets.QMessageBox, "exec", show),
        patch.object(operator.OperatorDialog, "exec", drive),
        patch.object(
            operator,
            "bundled_build_info",
            return_value={"package_kind": "local_psychopy"},
        ),
        patch.object(sys, "executable", "C:/Synthetic <Environment>/python.exe"),
    ):
        for covered in (False, True):
            with patch.object(
                operator, "local_psychopy_in_matrix", return_value=covered
            ):
                operator.run_operator_panel(
                    root,
                    start_session=run.start_session,
                    check_devices=run.check_devices,
                    version="test-version",
                )
    [(format_, heading, details)] = shown
    assert format_ is QtCore.Qt.TextFormat.PlainText
    assert "PsychoPy" in heading
    assert "C:/Synthetic <Environment>/python.exe" in details
    assert "--choose-python" in details


if __name__ == "__main__":
    operator.ensureQtApp()
    with TemporaryDirectory() as directory, patch.dict(os.environ, {DATA_DIR_ENV: ""}):
        root = Path(directory)
        verify_local_environment(root)
        store = QtCore.QSettings(
            str(root / "local.ini"), QtCore.QSettings.Format.IniFormat
        )
        settings = CollectionSettings(settings=store)
        rehearsal_root = root / "machine"
        verify_local_modes_without_project(settings, rehearsal_root)
        verify_retry_after_first_batch_failure(root, settings)
        settings.settings.clear()
        project, first = verify_picker(root / "project", settings)
        second = verify_second_batch(project, first, settings)
        verify_project_access(root, project, first, settings)
        verify_settings_recovery(root, project, first, settings)
        verify_folder_choice_recovery(root, project, first, settings)
        verify_history_scope(project, first, rehearsal_root)
        code = verify_registration(project, first, second)
        verify_link_dialog(project, first, second, settings)
        verify_launch(first, code)
        verify_launch(second, code)
        verify_operator(settings, project, first, second, code)
        verify_history_registry_reads(second)
        check_rejected(
            lambda: Project.create(project.root), CollectionError, "空文件夹"
        )
        project.root.rename(root / "moved")
        assert "重新定位" in settings.restore()[2]
        assert Project.open(root / "moved").id == project.id
    print("Collection projects, enrollment, launch and operator switching passed.")
