"""Offline discovery checks using isolated profiles and synthetic runtimes."""

import io
import json
import os
import platform
import runpy
import shlex
import shutil
import subprocess
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "packaging"))

import build_local_psychopy as builder  # noqa: E402
from stroop_efficacy import runtime, session_data  # noqa: E402

VERSION = "2026.2.5"
WINDOWS = sys.platform == "win32"


class ProbeTests(unittest.TestCase):
    def test_actual_interpreter_report_and_missing_dependency(self):
        info = {
            "package_kind": "local_psychopy",
            "psychopy_version": VERSION,
            "target_platform": sys.platform,
            "target_machine": builder.platform.machine(),
            "source_commit": "synthetic",
        }
        script = str(ROOT / "packaging" / "launch_local_psychopy.py")
        modules = {
            "psychopy": SimpleNamespace(__version__=VERSION),
            "psychtoolbox": SimpleNamespace(__version__="3.0.19.14"),
            "PyQt6": SimpleNamespace(
                QtCore=SimpleNamespace(
                    PYQT_VERSION_STR="6.12.1", qVersion=lambda: "6.12.0"
                )
            ),
            "run": SimpleNamespace(
                launch_experiment=lambda: None,
                open_timed_keyboard=lambda: SimpleNamespace(stop=lambda: None),
            ),
        }
        output = io.StringIO()
        with (
            patch.object(runtime, "bundled_build_info", return_value=info),
            patch.object(
                session_data, "code_version", return_value=("synthetic", "", {})
            ),
            patch.dict(sys.modules, modules),
            patch.object(sys, "argv", [script, "--check-environment"]),
            redirect_stdout(output),
        ):
            runpy.run_path(script, run_name="__main__")
            report = json.loads(output.getvalue().strip().removeprefix("STROOP_ENV="))
            self.assertEqual(report["executable"], sys.executable)
            self.assertEqual(report["qt"], "6.12.0")
            self.assertEqual(report["pyqt6"], "6.12.1")
            self.assertEqual(report["psychtoolbox"], "3.0.19.14")
            self.assertEqual(report["psychopy"], VERSION)
            self.assertEqual(report["python"], platform.python_version())
            self.assertIs(report["in_ci_matrix"], False)
            with TemporaryDirectory() as directory:
                result = Path(directory) / "report.json"
                with patch.object(
                    sys, "argv", [script, "--check-environment", str(result)]
                ):
                    runpy.run_path(script, run_name="__main__")
                self.assertEqual(json.loads(result.read_text(encoding="utf-8")), report)
            with patch.object(sys, "argv", [script]):
                runpy.run_path(script, run_name="__main__")
            with patch.dict(sys.modules, {"psychtoolbox": None}):
                with self.assertRaisesRegex(SystemExit, "缺少运行依赖：psychtoolbox"):
                    runpy.run_path(script, run_name="__main__")


# Exercise the actual compiled EXE / POSIX shell, without starting an experiment.
# Real Qt/PTB probes are run separately on the packaged release matrix.
PROBE = """
import json, os, subprocess, sys
from pathlib import Path

exe = Path(sys.executable)
checking = sys.argv[1:2] == ["--check-environment"]
if (exe.parent / "incompatible").exists():
    sys.exit("incompatible PsychoPy")
if (exe.parent / "inherited-output").exists():
    helper = '''
import os, time
from pathlib import Path
stop = Path(os.environ["SYNTHETIC_STOP"])
for _ in range(600):
    if stop.exists():
        break
    time.sleep(0.1)
'''
    child = subprocess.Popen([sys.executable, "-c", helper])
    Path(os.environ["SYNTHETIC_CHILD"]).write_text(str(child.pid), encoding="ascii")
    if (exe.parent / "inherited-failure").exists():
        sys.exit("synthetic probe error")
if (exe.parent / "hang").exists():
    import time
    time.sleep(90)
if (exe.parent / "noisy").exists():
    for _ in range(256):
        os.write(2, b"O" * 16384)
    scratch = Path(os.environ["TMPDIR"])
    sizes = [p.stat().st_size for p in scratch.rglob("*") if p.is_file()]
    print("\\nsize:" + str(max(sizes, default=0)), file=sys.stderr)
    if not checking:
        sys.exit("synthetic launch error")
if (exe.parent / "silent").exists():
    sys.exit(0)
if checking:
    report = json.dumps({"executable": sys.executable})
    invalid = exe.parent / "invalid-report"
    if invalid.is_file():
        report = invalid.read_text(encoding="utf-8")
    Path(sys.argv[2]).write_text(report, encoding="utf-8")
    if (exe.parent / "late-noise").exists():
        os.write(1, b"N" * 131072)
else:
    if (exe.parent / "pause-launch").exists():
        import signal
        helper = "import os, signal, sys, time; time.sleep(0.5); os.kill(int(sys.argv[1]), signal.SIGCONT)"
        subprocess.Popen([sys.executable, "-c", helper, str(os.getpid())])
        os.kill(os.getpid(), signal.SIGSTOP)
    if (exe.parent / "held-error").exists():
        subprocess.Popen([sys.executable, "-c", "import time; time.sleep(4)"])
        sys.exit("synthetic held launch error")
    Path(os.environ["SYNTHETIC_LAUNCH"]).write_text(str(exe), encoding="utf-8")
"""


