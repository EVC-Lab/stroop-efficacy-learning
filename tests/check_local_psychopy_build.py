"""Exercise Local PsychoPy validation and lightweight package construction."""

import hashlib
import json
import os
import plistlib
import runpy
import subprocess
import sys
import tarfile
import unittest
import zipfile
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "packaging"))

import build_local_psychopy as builder  # noqa: E402
import launch_local_psychopy as launcher  # noqa: E402
from stroop_efficacy import runtime, session_data  # noqa: E402


class LauncherTests(unittest.TestCase):
    def test_launcher_entrypoint_reports_environment_errors(self):
        with patch.object(runtime, "bundled_build_info", return_value=None):
            with self.assertRaises(SystemExit) as error:
                runpy.run_path(
                    str(ROOT / "packaging" / "launch_local_psychopy.py"),
                    run_name="__main__",
                )
        self.assertIn("RuntimeError", str(error.exception))
        self.assertIn("构建信息", str(error.exception))

    def test_environment_validation_and_launch(self):
        info = {
            "package_kind": "local_psychopy",
            "psychopy_version": "2026.2.5",
            "target_platform": sys.platform,
            "target_machine": "AMD64",
            "source_commit": "expected",
        }
        keyboard = SimpleNamespace(stop=unittest.mock.Mock())
        run = SimpleNamespace(
            open_timed_keyboard=unittest.mock.Mock(return_value=keyboard),
            launch_experiment=unittest.mock.Mock(),
        )
        psychopy = SimpleNamespace(__version__="2026.2.5")
        qtcore = SimpleNamespace(PYQT_VERSION_STR="6.12.1", QT_VERSION_STR="6.12.1")
        with (
            patch.object(runtime, "bundled_build_info", return_value=info),
            patch.object(
                session_data, "code_version", return_value=("expected", "", {})
            ),
            patch.object(launcher.platform, "machine", return_value="x86_64"),
            patch.object(sys, "version_info", (3, 11, 0)),
            patch.dict(
                sys.modules,
                {
                    "psychopy": psychopy,
                    "run": run,
                    "psychtoolbox": SimpleNamespace(__version__="3.0.19.14"),
                    "PyQt6": SimpleNamespace(QtCore=qtcore),
                    "PyQt6.QtCore": qtcore,
                },
            ),
        ):
            with patch.object(
                sys, "argv", ["launch_local_psychopy.py", "--check-environment"]
            ):
                launcher.launch()
            keyboard.stop.assert_called_once()
            run.launch_experiment.assert_not_called()
            with patch.object(sys, "argv", ["launch_local_psychopy.py"]):
                launcher.launch()
            run.launch_experiment.assert_called_once()

            psychopy.__version__ = "2099.1.0"
            with (
                patch.object(sys, "version_info", (3, 10, 11)),
                patch.object(sys, "argv", ["launch_local_psychopy.py"]),
            ):
                launcher.launch()
            self.assertEqual(run.launch_experiment.call_count, 2)
            with patch.object(
                session_data, "code_version", return_value=("modified", "", {})
            ):
                with self.assertRaisesRegex(RuntimeError, "实验代码"):
                    launcher.launch()
            with patch.object(launcher.platform, "machine", return_value="arm64"):
                with self.assertRaisesRegex(RuntimeError, "64 位 Python"):
                    launcher.launch()
            with patch.object(sys, "maxsize", 2**31 - 1):
                with self.assertRaisesRegex(RuntimeError, "64 位 Python"):
                    launcher.launch()
            with patch.object(runtime, "bundled_build_info", return_value=None):
                with self.assertRaisesRegex(RuntimeError, "构建信息"):
                    launcher.launch()


def probe_report(executable, *, status=0, stderr=b""):
    stdout = json.dumps(
        {
            "executable": str(executable),
            "python": "3.11.13",
            "psychopy": "2026.2.5",
            "pyqt6": "6.12.1",
            "qt": "6.12.1",
            "psychtoolbox": "3.0.19.14",
        }
    ).encode()
    return SimpleNamespace(returncode=status, stderr=stderr, stdout=stdout)


