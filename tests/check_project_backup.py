"""Synthetic roundtrip and failure checks for full project backups."""

import json
import os
import shutil
import sqlite3
import stat
import subprocess
import sys
from contextlib import closing, redirect_stderr
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PyQt6 import QtCore, QtGui, QtWidgets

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


def verify_copy_errors(project, target):
    _, identity = project_backup.backup_destination(project, target)

    def perform():
        return project_backup.backup_project(
            project, target, expected_identity=identity
        )

    ordinary_file = target.parent / "not-a-folder"
    ordinary_file.touch()
    assert "实际文件夹" in rejected(
        lambda: project_backup.backup_destination(project, ordinary_file),
        CollectionError,
    )

    assert "文件类型已变化" in rejected(
        lambda: project_backup._copy_file(target, target / "must-not-exist"),
        CollectionError,
    )
    assert not (target / "must-not-exist").exists()

    with patch.object(project_backup, "_protect_backup_directory"):
        previous = set(target.iterdir())
        first = project.batches()[0]
        invalid_lock = first.root / ".formal-locks" / "S001" / "unexpected.lock"
        invalid_lock.mkdir()
        try:
            assert "无法核对采集锁" in rejected(perform, CollectionError)
        finally:
            invalid_lock.rmdir()

        db = (
            project.root
            / registration.REGISTRY_DIRECTORY
            / registration.REGISTRY_FILENAME
        )
        held = db.with_suffix(".held")
        db.rename(held)
        try:
            assert "缺少配套的登记库" in rejected(perform, CollectionError)
            db.mkdir()
            try:
                assert "登记库不是普通文件" in rejected(perform, CollectionError)
            finally:
                db.rmdir()
        finally:
            held.rename(db)

        # A destination becoming unwritable after the project is staged must
        # not leave a folder that the operator can open as a project.
        rename = Path.rename

        def fail_publish(source, destination):
            if source.name == ".project-marker.partial":
                raise PermissionError("synthetic publication denied")
            return rename(source, destination)

        with patch.object(Path, "rename", fail_publish):
            assert "publication denied" in rejected(perform)
        assert set(target.iterdir()) == previous

        with patch.object(
            project_backup, "_copy_file", side_effect=RuntimeError("synthetic failure")
        ):
            assert "synthetic failure" in rejected(perform, RuntimeError)
        assert set(target.iterdir()) == previous

        actual_copy = project_backup._copy_file

        def interrupt_copy(source, destination):
            actual_copy(source, destination)
            raise KeyboardInterrupt("synthetic interrupt")

        with patch.object(project_backup, "_copy_file", side_effect=interrupt_copy):
            assert "synthetic interrupt" in rejected(perform, KeyboardInterrupt)
        assert set(target.iterdir()) == previous

        published = []

        def copy_with_collision(source, destination):
            actual_copy(source, destination)
            if destination.name == ".project-marker.partial":
                folder = destination.parent.parent / "project"
                folder.mkdir()
                marker = folder / "existing"
                marker.write_bytes(b"original")
                published.append(marker)

        with patch.object(
            project_backup, "_copy_file", side_effect=copy_with_collision
        ):
            assert "目标已存在" in rejected(perform, CollectionError)
        (marker,) = published
        assert marker.read_bytes() == b"original"
        assert not (marker.parent / "project.json").exists()


def verify_staging_identity(project, target):
    _, selected = project_backup.backup_destination(project, target)
    identify = project_backup._identity
    copy = project_backup._copy_file
    tree = project_backup._tree
    previous = set(target.iterdir())

    for checkpoint in ("copy", "readback", "publish"):
        armed = set()

        def changed(path):
            if path in armed:
                armed.remove(path)
                return (0, 0)
            return identify(path)

        def pre_copy(project, batches):
            (reserved,) = set(target.iterdir()) - previous
            staging = reserved / ".incomplete"
            armed.add(staging)
            yield from entries(project, batches)

        def pre_readback(path):
            yield from tree(path)
            if path.name == ".incomplete":
                armed.add(path)

        def pre_publish(src, dst):
            copy(src, dst)
            if dst.name == ".project-marker.partial":
                armed.add(dst.parent.parent / "project")

        def backup():
            return project_backup.backup_project(
                project, target, expected_identity=selected
            )

        entries = project_backup._project_entries
        with (
            patch.object(project_backup, "_protect_backup_directory"),
            patch.object(project_backup, "_identity", side_effect=changed),
            patch.object(
                project_backup,
                "_project_entries",
                side_effect=pre_copy if checkpoint == "copy" else entries,
            ),
            patch.object(
                project_backup,
                "_tree",
                side_effect=pre_readback if checkpoint == "readback" else tree,
            ),
            patch.object(
                project_backup,
                "_copy_file",
                side_effect=pre_publish if checkpoint == "publish" else copy,
            ),
        ):
            assert "暂存目录已变化" in rejected(backup, CollectionError)
        assert set(target.iterdir()) == previous

    # After interruption, a directory that no longer matches the one this
    # backup created must not be cleaned up through the reused path.
    staged = []

    def copy_then_interrupt(source, destination):
        copy(source, destination)
        staged.append(destination)
        raise KeyboardInterrupt("synthetic interrupt with directory identity loss")

    def cannot_confirm_stage(path):
        if staged and path == staged[0].parent:
            return (0, 0)
        return identify(path)

    with (
        patch.object(project_backup, "_protect_backup_directory"),
        patch.object(project_backup, "_identity", side_effect=cannot_confirm_stage),
        patch.object(project_backup, "_copy_file", side_effect=copy_then_interrupt),
    ):
        assert "directory identity loss" in rejected(backup, KeyboardInterrupt)
    (partial,) = staged
    assert partial.is_file()
    assert not (partial.parent / "project.json").exists()
    assert not (partial.parent.parent / "project").exists()