@unittest.skipUnless(
    WINDOWS or sys.platform in {"darwin", "linux"}, "supported packaged launcher"
)
class LocalDiscoveryTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.profile = self.root / "本机 环境"
        self.versions = self.profile / "psychopy4" / ".python"
        self.cache = (
            self.profile / "EVC-Lab/stroop-efficacy-learning/local-psychopy.txt"
        )
        self.launched = self.root / "launched.txt"
        self.child = self.root / "child.txt"
        self.addCleanup(self.stop_fixture_child)
        self.scratch = self.root / "scratch"
        self.scratch.mkdir()
        bin_dir = self.root / "bin"
        bin_dir.mkdir()
        if sys.platform == "darwin":
            contents = self.root / "Local PsychoPy.app/Contents"
            self.launcher = contents / "MacOS" / builder.LAUNCHER_NAME
            self.launcher.parent.mkdir(parents=True)
            payload = contents / "Resources"
        else:
            self.launcher = self.root / ("test.exe" if WINDOWS else "AppRun")
            payload = self.root / "payload"
        if not WINDOWS:
            # Keep the failed-launch assertion headless on GitHub runners.
            command = "osascript" if sys.platform == "darwin" else "notify-send"
            dialog = bin_dir / command
            dialog.write_text("#!/bin/sh\nexit 0\n", encoding="ascii")
            dialog.chmod(0o755)
        self.path = str(bin_dir) + os.pathsep + os.environ.get("PATH", "")
        payload.mkdir()
        (payload / "launch_local_psychopy.py").write_text(PROBE, encoding="utf-8")
        (payload / "build-info.json").write_text(
            json.dumps({"psychopy_version": VERSION}), encoding="utf-8"
        )
        (payload / "psychopy-version.txt").write_text(VERSION, encoding="ascii")
        self.payload = payload
        self.build_launcher()

    def build_launcher(self):
        if WINDOWS:
            builder.build_windows(self.payload, self.launcher, self.root)
        else:
            builder.copy_shell_launcher(self.launcher)

    def invoke(self, *args, status=0):
        result = subprocess.run(
            [str(self.launcher), *map(str, args)],
            cwd=self.root,
            env={
                **os.environ,
                "STROOP_LOCAL_PSYCHOPY_APPDATA_DIR": str(self.profile),
                "SYNTHETIC_LAUNCH": str(self.launched),
                "SYNTHETIC_CHILD": str(self.child),
                "SYNTHETIC_STOP": str(self.root / "stop"),
                "TMPDIR": str(self.scratch),
                "PATH": self.path,
                "DISPLAY": "",
                "WAYLAND_DISPLAY": "",
            },
            encoding="utf-8",
            capture_output=True,
            timeout=30,
        )
        self.assertEqual(
            result.returncode,
            status,
            f"{args!r}: stdout={result.stdout!r}; stderr={result.stderr!r}",
        )
        return result

    def probe(self, *args):
        result = self.invoke("--check-environment", *args)
        try:
            report = json.loads(result.stdout)
        except json.JSONDecodeError as exc:
            raise AssertionError(
                f"Invalid environment report (exit {result.returncode}): "
                f"stdout={result.stdout!r}; stderr={result.stderr!r}"
            ) from exc
        return Path(report["executable"])

    def venv(self, folder):
        subprocess.run(
            [sys.executable, "-m", "venv", "--without-pip", str(folder)],
            check=True,
            timeout=30,
        )
        return folder / ("Scripts/python.exe" if WINDOWS else "bin/python")

    def test_fixed_order_revalidation_and_explicit_choice(self):
        other = self.venv(self.root / "custom")
        self.assertFalse(self.cache.exists())
        self.invoke("--check-environment", status=1)
        current = self.venv(self.versions / "current")
        self.assertEqual(self.probe(), current)
        preferred = self.venv(self.versions / VERSION)
        self.assertEqual(self.probe(), preferred)
        self.assertFalse(self.cache.exists())
        invalid = preferred.parent / "incompatible"
        invalid.touch()
        self.assertEqual(self.probe(), current)
        for flag in ("--check-environment", "--python"):
            result = self.invoke(flag, preferred, status=1)
            self.assertIn("incompatible PsychoPy", result.stderr)
            self.assertIn(str(preferred), result.stderr)
        self.assertFalse(self.launched.exists())
        invalid.rename(preferred.parent / "silent")
        self.assertEqual(self.probe(), current)
        self.invoke("--python", other)
        self.assertEqual(Path(self.launched.read_text(encoding="utf-8")), other)
        self.assertEqual(self.probe(), other)
        self.assertEqual(self.probe(current), current)
        self.assertEqual(Path(self.cache.read_text(encoding="utf-8").strip()), other)
        (other.parent / "incompatible").touch()
        self.assertEqual(self.probe(), current)
        self.invoke("--check-environment", "python", status=1)
        self.invoke("--check-environment", other, current, status=2)

    def test_real_probe_excludes_plain_and_incomplete_environments(self):
        payload = self.payload
        shutil.copyfile(
            ROOT / "packaging" / "launch_local_psychopy.py",
            payload / "launch_local_psychopy.py",
        )
        info = {
            "package_kind": "local_psychopy",
            "psychopy_version": VERSION,
            "target_platform": sys.platform,
            "target_machine": builder.platform.machine(),
            "source_commit": "fixture",
        }
        (payload / "build-info.json").write_text(json.dumps(info), encoding="utf-8")
        package = payload / "stroop_efficacy"
        package.mkdir()
        (package / "__init__.py").touch()
        shutil.copyfile(
            ROOT / "stroop_efficacy" / "package_metadata.py",
            package / "package_metadata.py",
        )
        (package / "runtime.py").write_text(
            "import json\nfrom pathlib import Path\n"
            "def local_psychopy_in_matrix(python, psychopy): return False\n"
            "def bundled_build_info(required):\n"
            "    return json.loads((Path(__file__).parents[1] / 'build-info.json').read_text())\n",
            encoding="utf-8",
        )
        (package / "session_data.py").write_text(
            "def code_version(entrypoint): return ('fixture', '', {})\n",
            encoding="utf-8",
        )
        (payload / "run.py").write_text(
            "import psychopy\nfrom PyQt6 import QtCore\nimport psychtoolbox\n"
            "def open_timed_keyboard(): return psychtoolbox.open_keyboard()\n"
            "def launch_experiment(): raise AssertionError('must not launch')\n",
            encoding="utf-8",
        )
        self.build_launcher()

        def site_packages(root):
            relative = (
                "Lib/site-packages"
                if WINDOWS
                else f"lib/python{sys.version_info.major}.{sys.version_info.minor}/site-packages"
            )
            return root / relative

        bad_root = self.versions / VERSION
        good_root = self.versions / "current"
        bad = self.venv(bad_root)
        good = self.venv(good_root)

        def install_qt(root):
            packages = site_packages(root)
            packages.mkdir(parents=True, exist_ok=True)
            (packages / "PyQt6").mkdir()
            (packages / "PyQt6" / "__init__.py").touch()
            (packages / "PyQt6" / "QtCore.py").write_text(
                "PYQT_VERSION_STR = '6.12.1'\ndef qVersion(): return '6.12.0'\n",
                encoding="utf-8",
            )

        install_qt(good_root)
        good_site = site_packages(good_root)
        (good_site / "psychopy.py").write_text(
            "__version__ = '2099.1.0'\n", encoding="utf-8"
        )
        (good_site / "psychtoolbox.py").write_text(
            "import atexit, os\n"
            "__version__ = '3.0.19.14'\n"
            "class SyntheticKeyboard:\n"
            "    def stop(self): atexit.register(os.write, 1, b'L' * 131072)\n"
            "def open_keyboard(): return SyntheticKeyboard()\n",
            encoding="utf-8",
        )

        self.assertIn(
            "psychopy", self.invoke("--check-environment", bad, status=1).stderr
        )
        self.assertEqual(self.probe(), good)
        psychopy = site_packages(bad_root) / "psychopy.py"
        psychopy.write_text("__version__ = '0.0.0'\n", encoding="utf-8")
        self.assertIn("PyQt6", self.invoke("--check-environment", bad, status=1).stderr)
        install_qt(bad_root)
        self.assertIn(
            "psychtoolbox", self.invoke("--check-environment", bad, status=1).stderr
        )
        report = json.loads(self.invoke("--check-environment").stdout)
        self.assertEqual(Path(report["executable"]), good)
        self.assertEqual(report["psychopy"], "2099.1.0")
        self.assertIs(report["in_ci_matrix"], False)
        self.assertFalse(self.cache.exists())

    def stop_fixture_child(self):
        if self.child.is_file():
            (self.root / "stop").touch()
            sleep(0.15)  # Give any leaked fixture a chance to see the marker.

    def assert_probe_child_stopped(self):
        pid = self.child.read_text(encoding="ascii")
        deadline = monotonic() + 1
        while True:
            process = subprocess.run(
                ["ps", "-o", "stat=", "-p", pid],
                encoding="ascii",
                capture_output=True,
                timeout=2,
            )
            state = process.stdout.strip()
            if not state or state.startswith("Z"):
                return
            self.assertLess(monotonic(), deadline, f"Probe child {pid} is still alive")
            sleep(0.02)

    @unittest.skipIf(WINDOWS, "POSIX process groups")
    def test_inherited_output_does_not_delay_probe_completion(self):
        candidate = self.venv(self.versions / VERSION)
        (candidate.parent / "inherited-output").touch()
        start = monotonic()
        self.assertEqual(self.probe(candidate), candidate)
        self.assertLess(monotonic() - start, 6)
        self.assert_probe_child_stopped()
        (candidate.parent / "inherited-failure").touch()
        start = monotonic()
        result = self.invoke("--check-environment", candidate, status=1)
        self.assertLess(monotonic() - start, 6)
        self.assertIn("synthetic probe error", result.stderr)
        self.assert_probe_child_stopped()
        self.assertFalse(list(self.scratch.iterdir()))

    def test_probe_ignores_noise_written_after_report(self):
        candidate = self.venv(self.versions / VERSION)
        (candidate.parent / "late-noise").touch()
        for mode, args in (
            ("explicit interpreter", (candidate,)),
            ("automatic discovery", ()),
        ):
            with self.subTest(mode=mode):
                self.assertEqual(self.probe(*args), candidate)

    def test_probe_rejects_invalid_reports_and_falls_back(self):
        preferred = self.venv(self.versions / VERSION)
        fallback = self.venv(self.versions / "current")
        report = preferred.parent / "invalid-report"
        for value in (
            "not json",
            "[]",
            "{}",
            '{"executable": 1}',
            '{"executable": " "}',
        ):
            with self.subTest(value=value):
                report.write_text(value, encoding="utf-8")
                result = self.invoke("--check-environment", preferred, status=1)
                self.assertIn("自检结果", result.stderr)
                self.assertEqual(self.probe(), fallback)

    @unittest.skipIf(WINDOWS, "POSIX validator deadline")
    def test_report_validation_shares_probe_deadline(self):
        candidate = self.venv(self.versions / VERSION)
        wrapper = self.root / "wrapper" / "python"
        wrapper.parent.mkdir()
        wrapper.write_text(
            '#!/bin/sh\nif [ "$1" = -I ]; then exec sleep 60; fi\n'
            f'exec {shlex.quote(str(candidate))} "$@"\n',
            encoding="utf-8",
        )
        wrapper.chmod(0o755)
        source = self.launcher.read_text(encoding="utf-8")
        self.launcher.write_text(
            source.replace("deadline=$((SECONDS + 60))", "deadline=$((SECONDS + 2))"),
            encoding="utf-8",
        )
        start = monotonic()
        result = self.invoke("--check-environment", wrapper, status=1)
        self.assertLess(monotonic() - start, 6)
        self.assertIn("超时", result.stderr)
        self.assertFalse(list(self.scratch.iterdir()))

    @unittest.skipIf(WINDOWS, "POSIX stopped process")
    def test_live_launch_waits_for_resume_and_exit(self):
        candidate = self.venv(self.versions / VERSION)
        (candidate.parent / "pause-launch").touch()
        self.invoke("--python", candidate)
        self.assertTrue(self.launched.exists())

    @unittest.skipIf(WINDOWS, "POSIX diagnostic pipe")
    def test_failed_launch_with_held_output_still_reports_exit_status(self):
        candidate = self.venv(self.versions / VERSION)
        (candidate.parent / "held-error").touch()
        result = self.invoke("--python", candidate, status=1)
        self.assertIn("退出代码 1", result.stderr)

    @unittest.skipIf(WINDOWS, "POSIX capture limit")
    def test_noisy_probe_and_failed_launch_keep_bounded_diagnostics(self):
        candidate = self.venv(self.versions / VERSION)
        (candidate.parent / "noisy").touch()
        self.assertEqual(self.probe(candidate), candidate)
        result = self.invoke("--python", candidate, status=1)
        self.assertIn("synthetic launch error", result.stderr)
        captured_size = int(result.stderr.split("size:", 1)[1].splitlines()[0])
        self.assertLessEqual(captured_size, 65536)
        # The bounded tail may be followed by one short exit-status line.
        self.assertLessEqual(len(result.stderr.encode("utf-8")), 65536 + 128)
        self.assertFalse(list(self.scratch.iterdir()))

    @unittest.skipIf(WINDOWS, "POSIX launcher timeout")
    def test_hanging_interpreter_does_not_block_fallback(self):
        source = self.launcher.read_text(encoding="utf-8")
        self.launcher.write_text(
            source.replace('wait_group "$child" 60', 'wait_group "$child" 1'),
            encoding="utf-8",
        )
        broken = self.venv(self.versions / VERSION)
        (broken.parent / "hang").touch()
        (broken.parent / "inherited-output").touch()
        current = self.venv(self.versions / "current")
        start = monotonic()
        result = self.invoke("--check-environment", broken, status=1)
        self.assertLess(monotonic() - start, 6)
        self.assertIn("超时", result.stderr)
        self.assert_probe_child_stopped()
        self.assertEqual(self.probe(), current)
        self.assert_probe_child_stopped()
        self.assertFalse(list(self.scratch.iterdir()))

    @unittest.skipUnless(WINDOWS, "Official PsychoPy Standalone layout")
    def test_official_psychopy_install_precedes_initialized_studio(self):
        studio_python = self.venv(self.versions / VERSION)
        folder = self.profile / "Programs/PsychoPy"
        python = folder / "python.exe"
        shutil.copy2(self.venv(folder), python)
        for marker in ("psychopy/__init__.py", "psychopy_app/psychopyApp.py"):
            path = folder / "Lib/site-packages" / marker
            path.parent.mkdir(parents=True)
            path.touch()
        self.assertEqual(self.probe(), studio_python)
        (folder / "uninst.exe").touch()
        self.assertEqual(self.probe(), python)
        (folder / "incompatible").touch()
        self.assertEqual(self.probe(), studio_python)


if __name__ == "__main__":
    unittest.main()
