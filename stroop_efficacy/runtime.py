"""独立程序包的数据目录、构建信息和启动自检。"""

from __future__ import annotations

import hashlib
import json
import os
import sys
from pathlib import Path
from tempfile import TemporaryFile


from .instructions import (
    INSTRUCTIONS_RESOURCE,
    load_instructions,
    verify_instruction_digest,
)


from .package_metadata import (
    BUILD_INFO_SCHEMA_VERSION,
    BUNDLE_KIND,
    LOCAL_PSYCHOPY_KIND,
)


DATA_DIR_ENV = "STROOP_EFFICACY_DATA_DIR"
SMOKE_REPORT_ENV = "STROOP_EFFICACY_SMOKE_REPORT"
BUILD_INFO_NAME = "build-info.json"
SOURCE_ROOT = Path(__file__).resolve().parent.parent


def is_frozen():
    """区分 PyInstaller 完整 Bundle与源码或轻量版运行。"""
    return bool(getattr(sys, "frozen", False))


def bundle_root():
    """PyInstaller 解包资源目录；源码模式返回仓库根目录。"""
    return Path(getattr(sys, "_MEIPASS", SOURCE_ROOT)).resolve()


def executable_root():
    """程序所在目录，不用来保存会话数据。"""
    if not is_frozen():
        return SOURCE_ROOT
    executable = Path(sys.executable).resolve()
    if sys.platform == "darwin":  # pragma: no cover -- native macOS smoke
        for directory in executable.parents:
            if directory.suffix.lower() == ".app":
                return directory
    return executable.parent


def bundled_build_info(required=False):
    """读取完整 Bundle 或 Local PsychoPy 轻量版随包提供的版本记录。"""
    path = bundle_root() / BUILD_INFO_NAME
    if not is_frozen() and not path.is_file():
        return None
    try:
        info = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(info, dict):
            raise ValueError("构建信息必须是对象")
        if info.get("schema_version") != BUILD_INFO_SCHEMA_VERSION:
            raise ValueError("构建清单版本不一致")
        expected_kind = BUNDLE_KIND if is_frozen() else LOCAL_PSYCHOPY_KIND
        if info.get("package_kind") != expected_kind:
            raise ValueError(f"构建类型必须为 {expected_kind}")
        for key in (
            "release_version",
            "source_commit",
            "entrypoint_sha256",
            "module_sha256",
        ):
            if not info[key]:
                raise ValueError(f"构建信息缺少 {key}")
        if not isinstance(info["module_sha256"], dict):
            raise TypeError("module_sha256 必须是对象")
    except (OSError, ValueError, TypeError, KeyError) as exc:
        if required:
            raise RuntimeError(f"程序包构建信息无效：{path}\n{exc}") from exc
        return None
    return info


def local_psychopy_in_matrix(python_version, psychopy_version):
    """The shipped CI matrix is advisory, never a prerequisite for launching."""
    path = bundle_root() / "local-psychopy-matrix.json"
    try:
        matrix = json.loads(path.read_text(encoding="utf-8"))
        python_minor = ".".join(python_version.split(".")[:2])
        return (
            isinstance(matrix["python"], list)
            and isinstance(matrix["psychopy"], list)
            and python_minor in matrix["python"]
            and psychopy_version in matrix["psychopy"]
        )
    except (OSError, ValueError, TypeError, KeyError):
        return False


def app_data_root(*, environ=None, platform=None, home=None):
    """每个系统账户的统一应用数据目录，供源码和发布包共用。"""
    env = os.environ if environ is None else environ
    platform = sys.platform if platform is None else platform
    home = Path.home() if home is None else Path(home)
    if platform == "win32":
        base = (
            Path(env["LOCALAPPDATA"])
            if env.get("LOCALAPPDATA")
            else home / "AppData" / "Local"
        )
        return base / "EVC-Lab" / "StroopEfficacyLearning"
    if platform == "darwin":
        return (
            home
            / "Library"
            / "Application Support"
            / "EVC-Lab"
            / "StroopEfficacyLearning"
        )
    base = (
        Path(env["XDG_DATA_HOME"])
        if env.get("XDG_DATA_HOME")
        else home / ".local" / "share"
    )
    return base / "EVC-Lab" / "stroop-efficacy-learning"


def validate_archive_root(root, *, packaged=None):
    root = Path(root).expanduser().resolve()
    if packaged is None:
        packaged = is_frozen() or bundled_build_info() is not None
    if packaged and root.is_relative_to(executable_root()):
        raise RuntimeError(f"数据目录不能位于程序目录内：{root}")
    return root


def default_archive_root(
    *, environ=None, frozen=None, platform=None, home=None, source_root=None
):
    """返回采集目录建议值，自动化可通过环境变量覆盖。"""
    packaged = frozen
    if packaged is None:
        packaged = is_frozen() or bundled_build_info() is not None
    env = os.environ if environ is None else environ
    override = env.get(DATA_DIR_ENV, "").strip()
    if override:
        root = Path(override)
    elif not packaged:
        root = SOURCE_ROOT if source_root is None else Path(source_root)
        return root / "data"
    else:
        root = app_data_root(environ=env, platform=platform, home=home) / "data"
    return validate_archive_root(root, packaged=packaged)


def display_version(entrypoint):
    """登记页同时显示发布版本和源码提交。"""
    from .session_data import code_version

    info = bundled_build_info()
    commit, entry_hash, _ = code_version(entrypoint)
    if info is not None:
        edition = (
            "Local PsychoPy 轻量版"
            if info["package_kind"] == LOCAL_PSYCHOPY_KIND
            else "完整 Bundle"
        )
        return f"{edition} {info['release_version']} · {commit[:12]}" + (
            "（源码已改动）" if commit.endswith("-dirty") else ""
        )
    return commit if commit != "unknown" else f"入口 SHA-256 {entry_hash[:12]}"


def bundle_smoke_test(report_path=None):
    """在不打开实验窗口的情况下验证完整 Bundle、版本记录和数据目录。"""
    result = {"status": "failed"}
    try:
        if not is_frozen():
            raise RuntimeError("启动自检只适用于 PyInstaller 完整 Bundle。")
        info = bundled_build_info(required=True)
        instructions = load_instructions(bundle_root() / INSTRUCTIONS_RESOURCE)
        verify_instruction_digest(info["module_sha256"], instructions.sha256)
        with Path(sys.executable).open("rb") as executable:
            executable_sha256 = hashlib.file_digest(executable, "sha256").hexdigest()
        root = default_archive_root()
        root.mkdir(parents=True, exist_ok=True)
        with TemporaryFile(dir=root) as probe:
            probe.write(b"bundle-smoke-test")
            probe.flush()
        result = {
            "status": "ok",
            "release_version": info["release_version"],
            "package_kind": info["package_kind"],
            "source_commit": info["source_commit"],
            "entrypoint_sha256": info["entrypoint_sha256"],
            "module_sha256": info["module_sha256"],
            "executable_sha256": executable_sha256,
            "archive_root": str(root),
            "psychopy_version": info.get("psychopy_version", "unknown"),
        }
    except Exception as exc:
        result["error"] = f"{type(exc).__name__}: {exc}"
    destination = report_path or os.environ.get(SMOKE_REPORT_ENV)
    if destination:
        path = Path(destination)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    if result["status"] != "ok":
        raise RuntimeError(result["error"])
    return result
