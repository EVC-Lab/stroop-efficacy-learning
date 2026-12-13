"""Offline discovery checks using isolated profiles and synthetic runtimes."""

import io
import json
import os
import runpy
import shutil
import subprocess
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "packaging"))

import build_studio as studio  # noqa: E402
from stroop_efficacy import runtime, session_data  # noqa: E402

VERSION = "2026.2.5"
WINDOWS = sys.platform == "win32"


class ProbeTests(unittest.TestCase):
    def test_actual_interpreter_report_and_missing_dependency(self):
        info = {
            "package_kind": "studio",
            "psychopy_version": VERSION,
            "target_platform": sys.platform,
            "target_machine": studio.platform.machine(),
            "source_commit": "synthetic",
        }
        script = str(ROOT / "packaging" / "launch_studio.py")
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
            self.assertTrue(report["python"].startswith("3.11."))
            with patch.object(sys, "argv", [script]):
                runpy.run_path(script, run_name="__main__")
            with patch.dict(sys.modules, {"psychtoolbox": None}):
                with self.assertRaisesRegex(SystemExit, "缺少运行依赖：psychtoolbox"):
                    runpy.run_path(script, run_name="__main__")


# Exercise the actual compiled EXE / POSIX shell, without starting an experiment.
# Real Qt/PTB probes are run separately on the packaged release matrix.
PROBE = """
import json, os, sys
from pathlib import Path

exe = Path(sys.executable)
if (exe.parent / "incompatible").exists():
    sys.exit("incompatible PsychoPy")
if (exe.parent / "hang").exists():
    import time
    time.sleep(90)
if (exe.parent / "silent").exists():
    sys.exit(0)
if sys.argv[1:] == ["--check-environment"]:
    print("unrelated diagnostic before the probe")
    print("STROOP_ENV=" + json.dumps({"executable": sys.executable}))
    print("unrelated diagnostic after the probe")
else:
    Path(os.environ["SYNTHETIC_LAUNCH"]).write_text(str(exe), encoding="utf-8")
"""


@unittest.skipUnless(WINDOWS or sys.platform == "linux", "EXE or AppImage layout")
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
        payload = self.root / "payload"
        payload.mkdir()
        (payload / "launch_studio.py").write_text(PROBE, encoding="utf-8")
        (payload / "build-info.json").write_text(
            json.dumps({"psychopy_version": VERSION}), encoding="utf-8"
        )
        (payload / "studio-version.txt").write_text(VERSION, encoding="ascii")
        if WINDOWS:
            self.launcher = self.root / "test.exe"
            studio.build_windows(payload, self.launcher, self.root)
        else:
            self.launcher = self.root / "AppRun"
            studio.copy_shell_launcher(self.launcher)

    def invoke(self, *args, status=0):
        result = subprocess.run(
            [str(self.launcher), *map(str, args)],
            cwd=self.root,
            env={
                **os.environ,
                "STROOP_STUDIO_APPDATA_DIR": str(self.profile),
                "SYNTHETIC_LAUNCH": str(self.launched),
            },
            encoding="utf-8",
            capture_output=True,
            timeout=30,
        )
        self.assertEqual(result.returncode, status, result.stderr)
        return result

    def probe(self, *args):
        result = self.invoke("--check-environment", *args)
        return Path(json.loads(result.stdout)["executable"])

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

    @unittest.skipIf(WINDOWS, "POSIX launcher timeout")
    def test_hanging_interpreter_does_not_block_fallback(self):
        source = self.launcher.read_text(encoding="utf-8")
        self.launcher.write_text(
            source.replace("sleep 60 &", "sleep 1 &"), encoding="utf-8"
        )
        broken = self.venv(self.versions / VERSION)
        (broken.parent / "hang").touch()
        current = self.venv(self.versions / "current")
        result = self.invoke("--check-environment", broken, status=1)
        self.assertIn("超时", result.stderr)
        self.assertEqual(self.probe(), current)

    @unittest.skipUnless(WINDOWS, "Windows Standalone layout")
    def test_standalone_evidence_precedes_initialized_studio(self):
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
