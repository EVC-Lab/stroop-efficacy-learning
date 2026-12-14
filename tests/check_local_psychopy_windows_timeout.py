"""Verify that Windows bounds the entire probe tree, not the live experiment."""

import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "packaging"))

import build_local_psychopy as builder  # noqa: E402


SCRIPT = """
import json
import os
import subprocess
import sys
import time
from pathlib import Path

case = os.environ["SYNTHETIC_CASE"]
checking = sys.argv[1:2] == ["--check-environment"]
if checking:
    assert len(sys.argv) == 3
    target = Path(sys.argv[2])
    assert target.is_absolute() and target.parent == Path.cwd() and not target.exists()
    report = json.dumps({"executable": sys.executable}).encode("utf-8")
    if case == "missing":
        print("STROOP_ENV=" + report.decode("utf-8"), flush=True)
    else:
        if case in ("at-limit", "oversize"):
            report = report.ljust(65536 + (case == "oversize"))
        elif case == "malformed":
            report = report[:-1]
        elif case == "wrong-shape":
            report = b"[]"
        elif case == "invalid-utf8":
            report = report.replace(b'": "', b'": "' + bytes([255]), 1)
        target.write_bytes(report)
    if case == "quiet":
        # A library can emit megabytes after reporting, even during shutdown.
        sys.stdout.buffer.write(b"N" * (2 * 1024 * 1024))
        sys.stdout.flush()
    if case == "launch":
        sys.exit(0)

# Record the actual descendant's PID, not the venv redirector's. Removing
# the marker also lets the normal launch's helper finish independently.
child = '''
import json, os, time
from pathlib import Path
marker = Path(os.environ["SYNTHETIC_EXIT"])
pending = marker.with_suffix(".tmp")
pending.write_text(json.dumps([os.getpid(), os.getcwd()]), encoding="ascii")
pending.replace(marker)
for _ in range(150):
    if not marker.exists():
        break
    time.sleep(0.1)
'''
subprocess.Popen(
    [sys.executable, "-c", child],
    cwd=os.getcwd() if checking else os.environ["SystemRoot"],
    stdin=subprocess.DEVNULL,
    stdout=sys.stdout if case == "stdout" else subprocess.DEVNULL,
    stderr=sys.stderr if case in ("stderr", "launch") else subprocess.DEVNULL,
)
while not Path(os.environ["SYNTHETIC_EXIT"]).is_file():
    time.sleep(0.01)
if case == "hang":
    time.sleep(15)
if case == "stderr":
    sys.exit("synthetic probe error")
sys.exit(7 if case == "launch" else 0)
"""


def process_exited(pid):
    import _winapi

    try:
        handle = _winapi.OpenProcess(_winapi.SYNCHRONIZE, False, pid)
    except OSError as error:
        if error.winerror == 87:  # ERROR_INVALID_PARAMETER: no such PID.
            return True
        raise
    try:
        return _winapi.WaitForSingleObject(handle, 0) == _winapi.WAIT_OBJECT_0
    finally:
        _winapi.CloseHandle(handle)


@unittest.skipUnless(sys.platform == "win32", "Windows EXE")
class WindowsTimeoutTests(unittest.TestCase):
    def test_probe_reaps_descendants_without_stopping_a_live_launch(self):
        with TemporaryDirectory(prefix="本机 自检 ") as directory:
            root = Path(directory)
            source = Path("packaging/local_psychopy_launcher.cs")
            (root / source).parent.mkdir()
            # Shorten only the probe deadline in this isolated test build.
            text = (ROOT / source).read_text(encoding="utf-8")
            self.assertIn("ProbeTimeoutMs = 60000;", text)
            (root / source).write_text(
                text.replace("ProbeTimeoutMs = 60000;", "ProbeTimeoutMs = 3500;"),
                encoding="utf-8",
            )
            payload = root / "payload"
            payload.mkdir()
            (payload / "launch_local_psychopy.py").write_text(SCRIPT, encoding="utf-8")
            (payload / "build-info.json").write_text(
                json.dumps({"psychopy_version": "2026.2.5"}), encoding="utf-8"
            )
            exe = root / "test.exe"
            with patch.object(builder, "ROOT", root):
                builder.build_windows(payload, exe, root)
            cases = {
                "stdout": None,
                "stderr": "synthetic probe error",
                "quiet": None,
                "missing": "未收到运行环境自检结果",
                "at-limit": None,
                "oversize": "运行环境自检结果无效",
                "malformed": "运行环境自检结果无效",
                "wrong-shape": "运行环境自检结果无效",
                "invalid-utf8": "运行环境自检结果无效",
                "hang": "环境检查超时",
                "launch": "退出代码 7",
            }
            for case, reason in cases.items():
                with self.subTest(case=case):
                    marker = root / case
                    command = "--python" if case == "launch" else "--check-environment"
                    result = subprocess.run(
                        [str(exe), command, sys.executable],
                        env={
                            **os.environ,
                            "TMP": str(root),
                            "TEMP": str(root),
                            "STROOP_LOCAL_PSYCHOPY_APPDATA_DIR": str(root),
                            "SYNTHETIC_CASE": case,
                            "SYNTHETIC_EXIT": str(marker),
                        },
                        capture_output=True,
                        encoding="utf-8",
                        timeout=10,
                    )
                    pid, cwd = json.loads(marker.read_text(encoding="ascii"))
                    try:
                        self.assertEqual(process_exited(pid), case != "launch")
                    finally:
                        marker.unlink(missing_ok=True)
                    if case != "launch":
                        self.assertFalse(
                            Path(cwd).exists(), "Probe retained the payload"
                        )
                    if reason is None:
                        self.assertEqual(result.returncode, 0, result.stderr)
                        self.assertEqual(
                            Path(json.loads(result.stdout)["executable"]),
                            Path(sys.executable),
                        )
                    else:
                        self.assertEqual(result.returncode, 1)
                        self.assertEqual(result.stdout, "")
                        self.assertIn(reason, result.stderr)


if __name__ == "__main__":
    unittest.main()
