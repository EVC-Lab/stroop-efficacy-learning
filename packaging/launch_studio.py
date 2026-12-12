"""由轻量版启动器执行。使用本机 Studio 环境验证及运行实验。"""

import platform
import sys
from pathlib import Path


# 此入口随 Studio 一起打包，构建和发布脚本也可直接复用规则，无需携带构建工具。
def platform_key(system, machine):
    """比较时统一架构别名；构建记录仍保留平台报告的原值。"""
    machine = machine.lower()
    aliases = {"amd64": "x64", "x86_64": "x64", "aarch64": "arm64"}
    return system, aliases.get(machine, machine)


def launch():
    from stroop_efficacy.runtime import bundled_build_info
    from stroop_efficacy.session_data import code_version

    info = bundled_build_info(required=True)
    if info is None or info.get("package_kind") != "studio":
        raise RuntimeError("缺少 Studio 轻量版构建信息。请重新解压整个程序包。")
    expected = info["psychopy_version"]
    expected_machine = info["target_machine"]
    target = platform_key(info["target_platform"], expected_machine)
    if (
        sys.version_info[:2] != (3, 11)
        or sys.maxsize <= 2**32
        or platform_key(sys.platform, platform.machine()) != target
    ):
        raise RuntimeError(
            f"请选择 {expected_machine.lower()} 平台的 Python 3.11 环境。"
        )

    import psychopy

    if psychopy.__version__ != expected:
        raise RuntimeError(f"需要 PsychoPy {expected}，当前为 {psychopy.__version__}。")

    entrypoint = Path(__file__).with_name("run.py")
    commit, _, _ = code_version(entrypoint)
    if commit != info["source_commit"]:
        raise RuntimeError("程序包内的实验代码有改动。请重新下载并解压发布包。")

    from run import launch_experiment, open_timed_keyboard

    if sys.argv[1:] == ["--check-environment"]:
        # 通过正常入口导入 Qt、PsychoPy 和 PTB，再验证 PTB 键盘能初始化。
        keyboard = open_timed_keyboard()
        keyboard.stop()
    else:
        launch_experiment()


if __name__ == "__main__":
    try:
        launch()
    except Exception as error:
        sys.exit(f"{type(error).__name__}：{error}")
