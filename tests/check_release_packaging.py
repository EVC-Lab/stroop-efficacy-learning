"""两种发布包的路径、版本信息、启动自检与发布校验。"""

import hashlib
import json
import os
import sys
import tarfile
import zipfile
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "packaging"))
import build_bundle as builder  # noqa: E402
import release_common  # noqa: E402
import publish_release as publisher  # noqa: E402
from stroop_efficacy import runtime, session_data  # noqa: E402


def check_release_versions():
    assert release_common.release_version("v1.2.3") == "1.2.3"
    assert release_common.release_version("v1.2.3-rc.1") == "1.2.3-rc.1"
    assert release_common.release_version("v1.2.3-beta.5") == "1.2.3-beta.5"
    assert release_common.release_version("v0.0.0-ci.1") == "0.0.0-ci.1"
    for invalid in (
        "1.2.3",
        "release-v1.2.3",
        "v1.2",
        "v1.2.3+local",
        "main",
        "vendor-notes",
        "v1.2.3/extra",
    ):
        try:
            release_common.release_version(invalid)
        except ValueError:
            continue
        raise AssertionError(f"接受了无有效发布版本的标签：{invalid}")


def check_archive_paths(root):
    source = runtime.default_archive_root(
        environ={}, frozen=False, source_root=root / "source"
    )
    assert source == root / "source" / "data"
    for packaged in (False, True):
        override = runtime.default_archive_root(
            environ={runtime.DATA_DIR_ENV: str(root / "alternate data")},
            frozen=packaged,
            platform="win32",
            home=root / "home",
            source_root=root / "source",
        )
        assert override == (root / "alternate data").resolve()
    windows = runtime.default_archive_root(
        environ={"LOCALAPPDATA": str(root / "local-app-data")},
        frozen=True,
        platform="win32",
        home=root / "home",
    )
    assert windows == (
        root / "local-app-data" / "EVC-Lab" / "StroopEfficacyLearning" / "data"
    )
    mac = runtime.default_archive_root(
        environ={}, frozen=True, platform="darwin", home=root / "home"
    )
    assert mac == (
        root
        / "home"
        / "Library"
        / "Application Support"
        / "EVC-Lab"
        / "StroopEfficacyLearning"
        / "data"
    )
    linux = runtime.default_archive_root(
        environ={"XDG_DATA_HOME": str(root / "xdg")},
        frozen=True,
        platform="linux",
        home=root / "home",
    )
    assert linux == root / "xdg" / "EVC-Lab" / "stroop-efficacy-learning" / "data"


def check_macos_bundle_boundary(root):
    app = root / "StroopEfficacyLearning.app"
    executable = app / "Contents" / "MacOS" / "StroopEfficacyLearning"
    patches = frozen(app / "Contents" / "Frameworks", executable)
    with (
        patches[0],
        patches[1],
        patches[2],
        patch.object(runtime.sys, "platform", "darwin"),
    ):
        assert runtime.executable_root() == app.resolve()
        for subfolder in ("MacOS", "Resources", "Frameworks"):
            try:
                runtime.default_archive_root(
                    environ={
                        runtime.DATA_DIR_ENV: str(
                            app / "Contents" / subfolder / "sessions"
                        )
                    }
                )
            except RuntimeError:
                continue
            raise AssertionError(f"允许在 app 内保存数据：{subfolder}")


def write_build_info(directory, version="1.2.3", *, package_kind="bundle"):
    instruction_bytes = (ROOT / "stroop_efficacy" / "instructions.md").read_bytes()
    info = {
        "schema_version": 2,
        "package_kind": package_kind,
        "release_version": version,
        "source_commit": "a" * 40,
        "entrypoint_sha256": "b" * 64,
        "module_sha256": {
            "stroop_efficacy/runtime.py": "c" * 64,
            "stroop_efficacy/instructions.md": hashlib.sha256(
                instruction_bytes
            ).hexdigest(),
        },
        "psychopy_version": "2026.2.5",
    }
    directory.mkdir(parents=True, exist_ok=True)
    instructions = directory / "stroop_efficacy" / "instructions.md"
    instructions.parent.mkdir(exist_ok=True)
    instructions.write_bytes(instruction_bytes)
    (directory / runtime.BUILD_INFO_NAME).write_text(json.dumps(info), encoding="utf-8")
    return info


