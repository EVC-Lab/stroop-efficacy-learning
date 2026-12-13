"""Exercise offline handoff with synthetic archives and a fake U-drive directory."""

import csv
import hashlib
import json
import sys
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from zipfile import ZipFile

from PyQt6 import QtWidgets

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from stroop_efficacy import archive, registration, usb_export
from stroop_efficacy.collection import Batch, Project
from stroop_efficacy.formal_progress import lock_formal_run
from stroop_efficacy.session_data import TABLE_FIELDS, write_snapshot
from ui import usb_export as dialog_ui

NOW = datetime.now().astimezone()
TABLES = tuple((name, []) for name in TABLE_FIELDS)


def register(batch, name, birthday="2000-01-01"):
    identity = registration.Identity(name, "其他", birthday)
    code = registration.register_participant(batch, identity, reviewed=())
    token = registration.require_registered_code(batch, code, prepare_archive=True)
    return code, token


def record(batch, user, plan, *, status="completed", stamp=NOW, changes=None):
    code, token = user
    directory = batch.root / "formal" / code / archive.new_session_id(plan)
    directory.mkdir()
    meta = {
        "session_id": directory.name,
        "participant_code": code,
        "run_mode": "formal",
        "session_status": status,
        "started_at": stamp.isoformat(),
        "batch_id": batch.id,
        "plan_index": plan,
        "stage": "prac1",
        "third_practice_completed": False,
        "main_confirmed": False,
        archive.SESSION_OWNER_FIELD: archive.session_owner_tag(token, directory.name),
    }
    meta.update(changes or {})
    write_snapshot(directory, TABLES, meta)
    return directory, meta


def _add_trial(directory, meta, *, wrong_id=False, extra_cell=False):
    csv_path = directory / "trials.csv"
    with csv_path.open("a", encoding="utf-8", newline="") as stream:
        values = dict(
            participant_code="S999" if wrong_id else meta["participant_code"],
            session_id=meta["session_id"],
            phase="prac1",
            condition="mapping",
            word="color_patch",
        )
        row = [values.get(column, "") for column in TABLE_FIELDS["trials.csv"]]
        if extra_cell:
            row += ["unexpected synthetic name"]
        csv.writer(stream).writerow(row)
    meta_path = directory / "meta.json"
    manifest = json.loads(meta_path.read_bytes())
    manifest["tables"]["trials"] = {
        "row_count": 1,
        "sha256": hashlib.sha256(csv_path.read_bytes()).hexdigest(),
    }
    meta_path.write_text(json.dumps(manifest), encoding="utf-8")


def verify_collection(first, second, user, another):
    complete, complete_meta = record(first, user, 1)
    _add_trial(complete, complete_meta)
    interrupted, _ = record(first, user, 2, status="interrupted")
    recovery, meta = record(first, user, 3, status="error")
    write_snapshot(recovery, TABLES, meta)
    (recovery / "meta.json").write_text("{", encoding="utf-8")
    busy, _ = record(first, user, 4)
    record(first, user, 5, status="running")
    bad, _ = record(first, user, 6)
    (bad / "meta.json").unlink()
    record(first, user, 7, stamp=NOW - timedelta(days=1))
    record(first, user, 8, changes={"identity_note": "synthetic identity"})
    record(first, user, 9, changes={"batch_id": second.id})
    malformed, meta = record(first, user, 10)
    _add_trial(malformed, meta, extra_cell=True)
    foreign_row, meta = record(first, user, 11)
    _add_trial(foreign_row, meta, wrong_id=True)
    with_names, _ = record(
        first, user, 12, changes={"settings": {"word": {"red": {"name": "synthetic"}}}}
    )
    assert with_names.exists()
    record(
        first,
        user,
        13,
        changes={"orphan_trials": [{"participant_code": "S999"}]},
    )
    record(second, another, 1)
    (complete / "error.log").write_text("synthetic name, excluded", encoding="utf-8")
    with lock_formal_run(first.root, user[0], 4):
        result = usb_export.collect_handoff(first, NOW.date())
    expected = {complete.name, interrupted.name, recovery.name}
    assert {entry.session_id for entry in result.sessions} == expected
    assert {entry.snapshot for entry in result.sessions} == {"current", "previous"}
    assert busy.name not in expected
    assert result.skipped == {
        "busy": 1,
        "unfinished": 1,
        "unreadable": 1,
        "invalid_payload": 5,
        "wrong_batch": 1,
    }
    assert (
        len(usb_export.collect_handoff(first, NOW.date() - timedelta(days=1)).sessions)
        == 1
    )
    return result


