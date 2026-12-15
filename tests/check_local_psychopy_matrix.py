"""Exercise a single packaged Windows launcher with each CI runtime."""

import json
import platform
import subprocess
import sys
from pathlib import Path


def check(directory, python_minor, psychopy):
    (launcher,) = Path(directory).glob("*-windows-x64-local-psychopy.exe")
    result = subprocess.run(
        [str(launcher.resolve()), "--check-environment", sys.executable],
        capture_output=True,
        timeout=75,
    )
    if result.returncode:
        raise RuntimeError(result.stderr.decode("utf-8", errors="replace"))
    report = json.loads(result.stdout)
    print(report)
    assert Path(report["executable"]) == Path(sys.executable)
    assert report["python"] == platform.python_version()
    assert report["python"].startswith(python_minor + ".")
    assert report["psychopy"] == psychopy
    assert report["in_ci_matrix"] is True
    assert all(report[key] for key in ("pyqt6", "qt", "psychtoolbox"))


if __name__ == "__main__":
    check(*sys.argv[1:])