def frozen(bundle, executable):
    return (
        patch.object(runtime.sys, "frozen", True, create=True),
        patch.object(runtime.sys, "_MEIPASS", str(bundle), create=True),
        patch.object(runtime.sys, "executable", str(executable)),
    )


def check_frozen_metadata(root):
    bundle = root / "bundle"
    info = write_build_info(bundle)
    patches = frozen(bundle, root / "program" / "StroopEfficacyLearning.exe")
    with patches[0], patches[1], patches[2]:
        assert runtime.bundled_build_info(required=True) == info
        assert session_data.code_version(root / "missing.py") == (
            info["source_commit"],
            info["entrypoint_sha256"],
            info["module_sha256"],
        )
        instruction_sha256 = info["module_sha256"]["stroop_efficacy/instructions.md"]
        assert (
            session_data.code_version(
                root / "missing.py", instruction_sha256=instruction_sha256
            )[2]
            == info["module_sha256"]
        )
        try:
            session_data.code_version(
                root / "missing.py", instruction_sha256="different"
            )
        except ValueError as exc:
            assert "指导语文件的 SHA-256" in str(exc)
        else:
            raise AssertionError("完整 Bundle接受了与构建记录不符的指导语。")
        version = runtime.display_version(root / "missing.py")
        assert "1.2.3" in version and info["source_commit"][:12] in version


def check_local_psychopy_metadata(root):
    entrypoint = root / "run.py"
    module = root / "stroop_efficacy" / "session_data.py"
    module.parent.mkdir(parents=True)
    module.write_text("# module fixture", encoding="utf-8")
    entrypoint.write_text("# entry fixture", encoding="utf-8")
    with (
        patch.object(runtime, "SOURCE_ROOT", root),
        patch.object(session_data, "__file__", str(module)),
    ):
        assert runtime.bundled_build_info(required=True) is None
        info = write_build_info(root, package_kind="local_psychopy")
        _, entry_hash, module_hashes = session_data.code_version(entrypoint)
        info.update(
            entrypoint_sha256=entry_hash,
            module_sha256=module_hashes,
        )
        (root / runtime.BUILD_INFO_NAME).write_text(json.dumps(info), encoding="utf-8")
        assert runtime.bundled_build_info(required=True) == info
        assert session_data.code_version(entrypoint) == (
            info["source_commit"],
            entry_hash,
            module_hashes,
        )
        assert "Local PsychoPy" in runtime.display_version(entrypoint)

        data = root.parent / "local-psychopy-data"
        assert (
            runtime.default_archive_root(environ={runtime.DATA_DIR_ENV: str(data)})
            == data.resolve()
        )
        loaded = module_hashes["stroop_efficacy/instructions.md"]
        instructions = module.with_name("instructions.md")
        with instructions.open("ab") as stream:
            stream.write(b"\n")
        assert session_data.code_version(entrypoint, instruction_sha256=loaded) == (
            info["source_commit"],
            entry_hash,
            module_hashes,
        )
        commit, _, new_hashes = session_data.code_version(entrypoint)
        assert commit == info["source_commit"] + "-dirty"
        assert new_hashes["stroop_efficacy/instructions.md"] != loaded
        module.write_text("# modified fixture", encoding="utf-8")
        commit, _, actual_hashes = session_data.code_version(entrypoint)
        assert commit == info["source_commit"] + "-dirty"
        assert actual_hashes != module_hashes


