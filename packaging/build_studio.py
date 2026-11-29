"""构建 Windows Studio 轻量版，并用解压后的启动器检查环境。"""

import argparse
import json
import os
import platform
import shutil
import subprocess
import sys
import sysconfig
import tempfile
from pathlib import Path

from build_standalone import (
    APP_NAME,
    ROOT,
    STUDIO_PLATFORM_TAG,
    archive_package,
    build_info,
    extract_package,
    package_name,
    release_version,
    sha256,
)


LAUNCHER_NAME = "Start-StroopEfficacyLearning.exe"


def compile_launcher(destination):
    compiler = (
        Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    )
    subprocess.run(
        [
            str(compiler),
            "/nologo",
            "/codepage:65001",
            "/target:winexe",
            "/platform:x64",
            "/optimize+",
            "/reference:System.Windows.Forms.dll",
            "/reference:System.Web.Extensions.dll",
            f"/out:{destination}",
            str(ROOT / "packaging" / "studio_launcher.cs"),
        ],
        check=True,
    )


def check_extracted(extracted, work, psychopy_version):
    launcher = extracted / LAUNCHER_NAME
    appdata = work / "CI Studio 环境"
    environment = appdata / "psychopy4" / ".python" / psychopy_version
    env = {**os.environ, "APPDATA": str(appdata), "QT_QPA_PLATFORM": "offscreen"}
    check = [str(launcher), "--check-environment"]
    missing = subprocess.run(check, env=env, capture_output=True, timeout=75)
    if missing.returncode != 1:
        raise RuntimeError("缺少默认环境时，启动器未报告失败。")

    # CI 用已安装锁定依赖的 Python 模拟 Studio 的解释器布局。
    subprocess.run(
        [
            sys.executable,
            "-m",
            "venv",
            "--without-pip",
            str(environment),
        ],
        check=True,
        timeout=60,
    )
    (environment / "Lib/site-packages/ci-dependencies.pth").write_text(
        sysconfig.get_path("purelib") + "\n", encoding="locale"
    )
    subprocess.run(check, env=env, timeout=75, check=True)
    subprocess.run(check + [sys.executable], env=env, timeout=75, check=True)


def build(tag, output_root):
    version = release_version(tag)
    if sys.platform != "win32" or platform.machine().lower() != "amd64":
        raise RuntimeError("Studio 轻量版需要 Windows x64 构建环境。")
    info = build_info(ROOT, version)
    del info["pyinstaller_version"]
    info["package_kind"] = "studio"

    output_root = output_root.resolve()
    package = (output_root / "package").resolve()
    if not package.is_relative_to(output_root):
        raise RuntimeError(f"发布文件目录超出构建输出目录：{package}")
    output_root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="studio-", dir=output_root) as directory:
        work = Path(directory)
        staging = work / "staging" / APP_NAME
        staging.mkdir(parents=True)
        for name in ["run.py", *info["module_sha256"]]:
            target = staging / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(ROOT / name, target)
        shutil.copy2(ROOT / "packaging" / "launch_studio.py", staging)
        (staging / "build-info.json").write_text(
            json.dumps(info, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        (staging / "START-HERE.txt").write_text(
            "解压整个 ZIP，双击 Start-StroopEfficacyLearning.exe。\n"
            f"需要已初始化的 PsychoPy Studio {info['psychopy_version']}（Windows x64）。\n"
            "启动器会检查默认位置，也可以手动选择 Studio 环境里的 python.exe。\n"
            "没有兼容环境时，从同一 Release 下载 windows-x64.zip 完整 Bundle。\n",
            encoding="utf-8-sig",
        )
        compile_launcher(staging / LAUNCHER_NAME)
        candidate = work / package_name(version, STUDIO_PLATFORM_TAG)
        archive_package(staging, candidate, STUDIO_PLATFORM_TAG)
        restored = work / "解压的程序"
        extract_package(candidate, restored, STUDIO_PLATFORM_TAG)
        check_extracted(restored / APP_NAME, work, info["psychopy_version"])
        digest = sha256(candidate)
        checksum = candidate.with_name(candidate.name + ".sha256")
        checksum.write_text(f"{digest}  {candidate.name}\n", encoding="ascii")
        package.mkdir(parents=True, exist_ok=True)
        candidate.replace(package / candidate.name)
        checksum.replace(package / checksum.name)
    result = package / candidate.name
    print(f"{result.name}: {result.stat().st_size} bytes")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tag", required=True)
    parser.add_argument("--output-root", type=Path, default=ROOT / "dist")
    args = parser.parse_args()
    build(args.tag, args.output_root)
