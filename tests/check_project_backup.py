"""Synthetic roundtrip and failure checks for full project backups."""

import json
import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from PyQt6 import QtCore, QtWidgets

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import run
from stroop_efficacy import archive, project_backup, registration
from stroop_efficacy.collection import Batch, CollectionError, Project, project_change
from stroop_efficacy.formal_progress import formal_progress, lock_formal_run
from stroop_efficacy.session_data import TABLE_FIELDS, write_snapshot
from ui import project_backup as ui


def rejected(operation, error=OSError):
    try:
        operation()
    except error as exc:
        return str(exc)
    raise AssertionError("Unsafe backup operation was accepted.")


def verify_roundtrip(root):
    project = Project.create(root / "source")
    first, second = Batch.create(project), Batch.create(project)
    person = registration.Identity("合成参与者甲", "其他", "2000-01-01")
    standby = registration.Identity("合成参与者乙", "其他", "2000-02-02")
    code = registration.register_participant(first, person, reviewed=())
    other = registration.register_participant(second, standby, reviewed=())
    info = {"被试编号": code, "漂移方向": "反向"}
    pending = root / "destination"
    pending.mkdir()
    target, marker = project_backup.backup_destination(project, pending)
    perform = lambda: project_backup.backup_project(
        project, target, expected_identity=marker
    )

    def save_staged_session(info, mode, archive_root, *, formal_run):
        assert "正在采集" in rejected(perform, CollectionError)
        destination = archive_root / mode / info["被试编号"] / archive.new_session_id(1)
        destination.mkdir()
        meta = {
            "session_id": destination.name,
            "participant_code": code,
            "run_mode": "formal",
            "session_status": "completed",
            "plan_index": 1,
            "stage": "prac1",
            "third_practice_completed": False,
            "main_confirmed": False,
            "batch_id": first.id,
            "main_schedule": {"sequence": "A"},
            "sequence_group": "A",
            archive.SESSION_OWNER_FIELD: archive.session_owner_tag(
                formal_run.archive_owner, destination.name
            ),
        }
        tables = [(name, []) for name in TABLE_FIELDS]
        write_snapshot(destination, tables, meta)
        write_snapshot(destination, tables, meta)
        return run.SessionResult("completed", path=destination)

    with patch.object(run, "_start_registered", side_effect=save_staged_session):
        saved = run.start_session(
            info, "formal", project.root, plan=1, stage="prac1", batch=first
        )
    assert saved.status == "completed", saved.detail
    assert saved.path.is_dir()
    with project_change(project):
        assert "项目正在" in rejected(perform, CollectionError)
        assert "项目正在" in rejected(lambda: Batch.create(project), CollectionError)
        assert "项目正在" in rejected(
            lambda: registration.register_participant(second, person, reviewed=()),
            registration.RegistrationError,
        )
        assert "项目正在" in rejected(
            lambda: registration.register_participant(
                project.root, person, reviewed=()
            ),
            registration.RegistrationError,
        )
        blocked = run.start_session(
            info, "formal", project.root, plan=1, stage="prac2", batch=first
        )
        assert blocked.status == "startup_failed" and "项目正在" in blocked.detail
    for lock in (first, second):
        with lock_formal_run(lock.root, "S001", 42):
            assert "正在采集" in rejected(perform, CollectionError)
    assert not tuple(target.iterdir())
    assert "项目之外" in rejected(
        lambda: project_backup.backup_destination(project, first.root), CollectionError
    )
    assert "目标已变化" in rejected(
        lambda: project_backup.backup_project(
            project, target, expected_identity=(0, 0)
        ),
        CollectionError,
    )

    real_lstat = Path.lstat

    def redirected(path):
        if path == project.batches_dir:
            return SimpleNamespace(
                st_mode=stat.S_IFDIR,
                st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT,
            )
        return real_lstat(path)

    with (
        patch.object(Path, "lstat", redirected),
        patch.object(Project, "batches") as batches,
    ):
        assert "目录重定向" in rejected(perform, CollectionError)
        batches.assert_not_called()
    assert not tuple(target.iterdir())

    if os.name == "nt":
        with (
            patch.object(
                subprocess, "run", side_effect=subprocess.CalledProcessError(1, "acl")
            ),
            patch.object(project_backup, "_copy_file") as copy,
        ):
            assert "未复制项目资料" in rejected(perform, CollectionError)
            copy.assert_not_called()
        assert not tuple(target.iterdir())

    (project.root / "unrelated.csv").touch()
    for copy_failure in (PermissionError("read-only"), OSError(28, "no space")):
        with patch.object(project_backup, "_copy_file", side_effect=copy_failure):
            assert str(copy_failure) in rejected(perform)
        assert not tuple(target.iterdir())

    real_copy = project_backup._copy_file

    def corrupt(source, destination):
        real_copy(source, destination)
        if destination.name == "trials.csv":
            destination.write_bytes(b"corrupted synthetic data")

    with patch.object(project_backup, "_copy_file", side_effect=corrupt):
        assert "回读校验失败" in rejected(perform, CollectionError)
    assert not tuple(target.iterdir())

    unplugged = root / "unplugged"

    def disconnect(*_):
        target.rename(unplugged)
        target.mkdir()
        raise OSError("synthetic unplug")

    with patch.object(project_backup, "_copy_file", side_effect=disconnect):
        assert "synthetic unplug" in rejected(perform)
    assert not tuple(target.iterdir()) and not tuple(unplugged.glob("*/project"))
    assert not tuple(unplugged.glob("*/.incomplete/project.json"))
    assert "目标已变化" in rejected(perform, CollectionError)
    target.rmdir()
    unplugged.rename(target)

    ready = perform()
    previous = perform()
    assert ready != previous and previous.is_dir()
    hashes = json.loads((ready.parent / "backup-manifest.json").read_text("utf-8"))
    files = hashes["files_sha256"]
    assert any(name.endswith("/.previous.zip") for name in files)
    assert not any(".lock" in name or name == "unrelated.csv" for name in files)
    assert all(
        project_backup._digest(ready / name) == value for name, value in files.items()
    )

    restored_root = root / "new-computer"
    shutil.copytree(ready, restored_root)
    restored = Project.open(restored_root)
    assert restored.id == project.id
    resumed, held = restored.batches()
    assert (resumed.id, held.id) == (first.id, second.id)
    assert registration.get_registration_by_code(resumed, code).identity == person
    assert registration.get_registration_by_code(held, other).identity == standby
    progress = formal_progress(resumed.root, code, 1)
    assert progress.completed["prac1"] and not progress.completed["prac2"]
    entry = archive.describe_session(
        restored_root / saved.path.relative_to(project.root), code, "formal"
    )
    assert entry.status == "completed"
    with patch.object(
        run, "_start_registered", return_value=run.SessionResult("completed")
    ) as execute:
        result = run.start_session(
            info, "formal", restored_root, plan=1, stage="prac2", batch=resumed
        )
    assert result.status == "completed", result.detail
    assert execute.call_args.args[2] == resumed.root
    assert execute.call_args.kwargs["formal_run"].batch_id == first.id
    return project, target