def automatic_probe_python(root, version="2026.2.5"):
    return (
        root
        / "CI PsychoPy 环境"
        / "psychopy4"
        / ".python"
        / version
        / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
    )


class LocalPsychoPyBuildTests(unittest.TestCase):
    def setUp(self):
        self.temporary = TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)

    def test_platform_specific_matrix_and_advisory_fallback(self):
        info = {"target_platform": "win32"}
        windows = builder.runtime_matrix(info)
        other = builder.runtime_matrix(
            {
                "target_platform": "linux",
                "python_version": "3.11.13",
                "psychopy_version": "2026.2.5",
            }
        )
        with patch.object(runtime, "bundle_root", return_value=self.root):
            matches = runtime.local_psychopy_in_matrix
            matrix = self.root / "local-psychopy-matrix.json"
            self.assertFalse(matches("3.10.11", "2026.2.5"))
            for broken in (
                "{",
                "[]",
                "{}",
                '{"python":"3.10"}',
                '{"python":[],"psychopy":"2026.2.5"}',
            ):
                matrix.write_text(broken, encoding="utf-8")
                self.assertFalse(matches("3.10.11", "2026.2.5"))
            matrix.write_text(json.dumps(windows), encoding="utf-8")
            self.assertTrue(matches("3.10.11", "2026.2.5"))
            self.assertTrue(matches("3.11.3", "2026.2.4"))
            self.assertFalse(matches("3.10.11", "2099.1.0"))
            self.assertFalse(matches("3.99.0", "2026.2.5"))
            matrix.write_text(json.dumps(other), encoding="utf-8")
            self.assertFalse(matches("3.10.11", "2026.2.5"))
            self.assertTrue(matches("3.11.0", "2026.2.5"))

    def test_download_digest_and_libfuse_notices(self):
        data = b"fixture"
        destination = self.root / "download"
        digest = hashlib.sha256(data).hexdigest()
        with patch.object(builder, "urlopen", return_value=BytesIO(data)):
            builder.download_verified(destination, "https://example.invalid", digest)
        self.assertEqual(destination.read_bytes(), data)
        with patch.object(builder, "urlopen", return_value=BytesIO(data)):
            with self.assertRaisesRegex(RuntimeError, "摘要"):
                builder.download_verified(
                    destination, "https://example.invalid", "0" * 64
                )

        with tarfile.open(self.root / "fuse-3.15.0.tar.xz", "w:xz") as archive:
            for name in ("LGPL2.txt", "LICENSE", "AUTHORS"):
                content = name.encode()
                entry = tarfile.TarInfo(f"fuse-3.15.0/{name}")
                entry.size = len(content)
                archive.addfile(entry, BytesIO(content))
        self.assertEqual(
            dict(builder.libfuse_notices(self.root)),
            {
                f"libfuse-{name}": name.encode()
                for name in ("LGPL2.txt", "LICENSE", "AUTHORS")
            },
        )

    def test_build_cli_rejects_invalid_release_tag(self):
        output = self.root / "output"
        with patch.object(
            sys,
            "argv",
            [
                "build_local_psychopy.py",
                "--tag",
                "invalid",
                "--platform-tag",
                "windows-x64",
                "--output-root",
                str(output),
            ],
        ):
            with self.assertRaisesRegex(ValueError, "发布标签"):
                runpy.run_path(
                    str(ROOT / "packaging" / "build_local_psychopy.py"),
                    run_name="__main__",
                )
        self.assertFalse(output.exists())

    def test_build_dispatches_supported_macos_and_linux_targets(self):
        for system, machine, tag in (
            ("darwin", "x86_64", "macos-x64"),
            ("darwin", "AArch64", "macos-arm64"),
            ("linux", "x86_64", "linux-x64"),
        ):
            with self.subTest(tag=tag):
                info = {
                    "package_kind": "local_psychopy",
                    "psychopy_version": "2026.2.5",
                    "module_sha256": {},
                    "target_platform": system,
                    "python_version": "3.11.13",
                }

                def build(_payload, artifact, _work, *_args):
                    artifact.write_bytes(b"synthetic launcher")

                with (
                    patch.object(sys, "platform", system),
                    patch.object(builder.platform, "machine", return_value=machine),
                    patch.object(builder, "build_info", return_value=info),
                    patch.object(builder, "build_macos", side_effect=build) as mac,
                    patch.object(builder, "build_linux", side_effect=build) as linux,
                    patch.object(
                        builder,
                        "check_artifact",
                        side_effect=lambda _artifact, metadata, _work: metadata,
                    ),
                ):
                    artifact = builder.build("v1.2.3", tag, self.root / tag)
                self.assertEqual(artifact.read_bytes(), b"synthetic launcher")
                (mac if system == "darwin" else linux).assert_called_once()

    @unittest.skipUnless(sys.platform == "win32", "Windows Local PsychoPy launcher")
    def test_windows_launcher_reports_missing_interpreter_in_utf8(self):
        payload = self.root / "payload"
        payload.mkdir()
        (payload / "build-info.json").write_text(
            json.dumps({"psychopy_version": "2026.2.5"}), encoding="utf-8"
        )
        launcher = self.root / "local-psychopy.exe"
        builder.build_windows(payload, launcher, self.root)
        missing = self.root / "缺失环境" / "python.exe"
        result = subprocess.run(
            [str(launcher), "--check-environment", str(missing)],
            capture_output=True,
            timeout=30,
        )
        self.assertEqual(result.returncode, 1)
        self.assertIn(str(missing), result.stderr.decode("utf-8"))

    def test_platform_builders_prepare_payload(self):
        payload = self.root / "payload"
        payload.mkdir()
        (payload / "run.py").write_text("fixture", encoding="utf-8")
        assets = payload / "assets"
        assets.mkdir()
        (assets / "fixture.txt").write_text("asset", encoding="utf-8")
        work = self.root / "work"
        work.mkdir()
        artifact = self.root / "artifact"
        with (
            patch.object(builder.subprocess, "run") as command,
            patch.dict(os.environ, {"WINDIR": str(self.root)}),
        ):
            builder.build_windows(payload, artifact, work)
            with zipfile.ZipFile(work / "payload.zip") as archive:
                self.assertEqual(archive.read("run.py"), b"fixture")
                self.assertEqual(archive.read("assets/fixture.txt"), b"asset")
            self.assertIn(f"/out:{artifact}", command.call_args.args[0])

            builder.build_macos(payload, artifact, work, "1.2.3-rc.1")
            contents = work / "disk-image" / f"{builder.APP_NAME}.app" / "Contents"
            self.assertEqual((contents / "Resources" / "run.py").read_text(), "fixture")
            plist = plistlib.loads((contents / "Info.plist").read_bytes())
            self.assertEqual(plist["CFBundleVersion"], "1.2.3")
            self.assertEqual(
                plist["CFBundleIdentifier"],
                "org.evc-lab.stroop-efficacy-learning.local-psychopy",
            )
            self.assertNotIn(
                b"\r\n", (contents / "MacOS" / builder.LAUNCHER_NAME).read_bytes()
            )

            def download(destination, _url, _digest):
                destination.write_bytes(b"fixture")

            with (
                patch.object(builder, "download_verified", side_effect=download),
                patch.object(
                    builder,
                    "libfuse_notices",
                    return_value=[("libfuse-LICENSE", b"license")],
                ),
            ):
                builder.build_linux(payload, artifact, work)
            app = work / f"{builder.APP_NAME}.AppDir"
            self.assertEqual((app / "payload" / "run.py").read_text(), "fixture")
            desktop = (app / "stroop-local-psychopy.desktop").read_text(
                encoding="utf-8"
            )
            self.assertIn("Icon=stroop-local-psychopy", desktop.splitlines())
            self.assertTrue((app / "stroop-local-psychopy.svg").is_file())
            self.assertEqual(
                (app / builder.APPIMAGE_NOTICES / "libfuse-LICENSE").read_bytes(),
                b"license",
            )
            self.assertEqual(command.call_args.kwargs["env"]["ARCH"], "x86_64")

    def test_build_writes_checked_artifacts(self):
        source = self.root / "source"
        (source / "packaging").mkdir(parents=True)
        (source / "stroop_efficacy").mkdir()
        (source / "run.py").write_text("entry", encoding="utf-8")
        (source / "stroop_efficacy" / "sample.py").write_text(
            "module", encoding="utf-8"
        )
        (source / "packaging" / "launch_local_psychopy.py").write_text(
            "launcher", encoding="utf-8"
        )
        (source / "packaging" / "local-psychopy-windows.json").write_text(
            '{"python":["3.11"],"psychopy":["2026.2.5"]}', encoding="utf-8"
        )
        (source / "LICENSE").write_text("license", encoding="utf-8")
        (source / "stroop_efficacy" / "instructions.md").write_text(
            "instruction fixture", encoding="utf-8"
        )
        modules = {
            "stroop_efficacy/sample.py": "fixture",
            "stroop_efficacy/instructions.md": "fixture",
        }
        target = next(
            tag
            for tag, (system, arch) in builder.PLATFORM_TAGS.items()
            if system == sys.platform and arch == "x64"
        )

        def fake_build(payload, artifact, _work, *args):
            self.assertEqual((payload / "run.py").read_text(), "entry")
            self.assertEqual(
                (payload / "launch_local_psychopy.py").read_text(), "launcher"
            )
            self.assertEqual(
                (payload / "stroop_efficacy" / "instructions.md").read_text(),
                "instruction fixture",
            )
            packaged_matrix = json.loads(
                (payload / "local-psychopy-matrix.json").read_text(encoding="utf-8")
            )
            self.assertEqual(packaged_matrix["psychopy"], ["2026.2.5"])
            self.assertEqual(
                (payload / "psychopy-version.txt").read_text(), "2026.2.5\n"
            )
            self.assertEqual(
                json.loads((payload / "build-info.json").read_text(encoding="utf-8"))[
                    "package_kind"
                ],
                "local_psychopy",
            )
            artifact.write_bytes(b"checked artifact")

        with (
            patch.object(builder, "ROOT", source),
            patch.object(sys, "path", list(sys.path)),
            patch.object(
                session_data, "code_version", return_value=("abc123", "entry", modules)
            ),
            patch.object(builder.subprocess, "check_output", return_value=""),
            # The lightweight build must not depend on PyInstaller metadata.
            patch(
                "importlib.metadata.version",
                side_effect={"psychopy": "2026.2.5"}.__getitem__,
            ),
            patch.object(builder.platform, "machine", return_value="AMD64"),
            patch.object(builder, "build_windows", side_effect=fake_build),
            patch.object(builder, "build_macos", side_effect=fake_build),
            patch.object(builder, "build_linux", side_effect=fake_build),
            patch.object(
                builder,
                "check_artifact",
                side_effect=lambda _artifact, metadata, _work: metadata,
            ),
        ):
            artifact = builder.build("v1.2.3", target, self.root / "output")
        digest = hashlib.sha256(b"checked artifact").hexdigest()
        self.assertEqual(artifact.read_bytes(), b"checked artifact")
        self.assertEqual(
            artifact.with_name(artifact.name + ".sha256").read_text(),
            f"{digest}  {artifact.name}\n",
        )
        proof = json.loads(
            artifact.with_name(artifact.name + ".build.json").read_text(
                encoding="utf-8"
            )
        )
        self.assertEqual(proof["sha256"], digest)
        self.assertEqual(proof["build_info"]["package_kind"], "local_psychopy")
        self.assertEqual(proof["build_info"]["target_machine"], "AMD64")
        self.assertNotIn("pyinstaller_version", proof["build_info"])

    def test_application_checks_missing_and_valid_environments(self):
        info = {"python_version": "3.11.13", "psychopy_version": "2026.2.5"}
        launcher_path = self.root / "launcher"
        calls = []

        def run(command, **kwargs):
            calls.append(command)
            if command[1:3] == ["-m", "venv"]:
                (Path(command[-1]) / "site-packages").mkdir(parents=True)
                return SimpleNamespace(returncode=0)
            if len(calls) == 1 or "不存在的环境" in command[-1]:
                return SimpleNamespace(returncode=1, stderr=b"")
            return probe_report(
                command[-1] if len(command) == 3 else automatic_probe_python(self.root)
            )

        with (
            patch.object(
                builder.subprocess,
                "check_output",
                return_value=json.dumps(info).encode(),
            ),
            patch.object(builder.subprocess, "run", side_effect=run),
            patch.object(
                builder.sysconfig, "get_path", return_value="ci-site-packages"
            ),
        ):
            self.assertEqual(
                builder.check_application(launcher_path, info, self.root), info
            )
        pth = (
            self.root
            / "CI PsychoPy 环境"
            / "psychopy4"
            / ".python"
            / "2026.2.5"
            / "site-packages"
            / "ci-dependencies.pth"
        )
        self.assertEqual(pth.read_text(), "ci-site-packages\n")
        self.assertEqual(
            calls[-2], [str(launcher_path), "--check-environment", sys.executable]
        )

        with patch.object(builder.subprocess, "check_output", return_value=b"{}"):
            with self.assertRaisesRegex(RuntimeError, "构建信息"):
                builder.check_application(launcher_path, info, self.root)
        with (
            patch.object(
                builder.subprocess,
                "check_output",
                return_value=json.dumps(info).encode(),
            ),
            patch.object(
                builder.subprocess, "run", return_value=SimpleNamespace(returncode=0)
            ),
        ):
            with self.assertRaisesRegex(RuntimeError, "缺少默认环境"):
                builder.check_application(launcher_path, info, self.root)

    def test_application_rejects_failed_configured_environment(self):
        info = {"python_version": "3.11.13", "psychopy_version": "2026.2.5"}

        def run(command, **_kwargs):
            if command[1:3] == ["-m", "venv"]:
                (Path(command[-1]) / "site-packages").mkdir(parents=True)
                return SimpleNamespace(returncode=0)
            if len(command) == 2:
                return SimpleNamespace(returncode=1, stderr=b"")
            return SimpleNamespace(returncode=1, stderr=b"invalid interpreter")

        # Fail only the explicitly selected interpreter, after the default succeeds.
        def run_with_failure(command, **kwargs):
            if command[1:] == ["--check-environment"]:
                run_with_failure.calls += 1
                return probe_report(
                    automatic_probe_python(self.root),
                    status=1 if run_with_failure.calls == 1 else 0,
                )
            return run(command, **kwargs)

        run_with_failure.calls = 0
        with (
            patch.object(
                builder.subprocess,
                "check_output",
                return_value=json.dumps(info).encode(),
            ),
            patch.object(builder.subprocess, "run", side_effect=run_with_failure),
            patch.object(
                builder.sysconfig, "get_path", return_value="ci-site-packages"
            ),
        ):
            with self.assertRaisesRegex(RuntimeError, "invalid interpreter"):
                builder.check_application(self.root / "launcher", info, self.root)

    def test_application_rejects_unexpected_interpreter_and_silent_fallback(self):
        info = {"python_version": "3.11.13", "psychopy_version": "2026.2.5"}
        for expected in ("没有报告预期", "不应回退"):
            with self.subTest(expected=expected):

                def run(command, **kwargs):
                    if command[1:3] == ["-m", "venv"]:
                        (Path(command[-1]) / "site-packages").mkdir(
                            parents=True, exist_ok=True
                        )
                        return SimpleNamespace(returncode=0)
                    if len(command) == 2 and len(calls) == 0:
                        calls.append(command)
                        return SimpleNamespace(returncode=1, stderr=b"")
                    chosen = (
                        command[-1]
                        if len(command) == 3
                        else automatic_probe_python(self.root)
                    )
                    if expected == "没有报告预期":
                        chosen = self.root / "wrong-python"
                    return probe_report(chosen)

                calls = []
                with (
                    patch.object(
                        builder.subprocess,
                        "check_output",
                        return_value=json.dumps(info).encode(),
                    ),
                    patch.object(builder.subprocess, "run", side_effect=run),
                    patch.object(
                        builder.sysconfig, "get_path", return_value="ci-site-packages"
                    ),
                    self.assertRaisesRegex(RuntimeError, expected),
                ):
                    builder.check_application(self.root / "launcher", info, self.root)

    def test_appimage_notice_integrity(self):
        notices = self.root / "squashfs-root" / builder.APPIMAGE_NOTICES
        notices.mkdir(parents=True)
        source = notices / "source.tar"
        source.write_bytes(b"source")
        notice = notices / "libfuse-LICENSE"
        notice.write_bytes(b"license")
        sources = {
            "source.tar": (
                "https://example.invalid",
                hashlib.sha256(b"source").hexdigest(),
            )
        }
        with (
            patch.object(builder, "APPIMAGE_SOURCES", sources),
            patch.object(
                builder,
                "libfuse_notices",
                return_value=[("libfuse-LICENSE", b"license")],
            ),
            patch.object(builder.subprocess, "run"),
        ):
            builder.check_appimage_notices(self.root / "package.AppImage", self.root)
            source.write_bytes(b"modified")
            with self.assertRaisesRegex(RuntimeError, "源码摘要"):
                builder.check_appimage_notices(
                    self.root / "package.AppImage", self.root
                )
            source.write_bytes(b"source")
            notice.write_bytes(b"modified")
            with self.assertRaisesRegex(RuntimeError, "许可文件"):
                builder.check_appimage_notices(
                    self.root / "package.AppImage", self.root
                )

    def test_macos_disk_image_is_detached_after_failure(self):
        artifact = self.root / "package.dmg"
        work = self.root / "build"
        work.mkdir()
        with (
            patch.object(sys, "platform", "darwin"),
            patch.object(builder.subprocess, "run") as command,
            patch.object(
                builder,
                "check_application",
                side_effect=RuntimeError("invalid package"),
            ),
        ):
            with self.assertRaisesRegex(RuntimeError, "invalid package"):
                builder.check_artifact(artifact, {}, work)
        self.assertEqual(command.call_count, 2)
        attach = command.call_args_list[0].args[0]
        mount = Path(attach[-1])
        self.assertEqual(mount.parent, self.root)
        self.assertEqual(command.call_args.args[0], ["hdiutil", "detach", str(mount)])
        self.assertFalse(mount.exists())

    def test_macos_artifact_retries_busy_detach_and_keeps_report(self):
        work = self.root / "build"
        work.mkdir()
        busy = subprocess.CalledProcessError(
            16, "detach", stderr="hdiutil: detach failed - Resource busy\n"
        )
        with (
            patch.object(sys, "platform", "darwin"),
            patch.object(
                builder.subprocess, "run", side_effect=[None, busy, busy, busy, None]
            ) as command,
            patch.object(builder, "sleep") as wait,
            patch.object(builder, "check_application", return_value={"verified": True}),
        ):
            result = builder.check_artifact(self.root / "package.dmg", {}, work)
        mount = Path(command.call_args_list[0].args[0][-1])
        detach = ["hdiutil", "detach", str(mount)]
        self.assertFalse(mount.exists())
        self.assertEqual(result, {"verified": True})
        self.assertEqual(
            [call.args[0] for call in command.call_args_list[1:]], [detach] * 4
        )
        self.assertEqual(
            [call.args for call in wait.call_args_list], [(1,), (2,), (4,)]
        )

    def test_macos_busy_detach_stops_after_four_attempts(self):
        mount = self.root / "disk"
        busy = subprocess.CalledProcessError(16, "detach", stderr="Resource busy")
        with (
            patch.object(builder.subprocess, "run", side_effect=busy) as command,
            patch.object(builder, "sleep") as wait,
        ):
            with self.assertRaisesRegex(RuntimeError, "exit 16.*Resource busy"):
                builder.detach_disk_image(mount)
        self.assertEqual(command.call_count, 4)
        self.assertEqual(wait.call_count, 3)

    def test_macos_detach_does_not_retry_other_errors(self):
        mount = self.root / "disk"
        for code, detail in ((16, "Permission denied"), (1, "Resource busy")):
            error = subprocess.CalledProcessError(code, "detach", stderr=detail)
            with (
                self.subTest(code=code, detail=detail),
                patch.object(builder.subprocess, "run", side_effect=error) as command,
                patch.object(builder, "sleep") as wait,
            ):
                with self.assertRaisesRegex(RuntimeError, detail):
                    builder.detach_disk_image(mount)
                command.assert_called_once()
                wait.assert_not_called()

    def test_macos_detach_failure_keeps_original_check_error(self):
        original_cause = ValueError("environment report mismatch")

        def reject_package(launcher, *_):
            (launcher.parents[3] / "mounted-content").touch()
            raise RuntimeError("invalid package") from original_cause

        detach_error = subprocess.CalledProcessError(
            1, "detach", stderr="Permission denied"
        )
        with (
            patch.object(sys, "platform", "darwin"),
            patch.object(
                builder.subprocess, "run", side_effect=[None, detach_error]
            ) as command,
            patch.object(builder, "check_application", side_effect=reject_package),
        ):
            with self.assertRaises(RuntimeError) as raised:
                with TemporaryDirectory(dir=self.root) as directory:
                    work = Path(directory)
                    builder.check_artifact(work / "package.dmg", {}, work)
        mount = Path(command.call_args.args[0][-1])
        self.assertFalse(work.exists())
        self.assertEqual(mount.parent, self.root)
        self.assertTrue((mount / "mounted-content").exists())
        self.assertEqual(str(raised.exception), "invalid package")
        self.assertIs(raised.exception.__cause__, original_cause)
        self.assertIn("Permission denied", raised.exception.__notes__[0])

    def test_macos_attach_failure_only_removes_an_empty_mount_point(self):
        work = self.root / "build"
        work.mkdir()
        for mounted in (False, True):

            def fail_attach(command, **_):
                mount = Path(command[-1])
                if mounted:
                    (mount / "mounted-content").touch()
                raise subprocess.TimeoutExpired(command, 90)

            with (
                self.subTest(mounted=mounted),
                patch.object(sys, "platform", "darwin"),
                patch.object(builder.subprocess, "run", side_effect=fail_attach),
                self.assertRaises(subprocess.TimeoutExpired) as raised,
            ):
                builder.check_artifact(work / "package.dmg", {}, work)
            mount = Path(raised.exception.cmd[-1])
            self.assertEqual(mount.exists(), mounted)
            if mounted:
                self.assertTrue((mount / "mounted-content").exists())
                self.assertIn(str(mount), raised.exception.__notes__[0])

    def test_linux_artifact_checks_notices_before_launcher(self):
        artifact = self.root / "package.AppImage"
        with (
            patch.object(sys, "platform", "linux"),
            patch.object(builder, "check_appimage_notices") as notices,
            patch.object(
                builder, "check_application", return_value={"verified": True}
            ) as application,
        ):
            result = builder.check_artifact(artifact, {"verified": True}, self.root)
        notices.assert_called_once_with(artifact, self.root)
        application.assert_called_once_with(artifact, {"verified": True}, self.root)
        self.assertEqual(result, {"verified": True})

    def test_rejects_wrong_build_platform(self):
        with patch.object(
            builder.platform, "machine", return_value="not-a-supported-arch"
        ):
            with self.assertRaisesRegex(RuntimeError, "构建环境"):
                builder.build("v1.2.3", "windows-x64", self.root / "output")
        self.assertFalse((self.root / "output").exists())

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
            patch.object(builder, "build_info", return_value={}),
            patch.object(builder, "build_windows") as windows,
            patch.object(builder, "build_macos") as macos,
            patch.object(builder, "build_linux") as linux,
        ):
            with self.assertRaisesRegex(RuntimeError, "发布文件目录超出"):
                builder.build("v1.2.3", target, output)
        for build in (windows, macos, linux):
            build.assert_not_called()
        self.assertEqual(list(outside.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