def verify_writing(handoff, root):
    drive = root / "usb"
    drive.mkdir()
    try:
        usb_export.write_handoff(handoff, drive, expected_identity=(-1, -1))
    except usb_export.HandoffError as exc:
        assert "目标目录已变化" in str(exc)
    else:
        raise AssertionError("A changed target directory was accepted")
    assert not list(drive.iterdir())
    path, reused = usb_export.write_handoff(handoff, drive)
    assert not reused and path.name == "behavior.zip"
    original = path.read_bytes()
    with ZipFile(path) as archive_file:
        manifest = json.loads(archive_file.read("manifest.json"))
        assert manifest["batch_id"] == handoff.batch_id
        assert manifest["local_date"] == handoff.day.isoformat()
        assert manifest["export_version"] == 7
        assert len(manifest["sessions"]) == 3
        count = 1
        for entry in manifest["sessions"]:
            expected = next(
                x for x in handoff.sessions if x.session_id == entry["session_id"]
            )
            assert entry["snapshot"] == expected.snapshot
            assert entry["session_status"] == expected.session_status
            for name, digest in entry["files_sha256"].items():
                raw = archive_file.read(f"{expected.session_id}/{name}")
                assert hashlib.sha256(raw).hexdigest() == digest
                assert raw == expected.files[name]
                count += 1
        assert len(archive_file.namelist()) == count
    assert usb_export.write_handoff(handoff, drive) == (path, True)
    assert path.read_bytes() == original
    path.write_bytes(b"not a ZIP")
    try:
        usb_export.write_handoff(handoff, drive)
    except usb_export.HandoffError as exc:
        assert "同名目录" in str(exc)
    else:
        raise AssertionError("An existing nonmatching file was replaced")
    assert path.read_bytes() == b"not a ZIP"

    for problem in ("write", "read"):
        target = root / problem
        target.mkdir()
        component = usb_export.os if problem == "write" else usb_export
        name = "fsync" if problem == "write" else "_check_archive"
        with patch.object(component, name, side_effect=OSError("synthetic I/O error")):
            try:
                usb_export.write_handoff(handoff, target)
            except usb_export.HandoffError:
                pass
            else:
                raise AssertionError("A failed copy was reported as successful")
        assert list(target.iterdir()) == []

    try:
        usb_export.write_handoff(handoff, handoff.source_root)
    except usb_export.HandoffError as exc:
        assert "采集项目之外" in str(exc)
    else:
        raise AssertionError("Source was accepted as export destination")


def verify_dialog(first, handoff, root):
    destination = root / "ui-usb"
    destination.mkdir()

    def interact(dialog):
        button = next(
            item
            for item in dialog.findChildren(QtWidgets.QPushButton)
            if item.text() == "核对并选择 U 盘…"
        )
        button.click()

    with (
        patch.object(QtWidgets.QDialog, "exec", interact),
        patch.object(
            QtWidgets.QFileDialog, "getExistingDirectory", return_value=str(destination)
        ),
        patch.object(dialog_ui, "collect_handoff", return_value=handoff) as gather,
        patch.object(dialog_ui, "confirm_action", side_effect=[False, True]) as confirm,
        patch.object(QtWidgets.QMessageBox, "information") as done,
    ):
        dialog_ui.request_usb_export(None, first)
        assert list(destination.iterdir()) == [] and not done.called
        dialog_ui.request_usb_export(None, first)
        gather.assert_called_with(first, NOW.date())
        assert str(destination.resolve(strict=True)) in confirm.call_args.args[3]
        assert "3 场" in confirm.call_args.args[3]
        assert "安全弹出" in done.call_args.args[2]
        assert len(list(destination.glob("*/behavior.zip"))) == 1


if __name__ == "__main__":
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    with TemporaryDirectory() as directory:
        root = Path(directory)
        project = Project.create(root / "project")
        first, second = Batch.create(project), Batch.create(project)
        user = register(first, "合成参与者甲")
        another = register(second, "合成参与者乙", "2000-02-02")
        handoff = verify_collection(first, second, user, another)
        verify_writing(handoff, root)
        verify_dialog(first, handoff, root)
    print("USB handoff checks passed.")
