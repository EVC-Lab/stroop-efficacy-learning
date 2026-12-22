"""构建 Windows EXE、macOS DMG 和 Linux AppImage 轻量版并自检。"""

import argparse
import json
import os
import platform
import plistlib
import shutil
import subprocess
import sys
import sysconfig
import tarfile
import tempfile
import zipfile
from contextlib import suppress
from pathlib import Path
from time import sleep
from urllib.request import urlopen

from release_common import (
    APP_NAME,
    PLATFORM_TAGS,
    ROOT,
    build_info,
    release_version,
    sha256,
    local_psychopy_package_name,
)
from stroop_efficacy.package_metadata import LOCAL_PSYCHOPY_KIND, platform_key


LAUNCHER_NAME = "Start-StroopEfficacyLearning"
APPIMAGE_TOOLS = {
    "appimagetool-x86_64.AppImage": (
        "https://github.com/AppImage/appimagetool/releases/download/1.9.1/",
        "ed4ce84f0d9caff66f50bcca6ff6f35aae54ce8135408b3fa33abfc3cb384eb0",
    ),
    "runtime-x86_64": (
        "https://github.com/AppImage/type2-runtime/releases/download/20251108/",
        "2fca8b443c92510f1483a883f60061ad09b46b978b2631c807cd873a47ec260d",
    ),
}

APPIMAGE_SOURCES = {
    "fuse-3.15.0.tar.xz": (
        "https://github.com/libfuse/libfuse/releases/download/fuse-3.15.0/fuse-3.15.0.tar.xz",
        "70589cfd5e1cff7ccd6ac91c86c01be340b227285c5e200baa284e401eea2ca0",
    ),
    "type2-runtime-20251108.tar.gz": (
        "https://codeload.github.com/AppImage/type2-runtime/tar.gz/dd6cebedcbddde9c82f89b011e8e1d40b6e43868",
        "f5fec23be76e50e2445ed2d018bac49b367490fc483c62c4637e99ec705d27ba",
    ),
}
APPIMAGE_NOTICES = Path("usr/share/doc/appimage-runtime")


def download_verified(destination, url, digest):
    with urlopen(url, timeout=60) as download, destination.open("wb") as file:
        shutil.copyfileobj(download, file)
    if sha256(destination) != digest:
        raise RuntimeError(f"AppImage 依赖文件摘要不一致：{destination.name}")


def libfuse_notices(source_dir):
    with tarfile.open(source_dir / "fuse-3.15.0.tar.xz") as archive:
        for name in ("LGPL2.txt", "LICENSE", "AUTHORS"):
            with archive.extractfile(f"fuse-3.15.0/{name}") as notice:
                yield f"libfuse-{name}", notice.read()


def build_windows(payload, artifact, work):
    resource = work / "payload.zip"
    with zipfile.ZipFile(resource, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(payload.rglob("*")):
            if path.is_file():
                archive.write(path, path.relative_to(payload))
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
            "/reference:System.IO.Compression.dll",
            "/reference:System.IO.Compression.FileSystem.dll",
            f"/resource:{resource},LocalPsychoPyPayload",
            f"/out:{artifact}",
            str(ROOT / "packaging" / "local_psychopy_launcher.cs"),
        ],
        check=True,
    )


def copy_shell_launcher(destination):
    # Git on Windows may check out CRLF. The app must execute as a POSIX script.
    source = (ROOT / "packaging" / "local_psychopy_launcher.sh").read_text(
        encoding="utf-8"
    )
    destination.write_text(source, encoding="utf-8", newline="\n")
    destination.chmod(0o755)


def build_macos(payload, artifact, work, version):
    contents = work / "disk-image" / f"{APP_NAME}.app" / "Contents"
    (contents / "MacOS").mkdir(parents=True)
    shutil.copytree(payload, contents / "Resources")
    copy_shell_launcher(contents / "MacOS" / LAUNCHER_NAME)
    (contents / "Info.plist").write_bytes(
        plistlib.dumps(
            {
                "CFBundleExecutable": LAUNCHER_NAME,
                "CFBundleIdentifier": "org.evc-lab.stroop-efficacy-learning.local-psychopy",
                "CFBundleName": "Stroop Efficacy Local PsychoPy",
                "CFBundlePackageType": "APPL",
                "CFBundleShortVersionString": version.split("-", 1)[0],
                "CFBundleVersion": version.split("-", 1)[0],
                "NSHighResolutionCapable": True,
            }
        )
    )
    subprocess.run(
        [
            "hdiutil",
            "create",
            "-format",
            "UDZO",
            "-volname",
            "Stroop Efficacy Local PsychoPy",
            "-srcfolder",
            str(work / "disk-image"),
            str(artifact),
        ],
        check=True,
        timeout=120,
    )


