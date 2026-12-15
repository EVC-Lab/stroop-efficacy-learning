"""核对完整 Bundle 和 Local PsychoPy 产物并上传缺失的 GitHub Release 附件。"""

import argparse
import json
import subprocess
import tarfile
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlencode

from release_common import (
    APP_NAME,
    PLATFORM_TAGS,
    bundle_package_name,
    release_version,
    sha256,
    local_psychopy_package_name,
)
from stroop_efficacy.package_metadata import (
    BUILD_INFO_SCHEMA_VERSION,
    BUNDLE_KIND,
    LOCAL_PSYCHOPY_KIND,
    platform_key,
)


MANIFEST_NAME = "release-manifest.json"


def package_info(package):
    member = f"{APP_NAME}/build-info.json"
    if package.suffix == ".gz":
        with tarfile.open(package, "r:gz") as archive:
            with archive.extractfile(member) as metadata:
                return json.load(metadata)
    with zipfile.ZipFile(package) as archive:
        return json.loads(archive.read(member))


def verified_files(directory, version, commit):
    bundles = {
        directory / bundle_package_name(version, tag): tag for tag in PLATFORM_TAGS
    }
    local_psychopy = {
        directory / local_psychopy_package_name(version, tag): tag
        for tag in PLATFORM_TAGS
    }
    packages = {**bundles, **local_psychopy}
    checksums = {path: path.with_name(path.name + ".sha256") for path in packages}
    proofs = {
        path: path.with_name(path.name + ".build.json") for path in local_psychopy
    }
    expected = set(packages) | set(checksums.values()) | set(proofs.values())
    if set(directory.iterdir()) != expected or not all(p.is_file() for p in expected):
        raise RuntimeError("附件目录必须包含两套四平台程序、校验文件和轻量版自检记录。")

    files = {}
    for package, tag in packages.items():
        checksum = checksums[package]
        digest = sha256(package)
        if checksum.read_text(encoding="ascii").strip().split() != [
            digest,
            package.name,
        ]:
            raise RuntimeError(f"{package.name} 与其 SHA-256 文件不一致。")
        expected_kind = BUNDLE_KIND
        if package in local_psychopy:
            expected_kind = LOCAL_PSYCHOPY_KIND
            proof = json.loads(proofs[package].read_text(encoding="utf-8"))
            if proof["sha256"] != digest:
                raise RuntimeError(f"{package.name} 与构建自检的 SHA-256 不一致。")
            info = proof["build_info"]
        else:
            info = package_info(package)
        target = platform_key(
            info.get("target_platform"), info.get("target_machine", "")
        )
        if target != PLATFORM_TAGS[tag]:
            raise RuntimeError(f"{package.name} 的目标平台与附件名不一致。")
        if (
            info.get("source_commit") != commit
            or info.get("release_version") != version
        ):
            raise RuntimeError(f"{package.name} 的源码提交或版本与本次发布不一致。")
        if info.get("schema_version") != BUILD_INFO_SCHEMA_VERSION:
            raise RuntimeError(f"{package.name} 的构建清单版本不一致。")
        if info.get("package_kind") != expected_kind:
            raise RuntimeError(f"{package.name} 的构建类型与附件名不一致。")
        files[package] = digest
        files[checksum] = sha256(checksum)
    return files


def gh_json(endpoint, *flags):
    return json.loads(subprocess.check_output(["gh", "api", endpoint, *flags]))


def verify_release_target(repository, release, tag, commit):
    published = gh_json(release)
    if published["tag_name"] != tag or published["draft"]:
        raise RuntimeError("触发事件对应的 Release 标签或发布状态已改变。")

    git_api = f"repos/{repository}/git"
    target = gh_json(f"{git_api}/ref/tags/{tag}")["object"]
    while target["type"] == "tag":
        target = gh_json(f"{git_api}/tags/{target['sha']}")["object"]
    if target["type"] != "commit" or target["sha"] != commit:
        raise RuntimeError(f"标签 {tag} 与触发本次构建的提交不一致。")


def missing_assets(files, remote):
    missing = []
    for path, digest in files.items():
        existing = remote.get(path.name)
        if existing is None:
            missing.append(path)
        elif (
            existing["state"] != "uploaded"
            or existing.get("digest") != f"sha256:{digest}"
        ):
            raise RuntimeError(f"Release 已有同名但未完成或内容不同的附件：{path.name}")
    return missing


def release_assets(release):
    pages = gh_json(f"{release}/assets?per_page=100", "--paginate", "--slurp")
    return {asset["name"]: asset for page in pages for asset in page}


def upload(release, paths):
    for path in paths:
        query = urlencode({"name": path.name})
        subprocess.run(
            [
                "gh",
                "api",
                f"https://uploads.github.com/{release}/assets?{query}",
                "--method",
                "POST",
                "--header",
                "Content-Type: application/octet-stream",
                "--input",
                str(path),
                "--silent",
            ],
            check=True,
        )


def publish(directory, repository, release_id, tag, commit):
    version = release_version(tag)
    files = verified_files(directory, version, commit)
    release = f"repos/{repository}/releases/{release_id}"

    with TemporaryDirectory(prefix="release-manifest-") as temporary:
        manifest = Path(temporary) / MANIFEST_NAME
        manifest.write_text(
            json.dumps(
                {
                    "tag": tag,
                    "source_commit": commit,
                    "sha256": {path.name: digest for path, digest in files.items()},
                },
                indent=2,
                sort_keys=True,
            )
            + "\n",
            encoding="utf-8",
        )
        complete = {**files, manifest: sha256(manifest)}
        verify_release_target(repository, release, tag, commit)
        pending = missing_assets(complete, release_assets(release))
        upload(release, [path for path in pending if path != manifest])
        if missing_assets(files, release_assets(release)):
            raise RuntimeError("附件上传后未找到所有程序包和校验文件。")

        verify_release_target(repository, release, tag, commit)
        if manifest in pending:
            upload(release, [manifest])
        if missing_assets(complete, release_assets(release)):
            raise RuntimeError("Release 附件清单未通过最终核对。")
        verify_release_target(repository, release, tag, commit)
        print(f"{tag} 的全部程序包、校验文件和发布清单已核验。")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--repo", required=True)
    parser.add_argument("--release-id", type=int, required=True)
    parser.add_argument("--tag", required=True)
    parser.add_argument("--commit", required=True)
    args = parser.parse_args()
    publish(args.directory, args.repo, args.release_id, args.tag, args.commit)


if __name__ == "__main__":  # pragma: no cover -- main() tested directly
    main()