def check_smoke_test(root):
    bundle = root / "bundle"
    info = write_build_info(bundle, version="2.0.0-rc.1")
    report = root / "reports" / "smoke.json"
    data = root / "persistent" / "sessions"
    executable = root / "program" / "StroopEfficacyLearning"
    executable.parent.mkdir()
    payload = b"frozen executable fixture"
    executable.write_bytes(payload)
    expected = hashlib.sha256(payload).hexdigest()
    patches = frozen(bundle, executable)
    env = {
        runtime.DATA_DIR_ENV: str(data),
        runtime.SMOKE_REPORT_ENV: str(report),
    }
    with patches[0], patches[1], patches[2], patch.dict(os.environ, env, clear=False):
        result = runtime.bundle_smoke_test()
        builder.validate_smoke_report(result, info, expected)
        with patch.dict(os.environ, {runtime.SMOKE_REPORT_ENV: ""}):
            reportless = runtime.bundle_smoke_test()
        instructions = bundle / "stroop_efficacy" / "instructions.md"
        original = instructions.read_bytes()
        instructions.write_bytes(original + b"\n")
        try:
            runtime.bundle_smoke_test(report_path=report.parent / "instructions.json")
        except RuntimeError as exc:
            assert "指导语文件的 SHA-256" in str(exc)
        else:
            raise AssertionError("指导语内容不匹配时仍通过构建自检。")
        instructions.write_bytes(original)
        executable.write_bytes(payload + b"modified")
        tampered = runtime.bundle_smoke_test(
            report_path=report.parent / "tampered.json"
        )
        try:
            builder.validate_smoke_report(tampered, info, expected)
        except RuntimeError as exc:
            assert "SHA-256" in str(exc)
        else:
            raise AssertionError("可执行文件内容不匹配时仍通过构建自检。")
    assert result["status"] == "ok"
    assert result["release_version"] == "2.0.0-rc.1"
    assert result["package_kind"] == "bundle"
    assert Path(result["archive_root"]) == data.resolve()
    assert json.loads(report.read_text(encoding="utf-8")) == result
    assert reportless["status"] == "ok"
    assert data.is_dir()


def check_missing_info(root):
    patches = frozen(root / "empty", root / "program" / "app")
    with patches[0], patches[1], patches[2]:
        try:
            runtime.bundled_build_info(required=True)
        except RuntimeError:
            return
    raise AssertionError("完整 Bundle缺少构建信息时没有报错。")


def check_invalid_platform(root):
    output = root / "output"
    try:
        builder.build("1.2.3", "unsupported-platform", root=root, output_root=output)
    except ValueError:
        assert not output.exists()
        return
    raise AssertionError("未经支持的平台可以创建构建输出。")


