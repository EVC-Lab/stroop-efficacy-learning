"""Verify release publication rejects incomplete or inconsistent assets."""

import hashlib
import json
import sys
import unittest
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "packaging"))
import publish_release as publisher  # noqa: E402


class PublisherTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.version = "1.2.3"
        self.commit = "a" * 40
        self.platform = "windows-x64"
        self.platforms = patch.object(
            publisher, "PLATFORM_TAGS", {self.platform: ("win32", "x64")}
        )
        self.platforms.start()
        self.addCleanup(self.platforms.stop)
        self.bundle = self.directory / publisher.bundle_package_name(
            self.version, self.platform
        )
        self.local_psychopy = self.directory / publisher.local_psychopy_package_name(
            self.version, self.platform
        )
        self.info = {
            "release_version": self.version,
            "schema_version": 2,
            "package_kind": "bundle",
            "source_commit": self.commit,
            "target_platform": "win32",
            "target_machine": "AMD64",
        }
        with zipfile.ZipFile(self.bundle, "w") as archive:
            archive.writestr(
                f"{publisher.APP_NAME}/build-info.json", json.dumps(self.info)
            )
        self.local_psychopy.write_bytes(b"synthetic launcher")
        for package in (self.bundle, self.local_psychopy):
            digest = hashlib.sha256(package.read_bytes()).hexdigest()
            package.with_name(package.name + ".sha256").write_text(
                f"{digest}  {package.name}\n", encoding="ascii"
            )
        self.proof = self.local_psychopy.with_name(
            self.local_psychopy.name + ".build.json"
        )
        self.proof_info = {
            "sha256": hashlib.sha256(self.local_psychopy.read_bytes()).hexdigest(),
            "build_info": {**self.info, "package_kind": "local_psychopy"},
        }
        self.proof.write_text(json.dumps(self.proof_info), encoding="utf-8")

    def verify(self):
        return publisher.verified_files(self.directory, self.version, self.commit)

    def test_local_psychopy_asset_names_are_used_for_all_platforms(self):
        expected = {
            "windows-x64": ".exe",
            "linux-x64": ".AppImage",
            "macos-arm64": ".dmg",
            "macos-x64": ".dmg",
        }
        for tag, suffix in expected.items():
            with self.subTest(tag=tag):
                bundle_suffix = ".tar.gz" if tag == "linux-x64" else ".zip"
                self.assertEqual(
                    publisher.bundle_package_name(self.version, tag),
                    f"{publisher.APP_NAME}-{self.version}-{tag}{bundle_suffix}",
                )
                self.assertEqual(
                    publisher.local_psychopy_package_name(self.version, tag),
                    f"{publisher.APP_NAME}-{self.version}-{tag}-local-psychopy{suffix}",
                )
        obsolete = self.local_psychopy.with_name(
            self.local_psychopy.name.replace("-local-psychopy", "-unexpected")
        )
        self.local_psychopy.rename(obsolete)
        with self.assertRaisesRegex(RuntimeError, "附件目录"):
            self.verify()

    def test_asset_set_checksum_platform_and_kind_must_match(self):
        self.assertEqual(len(self.verify()), 4)
        extra = self.directory / "unexpected"
        extra.write_text("extra", encoding="utf-8")
        with self.assertRaisesRegex(RuntimeError, "附件目录"):
            self.verify()
        extra.unlink()

        checksum = self.local_psychopy.with_name(self.local_psychopy.name + ".sha256")
        original = checksum.read_text(encoding="ascii")
        checksum.write_text(
            "0" * 64 + "  " + self.local_psychopy.name, encoding="ascii"
        )
        with self.assertRaisesRegex(RuntimeError, "SHA-256"):
            self.verify()
        checksum.write_text(original, encoding="ascii")

        for field, value, message in (
            ("target_platform", "linux", "目标平台"),
            ("package_kind", "bundle", "构建类型"),
            ("schema_version", -1, "构建清单版本"),
        ):
            with self.subTest(field=field):
                proof = {
                    **self.proof_info,
                    "build_info": {**self.proof_info["build_info"], field: value},
                }
                self.proof.write_text(json.dumps(proof), encoding="utf-8")
                with self.assertRaisesRegex(RuntimeError, message):
                    self.verify()

    def test_bundle_target_must_match_even_when_checksum_is_valid(self):
        for mismatch in ({"target_platform": "linux"}, {"target_machine": "arm64"}):
            with (
                self.subTest(mismatch=mismatch),
                patch.object(
                    publisher, "package_info", return_value={**self.info, **mismatch}
                ),
                self.assertRaisesRegex(RuntimeError, "目标平台"),
            ):
                self.verify()

    def test_full_package_requires_an_explicit_matching_kind(self):
        missing = dict(self.info)
        del missing["package_kind"]
        mismatched = {**self.info, "package_kind": "local_psychopy"}
        for info in (missing, mismatched):
            with (
                self.subTest(info=info),
                patch.object(publisher, "package_info", return_value=info),
                self.assertRaisesRegex(RuntimeError, "构建类型"),
            ):
                self.verify()

    def test_release_target_rejects_draft_and_changed_tag(self):
        for release in (
            {"tag_name": "v1.2.3", "draft": True},
            {"tag_name": "v9.9.9", "draft": False},
        ):
            with self.subTest(release=release):
                with patch.object(publisher, "gh_json", return_value=release):
                    with self.assertRaisesRegex(RuntimeError, "发布状态"):
                        publisher.verify_release_target(
                            "test/repo", "release", "v1.2.3", self.commit
                        )

    def test_paginated_asset_listing(self):
        pages = [
            [{"name": "first", "state": "uploaded"}],
            [{"name": "second", "state": "uploaded"}],
        ]
        with patch.object(publisher, "gh_json", return_value=pages) as request:
            result = publisher.release_assets("repos/test/repo/releases/1")
        self.assertEqual(set(result), {"first", "second"})
        request.assert_called_once_with(
            "repos/test/repo/releases/1/assets?per_page=100", "--paginate", "--slurp"
        )

    def test_api_json_is_decoded_and_cli_passes_release_identity(self):
        with patch.object(
            publisher.subprocess, "check_output", return_value=b'{"id": 42}'
        ) as command:
            self.assertEqual(
                publisher.gh_json("repos/test/repo/releases/42"), {"id": 42}
            )
        command.assert_called_once_with(["gh", "api", "repos/test/repo/releases/42"])
        with (
            patch.object(
                sys,
                "argv",
                [
                    "publish_release.py",
                    str(self.directory),
                    "--repo",
                    "test/repo",
                    "--release-id",
                    "42",
                    "--tag",
                    "v1.2.3",
                    "--commit",
                    self.commit,
                ],
            ),
            patch.object(publisher, "publish") as publish,
        ):
            publisher.main()
        publish.assert_called_once_with(
            self.directory, "test/repo", 42, "v1.2.3", self.commit
        )

    def test_publish_refuses_missing_assets_after_upload(self):
        with (
            patch.object(publisher, "verify_release_target"),
            patch.object(publisher, "release_assets", return_value={}),
            patch.object(publisher, "upload") as upload,
        ):
            with self.assertRaisesRegex(RuntimeError, "未找到所有程序包"):
                publisher.publish(self.directory, "test/repo", 1, "v1.2.3", self.commit)
        upload.assert_called_once()
        self.assertTrue(
            all(
                path.name != publisher.MANIFEST_NAME
                for path in upload.call_args.args[1]
            )
        )

    def test_publish_detects_missing_final_manifest(self):
        uploaded = {
            path.name: {"state": "uploaded", "digest": f"sha256:{digest}"}
            for path, digest in self.verify().items()
        }
        with (
            patch.object(publisher, "verify_release_target"),
            patch.object(
                publisher, "release_assets", side_effect=[{}, uploaded, uploaded]
            ),
            patch.object(publisher, "upload") as upload,
        ):
            with self.assertRaisesRegex(RuntimeError, "附件清单"):
                publisher.publish(self.directory, "test/repo", 1, "v1.2.3", self.commit)
        self.assertEqual(upload.call_count, 2)
        self.assertEqual(upload.call_args.args[1][0].name, publisher.MANIFEST_NAME)


if __name__ == "__main__":
    unittest.main()