def verify_dialog(project, target):
    foreground = QtCore.QThread.currentThread()
    actual_backup = ui.backup_project

    def run_in_background(*args, **kwargs):
        if QtCore.QThread.currentThread() == foreground:
            raise AssertionError("The copy must not run on the GUI thread.")
        return actual_backup(*args, **kwargs)

    with (
        patch.object(ui, "backup_project", side_effect=run_in_background),
        patch.object(
            QtWidgets.QFileDialog,
            "getExistingDirectory",
            side_effect=["", str(target), str(target), str(project.root)],
        ),
        patch.object(ui, "confirm_action", side_effect=[False, True]) as confirm,
        patch.object(QtWidgets.QMessageBox, "information") as info,
        patch.object(QtWidgets.QMessageBox, "warning") as warning,
    ):
        previous = tuple(target.iterdir())
        ui.request_project_backup(None, project, "合成测试")
        confirm.assert_not_called()
        ui.request_project_backup(None, project, "合成测试")
        assert tuple(target.iterdir()) == previous
        ui.request_project_backup(None, project, "合成测试")
        assert "身份登记库" in confirm.call_args.args[3]
        info.assert_called_once()
        warning.assert_not_called()
        ui.request_project_backup(None, project, "合成测试")
        assert confirm.call_count == 2
        assert "项目之外" in warning.call_args.args[2]
        assert "检查连接" not in warning.call_args.args[2]


if __name__ == "__main__":
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    with TemporaryDirectory() as directory:
        verify_dialog(*verify_roundtrip(Path(directory)))
    print("Full-project backup, restore, and failure checks passed.")