_HOT_JOURNAL = """
import os, sqlite3, sys
db = sqlite3.connect(sys.argv[1])
db.execute("CREATE TABLE synthetic_padding (payload BLOB)")
db.commit()
db.execute("PRAGMA cache_size=5")
db.execute("BEGIN IMMEDIATE")
db.execute("UPDATE participants SET name='aborted synthetic name'")
db.executemany(
    "INSERT INTO synthetic_padding VALUES (zeroblob(4096))",
    [()] * 300,
)
os._exit(0)
"""


def verify_registry_recovery(root):
    project = Project.create(root / "recovery-source")
    batch = Batch.create(project)
    participant = registration.Identity("合成登记", "其他", "2000-01-01")
    code = registration.register_participant(batch, participant, reviewed=())
    registry = project.root / registration.REGISTRY_DIRECTORY
    db = registry / registration.REGISTRY_FILENAME
    journal = db.with_name(db.name + "-journal")
    target = root / "recovery-target"
    target.mkdir()
    target, identity = project_backup.backup_destination(project, target)

    def perform():
        return project_backup.backup_project(
            project, target, expected_identity=identity
        )

    subprocess.run([sys.executable, "-c", _HOT_JOURNAL, str(db)], check=True)
    assert journal.is_file()
    damaged = db.read_bytes(), journal.read_bytes()
    with closing(sqlite3.connect(f"{db.as_uri()}?mode=ro", uri=True)) as source:
        try:
            source.execute("SELECT name FROM participants").fetchall()
        except sqlite3.OperationalError as exc:
            if hasattr(exc, "sqlite_errorname"):
                assert exc.sqlite_errorname == "SQLITE_READONLY_ROLLBACK"
            else:
                # Python 3.10 exposes only the SQLite error text.
                assert "readonly database" in str(exc)
        else:
            raise AssertionError(
                "The synthetic transaction did not leave a hot journal."
            )

    result = perform()
    assert (db.read_bytes(), journal.read_bytes()) == damaged
    [restored] = Project.open(result).batches()
    assert registration.get_registration_by_code(restored, code).identity == participant
    copy_db = result / db.relative_to(project.root)
    assert list(copy_db.parent.iterdir()) == [copy_db]
    manifest = json.loads((result.parent / "backup-manifest.json").read_text("utf-8"))
    digests = manifest["files_sha256"]
    assert all(
        project_backup._digest(result / name) == digest
        for name, digest in digests.items()
    )
    assert not any(name.endswith(("-journal", "-wal", "-shm")) for name in digests)

    # Recover the synthetic original deliberately, then test a committed WAL
    # transaction whose pages have not been checkpointed into the base file.
    with closing(sqlite3.connect(db)) as writer:
        writer.execute("SELECT name FROM participants").fetchall()
        assert writer.execute("PRAGMA journal_mode=WAL").fetchone() == ("wal",)
        writer.execute("PRAGMA wal_autocheckpoint=0")
        writer.execute("UPDATE participants SET name='committed synthetic name'")
        writer.commit()
        wal = db.with_name(db.name + "-wal")
        raw = db.read_bytes(), wal.read_bytes()
        result = perform()
        assert (db.read_bytes(), wal.read_bytes()) == raw
        [restored] = Project.open(result).batches()
        assert (
            registration.get_registration_by_code(restored, code).identity.name
            == "committed synthetic name"
        )
        assert list((result / registry.name).iterdir()) == [
            result / db.relative_to(project.root)
        ]

    # A SQLite quick check can succeed even when all enrollment data is gone.
    registration.require_registered_code(batch, code, prepare_archive=True)
    previous = set(target.iterdir())
    with closing(sqlite3.connect(db)) as writer:
        writer.execute("DELETE FROM enrollments")
        writer.commit()
    assert "登记库为空" in rejected(perform, CollectionError)
    assert set(target.iterdir()) == previous
    db.write_bytes(b"")
    assert "登记库为空" in rejected(perform, CollectionError)
    assert db.read_bytes() == b"" and set(target.iterdir()) == previous

    # Corrupt SQLite bytes must not be published as a restorable project.
    db.write_bytes(b"synthetic bytes, not a database")
    assert "登记库无法恢复" in rejected(perform, CollectionError)
    assert set(target.iterdir()) == previous


