"""Validate the local interpreter and run the packaged experiment."""

import json
import platform
import sys
from pathlib import Path


def platform_key(system, machine):
    """Normalize architecture aliases without changing the build record."""
    machine = machine.lower()
    aliases = {"amd64": "x64", "x86_64": "x64", "aarch64": "arm64"}
    return system, aliases.get(machine, machine)


def environment_report():
    """Report the active venv path, not the symlink target of its executable."""
    import psychopy
    import psychtoolbox
    from PyQt6 import QtCore

    return {
        "executable": sys.executable,
        "python": platform.python_version(),
        "psychopy": psychopy.__version__,
        "pyqt6": QtCore.PYQT_VERSION_STR,
        "qt": QtCore.qVersion(),
        "psychtoolbox": psychtoolbox.__version__,
    }


def launch():
    from stroop_efficacy.runtime import bundled_build_info
    from stroop_efficacy.session_data import code_version

    info = bundled_build_info(required=True)
    if info is None or info.get("package_kind") != "local_psychopy":
        raise RuntimeError("缺少 Local PsychoPy 轻量版构建信息。请重新解压整个程序包。")
    expected = info["psychopy_version"]
    expected_machine = info["target_machine"]
    target = platform_key(info["target_platform"], expected_machine)
    if (
        sys.version_info[:2] != (3, 11)
        or sys.maxsize <= 2**32
        or platform_key(sys.platform, platform.machine()) != target
    ):
        raise RuntimeError(
            f"需要 {expected_machine.lower()} 平台的 64 位 Python 3.11；"
            f"当前为 Python {platform.python_version()}（{platform.machine()}）。"
        )

    import psychopy

    if psychopy.__version__ != expected:
        raise RuntimeError(f"需要 PsychoPy {expected}，当前为 {psychopy.__version__}。")

    entrypoint = Path(__file__).with_name("run.py")
    commit, _, _ = code_version(entrypoint)
    if commit != info["source_commit"]:
        raise RuntimeError("程序包内的实验代码有改动。请重新下载并解压发布包。")

    from run import launch_experiment, open_timed_keyboard

    if sys.argv[1:2] == ["--check-environment"]:
        # Exercise the real Qt imports and PTB backend, not just package metadata.
        keyboard = open_timed_keyboard()
        keyboard.stop()
    else:
        launch_experiment()


if __name__ == "__main__":
    try:
        launch()
        if sys.argv[1:2] == ["--check-environment"]:
            report = json.dumps(environment_report())
            if len(sys.argv) == 3:
                # Native launchers keep the result separate from library logs.
                with Path(sys.argv[2]).open("x", encoding="utf-8") as result:
                    result.write(report)
            else:
                print("\nSTROOP_ENV=" + report, flush=True)
    except ModuleNotFoundError as error:
        sys.exit(f"所选 Python 缺少运行依赖：{error.name}。")
    except Exception as error:
        sys.exit(f"{type(error).__name__}：{error}")
