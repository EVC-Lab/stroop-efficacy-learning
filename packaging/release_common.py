"""Shared version, artifact naming, and build metadata for the release pipeline."""

import argparse
import hashlib
import importlib.metadata
import platform
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from stroop_efficacy.package_metadata import (  # noqa: E402
    BUILD_INFO_SCHEMA_VERSION,
    BUNDLE_KIND,
    LOCAL_PSYCHOPY_KIND,
)

APP_NAME = "StroopEfficacyLearning"
PLATFORM_TAGS = {
    "windows-x64": ("win32", "x64"),
    "linux-x64": ("linux", "x64"),
    "macos-x64": ("darwin", "x64"),
    "macos-arm64": ("darwin", "arm64"),
}
LOCAL_PSYCHOPY_SUFFIXES = {
    "windows-x64": ".exe",
    "linux-x64": ".AppImage",
    "macos-x64": ".dmg",
    "macos-arm64": ".dmg",
}
RELEASE_PATTERN = re.compile(r"v(?P<version>\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?)")


def release_version(tag):
    """只接受项目发布标签，返回不带标签前缀的版本号。"""
    match = RELEASE_PATTERN.fullmatch(tag)
    if match is None:
        raise ValueError(f"发布标签必须是 vX.Y.Z 或 vX.Y.Z-<预发布标识>：{tag}")
    return match["version"]


def bundle_package_name(version, platform_tag):
    suffix = ".tar.gz" if platform_tag == "linux-x64" else ".zip"
    return f"{APP_NAME}-{version}-{platform_tag}{suffix}"


def local_psychopy_package_name(version, platform_tag):
    return f"{APP_NAME}-{version}-{platform_tag}-local-psychopy{LOCAL_PSYCHOPY_SUFFIXES[platform_tag]}"


def build_info(root, version, *, package_kind):
    if package_kind not in {BUNDLE_KIND, LOCAL_PSYCHOPY_KIND}:
        raise ValueError(f"Unknown package kind: {package_kind}")
    sys.path.insert(0, str(root))
    from stroop_efficacy.session_data import code_version

    commit, entry_hash, module_hashes = code_version(root / "run.py", git_timeout=10)
    dirty = subprocess.check_output(
        ["git", "status", "--porcelain", "--untracked-files=normal"],
        cwd=root,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if dirty or commit == "unknown" or commit.endswith("-dirty"):
        details = []
        if commit == "unknown":
            details.append("无法读取 Git 提交")
        elif commit.endswith("-dirty"):
            details.append(f"源码文件已修改：{commit}")
        if dirty:
            details.append(f"工作区状态：\n{dirty.rstrip()}")
        detail_text = "\n".join(details)
        raise RuntimeError(
            "发布构建必须来自干净且可识别的 Git 提交。"
            + (f"\n{detail_text}" if detail_text else "")
        )
    info = {
        "schema_version": BUILD_INFO_SCHEMA_VERSION,
        "package_kind": package_kind,
        "release_version": version,
        "source_commit": commit,
        "entrypoint_sha256": entry_hash,
        "module_sha256": module_hashes,
        "python_version": platform.python_version(),
        "psychopy_version": importlib.metadata.version("psychopy"),
        "target_platform": sys.platform,
        "target_machine": platform.machine(),
        "built_at": datetime.now(timezone.utc).isoformat(),
    }
    if package_kind == BUNDLE_KIND:
        info["pyinstaller_version"] = importlib.metadata.version("pyinstaller")
    return info


def sha256(path):
    with path.open("rb") as contents:
        return hashlib.file_digest(contents, "sha256").hexdigest()


def main():
    parser = argparse.ArgumentParser(description="Validate a project release tag.")
    parser.add_argument("tag")
    args = parser.parse_args()
    try:
        version = release_version(args.tag)
    except ValueError as exc:
        parser.error(str(exc))
    print(version)


if __name__ == "__main__":
    main()