def build_linux(payload, artifact, work):
    app_dir = work / f"{APP_NAME}.AppDir"
    shutil.copytree(payload, app_dir / "payload")
    copy_shell_launcher(app_dir / "AppRun")
    notices = app_dir / APPIMAGE_NOTICES
    notices.mkdir(parents=True)
    for name, (url, digest) in APPIMAGE_SOURCES.items():
        download_verified(notices / name, url, digest)
    for name, contents in libfuse_notices(notices):
        (notices / name).write_bytes(contents)
    shutil.copy2(
        ROOT / "packaging" / "appimage-runtime-LICENSE.txt",
        app_dir / "appimage-runtime-LICENSE.txt",
    )
    (app_dir / "stroop-local-psychopy.desktop").write_text(
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Name=Stroop Efficacy Local PsychoPy\n"
        "Exec=AppRun\n"
        "Icon=stroop-local-psychopy\n"
        "Categories=Science;Education;\n",
        encoding="utf-8",
    )
    (app_dir / "stroop-local-psychopy.svg").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" width="128" height="128">'
        '<rect width="128" height="128" rx="20" fill="#1e293b"/>'
        '<circle cx="42" cy="64" r="19" fill="#e11d48"/>'
        '<circle cx="86" cy="64" r="19" fill="#60a5fa"/></svg>\n',
        encoding="utf-8",
    )
    tools = []
    for name, (url, digest) in APPIMAGE_TOOLS.items():
        destination = work / name
        download_verified(destination, url + name, digest)
        tools.append(destination)
    appimagetool, runtime = tools
    appimagetool.chmod(0o755)
    subprocess.run(
        [
            str(appimagetool),
            "--no-appstream",
            "--runtime-file",
            str(runtime),
            str(app_dir),
            str(artifact),
        ],
        env={**os.environ, "APPIMAGE_EXTRACT_AND_RUN": "1", "ARCH": "x86_64"},
        check=True,
        timeout=120,
    )


def check_application(launcher, info, work):
    appdata = work / "CI PsychoPy 环境"
    environment = appdata / "psychopy4" / ".python" / info["psychopy_version"]
    env = {
        **os.environ,
        "STROOP_LOCAL_PSYCHOPY_APPDATA_DIR": str(appdata),
        "QT_QPA_PLATFORM": "offscreen",
        "APPIMAGE_EXTRACT_AND_RUN": "1",
    }
    embedded = json.loads(
        subprocess.check_output([str(launcher), "--build-info"], env=env, timeout=30)
    )
    if embedded != info:
        raise RuntimeError("轻量版包内构建信息不一致。")

    check = [str(launcher), "--check-environment"]
    missing = subprocess.run(check, env=env, capture_output=True, timeout=75)
    if missing.returncode != 1:
        raise RuntimeError("缺少默认环境时，启动器未报告失败。")

    # 用锁定依赖模拟 Studio 的解释器目录，在 CI 测试实际运行的产物。
    subprocess.run(
        [sys.executable, "-m", "venv", "--without-pip", str(environment)],
        check=True,
        timeout=60,
    )
    deps = next(environment.rglob("site-packages")) / "ci-dependencies.pth"
    deps.write_text(sysconfig.get_path("purelib") + "\n", encoding="locale")
    automatic = environment / (
        "Scripts/python.exe" if sys.platform == "win32" else "bin/python"
    )
    for command, expected in (
        (check, automatic),
        ([*check, sys.executable], Path(sys.executable)),
    ):
        result = subprocess.run(command, env=env, capture_output=True, timeout=75)
        if result.returncode:
            raise RuntimeError(result.stderr.decode("utf-8", errors="replace"))
        try:
            report = json.loads(result.stdout)
            if (
                Path(report["executable"]).absolute() != expected.absolute()
                or report["python"] != info["python_version"]
                or report["psychopy"] != info["psychopy_version"]
                or not all(
                    isinstance(report[key], str) and report[key]
                    for key in ("pyqt6", "qt", "psychtoolbox")
                )
            ):
                raise ValueError(
                    "Environment report does not match selected interpreter"
                )
        except (ValueError, KeyError, AttributeError, TypeError) as exc:
            raise RuntimeError("轻量版没有报告预期的本机环境。") from exc

    absent = work / "不存在的环境" / automatic.name
    mismatch = subprocess.run(
        [*check, str(absent)], env=env, capture_output=True, timeout=75
    )
    if mismatch.returncode != 1:
        raise RuntimeError("明确指定不存在的解释器时，启动器不应回退到其他环境。")
    return embedded


def check_appimage_notices(artifact, work):
    subprocess.run(
        [str(artifact), "--appimage-extract", f"{APPIMAGE_NOTICES.as_posix()}/*"],
        cwd=work,
        stdout=subprocess.DEVNULL,
        check=True,
        timeout=45,
    )
    notices = work / "squashfs-root" / APPIMAGE_NOTICES
    for name, (_, digest) in APPIMAGE_SOURCES.items():
        if sha256(notices / name) != digest:
            raise RuntimeError(f"AppImage 内的源码摘要不一致：{name}")
    for name, contents in libfuse_notices(notices):
        if (notices / name).read_bytes() != contents:
            raise RuntimeError(f"AppImage 内的许可文件不一致：{name}")


