"""Synthetic checks for identity matching and concurrent code assignment."""

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import patch

from stroop_efficacy import registration as registry


def issue_code(root, mode, name):
    identity = registry.Identity(name, "其他", "2001-02-03")
    return registry.register_participant(
        root, mode, identity, reviewed=registry.find_registrations(root, identity)
    )


def verify_registration(root):
    first = registry.Identity("  合成一号  ", "女", "2000-02-29")
    second = registry.Identity("合成二号", "男", "2000-03-01")
    assert registry.find_registrations(root, first) == ()
    assert not root.exists()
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

    assert registry.code_available_for_session(root, "formal", "S001")
    assert not registry.code_available_for_session(root, "formal", "P001")
    assert not registry.code_available_for_session(root, "formal", "QA-UNKNOWN")
    assert not (root / "formal").exists()
    corrected = registry.Identity("合成一号", "女", "2000-02-28")
    matches = registry.find_registrations(root, corrected)
    assert (
        registry.register_participant(
            root,
            "formal",
            corrected,
            reviewed=matches,
            selected=matches[0],
            correct=True,
        )
        == "S001"
    )
    matches = registry.find_registrations(root, corrected)
    assert matches[0].identity == corrected and matches[0].pilot_code == "P001"
    assert (
        registry.register_participant(root, "formal", corrected, reviewed=matches)
        == "S003"
    )
    assert len(registry.find_registrations(root, corrected)) == 2

    existing = root / "formal" / "S008" / "p1-test"
    existing.mkdir(parents=True)
    assert registry.code_available_for_session(root, "formal", "S008")
    assert issue_code(root, "formal", "合成三号") == "S009"
    assert issue_code(root, "pilot", "合成四号") == "P003"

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
    assert set(register_together((left, right))) == {"S010", "S011"}
    shared = registry.Identity("并发同一人", "男", "2002-06-01")
    result = register_together((shared, shared))
    assert result.count("S012") == 1 and any("重新核对" in item for item in result)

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
