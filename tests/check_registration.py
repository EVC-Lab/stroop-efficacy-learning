"""Synthetic checks for identity matching and concurrent code assignment."""

import os
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from shutil import copytree
from threading import Barrier
from unittest.mock import patch

from stroop_efficacy import registration as registry
from stroop_efficacy import archive
from stroop_efficacy.formal_progress import formal_progress
from stroop_efficacy.session_data import TABLE_FIELDS, write_snapshot


def issue_code(root, mode, name):
    identity = registry.Identity(name, "其他", "2001-02-03")
    return registry.register_participant(
        root, mode, identity, reviewed=registry.find_registrations(root, identity)
    )


def expect_registration_error(action, message):
    try:
        action()
    except registry.RegistrationError as exc:
        assert message in str(exc)
    else:
        raise AssertionError("Invalid registration operation was accepted.")


def verify_archive_ownership(root):
    source = root / "collected"
    foreign = root / "foreign"
    assert issue_code(source, "formal", "归档甲") == "S001"
    assert issue_code(foreign, "formal", "归档乙") == "S001"
    subject = source / "formal" / "S001"
    registry.require_registered_code(source, "formal", "S001")
    assert not subject.exists()
    owner = registry.require_registered_code(
        source, "formal", "S001", prepare_archive=True
    )
    run = subject / archive.new_session_id(1)
    run.mkdir()
    tables = [(csv_name, []) for csv_name in TABLE_FIELDS]
    meta = {
        "会话编号": run.name,
        "被试编号": "S001",
        "运行模式": "formal",
        "会话状态": "completed",
        "计划采集场次": 1,
        "采集阶段": "prac1",
        "第三轮练习完成": False,
        "正式任务已确认": False,
        archive.SESSION_OWNER_FIELD: archive.session_owner_tag(owner, run.name),
    }
    write_snapshot(run, tables, meta)
    write_snapshot(run, tables, meta)  # Also exercise the fallback snapshot.

    restored = root / "restored"
    copytree(source, restored)
    registry.require_registered_code(restored, "formal", "S001")
    original = registry.get_registration_by_code(restored, "formal", "S001")
    corrected = registry.Identity("更正档案甲", "女", "2000-01-02")
    assert (
        registry.correct_registration(
            restored, "formal", original, corrected, reviewed=()
        )
        == "S001"
    )
    registry.require_registered_code(restored, "formal", "S001")
    assert formal_progress(restored, "S001", 1).completed["prac1"] == 1
    (restored_entry,) = archive.list_sessions(
        restored,
        "S001",
        registered_owner_for=lambda mode, code: registry.require_registered_code(
            restored, mode, code
        ),
    )
    assert restored_entry.snapshot == "current" and restored_entry.status == "completed"

    duplicate = root / "copied-session"
    assert issue_code(duplicate, "formal", "归档丙") == "S001"
    registry.require_registered_code(duplicate, "formal", "S001", prepare_archive=True)
    copied = duplicate / "formal" / "S001" / run.name
    copytree(run, copied)
    registry.require_registered_code(duplicate, "formal", "S001")
    progress = formal_progress(duplicate, "S001", 1)
    assert not progress.completed["prac1"] and progress.unreadable_plan
    (copied / "trials.csv").write_text("damaged", encoding="utf-8")
    assert archive.describe_session(copied, "S001", "formal").snapshot == "unreadable"

    unsigned = duplicate / "formal" / "S001" / archive.new_session_id(2)
    unsigned_meta = {**meta, "会话编号": unsigned.name, "计划采集场次": 2}
    unsigned_meta.pop(archive.SESSION_OWNER_FIELD)
    unsigned.mkdir()
    write_snapshot(unsigned, tables, unsigned_meta)
    assert formal_progress(duplicate, "S001", 2).unreadable_plan

    mixed = foreign / "formal" / "S001"
    expected_owner = registry.require_registered_code(foreign, "formal", "S001")
    copytree(subject, mixed)
    expect_registration_error(
        lambda: registry.require_registered_code(foreign, "formal", "S001"), "归属不符"
    )
    (folder_entry,) = archive.list_sessions(foreign, "S001")
    assert folder_entry.snapshot == "current"
    (mixed_entry,) = archive.list_sessions(
        foreign, "S001", registered_owner_for=lambda _mode, _code: expected_owner
    )
    assert mixed_entry.path == mixed / run.name
    assert mixed_entry.snapshot == "owner_unverified"
    assert mixed_entry.status == "unverified" and mixed_entry.completed == "—"
    (marker,) = mixed.glob(f"{registry.ARCHIVE_OWNER_PREFIX}*")
    marker.unlink()
    expect_registration_error(
        lambda: registry.require_registered_code(
            foreign, "formal", "S001", prepare_archive=True
        ),
        "缺少归属标记",
    )
    assert not list(mixed.glob(f"{registry.ARCHIVE_OWNER_PREFIX}*"))