def verify_registry_pairing(root):
    project = Project.create(root / "pairing-source")
    first, second = Batch.create(project), Batch.create(project)
    destination = root / "pairing-target"
    destination.mkdir()
    target, identity = project_backup.backup_destination(project, destination)
    registry = project.root / registration.REGISTRY_DIRECTORY
    registry.mkdir(mode=0o700)
    db = registry / registration.REGISTRY_FILENAME

    def perform():
        return project_backup.backup_project(
            project, target, expected_identity=identity
        )

    # Do not copy or publish transaction sidecars without a main database,
    # even in a new project with no formal records.
    for suffix in ("-journal", "-wal"):
        sidecar = db.with_name(db.name + suffix)
        sidecar.write_bytes(b"synthetic orphan")
        with patch.object(
            project_backup, "_copy_file", wraps=project_backup._copy_file
        ) as copy:
            assert "登记库" in rejected(perform, CollectionError)
            copy.assert_not_called()
        assert (
            not tuple(target.iterdir()) and sidecar.read_bytes() == b"synthetic orphan"
        )
        sidecar.unlink()

    first_person = registration.Identity("合成甲", "其他", "2000-01-01")
    second_person = registration.Identity("合成乙", "其他", "2000-02-02")
    spare = registration.Identity("合成丙", "其他", "2000-03-03")
    first_code = registration.register_participant(first, first_person, reviewed=())
    second_code = registration.register_participant(second, second_person, reviewed=())
    other_code = registration.register_participant(second, spare, reviewed=())
    assert first_code == second_code and other_code != second_code
    registration.require_registered_code(second, second_code, prepare_archive=True)
    (second.root / "formal" / "desktop.ini").write_bytes(b"synthetic auxiliary file")
    (
        second.root / "formal" / other_code
    ).mkdir()  # No owner marker until this code is used.

    held = db.with_suffix(".held")
    db.rename(held)
    try:
        with patch.object(
            project_backup, "_copy_file", wraps=project_backup._copy_file
        ) as copy:
            assert "缺少配套的登记库" in rejected(perform, CollectionError)
            copy.assert_not_called()
        assert not tuple(target.iterdir())
    finally:
        held.rename(db)

    formal = second.root / "formal"
    (formal / other_code).rmdir()
    for filename in (other_code.lower(), "S003"):
        occupied = formal / filename
        occupied.write_bytes(b"synthetic file at a participant directory")
        assert "路径被普通文件占用" in rejected(perform, CollectionError)
        assert not tuple(target.iterdir())
        assert occupied.read_bytes() == b"synthetic file at a participant directory"
        occupied.unlink()
    (formal / other_code).mkdir()
    valid = perform()
    assert Project.open(valid).id == project.id
    assert (valid / "batches" / second.id / "formal" / "desktop.ini").is_file()
    previous = set(target.iterdir())
    with closing(sqlite3.connect(db)) as source:
        [owner_key] = source.execute(
            "SELECT owner_key FROM enrollments WHERE batch_id = ? AND code = ?",
            (second.id, second_code),
        ).fetchone()
        source.execute(
            "UPDATE enrollments SET owner_key = ? WHERE batch_id = ? AND code = ?",
            ("0" * 32, second.id, second_code),
        )
        source.commit()
        assert "归属" in rejected(perform, CollectionError)
        assert set(target.iterdir()) == previous
        source.execute(
            "UPDATE enrollments SET owner_key = ? WHERE batch_id = ? AND code = ?",
            (owner_key, second.id, second_code),
        )
        source.execute(
            "DELETE FROM enrollments WHERE batch_id = ? AND code = ?",
            (second.id, second_code),
        )
        source.commit()
    before = db.read_bytes()
    assert (
        registration.get_registration_by_code(first, first_code).identity
        == first_person
    )
    assert registration.get_registration_by_code(second, other_code).identity == spare
    assert registration.get_registration_by_code(second, second_code) is None
    assert "批次或编号与登记不匹配" in rejected(perform, CollectionError)
    assert set(target.iterdir()) == previous and db.read_bytes() == before