def check_publish_retry(directory):
    directory.mkdir()
    tag = "v1.2.3"
    commit = "a" * 40
    version = release_common.release_version(tag)
    asset_count = len(builder.PLATFORM_TAGS) * 4
    member = f"{builder.APP_NAME}/build-info.json"
    for platform_tag, (system, machine) in builder.PLATFORM_TAGS.items():
        info = {
            "source_commit": commit,
            "schema_version": 2,
            "package_kind": "bundle",
            "release_version": version,
            "target_platform": system,
            "target_machine": machine,
        }
        metadata = json.dumps(info).encode()
        archive = directory / release_common.bundle_package_name(version, platform_tag)
        if archive.suffix == ".gz":
            with tarfile.open(archive, "w:gz") as bundle:
                entry = tarfile.TarInfo(member)
                entry.size = len(metadata)
                bundle.addfile(entry, BytesIO(metadata))
        else:
            with zipfile.ZipFile(archive, "w") as bundle:
                bundle.writestr(member, metadata)
        archive.with_name(archive.name + ".sha256").write_text(
            f"{builder.sha256(archive)}  {archive.name}\n", encoding="ascii"
        )
        launcher = directory / release_common.local_psychopy_package_name(
            version, platform_tag
        )
        launcher.write_bytes(b"fixture local PsychoPy launcher")
        digest = builder.sha256(launcher)
        launcher.with_name(launcher.name + ".sha256").write_text(
            f"{digest}  {launcher.name}\n", encoding="ascii"
        )
        proof = launcher.with_name(launcher.name + ".build.json")
        proof_info = {
            "sha256": digest,
            "build_info": {**info, "package_kind": "local_psychopy"},
        }
        proof.write_text(json.dumps(proof_info), encoding="utf-8")

    proof.write_text(json.dumps({**proof_info, "sha256": "f" * 64}), encoding="utf-8")
    try:
        publisher.verified_files(directory, version, commit)
    except RuntimeError as exc:
        assert "构建自检" in str(exc)
    else:
        raise AssertionError("允许上传与自检记录不匹配的轻量版。")
    proof.write_text(json.dumps(proof_info), encoding="utf-8")

    try:
        publisher.verified_files(directory, version, "b" * 40)
    except RuntimeError as exc:
        assert "源码提交" in str(exc)
    else:
        raise AssertionError("允许上传其他提交的程序包。")

    remote = {}
    uploads = []

    def upload(release, paths):
        assert release == "repos/test/repo/releases/123"
        if not paths:
            return
        uploads.append([path.name for path in paths])
        if paths[0].name == publisher.MANIFEST_NAME:
            assert len(remote) == asset_count
            marker = json.loads(paths[0].read_text(encoding="utf-8"))
            assert marker["source_commit"] == commit
            assert len(marker["sha256"]) == asset_count
        for path in paths:
            assert path.name not in remote
            remote[path.name] = {
                "state": "uploaded",
                "digest": f"sha256:{builder.sha256(path)}",
            }
            if len(uploads) == 1:
                raise OSError("interrupted upload")

    with (
        patch.object(publisher, "verify_release_target"),
        patch.object(publisher, "release_assets", side_effect=lambda _: dict(remote)),
        patch.object(publisher, "upload", side_effect=upload),
    ):
        args = directory, "test/repo", 123, tag, commit
        try:
            publisher.publish(*args)
        except OSError:
            assert len(remote) == 1 and publisher.MANIFEST_NAME not in remote
        else:
            raise AssertionError("模拟上传中断未生效。")

        publisher.publish(*args)
        assert [len(batch) for batch in uploads] == [asset_count, asset_count - 1, 1]
        assert publisher.MANIFEST_NAME in remote
        publisher.publish(*args)
        assert len(uploads) == 3

        first = next(iter(remote))
        remote[first]["digest"] = "sha256:mismatch"
        try:
            publisher.publish(*args)
        except RuntimeError as exc:
            assert first in str(exc) and len(uploads) == 3
        else:
            raise AssertionError("同名附件发生冲突时仍继续上传。")


def check_upload_address(directory):
    artifact = directory / "bundle.zip"
    with patch.object(publisher.subprocess, "run") as command:
        publisher.upload("repos/test/repo/releases/123", [artifact])
    (argv,) = command.call_args.args
    assert argv[:3] == [
        "gh",
        "api",
        "https://uploads.github.com/repos/test/repo/releases/123/assets?name=bundle.zip",
    ]
    assert argv[argv.index("--method") + 1] == "POST"
    assert argv[argv.index("--input") + 1] == str(artifact)


def check_release_target():
    repo, release, tag = (
        "test/repo",
        "repos/test/repo/releases/123",
        "v1.2.3",
    )
    commit = "a" * 40
    for actual in (commit, "b" * 40):
        responses = [
            {"tag_name": tag, "draft": False},
            {"object": {"type": "tag", "sha": "c" * 40}},
            {"object": {"type": "commit", "sha": actual}},
        ]
        with patch.object(publisher, "gh_json", side_effect=responses):
            try:
                publisher.verify_release_target(repo, release, tag, commit)
            except RuntimeError:
                assert actual != commit
            else:
                assert actual == commit


def main():
    check_release_versions()
    with TemporaryDirectory() as directory:
        root = Path(directory).resolve()
        check_archive_paths(root)
        check_macos_bundle_boundary(root)
        check_invalid_platform(root)
        check_frozen_metadata(root)
        check_local_psychopy_metadata(root / "local_psychopy")
        check_smoke_test(root)
        check_missing_info(root)
        check_publish_retry(root / "release-assets")
        check_release_target()
        check_upload_address(root)
    print(
        "Release packaging metadata, paths, smoke tests, and publication checks passed."
    )


if __name__ == "__main__":
    main()