def verify_registration(root):
    first = registry.Identity("  合成一号  ", "女", "2000-02-29")
    second = registry.Identity("合成二号", "男", "2000-03-01")
    assert registry.find_registrations(root, first) == ()
    assert not (root / registry.REGISTRY_DIRECTORY).exists()
    for bad_input in (
        ("", "女", "2000-02-29"),
        ("合成一号", "", "2000-02-29"),
        ("合成一号", "女", ""),
        ("合成一号", "女", "2001-02-29"),
        ("合成一号", "女", "9999-01-01"),
    ):
        try:
            registry.Identity(*bad_input)
        except ValueError:
            continue
        raise AssertionError("Invalid registration accepted.")

    assert registry.register_participant(root, "formal", first, reviewed=()) == "S001"
    matches = registry.find_registrations(root, first)
    assert len(matches) == 1 and matches[0].identity.name == "合成一号"
    assert (
        registry.register_participant(
            root, "pilot", first, reviewed=matches, selected=matches[0]
        )
        == "P001"
    )
    assert registry.register_participant(root, "formal", second, reviewed=()) == "S002"
    matches = registry.find_registrations(root, second)
    assert (
        registry.register_participant(
            root, "pilot", second, reviewed=matches, selected=matches[0]
        )
        == "P002"
    )

    registry.require_registered_code(root, "formal", "S001")
    for code in ("P001", "QA-UNKNOWN"):
        expect_registration_error(
            lambda: registry.require_registered_code(root, "formal", code), "未登记"
        )
    assert not (root / "formal").exists()
    original = registry.find_registrations(root, first)[0]
    corrected = registry.Identity("Élodie", "其他", "2000-02-28")
    assert registry.find_registrations(root, corrected) == ()
    assert (
        registry.correct_registration(root, "formal", original, corrected, reviewed=())
        == "S001"
    )
    expect_registration_error(
        lambda: registry.correct_registration(
            root, "formal", original, first, reviewed=()
        ),
        "重新核对",
    )
    same_name = registry.Identity("E\u0301LODIE", "男", "2000-05-02")
    assert registry.find_registrations(root, same_name)[0].identity == corrected
    matches = registry.find_registrations(root, corrected)
    assert matches[0].identity == corrected and matches[0].pilot_code == "P001"
    assert (
        registry.register_participant(root, "formal", corrected, reviewed=matches)
        == "S003"
    )
    assert len(registry.find_registrations(root, corrected)) == 2

    updated = registry.get_registration(root, original.person_id)
    reviewed = registry.find_correction_matches(root, updated, second)
    assert [record.formal_code for record in reviewed] == ["S002"]
    expect_registration_error(
        lambda: registry.correct_registration(
            root, "formal", updated, second, reviewed=()
        ),
        "再次核对",
    )
    assert registry.get_registration(root, original.person_id) == updated
    assert (
        registry.correct_registration(
            root, "formal", updated, second, reviewed=reviewed
        )
        == "S001"
    )
    assert {
        record.formal_code for record in registry.find_registrations(root, second)
    } == {"S001", "S002"}

    existing = root / "formal" / "S004"
    existing.mkdir(parents=True)
    expect_registration_error(
        lambda: registry.require_registered_code(root, "formal", "S004"), "未登记"
    )
    expect_registration_error(
        lambda: issue_code(root, "formal", "合成三号"), "同一份备份"
    )
    existing.rmdir()
    assert issue_code(root, "formal", "合成三号") == "S004"
    assert issue_code(root, "pilot", "合成四号") == "P003"

    orphan_root = root / "orphan"
    (orphan_root / "pilot" / "P001").mkdir(parents=True)
    expect_registration_error(
        lambda: registry.find_registrations(orphan_root, first), "缺少对应的登记表"
    )
    expect_registration_error(
        lambda: registry.register_participant(orphan_root, "pilot", first, reviewed=()),
        "缺少对应的登记表",
    )

    blank_path = orphan_root / registry.REGISTRY_DIRECTORY / "participants.sqlite3"
    blank_path.parent.mkdir(mode=0o700)
    blank_path.touch(mode=0o600)
    expect_registration_error(
        lambda: registry.find_registrations(orphan_root, first), "登记表为空"
    )
    expect_registration_error(
        lambda: registry.register_participant(orphan_root, "pilot", first, reviewed=()),
        "登记表为空",
    )
    assert blank_path.stat().st_size == 0
    connection = sqlite3.connect(blank_path)
    try:
        with connection:
            connection.execute(registry.SCHEMA)
        expect_registration_error(
            lambda: registry.register_participant(
                orphan_root, "pilot", first, reviewed=()
            ),
            "登记表为空",
        )
        assert connection.execute("SELECT COUNT(*) FROM participants").fetchone() == (
            0,
        )
    finally:
        connection.close()

    if os.name == "posix":
        db = root / registry.REGISTRY_DIRECTORY / "participants.sqlite3"
        assert db.stat().st_mode & 0o077 == 0
        db.chmod(0o644)
        expect_registration_error(
            lambda: registry.find_registrations(root, first), "当前采集账户"
        )
        db.chmod(0o600)

    def register_together(identities):
        ready = Barrier(2)

        def issue(identity):
            reviewed = registry.find_registrations(root, identity)
            ready.wait(timeout=5)
            try:
                return registry.register_participant(
                    root, "formal", identity, reviewed=reviewed
                )
            except registry.RegistrationError as exc:
                return str(exc)

        with ThreadPoolExecutor(max_workers=2) as workers:
            return list(workers.map(issue, identities))

    left = registry.Identity("并发甲", "女", "2002-04-01")
    right = registry.Identity("并发乙", "男", "2002-05-01")
    assert set(register_together((left, right))) == {"S005", "S006"}
    shared = registry.Identity("并发同一人", "男", "2002-06-01")
    result = register_together((shared, shared))
    assert result.count("S007") == 1 and any("重新核对" in item for item in result)

    retry_identity = registry.Identity("重试", "男", "2002-07-01")
    # Fail after SQL transaction setup. The failed operation must neither
    # leave a registration nor advance the number, including on first use.
    retry_root = root / "retry"
    with patch.object(registry, "_next_code", side_effect=sqlite3.OperationalError):
        try:
            registry.register_participant(
                retry_root, "formal", retry_identity, reviewed=()
            )
        except registry.RegistrationError:
            pass
        else:
            raise AssertionError("A failed save returned a participant code.")
    assert registry.find_registrations(retry_root, retry_identity) == ()
    assert (
        registry.register_participant(retry_root, "formal", retry_identity, reviewed=())
        == "S001"
    )

    verify_archive_ownership(root / "ownership")
    occupied = root / "occupied"
    unrelated = occupied / "existing-record"
    unrelated.mkdir(parents=True)
    (unrelated / "meta.json").write_text("{}", encoding="utf-8")
    expect_registration_error(
        lambda: registry.register_participant(occupied, "formal", first, reviewed=()),
        "空数据目录",
    )
    assert not (occupied / registry.REGISTRY_DIRECTORY).exists()

    loose_archive = root / "loose-archive"
    loose_archive.mkdir()
    (loose_archive / "META.JSON").write_text("{}", encoding="utf-8")
    expect_registration_error(
        lambda: registry.register_participant(
            loose_archive, "formal", first, reviewed=()
        ),
        "已有归档",
    )
    assert not (loose_archive / registry.REGISTRY_DIRECTORY).exists()

    clean_for_registration = root / "files-and-quick"
    (clean_for_registration / "quick" / "QA-EXAMPLE").mkdir(parents=True)
    note = clean_for_registration / "desktop.ini"
    note.write_text("OS folder metadata", encoding="utf-8")
    (clean_for_registration / "notes.txt").write_text("QA notes", encoding="utf-8")
    (clean_for_registration / "formal").mkdir()
    (clean_for_registration / "formal" / "desktop.ini").write_text(
        "OS folder metadata", encoding="utf-8"
    )
    assert (
        registry.register_participant(
            clean_for_registration, "formal", first, reviewed=()
        )
        == "S001"
    )
    assert note.read_text(encoding="utf-8") == "OS folder metadata"
