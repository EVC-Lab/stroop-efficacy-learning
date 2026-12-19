"""Verify full Bundle build metadata, smoke checks, and package assembly."""

import contextlib
import hashlib
import json
import os
import runpy
import sys
import unittest
import zipfile
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "packaging"))

import build_bundle as builder  # noqa: E402
import release_common  # noqa: E402
from stroop_efficacy import session_data  # noqa: E402


class PackageBuildTests(unittest.TestCase):
    def setUp(self):
        self.temporary = TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)

    def test_build_info_rejects_dirty_or_unknown_source(self):
        version = ("abc123", "entry-hash", {"module.py": "module-hash"})
        with (
            patch.object(sys, "path", list(sys.path)),
            patch.object(session_data, "code_version", return_value=version) as code,
            patch.object(builder.subprocess, "check_output", return_value="") as status,
            patch.object(builder.platform, "machine", return_value="AMD64"),
            patch.object(
                release_common.importlib.metadata,
                "version",
                side_effect=lambda name: name + "-version",
            ),
        ):
            info = release_common.build_info(self.root, "1.2.3", package_kind="bundle")
            code.assert_called_with(self.root / "run.py", git_timeout=10)
            self.assertEqual(status.call_args.kwargs["cwd"], self.root)
            self.assertEqual(info["source_commit"], "abc123")
            self.assertEqual(info["module_sha256"], version[2])
            self.assertEqual(info["psychopy_version"], "psychopy-version")
            self.assertEqual(info["pyinstaller_version"], "pyinstaller-version")
            self.assertEqual(info["package_kind"], "bundle")
            self.assertEqual(info["schema_version"], 2)
            self.assertEqual(info["release_version"], "1.2.3")
            lightweight = release_common.build_info(
                self.root, "1.2.3", package_kind="local_psychopy"
            )
            self.assertEqual(lightweight["package_kind"], "local_psychopy")
            self.assertEqual(lightweight["release_version"], "1.2.3")
            self.assertNotIn("pyinstaller_version", lightweight)
            with self.assertRaisesRegex(ValueError, "Unknown package kind"):
                release_common.build_info(self.root, "1.2.3", package_kind="invalid")
            self.assertEqual(info["target_machine"], "AMD64")
            status.return_value = "?? untracked.py"
            with self.assertRaisesRegex(
                RuntimeError, r"工作区状态：\n\?\? untracked\.py"
            ):
                release_common.build_info(self.root, "1.2.3", package_kind="bundle")
            status.return_value = ""
            for commit in ("unknown", "abc123-dirty"):
                code.return_value = (commit, *version[1:])
                expected_error = (
                    "无法读取 Git 提交" if commit == "unknown" else "源码文件已修改"
                )
                with self.assertRaisesRegex(RuntimeError, expected_error):
                    release_common.build_info(self.root, "1.2.3", package_kind="bundle")

    def test_smoke_test_validates_report_and_process_failure(self):
        info = {
            "release_version": "1.2.3",
            "package_kind": "bundle",
            "source_commit": "commit",
            "entrypoint_sha256": "entry",
            "module_sha256": {"module": "digest"},
        }
        expected = {**info, "status": "ok", "executable_sha256": "exe-hash"}
        executable = self.root / "program"

        def run(command, **kwargs):
            self.assertEqual(command, [str(executable), "--bundle-smoke-test"])
            report = Path(kwargs["env"]["STROOP_EFFICACY_SMOKE_REPORT"])
            report.write_text(json.dumps(expected), encoding="utf-8")
            return SimpleNamespace(returncode=0, stdout="", stderr="")

        with patch.object(builder.subprocess, "run", side_effect=run):
            self.assertEqual(
                builder.smoke_test(executable, info, "exe-hash", self.root), expected
            )
        with patch.object(
            builder.subprocess,
            "run",
            return_value=SimpleNamespace(returncode=1, stdout="out", stderr="err"),
        ):
            with self.assertRaisesRegex(RuntimeError, "启动自检失败"):
                builder.smoke_test(executable, info, "exe-hash", self.root)
        with patch.object(
            builder.subprocess,
            "run",
            return_value=SimpleNamespace(returncode=0, stdout="", stderr=""),
        ):
            with self.assertRaisesRegex(RuntimeError, "启动自检失败"):
                builder.smoke_test(executable, info, "exe-hash", self.root)

        for field in (
            "status",
            "release_version",
            "package_kind",
            "source_commit",
            "entrypoint_sha256",
            "module_sha256",
            "executable_sha256",
        ):
            with self.subTest(field=field):
                with self.assertRaises(RuntimeError):
                    builder.validate_smoke_report(
                        {**expected, field: "incorrect"}, info, "exe-hash"
                    )

    def test_archive_round_trip(self):
        staging = self.root / "staging" / builder.APP_NAME
        staging.mkdir(parents=True)
        (staging / "data.txt").write_text("payload", encoding="utf-8")
        for platform, suffix in (("windows-x64", ".zip"), ("linux-x64", ".tar.gz")):
            with self.subTest(platform=platform):
                archive = self.root / ("package" + suffix)
                restored = self.root / ("restored-" + platform)
                restored.mkdir()
                builder.archive_package(staging, archive, platform)
                builder.extract_package(archive, restored, platform)
                self.assertEqual(
                    (restored / builder.APP_NAME / "data.txt").read_text(), "payload"
                )

    def test_build_checks_and_archives_the_constructed_executable(self):
        if sys.platform != "win32":
            self.skipTest("The CI coverage job exercises the Windows package format")
        source = self.root / "source"
        (source / "packaging").mkdir(parents=True)
        (source / "packaging" / "bundle-README.txt").write_text(
            "version {{VERSION}}", encoding="utf-8"
        )
        (source / "LICENSE").write_text("license", encoding="utf-8")
        info = {"release_version": "1.2.3", "source_commit": "commit"}
        checks = []

        def pyinstaller(_root, _work, dist, info_path):
            self.assertEqual(json.loads(info_path.read_text(encoding="utf-8")), info)
            exe = builder.executable_path(dist)
            exe.parent.mkdir(parents=True)
            exe.write_bytes(b"synthetic executable")

        def smoke(executable, metadata, digest, _work):
            self.assertEqual(metadata, info)
            self.assertEqual(
                hashlib.sha256(executable.read_bytes()).hexdigest(), digest
            )
            checks.append(executable)
            return {"status": "ok", "executable_sha256": digest}

        with (
            patch.object(builder.platform, "machine", return_value="AMD64"),
            patch.object(builder, "build_info", return_value=info),
            patch.object(builder, "run_pyinstaller", side_effect=pyinstaller),
            patch.object(builder, "smoke_test", side_effect=smoke),
        ):
            artifact = builder.build(
                "1.2.3", "windows-x64", root=source, output_root=self.root / "output"
            )
        self.assertEqual(len(checks), 2)
        self.assertNotEqual(checks[0], checks[1])
        with zipfile.ZipFile(artifact) as archive:
            self.assertEqual(
                archive.read(f"{builder.APP_NAME}/START-HERE.txt"), b"version 1.2.3"
            )
            self.assertEqual(
                archive.read(
                    f"{builder.APP_NAME}/{builder.APP_NAME}/{builder.APP_NAME}.exe"
                ),
                b"synthetic executable",
            )
            self.assertEqual(
                json.loads(archive.read(f"{builder.APP_NAME}/build-info.json")), info
            )
        digest = hashlib.sha256(artifact.read_bytes()).hexdigest()
        self.assertEqual(
            artifact.with_name(artifact.name + ".sha256").read_text(),
            f"{digest}  {artifact.name}\n",
        )

    def test_build_rejects_missing_executable_and_wrong_architecture(self):
        with patch.object(builder.platform, "machine", return_value="unsupported"):
            with self.assertRaisesRegex(ValueError, "构建环境"):
                builder.build("1.2.3", "windows-x64", root=self.root)
        if sys.platform == "win32":
            with (
                patch.object(builder.platform, "machine", return_value="AMD64"),
                patch.object(builder, "build_info", return_value={}),
                patch.object(builder, "run_pyinstaller"),
            ):
                with self.assertRaisesRegex(RuntimeError, "未生成预期程序"):
                    builder.build("1.2.3", "windows-x64", root=self.root)
                self.assertFalse((self.root / "dist" / "package").exists())

    def test_build_rejects_package_directory_link_outside_output(self):
        target = next(
            (
                tag
                for tag, (system, arch) in builder.PLATFORM_TAGS.items()
                if system == sys.platform and arch == "x64"
            ),
            None,
        )
        if target is None:
            self.skipTest("No x64 build target for this platform")
        output = self.root / "output"
        outside = self.root / "outside"
        output.mkdir()
        outside.mkdir()
        try:
            (output / "package").symlink_to(outside, target_is_directory=True)
        except OSError as exc:
            if sys.platform == "win32" and getattr(exc, "winerror", None) == 1314:
                self.skipTest(f"Directory symlink privilege unavailable: {exc}")
            raise
        with (
            patch.object(builder.platform, "machine", return_value="x86_64"),
            patch.object(builder, "build_info") as info,
        ):
            with self.assertRaisesRegex(ValueError, "发布文件目录超出"):
                builder.build("1.2.3", target, root=self.root, output_root=output)
        info.assert_not_called()
        self.assertEqual(list(outside.iterdir()), [])

    def test_build_rejects_changed_symlink_targets_before_publishing(self):
        if sys.platform != "win32":
            self.skipTest("The CI coverage job exercises the Windows package format")
        source = self.root / "source"
        (source / "packaging").mkdir(parents=True)
        (source / "packaging" / "bundle-README.txt").write_text(
            "version {{VERSION}}", encoding="utf-8"
        )
        (source / "LICENSE").write_text("license", encoding="utf-8")
        output = self.root / "output"

        def pyinstaller(_root, _work, dist, _info_path):
            executable = builder.executable_path(dist)
            executable.parent.mkdir(parents=True)
            executable.write_bytes(b"synthetic executable")

        with (
            patch.object(builder.platform, "machine", return_value="AMD64"),
            patch.object(builder, "build_info", return_value={}),
            patch.object(builder, "run_pyinstaller", side_effect=pyinstaller),
            patch.object(builder, "smoke_test", return_value={"status": "ok"}) as smoke,
            patch.object(
                builder,
                "symlink_targets",
                side_effect=[{Path("link"): Path("original")}, {}],
            ),
        ):
            with self.assertRaisesRegex(RuntimeError, "符号链接不一致"):
                builder.build("1.2.3", "windows-x64", root=source, output_root=output)
        smoke.assert_called_once()
        self.assertFalse((output / "package").exists())

    def test_cli_validates_version_and_platform(self):
        for arguments in (
            [],
            ["--tag", "v1.2.3", "--version", "1.2.4"],
            ["--version", "1.2.3"],
        ):
            with (
                patch.object(sys, "argv", ["build_bundle.py", *arguments]),
                contextlib.redirect_stderr(StringIO()),
            ):
                with self.assertRaises(SystemExit) as error:
                    builder.main()
            self.assertEqual(error.exception.code, 2)
        with (
            patch.object(
                sys,
                "argv",
                [
                    "build_bundle.py",
                    "--version",
                    "1.2.3",
                    "--platform-tag",
                    "windows-x64",
                ],
            ),
            patch.object(builder, "build") as build,
        ):
            builder.main()
        build.assert_called_once_with("1.2.3", "windows-x64", output_root=None)

    def test_bundle_script_help_runs_without_building(self):
        script = ROOT / "packaging" / "build_bundle.py"
        with (
            patch.object(sys, "argv", [str(script), "--help"]),
            contextlib.redirect_stdout(StringIO()) as output,
            self.assertRaises(SystemExit) as error,
        ):
            runpy.run_path(str(script), run_name="__main__")
        self.assertEqual(error.exception.code, 0)
        self.assertIn("--platform-tag", output.getvalue())

    def test_bundle_cli_builds_when_tag_and_version_agree(self):
        output = self.root / "output"
        with (
            patch.object(
                sys,
                "argv",
                [
                    "build_bundle.py",
                    "--tag",
                    "v1.2.3-rc.1",
                    "--version",
                    "1.2.3-rc.1",
                    "--platform-tag",
                    "windows-x64",
                    "--output-root",
                    str(output),
                ],
            ),
            patch.object(builder, "build") as build,
        ):
            builder.main()
        build.assert_called_once_with("1.2.3-rc.1", "windows-x64", output_root=output)

    def test_pyinstaller_receives_required_runtime_dependencies(self):
        pyinstaller = ModuleType("PyInstaller")
        pyinstaller.__path__ = []
        main = ModuleType("PyInstaller.__main__")
        main.run = Mock()
        pyinstaller.__main__ = main
        with patch.dict(
            sys.modules, {"PyInstaller": pyinstaller, "PyInstaller.__main__": main}
        ):
            builder.run_pyinstaller(
                self.root,
                self.root / "work",
                self.root / "dist",
                self.root / "build-info.json",
            )
        arguments = main.run.call_args.args[0]
        self.assertIn(str(self.root / "run.py"), arguments)
        self.assertIn("psychopy", arguments)
        self.assertIn("psychtoolbox", arguments)
        self.assertEqual(arguments.count("--collect-all"), 2)
        self.assertIn("--windowed", arguments)
        self.assertIn(
            f"{self.root / 'stroop_efficacy' / 'instructions.md'}{os.pathsep}stroop_efficacy",
            arguments,
        )

    def test_cli_entrypoint_validates_tag_without_building(self):
        with (
            patch.object(
                sys,
                "argv",
                ["release_common.py", "v1.2.3"],
            ),
            contextlib.redirect_stdout(StringIO()) as output,
        ):
            runpy.run_path(
                str(ROOT / "packaging" / "release_common.py"), run_name="__main__"
            )
        self.assertEqual(output.getvalue().strip(), "1.2.3")
        with (
            patch.object(sys, "argv", ["release_common.py", "unversioned"]),
            contextlib.redirect_stderr(StringIO()) as output,
            self.assertRaises(SystemExit) as error,
        ):
            release_common.main()
        self.assertEqual(error.exception.code, 2)
        self.assertIn("发布标签", output.getvalue())


if __name__ == "__main__":
    unittest.main()