def verify_registry_checks(root):
    stage = root / "injected-registry-checks"
    stage.mkdir()
    relative = f"{registration.REGISTRY_DIRECTORY}/{registration.REGISTRY_FILENAME}"
    for suffix in ("-journal", "-wal"):
        assert "事务日志" in rejected(
            lambda: project_backup._recover_registry(
                stage, {relative + suffix: "orphan"}
            ),
            CollectionError,
        )

    batch = SimpleNamespace(id="synthetic")
    (stage / "batches" / batch.id / "formal" / "S001").mkdir(parents=True)
    assert "缺少配套的登记库" in rejected(
        lambda: project_backup._recover_registry(stage, {}, batches=(batch,)),
        CollectionError,
    )
    for journal_result, check_result, expected in (
        (("wal",), [("ok",)], "日志未能合并"),
        (("delete",), [("synthetic page problem",)], "完整性校验未通过"),
    ):
        db = Mock()
        journal = Mock()
        journal.fetchone.return_value = journal_result
        integrity = Mock()
        integrity.fetchall.return_value = check_result
        db.execute.side_effect = [journal, integrity]
        with patch.object(sqlite3, "connect", return_value=db):
            assert expected in rejected(
                lambda: project_backup._recover_registry(stage, {relative: "unused"}),
                CollectionError,
            )
        db.close.assert_called_once()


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


def verify_dialog_errors(project, target):
    for error, message, storage_hint in (
        (PermissionError("synthetic disk failure"), "synthetic disk failure", True),
        (CollectionError("还有场次正在采集"), "还有场次正在采集", False),
        (RuntimeError("synthetic sensitive detail"), "RuntimeError", False),
    ):
        captured = StringIO()

        with (
            patch.object(
                QtWidgets.QFileDialog, "getExistingDirectory", return_value=str(target)
            ),
            patch.object(ui, "confirm_action", return_value=True),
            patch.object(ui, "backup_project", side_effect=error),
            patch.object(QtWidgets.QMessageBox, "information") as success,
            patch.object(QtWidgets.QMessageBox, "warning") as warning,
            redirect_stderr(captured),
        ):
            ui.request_project_backup(None, project, "合成测试")
        success.assert_not_called()
        warning.assert_called_once()
        detail = warning.call_args.args[2]
        assert (str(error) if isinstance(error, CollectionError) else message) in detail
        assert ("检查连接" in detail) == storage_hint
        if isinstance(error, RuntimeError):
            assert (
                "Unexpected project backup failure: RuntimeError" in captured.getvalue()
            )
            assert "in run" in captured.getvalue()
            assert "synthetic sensitive detail" not in captured.getvalue() + detail
        else:
            assert not captured.getvalue()

    dialog = ui._BackupProgress()
    dialog.show()
    dialog.reject()
    event = QtGui.QCloseEvent()
    dialog.closeEvent(event)
    assert not event.isAccepted() and dialog.isVisible()
    dialog.accept()
    assert not dialog.isVisible()


def verify_worker_results(project, target):
    # Qt invokes run from a native thread in the integration test. Test the
    # worker's result contract directly as well, without relying on Qt delivery.
    _, identity = project_backup.backup_destination(project, target)
    expected = target / "synthetic-result"
    worker = ui._BackupWorker(project, target, identity, None)
    with patch.object(ui, "backup_project", return_value=expected):
        worker.run()
    assert worker.path == expected and worker.error is None

    for failure in (
        PermissionError("synthetic denied"),
        RuntimeError("private detail"),
        KeyboardInterrupt("private detail"),
    ):
        worker = ui._BackupWorker(project, target, identity, None)
        output = StringIO()
        with (
            patch.object(ui, "backup_project", side_effect=failure),
            redirect_stderr(output),
        ):
            worker.run()
        assert worker.path is None
        if isinstance(failure, OSError):
            assert worker.error is failure and not output.getvalue()
        else:
            assert isinstance(worker.error, CollectionError)
            assert "in run" in output.getvalue()
            assert "private detail" not in output.getvalue() + str(worker.error)


if __name__ == "__main__":
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    with TemporaryDirectory() as directory:
        project, target = verify_roundtrip(Path(directory))
        verify_copy_errors(project, target)
        verify_registry_recovery(Path(directory))
        verify_registry_pairing(Path(directory))
        verify_registry_checks(Path(directory))
        verify_staging_identity(project, target)
        verify_dialog(project, target)
        verify_dialog_errors(project, target)
        verify_worker_results(project, target)
    print("Full-project backup, restore, and failure checks passed.")
