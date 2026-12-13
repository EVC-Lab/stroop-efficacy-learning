"""Bound Windows probes even when a child inherits a redirected stream."""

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

import build_studio as studio  # noqa: E402


SCRIPT = """
import json
import os
import subprocess
import sys
from pathlib import Path

case = os.environ["SYNTHETIC_CASE"]
checking = sys.argv[1:] == ["--check-environment"]
if checking:
    print("STROOP_ENV=" + json.dumps({"executable": sys.executable}), flush=True)
if checking != (case == "launch"):
    subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(10)"],
        cwd=os.environ["SystemRoot"],
        stdin=subprocess.DEVNULL,
        stdout=sys.stdout if case == "stdout" else subprocess.DEVNULL,
        stderr=subprocess.DEVNULL if case == "stdout" else sys.stderr,
    )
    Path(os.environ["SYNTHETIC_EXIT"]).write_text(case, encoding="ascii")
    sys.exit(0 if case == "stdout" else 7)
"""


@unittest.skipUnless(sys.platform == "win32", "Windows EXE")
class WindowsTimeoutTests(unittest.TestCase):
    def test_inherited_streams_do_not_block_launch_or_probe(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            source = Path("packaging/studio_launcher.cs")
            (root / source).parent.mkdir()
            # Shorten only the probe deadline in this isolated test build.
            text = (ROOT / source).read_text(encoding="utf-8")
            self.assertIn("ProbeTimeoutMs = 60000;", text)
            (root / source).write_text(
                text.replace("ProbeTimeoutMs = 60000;", "ProbeTimeoutMs = 2000;"),
                encoding="utf-8",
            )
            payload = root / "payload"
            payload.mkdir()
            (payload / "launch_studio.py").write_text(SCRIPT, encoding="utf-8")
            (payload / "build-info.json").write_text(
                json.dumps({"psychopy_version": "2026.2.5"}), encoding="utf-8"
            )
            exe = root / "test.exe"
            with patch.object(studio, "ROOT", root):
                studio.build_windows(payload, exe, root)
            for case in ("stdout", "stderr", "launch"):
                with self.subTest(case=case):
                    marker = root / case
                    command = "--python" if case == "launch" else "--check-environment"
                    result = subprocess.run(
                        [str(exe), command, sys.executable],
                        env={
                            **os.environ,
                            "STROOP_STUDIO_APPDATA_DIR": str(root),
                            "SYNTHETIC_CASE": case,
                            "SYNTHETIC_EXIT": str(marker),
                        },
                        capture_output=True,
                        encoding="utf-8",
                        timeout=7,
                    )
                    self.assertEqual(marker.read_text(encoding="ascii"), case)
                    self.assertEqual(result.returncode, 1)
                    self.assertEqual(result.stdout, "")
                    self.assertIn(
                        "退出代码 7" if case == "launch" else "环境检查超时",
                        result.stderr,
                    )


if __name__ == "__main__":
    unittest.main()
