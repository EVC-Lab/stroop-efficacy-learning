"""Synthetic acceptance checks for project selection and batch enrollment."""

import csv
import os
import sys
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from PyQt6 import QtCore, QtWidgets

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import run
from stroop_efficacy import registration as registry
from stroop_efficacy.collection import Batch, CollectionError, Project, Protocol
from stroop_efficacy.runtime import DATA_DIR_ENV
from ui import operator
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
    def fill(dialog):
        if dialog.windowTitle() == "采集设置":
            button(dialog, "新建项目").click()
            button(dialog, "新建批次").click()
            button(dialog, "应用").click()
        else:
            dialog.findChild(QtWidgets.QLineEdit, "batch_name").setText("小规模测试")
            buttons = dialog.findChild(QtWidgets.QDialogButtonBox)
            buttons.button(QtWidgets.QDialogButtonBox.StandardButton.Ok).click()

    assert settings.restore() == (None, None, "")
    with (
        patch.object(
            QtWidgets.QFileDialog, "getExistingDirectory", return_value=str(root)
        ),
        patch.object(QtWidgets.QDialog, "exec", fill),
    ):
        project, pilot = request_collection(None, settings, None, None)
    assert project.root == root.resolve()
    assert pilot.purpose == "pilot"
    assert settings.restore() == (project, pilot, "")
    return project, pilot


def verify_registration(project, pilot, protocol):
    blocked = Batch.create(project, "正式一", "formal", protocol)
    allowed = Batch.create(project, "复测", "formal", protocol, allow_after_pilot=True)
    identity = registry.Identity("合成参与者", "其他", "2000-01-01")
    first_code = registry.register_participant(pilot, identity, reviewed=())
    pilot_owner = registry.require_registered_code(
        pilot, first_code, prepare_archive=True
    )
    pilot_matches = registry.find_registrations(pilot, identity)
    assert (
        registry.register_participant(
            pilot, identity, reviewed=pilot_matches, selected=pilot_matches[0]
        )
        == first_code
    )

    matches = registry.find_registrations(blocked, identity)
    assert not matches[0].code and matches[0].attended_pilot
    check_rejected(
        lambda: registry.register_participant(
            blocked, identity, reviewed=matches, selected=matches[0]
        ),
        registry.RegistrationError,
        "招募方案不允许",
    )
    other = registry.Identity("另一位合成参与者", "女", "2000-02-02")
    other_code = registry.register_participant(allowed, other, reviewed=())
    assert other_code == first_code == "S001"
    matches = registry.find_registrations(allowed, identity)
    second_code = registry.register_participant(
        allowed, identity, reviewed=matches, selected=matches[0]
    )
    assert second_code == "S002"
    assert registry.require_registered_code(allowed, second_code) != pilot_owner
    original = registry.get_registration_by_code(allowed, second_code)
    assert original.person_id == pilot_matches[0].person_id
    corrected = registry.Identity("更正后的合成参与者", "其他", "2000-01-01")
    registry.correct_registration(allowed, original, corrected, reviewed=())
    assert registry.get_registration_by_code(pilot, first_code).identity == corrected
    assert not (allowed.root / "formal").exists()
    assert (
        project.root / registry.REGISTRY_DIRECTORY / registry.REGISTRY_FILENAME
    ).is_file()
    destination = project.root / "paired.csv"
    assert registry.export_batch_links(pilot, allowed, destination) == 1
    with destination.open(encoding="utf-8-sig", newline="") as stream:
        columns, pair = csv.reader(stream)
    assert columns == ["批次ID1", "参与者编号1", "批次ID2", "参与者编号2"]
    assert pair == [pilot.id, first_code, allowed.id, second_code]
    check_rejected(
        lambda: registry.export_batch_links(pilot, allowed, destination),
        FileExistsError,
        "paired.csv",
    )
    return allowed, first_code


def verify_link_dialog(project, pilot, formal, settings):
    output = project.root / "dialog-links.csv"

    def drive(dialog):
        export = button(dialog, "导出跨批编号对照")
        assert export.isEnabled()
        export.click()

    with (
        patch.object(QtWidgets.QDialog, "exec", drive),
        patch.object(
            QtWidgets.QInputDialog, "getItem", return_value=(formal.description, True)
        ),
        patch.object(
            QtWidgets.QFileDialog, "getSaveFileName", return_value=(str(output), "CSV")
        ),
        patch.object(QtWidgets.QMessageBox, "information") as message,
    ):
        assert request_collection(None, settings, project, pilot) is None
    assert output.is_file()
    assert "1 条" in message.call_args.args[2]


def verify_launch(pilot, formal, code, protocol):
    info = {"被试编号": code, "漂移方向": "自动"}
    with (
        patch.object(
            run.Protocol,
            "current",
            return_value=replace(protocol, parameter_sha256="changed"),
        ),
        patch.object(run, "open_timed_keyboard") as keyboard,
    ):
        result = run.start_session(
            info, "formal", formal.project.root, plan=1, stage="prac1", batch=formal
        )
        assert result.status == "startup_failed" and "锁定" in result.detail
        keyboard.assert_not_called()
    with patch.object(
        run, "_start_registered", return_value=run.SessionResult("completed")
    ) as start:
        result = run.start_session(
            info, "formal", pilot.project.root, plan=1, stage="prac1", batch=pilot
        )
        assert result.status == "completed"
    assert start.call_args.args[2] == pilot.root
    session = start.call_args.kwargs["formal_run"]
    assert session.batch_id == pilot.id and session.batch_purpose == "pilot"


def verify_operator(settings, project, pilot, formal, code):
    def drive(dialog):
        button(dialog, "登记参与者").click()
        field = dialog.findChild(QtWidgets.QLineEdit, "participant_code")
        assert field.text() == code
        button(dialog, "采集设置").click()
        assert field.text() == ""
        active = dialog.findChild(QtWidgets.QLabel, "active_batch")
        path = dialog.findChild(QtWidgets.QLabel, "archive_path")
        assert formal.description in active.text()
        assert str(formal.root) == path.text()
        assert not button(dialog, "练习").isEnabled()

    with (
        patch.object(operator.OperatorDialog, "exec", drive),
        patch.object(
            operator, "request_registration", return_value=(code, False)
        ) as registration,
        patch.object(operator, "request_collection", return_value=(project, formal)),
    ):
        operator.run_operator_panel(
            None,
            start_session=run.start_session,
            check_devices=run.check_devices,
            version="验证",
            collection=settings,
        )
    assert registration.call_args.args[1] == pilot


if __name__ == "__main__":
    operator.ensureQtApp()
    with TemporaryDirectory() as directory, patch.dict(os.environ, {DATA_DIR_ENV: ""}):
        root = Path(directory)
        protocol = Protocol.current()
        store = QtCore.QSettings(
            str(root / "local.ini"), QtCore.QSettings.Format.IniFormat
        )
        settings = CollectionSettings(protocol, settings=store)
        project, pilot = verify_picker(root / "project", settings)
        formal, code = verify_registration(project, pilot, protocol)
        verify_link_dialog(project, pilot, formal, settings)
        verify_launch(pilot, formal, code, protocol)
        verify_operator(settings, project, pilot, formal, code)
        check_rejected(
            lambda: Project.create(project.root), CollectionError, "空文件夹"
        )
        project.root.rename(root / "moved")
        assert "重新定位" in settings.restore()[2]
        assert Project.open(root / "moved").id == project.id
    print("Collection projects, enrollment, launch and operator switching passed.")
