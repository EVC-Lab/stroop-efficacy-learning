"""Verify archive, registration, and runtime failure paths with synthetic data."""

import errno
import hashlib
import json
import os
import random
import sqlite3
import subprocess
import sys
import unittest
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from stroop_efficacy import (  # noqa: E402
    archive,
    collection,
    design,
    formal_progress,
    registration,
    runtime,
    session_data,
    session_summary,
)


class ResilienceTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def test_collection_rejects_invalid_project_locations(self):
        rehearsal = self.root / "application" / "rehearsal"
        with patch.object(collection, "app_data_root", return_value=rehearsal.parent):
            for directory in (rehearsal.parent, rehearsal / "child"):
                with (
                    self.subTest(directory=directory),
                    self.assertRaisesRegex(
                        collection.CollectionError, "演练有自己的保存目录"
                    ),
                ):
                    collection.Project.inspect(directory)
        self.assertFalse(rehearsal.parent.exists())

        plain_file = self.root / "not-a-folder"
        plain_file.write_text("existing", encoding="utf-8")
        with self.assertRaisesRegex(collection.CollectionError, "无法读取此文件夹"):
            collection.Project.inspect(plain_file)
        with self.assertRaisesRegex(collection.CollectionError, "无法在此处新建"):
            collection.Project.create(plain_file)
        self.assertEqual(plain_file.read_text(encoding="utf-8"), "existing")

        project = collection.Project.create(self.root / "project")
        with patch.object(collection, "TemporaryFile", side_effect=PermissionError):
            with self.assertRaisesRegex(collection.CollectionError, "保存位置不可写"):
                project.verify()
        marker = project.root / collection.PROJECT_FILE
        marker.write_text(json.dumps({"id": "invalid"}), encoding="utf-8")
        with self.assertRaisesRegex(collection.CollectionError, "找不到有效"):
            collection.Project.open(project.root)
        marker.write_text(json.dumps({"id": "0" * 32}), encoding="utf-8")
        with self.assertRaisesRegex(collection.CollectionError, "另一个采集项目"):
            project.verify()

    def test_collection_batch_checks_and_failed_publishing(self):
        project = collection.Project.create(self.root / "project")
        first = collection.Batch.create(project)
        with patch.object(collection, "TemporaryDirectory", side_effect=OSError):
            with self.assertRaisesRegex(collection.CollectionError, "无法新建批次"):
                collection.Batch.create(project)
        self.assertEqual(project.batches(), (first,))
        self.assertEqual(collection.Batch.create(project).number, 2)

        with self.assertRaisesRegex(collection.CollectionError, "批次缺失或无法核验"):
            collection.Batch.open(project, "../outside")
        stale = replace(first, number=50)
        with self.assertRaisesRegex(collection.CollectionError, "批次配置已变化"):
            stale.verify()
        with self.assertRaisesRegex(registration.RegistrationError, "批次配置已变化"):
            registration.get_registration_by_code(stale, "S001")

        is_symlink = Path.is_symlink
        linked = {project.root / collection.PROJECT_FILE}

        def reports_link(path):
            return path in linked or is_symlink(path)

        with patch.object(Path, "is_symlink", reports_link):
            with self.assertRaisesRegex(collection.CollectionError, "找不到有效"):
                collection.Project.open(project.root)
            linked.clear()
            linked.add(project.batches_dir)
            with self.assertRaisesRegex(
                collection.CollectionError, "批次保存目录须使用实际目录"
            ):
                collection.Batch.create(project)

        marker = first.root / collection.BATCH_FILE
        record = json.loads(marker.read_text(encoding="utf-8"))
        record["number"] = 0
        marker.write_text(json.dumps(record), encoding="utf-8")
        with self.assertRaisesRegex(collection.CollectionError, "批次缺失或无法核验"):
            collection.Batch.open(project, first.id)

    def test_batch_link_export_rejects_invalid_pairs_and_cleans_failed_output(self):
        project = collection.Project.create(self.root / "project")
        first = collection.Batch.create(project)
        second = collection.Batch.create(project)
        foreign = collection.Batch.create(
            collection.Project.create(self.root / "foreign")
        )
        output = self.root / "pairs.csv"

        for invalid in (first, foreign):
            with (
                self.subTest(batch=invalid),
                self.assertRaisesRegex(
                    registration.RegistrationError, "同一项目的两个不同批次"
                ),
            ):
                registration.export_batch_links(first, invalid, output)
        self.assertFalse(output.exists())

        with patch.object(
            registration.csv, "writer", side_effect=OSError("write failed")
        ):
            with self.assertRaisesRegex(OSError, "write failed"):
                registration.export_batch_links(first, second, output)
        self.assertFalse(output.exists())
        self.assertEqual(registration.export_batch_links(first, second, output), 0)
        self.assertEqual(
            output.read_text(encoding="utf-8-sig").splitlines(),
            ["batch_id_1,participant_code_1,batch_id_2,participant_code_2"],
        )

    def test_invalid_build_info_is_not_accepted(self):
        path = self.root / runtime.BUILD_INFO_NAME
        valid = {
            "schema_version": 2,
            "package_kind": "local_psychopy",
            "release_version": "1.2.3",
            "source_commit": "commit",
            "entrypoint_sha256": "entry",
            "module_sha256": {"module": "digest"},
        }
        cases = [
            "not json",
            json.dumps([]),
            json.dumps({**valid, "schema_version": -1}),
            json.dumps({**valid, "package_kind": "other"}),
            json.dumps({**valid, "source_commit": ""}),
            json.dumps({**valid, "module_sha256": "not a mapping"}),
        ]
        with patch.object(runtime, "SOURCE_ROOT", self.root):
            for content in cases:
                with self.subTest(content=content):
                    path.write_text(content, encoding="utf-8")
                    self.assertIsNone(runtime.bundled_build_info())
                    with self.assertRaisesRegex(RuntimeError, "构建信息无效"):
                        runtime.bundled_build_info(required=True)

    def test_failed_unfrozen_smoke_test_writes_failure_report(self):
        report = self.root / "report" / "smoke.json"
        with patch.object(runtime, "is_frozen", return_value=False):
            with self.assertRaisesRegex(RuntimeError, "只适用于"):
                runtime.bundle_smoke_test(report_path=report)
        result = json.loads(report.read_text(encoding="utf-8"))
        self.assertEqual(result["status"], "failed")
        self.assertIn("RuntimeError", result["error"])

    def test_registry_rejects_legacy_schema_and_unreviewed_selection(self):
        directory = self.root / registration.REGISTRY_DIRECTORY
        directory.mkdir(mode=0o700)
        with closing(
            sqlite3.connect(directory / registration.REGISTRY_FILENAME)
        ) as database:
            database.execute(
                "CREATE TABLE participants (person_id INTEGER PRIMARY KEY)"
            )
        (directory / registration.REGISTRY_FILENAME).chmod(0o600)
        with self.assertRaisesRegex(registration.RegistrationError, "格式与本版不一致"):
            registration.get_registration(self.root, 1)

        identity = registration.Identity("Synthetic", "其他", "2000-01-01")
        selected = registration.Registration(
            1,
            identity,
            "S001",
        )
        with self.assertRaisesRegex(ValueError, "选择并核对"):
            registration.register_participant(
                self.root, identity, reviewed=(), selected=selected
            )
        with self.assertRaisesRegex(ValueError, "编码须"):
            registration.get_registration_by_code(self.root, "../S001")

    def test_registry_creation_handles_another_window_creating_the_file(self):
        identity = registration.Identity("Synthetic", "其他", "2000-01-01")
        real_open = os.open

        def concurrent_open(path, flags, mode):
            descriptor = real_open(path, flags, mode)
            os.close(descriptor)
            raise FileExistsError("another window created the registry")

        with patch.object(registration.os, "open", side_effect=concurrent_open):
            code = registration.register_participant(self.root, identity, reviewed=())
        self.assertEqual(code, "S001")
        self.assertEqual(
            registration.get_registration_by_code(self.root, code).identity,
            identity,
        )

    def test_registry_path_checks_and_empty_lookups(self):
        link = SimpleNamespace(is_symlink=lambda: True)
        with self.assertRaisesRegex(registration.RegistrationError, "实际路径"):
            registration._require_private(link)
        self.assertIsNone(registration.get_registration(self.root, 1))
        self.assertIsNone(registration.get_registration_by_code(self.root, "S001"))
        self.assertEqual(registration.history_owners(self.root), {})
        empty = self.root / "formal" / "S001"
        empty.mkdir(parents=True)
        self.assertFalse(registration._check_archive_owner(empty, empty / "marker"))

    def test_history_owners_are_batch_scoped_and_do_not_authorize_startup(self):
        project = collection.Project.create(self.root)
        first = collection.Batch.create(project)
        second = collection.Batch.create(project)
        identity = registration.Identity("合成甲", "其他", "2000-01-02")
        other = registration.Identity("合成乙", "其他", "2000-01-03")
        registration.register_participant(first, identity, reviewed=())
        registration.register_participant(second, other, reviewed=())
        matches = registration.find_registrations(second, identity)
        registration.register_participant(
            second, identity, reviewed=matches, selected=matches[0]
        )
        expected = {
            code: registration.require_registered_code(second, code)
            for code in ("S001", "S002")
        }
        self.assertNotEqual(
            registration.history_owners(first)["S001"], expected["S001"]
        )
        with patch.object(
            collection, "check_writable", side_effect=collection.CollectionError
        ):
            self.assertEqual(registration.history_owners(second), expected)
            self.assertEqual(
                registration.history_owners(second, "s001"), {"S001": expected["S001"]}
            )
            with self.assertRaises(registration.RegistrationError):
                registration.require_registered_code(second, "S001")
        self.assertEqual(registration.history_owners(replace(second, number=99)), {})
        self.assertFalse((second.root / "formal").exists())

    def test_first_registration_rejects_symlinked_archive_root_entry(self):
        target = self.root.parent / f"{self.root.name}-archive-target"
        target.write_text("synthetic archive", encoding="utf-8")
        self.addCleanup(target.unlink)
        link = self.root / "old-archive"
        try:
            link.symlink_to(target)
        except OSError as exc:
            if sys.platform == "win32" and getattr(exc, "winerror", None) == 1314:
                self.skipTest(f"Symlink privilege unavailable: {exc}")
            raise

        identity = registration.Identity("Synthetic", "其他", "2000-01-01")
        with self.assertRaisesRegex(registration.RegistrationError, "已有归档"):
            registration.register_participant(self.root, identity, reviewed=())
        self.assertTrue(target.is_file())

    def test_posix_registry_permissions_must_be_private_and_owned(self):
        path = SimpleNamespace(
            is_symlink=lambda: False,
            stat=lambda: SimpleNamespace(st_uid=42, st_mode=0o600),
        )
        with (
            patch.object(registration.os, "name", "posix"),
            patch.object(registration.os, "getuid", return_value=42, create=True),
        ):
            registration._require_private(path)
            path.stat = lambda: SimpleNamespace(st_uid=99, st_mode=0o600)
            with self.assertRaisesRegex(registration.RegistrationError, "当前采集账户"):
                registration._require_private(path)
            path.stat = lambda: SimpleNamespace(st_uid=42, st_mode=0o644)
            with self.assertRaisesRegex(registration.RegistrationError, "当前采集账户"):
                registration._require_private(path)

    def test_archive_can_report_unreadable_after_participant_directory_disappears(self):
        directory = self.root / "formal" / "S001" / ("p1-" + "a" * 32)

        def missing_during_iteration():
            raise FileNotFoundError
            yield  # iterdir may scan lazily, depending on the Python version

        for listing in (FileNotFoundError, missing_during_iteration):
            with (
                self.subTest(listing=listing.__name__),
                patch.object(Path, "iterdir", side_effect=listing),
            ):
                entry = archive.describe_session(directory, "S001", "formal")
                self.assertEqual(entry.snapshot, "unreadable")
                self.assertEqual(entry.path, directory)
                self.assertIsNone(entry.summary)

    def test_archive_rejects_bad_owner_and_mismatched_metadata(self):
        directory = self.root / "formal" / "S001" / ("p1-" + "a" * 32)
        directory.mkdir(parents=True)
        for token in ("a" * 32, "b" * 32):
            (directory.parent / (archive.ARCHIVE_OWNER_PREFIX + token)).touch()

        def read_snapshot(_directory, *, matches_snapshot):
            self.assertFalse(matches_snapshot({"session_id": "different"}, {}))
            return None, False

        with patch.object(archive, "read_verified_snapshot", side_effect=read_snapshot):
            entry = archive.describe_session(directory, "S001", "formal")
        self.assertEqual(entry.snapshot, "unreadable")
        self.assertEqual(entry.status, "unverified")
        with patch.object(
            archive,
            "read_verified_snapshot",
            return_value=(({"session_status": "invalid"}, {}), False),
        ):
            entry = archive.describe_session(directory, "S001", "formal")
        self.assertEqual(entry.status, "unverified")

    def test_formal_schedule_rejects_invalid_lengths_and_indices(self):
        for n in (0, 12, 289):
            with self.subTest(n=n), self.assertRaisesRegex(ValueError, "正式调度"):
                design.make_main_schedule(
                    False, random.Random(1), {**design.CFG, "N_INTERVALS": n}
                )
        schedule = design.make_main_schedule(False, random.Random(1))
        for index in (-1, len(schedule.windows)):
            with (
                self.subTest(index=index),
                self.assertRaisesRegex(ValueError, "区段下标"),
            ):
                schedule.block_number(index)

    def test_code_version_marks_tracked_source_changes_dirty(self):
        entrypoint = self.root / "run.py"
        entrypoint.write_text("# synthetic\n", encoding="utf-8")
        module = self.root / "stroop_efficacy" / "session_data.py"
        module.parent.mkdir()
        module.write_text("# synthetic module\n", encoding="utf-8")
        instructions = module.with_name("instructions.md")
        instructions.write_text("synthetic instructions\n", encoding="utf-8")
        nested_entrypoint = module.with_name("run.py")
        nested_entrypoint.write_bytes(entrypoint.read_bytes())
        ui = self.root / "ui"
        ui.mkdir()
        (ui / "operator.py").touch()
        with (
            patch.object(session_data, "__file__", str(module)),
            patch.object(runtime, "bundled_build_info", return_value=None),
            patch.object(
                session_data.subprocess,
                "check_output",
                side_effect=["", "commit", " M stroop_efficacy/instructions.md"] * 2,
            ) as git,
        ):
            main = session_data.code_version(entrypoint, git_timeout=10)
            nested = session_data.code_version(nested_entrypoint, git_timeout=10)
        commit, script_hash, hashes = nested
        self.assertEqual(commit, "commit-dirty")
        self.assertEqual(script_hash, main[1])
        self.assertEqual(
            set(hashes),
            {
                "stroop_efficacy/session_data.py",
                "stroop_efficacy/instructions.md",
                "ui/operator.py",
            },
        )
        self.assertEqual(
            hashes["stroop_efficacy/instructions.md"],
            main[2]["stroop_efficacy/instructions.md"],
        )
        self.assertIn("stroop_efficacy/run.py", git.call_args.args[0])
        self.assertIn("stroop_efficacy/instructions.md", git.call_args.args[0])
        self.assertEqual(git.call_args.kwargs["cwd"], self.root.resolve())
        self.assertEqual(
            [call.kwargs["timeout"] for call in git.call_args_list], [10] * 6
        )

    def test_code_version_keeps_source_hashes_when_git_is_unavailable(self):
        entrypoint = self.root / "run.py"
        module = self.root / "stroop_efficacy" / "session_data.py"
        module.parent.mkdir()
        instructions = module.with_name("instructions.md")
        payloads = {
            entrypoint: b"# task entrypoint",
            module: b"# task module",
            instructions: b"synthetic instructions",
        }
        for file, payload in payloads.items():
            file.write_bytes(payload)
        for failure in (
            FileNotFoundError("git"),
            subprocess.CalledProcessError(1, ["git", "ls-files"]),
            subprocess.TimeoutExpired(["git", "ls-files"], 2),
        ):
            with (
                self.subTest(error=type(failure).__name__),
                patch.object(session_data, "__file__", str(module)),
                patch.object(runtime, "bundled_build_info", return_value=None),
                patch.object(
                    session_data.subprocess, "check_output", side_effect=failure
                ) as git,
            ):
                commit, entry_hash, hashes = session_data.code_version(entrypoint)
            git.assert_called_once()
            self.assertEqual(commit, "unknown")
            self.assertEqual(
                entry_hash, hashlib.sha256(payloads[entrypoint]).hexdigest()
            )
            self.assertEqual(
                hashes,
                {
                    path.relative_to(self.root).as_posix(): hashlib.sha256(
                        payloads[path]
                    ).hexdigest()
                    for path in (module, instructions)
                },
            )

    def test_ambiguous_owner_marker_rejects_archive(self):
        directory = self.root / "formal" / "S001"
        directory.mkdir(parents=True)
        (directory / (archive.ARCHIVE_OWNER_PREFIX + "a" * 32)).touch()
        (directory / (archive.ARCHIVE_OWNER_PREFIX + "b" * 32)).touch()
        with self.assertRaisesRegex(ValueError, "归属标记"):
            archive.archive_owner(directory.iterdir())
        with self.assertRaisesRegex(registration.RegistrationError, "归属标记"):
            registration._check_archive_owner(
                directory,
                directory / (archive.ARCHIVE_OWNER_PREFIX + "a" * 32),
            )

    def test_registered_archive_rejects_malformed_owner_marker(self):
        identity = registration.Identity("Synthetic", "其他", "2000-01-01")
        code = registration.register_participant(self.root, identity, reviewed=())
        registration.require_registered_code(self.root, code, prepare_archive=True)
        directory = self.root / "formal" / code
        marker = next(directory.glob(f"{archive.ARCHIVE_OWNER_PREFIX}*"))
        marker.rename(directory / f"{archive.ARCHIVE_OWNER_PREFIX}not-a-token")
        with self.assertRaisesRegex(registration.RegistrationError, "归属标记无法校验"):
            registration.require_registered_code(self.root, code)

    def test_registered_archive_rejects_symlink_owner_marker(self):
        identity = registration.Identity("Synthetic", "其他", "2000-01-01")
        code = registration.register_participant(self.root, identity, reviewed=())
        registration.require_registered_code(self.root, code, prepare_archive=True)
        directory = self.root / "formal" / code
        marker = next(directory.glob(f"{archive.ARCHIVE_OWNER_PREFIX}*"))
        target = self.root / "synthetic-marker-target"
        target.touch()
        marker.unlink()
        try:
            marker.symlink_to(target)
        except OSError as exc:
            if sys.platform == "win32" and getattr(exc, "winerror", None) == 1314:
                self.skipTest(f"Symlink privilege unavailable: {exc}")
            raise
        with self.assertRaisesRegex(registration.RegistrationError, "归属标记无法校验"):
            registration.require_registered_code(self.root, code)
        self.assertTrue(target.is_file())

    def test_summary_excludes_invalid_rts_without_changing_accuracy(self):
        trials = (
            "phase,response_status,correct,rt_s\n"
            "main,responded,1,0.2\n"
            "main,responded,1,0.4\n"
            "main,responded,1,-0.5\n"
            "main,responded,1,nan\n"
            "main,responded,1,inf\n"
            "main,responded,1,invalid\n"
            "main,responded,0,0.3\n"
            "main,timeout,0,\n"
            "main,interrupted,,\n"
            "legacy,responded,1,0.2\n"
        )
        intervals = "phase,interval_points\nmain,10\nmain,20\nmain,\nprac3,10\n"
        result = session_summary.summarize_session(
            {
                "trials.csv": trials.encode("utf-8"),
                "intervals.csv": intervals.encode("utf-8"),
            }
        )
        stats = result.trials["main"]
        self.assertEqual(
            (stats.assessed, stats.correct, stats.incorrect, stats.unanswered),
            (8, 6, 1, 1),
        )
        self.assertAlmostEqual(stats.median_correct_rt_ms, 300.0)
        self.assertEqual((result.points, result.settled_intervals), (30.0, 2))
        self.assertEqual(set(result.trials), {"main"})

    def test_participant_archive_scans_owner_once_per_query_and_rechecks(self):
        subject = self.root / "formal" / "S001"
        subject.mkdir(parents=True)
        owner = "a" * 32
        marker = subject / (archive.ARCHIVE_OWNER_PREFIX + owner)
        marker.touch()
        paths = [subject / f"p1-{index:032x}" for index in range(3)]
        for path in paths:
            path.mkdir()
            session_data.write_snapshot(
                path,
                [(name, []) for name in session_data.TABLE_FIELDS],
                {
                    "session_id": path.name,
                    "participant_code": "S001",
                    "run_mode": "formal",
                    archive.SESSION_OWNER_FIELD: archive.session_owner_tag(
                        owner, path.name
                    ),
                    "plan_index": 1,
                    "stage": "prac1",
                    "session_status": "completed",
                    "third_practice_completed": False,
                    "main_confirmed": False,
                },
            )

        scans = []
        read_directory = Path.iterdir

        def count_scan(path):
            if path == subject:
                scans.append(path)
            return read_directory(path)

        with patch.object(Path, "iterdir", new=count_scan):
            entries = archive.list_sessions(
                self.root, "s001", registered_owner_for=lambda _: owner
            )
            self.assertEqual(len(entries), 3)
            self.assertTrue(all(entry.snapshot == "current" for entry in entries))
            self.assertEqual(scans, [subject])
            progress = formal_progress.formal_progress(self.root, "S001", 1)
            self.assertEqual(progress.completed["prac1"], 3)
            self.assertEqual(scans, [subject, subject])

            # Refresh must recheck ownership, not carry a token across scans.
            (subject / (archive.ARCHIVE_OWNER_PREFIX + "b" * 32)).touch()
            entries = archive.list_sessions(
                self.root, "s001", registered_owner_for=lambda _: owner
            )
            self.assertEqual(len(entries), 3)
            self.assertTrue(
                all(entry.snapshot == "owner_unverified" for entry in entries)
            )
            progress = formal_progress.formal_progress(self.root, "S001", 1)
            self.assertTrue(progress.unreadable_plan)
            self.assertEqual(progress.completed["prac1"], 0)
            self.assertEqual(scans, [subject] * 4)

    def test_archive_orders_timezone_aware_session_timestamps(self):
        subject = self.root / "quick" / "S001"
        paths = [
            subject / ("p1-" + "a" * 32),
            subject / ("p1-" + "b" * 32),
            subject / ("p1-" + "c" * 32),
        ]
        for path in paths:
            path.mkdir(parents=True)
        records = {
            paths[0]: SimpleNamespace(
                started_at="2025-02-01T10:00:00+02:00", session_id="offset"
            ),
            paths[1]: SimpleNamespace(
                started_at="2025-02-01T07:30:00+00:00", session_id="utc"
            ),
            paths[2]: SimpleNamespace(
                started_at="2025-02-01T08:00:00", session_id="naive"
            ),
        }
        with (
            patch.object(archive, "is_session_directory", return_value=True),
            patch.object(
                archive,
                "describe_session",
                side_effect=lambda path, *_args, **_kwargs: records[path],
            ),
        ):
            entries = archive.list_sessions(self.root, "S001")
        self.assertEqual(
            [entry.session_id for entry in entries], ["offset", "utc", "naive"]
        )

    def test_third_practice_rejects_invalid_interval_records(self):
        meta = {
            "settings": {
                "prac_windows": [2.0, 2.0],
                "prac_probes": [[1, "efficacy"], [2, "reward"]],
            },
            "third_practice_completed": False,
        }
        header = "phase,interval_index,interval_status\n"
        valid = (header + "prac3,1,completed\nprac3,2,interrupted\n").encode("utf-8")
        no_probes = b""
        first_probe = "phase,interval_index,after_interval_index,probe_type\nprac3,1,1,efficacy\n".encode()
        self.assertEqual(
            archive._third_practice_interval_count(meta, valid, first_probe), 1
        )
        for rows in (
            "prac3,2,completed\n",
            "prac1,1,completed\n",
            "prac3,1,invalid\n",
            "prac3,1,completed\nprac3,2,completed\nprac3,3,completed\n",
        ):
            with self.subTest(rows=rows):
                self.assertIsNone(
                    archive._third_practice_interval_count(
                        meta, (header + rows).encode("utf-8"), no_probes
                    )
                )
        for settings in (
            None,
            {"prac_windows": [], "prac_probes": [[1, "efficacy"], [2, "reward"]]},
        ):
            with self.subTest(settings=settings):
                self.assertIsNone(
                    archive._third_practice_interval_count(
                        {"settings": settings}, valid, no_probes
                    )
                )

    def test_practice_probe_plan_covers_both_kinds_once(self):
        settings = {
            "PRAC_WINDOWS": [2.0, 2.0, 3.0, 4.0],
            "PRAC_PROBES": ((2, "efficacy"), (4, "reward")),
        }
        self.assertEqual(
            design.practice_probes(settings), ((2, "efficacy"), (4, "reward"))
        )
        with self.assertRaises(ValueError):
            design.practice_probes({"PRAC_WINDOWS": [2.0, 2.0, 3.0, 4.0]})
        with self.assertRaises(ValueError):
            design.practice_probes({"PRAC_PROBES": settings["PRAC_PROBES"]})
        for plan in (
            ((4, "efficacy"), (2, "reward")),  # 区段顺序与计划不符
            ((2, "reward"), (4, "efficacy")),  # 题型顺序反了
            ((2, "efficacy"), (2, "reward")),  # 同一区段两次
            ((2, "efficacy"),),  # 缺一类题
            (),
            ((2, "efficacy"), (6, "reward")),  # 超出练习区段
            (("2", "efficacy"), (4, "reward")),  # 区段号不是整数
            ((2, ["efficacy"]), (4, "reward")),  # 题型不是字符串
            ((2, "unknown"), (4, "reward")),  # 无法识别的题型
        ):
            with self.subTest(plan=plan):
                with self.assertRaises(ValueError):
                    design.practice_probes(
                        {"PRAC_WINDOWS": [2.0, 2.0, 3.0, 4.0], "PRAC_PROBES": plan}
                    )
        for plan in ("efficacy", {"a": 1}, 2, None):
            with self.subTest(plan=plan):
                with self.assertRaises(ValueError):
                    design.practice_probes(
                        {"PRAC_WINDOWS": [2.0, 2.0, 3.0, 4.0], "PRAC_PROBES": plan}
                    )

    def test_third_practice_requires_planned_probes(self):
        meta = {
            "settings": {
                "prac_windows": [2.0, 2.0],
                "prac_probes": [[1, "efficacy"], [2, "reward"]],
            },
            "third_practice_completed": True,
        }
        intervals = "phase,interval_index,interval_status\nprac3,1,completed\nprac3,2,completed\n".encode()
        probe_header = "phase,interval_index,after_interval_index,probe_type\n"
        complete = probe_header + "prac3,1,1,efficacy\nprac3,2,2,reward\n"
        self.assertEqual(
            archive._third_practice_interval_count(
                meta, intervals, complete.encode("utf-8")
            ),
            2,
        )
        for probes in (
            "",  # 两道滑块都没有确认
            "prac3,1,1,efficacy\n",
            "prac3,1,1,efficacy\nprac3,2,2,efficacy\n",  # 类型顺序不符
            "prac3,2,2,efficacy\nprac3,1,1,reward\n",  # 位置顺序不符
            "main,1,1,efficacy\n",  # 只有正式探测，练习滑块缺失
        ):
            with self.subTest(probes=probes):
                self.assertIsNone(
                    archive._third_practice_interval_count(
                        meta,
                        intervals,
                        (probe_header + probes).encode("utf-8")
                        if probes
                        else probe_header.encode("utf-8"),
                    )
                )
        # 正式探测行不参与练习核对：混在练习行之前的 main 行不影响计数。
        self.assertEqual(
            archive._third_practice_interval_count(
                meta,
                intervals,
                (
                    probe_header
                    + "main,1,1,efficacy\nprac3,1,1,efficacy\nprac3,2,2,reward\n"
                ).encode("utf-8"),
            ),
            2,
        )
        partial = {**meta, "third_practice_completed": False}
        self.assertEqual(
            archive._third_practice_interval_count(
                partial,
                intervals,
                (probe_header + "prac3,1,1,efficacy\n").encode("utf-8"),
            ),
            2,
        )
        # 已开始第二段时，第一段反馈后的滑块必须已确认。
        self.assertIsNone(
            archive._third_practice_interval_count(
                partial, intervals, probe_header.encode("utf-8")
            )
        )
        # 第二段中断时，第二道题不应出现。
        interrupted = intervals.replace(b"prac3,2,completed", b"prac3,2,interrupted")
        self.assertIsNone(
            archive._third_practice_interval_count(
                partial, interrupted, complete.encode("utf-8")
            )
        )
        self.assertIsNone(
            archive._third_practice_interval_count(
                {**meta, "third_practice_completed": False},
                intervals,
                complete.encode("utf-8"),
            )
        )
        # 滑块计划为 null 时，即使区段都完成也无法通过校验。
        self.assertIsNone(
            archive._third_practice_interval_count(
                {**meta, "settings": {"prac_windows": [2.0, 2.0], "prac_probes": None}},
                intervals,
                probe_header.encode("utf-8"),
            )
        )

    def test_progress_preserves_sequence_conflict_and_archive_warning(self):
        progress = formal_progress.FormalProgress(
            unreadable_plan=True, confirmed_sequences={"A", "B"}
        )
        summary = progress.summary(sequence="A")
        self.assertIn("不同序列", summary)
        self.assertIn("无法校验", summary)
        with self.assertRaises(formal_progress.StageUnavailable):
            formal_progress.FormalRun(1, "invalid")

    def test_unconfirmed_main_attempt_leaves_practice_incomplete(self):
        directory = self.root / "formal" / "S001" / ("p1-" + "a" * 32)
        directory.mkdir(parents=True)
        entry = SimpleNamespace(
            planned_session=1,
            snapshot="current",
            stage="main",
            verified_status="interrupted",
            third_completed=False,
            main_confirmed=False,
            sequence="",
        )
        with patch.object(formal_progress, "describe_session", return_value=entry):
            progress = formal_progress.formal_progress(self.root, "S001", 1)
        self.assertIn("prac3", progress.attempted)
        self.assertNotIn("main", progress.attempted)
        self.assertEqual(progress.completed["prac3"], 0)

    def test_progress_tracks_confirmed_main_and_ignores_unknown_stage(self):
        directory = self.root / "formal" / "S001"
        directory.mkdir(parents=True)
        for index in range(3):
            (directory / f"p1-{index:032x}").mkdir()
        common = {
            "planned_session": 1,
            "snapshot": "current",
            "verified_status": "interrupted",
            "third_completed": False,
            "main_confirmed": False,
            "sequence": "",
        }
        records = [
            SimpleNamespace(**{**common, "stage": "legacy"}),
            SimpleNamespace(**{**common, "stage": "main", "main_confirmed": True}),
            SimpleNamespace(
                **{
                    **common,
                    "stage": "main",
                    "verified_status": "completed",
                    "third_completed": True,
                    "main_confirmed": True,
                    "sequence": "A",
                }
            ),
        ]
        with patch.object(formal_progress, "describe_session", side_effect=records):
            progress = formal_progress.formal_progress(self.root, "S001", 1)
        self.assertIn("main", progress.attempted)
        self.assertEqual(progress.confirmed_sequences, {"A"})
        self.assertEqual(progress.completed["main"], 1)
        self.assertEqual(progress.completed["prac3"], 1)

    def test_unexpected_lock_error_is_not_treated_as_contention(self):
        if sys.platform != "win32":
            self.skipTest("CI uses Windows file locking")
        import msvcrt

        with patch.object(
            msvcrt, "locking", side_effect=OSError(errno.EIO, "I/O error")
        ):
            with self.assertRaises(OSError) as error:
                with formal_progress.lock_formal_run(self.root, "S001", 1):
                    self.fail("Lock unexpectedly acquired")
        self.assertEqual(error.exception.errno, errno.EIO)

    def test_formal_lock_blocks_other_process_until_released(self):
        script = (
            "import sys\n"
            "from stroop_efficacy.formal_progress import lock_formal_run, StageUnavailable\n"
            "try:\n"
            "    with lock_formal_run(sys.argv[1], 'S001', 1):\n"
            "        blocked = False\n"
            "except StageUnavailable:\n"
            "    blocked = True\n"
            "assert blocked == (sys.argv[2] == 'blocked')\n"
        )
        command = [sys.executable, "-c", script, str(self.root)]
        with formal_progress.lock_formal_run(self.root, "S001", 1):
            subprocess.run([*command, "blocked"], check=True, timeout=30)
        subprocess.run([*command, "available"], check=True, timeout=30)


if __name__ == "__main__":
    unittest.main()