def detach_disk_image(mount):
    command = ["hdiutil", "detach", str(mount)]
    # Retry only the observed transient busy error, without forcing an eject.
    retry_delays = iter((1, 2, 4))
    while True:
        try:
            subprocess.run(
                command,
                check=True,
                timeout=60,
                stderr=subprocess.PIPE,
                encoding="utf-8",
                errors="replace",
                env={**os.environ, "LC_ALL": "C"},
            )
            return
        except subprocess.CalledProcessError as exc:
            detail = (exc.stderr or "").strip()
            delay = next(retry_delays, None)
            if delay is None or not (
                exc.returncode == 16 and detail.lower().endswith("resource busy")
            ):
                raise RuntimeError(
                    f"hdiutil detach failed at {mount} (exit {exc.returncode}): {detail}"
                ) from exc
            sleep(delay)


def check_artifact(artifact, info, work):
    if sys.platform == "linux":
        check_appimage_notices(artifact, work)
    if sys.platform != "darwin":
        return check_application(artifact, info, work)
    # The build's TemporaryDirectory must never recurse into a mounted image.
    mount = Path(tempfile.mkdtemp(prefix="解压的程序-", dir=work.parent))
    try:
        subprocess.run(
            [
                "hdiutil",
                "attach",
                str(artifact),
                "-readonly",
                "-nobrowse",
                "-mountpoint",
                str(mount),
            ],
            check=True,
            timeout=90,
        )
    except BaseException as attach_error:
        try:
            mount.rmdir()
        except OSError as remove_error:
            attach_error.add_note(f"Mount point retained at {mount}: {remove_error}")
        raise

    def unmount():
        detach_disk_image(mount)
        with suppress(FileNotFoundError):
            mount.rmdir()

    try:
        launcher = mount / f"{APP_NAME}.app" / "Contents" / "MacOS" / LAUNCHER_NAME
        result = check_application(launcher, info, work)
    except BaseException as check_error:
        try:
            unmount()
        except Exception as cleanup_error:
            check_error.add_note(
                f"Disk image cleanup at {mount} also failed: {cleanup_error}"
            )
        raise
    unmount()
    return result


def runtime_matrix(info):
    """Windows runs additional CI combinations. Other platforms smoke-test the build pair."""
    if info["target_platform"] == "win32":
        return json.loads(
            (ROOT / "packaging" / "local-psychopy-windows.json").read_text(
                encoding="utf-8"
            )
        )
    return {
        "python": [".".join(info["python_version"].split(".")[:2])],
        "psychopy": [info["psychopy_version"]],
    }


def build(tag, platform_tag, output_root):
    version = release_version(tag)
    if platform_key(sys.platform, platform.machine()) != PLATFORM_TAGS[platform_tag]:
        raise RuntimeError(f"{platform_tag} 需要对应平台的构建环境。")

    info = build_info(ROOT, version, package_kind=LOCAL_PSYCHOPY_KIND)

    output_root = output_root.resolve()
    package = (output_root / "package").resolve()
    if not package.is_relative_to(output_root):
        raise RuntimeError(f"发布文件目录超出构建输出目录：{package}")
    output_root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(
        prefix="local-psychopy-", dir=output_root
    ) as directory:
        work = Path(directory)
        payload = work / "app"
        for name in ["run.py", *info["module_sha256"]]:
            target = payload / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(ROOT / name, target)
        shutil.copy2(ROOT / "packaging" / "launch_local_psychopy.py", payload)
        shutil.copy2(ROOT / "LICENSE", payload / "LICENSE")
        (payload / "build-info.json").write_text(
            json.dumps(info, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        (payload / "local-psychopy-matrix.json").write_text(
            json.dumps(runtime_matrix(info)), encoding="utf-8"
        )
        (payload / "psychopy-version.txt").write_text(
            info["psychopy_version"] + "\n", encoding="ascii"
        )

        isolated = work / "下载的程序"
        isolated.mkdir()
        candidate = isolated / local_psychopy_package_name(version, platform_tag)
        if sys.platform == "win32":
            build_windows(payload, candidate, work)
        elif sys.platform == "darwin":
            build_macos(payload, candidate, work, version)
        else:
            build_linux(payload, candidate, work)

        embedded = check_artifact(candidate, info, work)
        digest = sha256(candidate)
        checksum = candidate.with_name(candidate.name + ".sha256")
        checksum.write_text(f"{digest}  {candidate.name}\n", encoding="ascii")
        # 发布任务在 Linux 上核对各平台自检所得信息及同一个文件的摘要。
        proof = candidate.with_name(candidate.name + ".build.json")
        proof.write_text(
            json.dumps({"sha256": digest, "build_info": embedded}, ensure_ascii=False),
            encoding="utf-8",
        )
        package.mkdir(parents=True, exist_ok=True)
        for path in (candidate, checksum, proof):
            path.replace(package / path.name)
    result = package / candidate.name
    print(f"{result.name}: {result.stat().st_size} bytes")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tag", required=True)
    parser.add_argument("--platform-tag", required=True, choices=PLATFORM_TAGS)
    parser.add_argument("--output-root", type=Path, default=ROOT / "dist")
    args = parser.parse_args()
    build(args.tag, args.platform_tag, args.output_root)
