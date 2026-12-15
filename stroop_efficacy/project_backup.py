"""Verified offline backups of restorable collection projects."""

import hashlib
import json
import os
import re
import shutil
import sqlite3
import stat
import subprocess
from contextlib import closing
from datetime import datetime
from pathlib import Path
from tempfile import mkdtemp

from .archive import COLLECTION_MODE
from .collection import BATCH_FILE, PROJECT_FILE, CollectionError, project_change
from .file_lock import FileLockBusy, lock_file
from .registration import (
    REGISTRY_DIRECTORY,
    REGISTRY_FILENAME,
    RegistrationError,
    verify_archive_owner,
)

_REGISTRY = f"{REGISTRY_DIRECTORY}/{REGISTRY_FILENAME}"
_JOURNALS = ("-journal", "-wal")


def _info(path):
    details = path.lstat()
    if stat.S_ISLNK(details.st_mode) or (
        getattr(details, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    ):
        raise CollectionError("备份不支持符号链接或目录重定向。")
    return details


def _identity(path):
    details = _info(path)
    if not stat.S_ISDIR(details.st_mode):
        raise CollectionError("目标须为实际文件夹。")
    return details.st_dev, details.st_ino


def backup_destination(project, chosen):
    target = Path(chosen).resolve(strict=True)
    if target.is_relative_to(project.root):
        raise CollectionError("请选择采集项目之外的备份位置。")
    return target, _identity(target)


def _verify_idle(batches):
    # The project gate prevents new formal runs from acquiring a session lock.
    for batch in batches:
        locks = batch.root / ".formal-locks"
        if not os.path.lexists(locks):
            continue
        _identity(locks)
        for participant in locks.iterdir():
            _identity(participant)
            for path in participant.glob("*.lock"):
                if not stat.S_ISREG(_info(path).st_mode):
                    raise CollectionError("无法核对采集锁。")
                try:
                    with lock_file(path):
                        pass
                except FileLockBusy:
                    raise CollectionError(
                        "还有场次正在采集。请结束采集后再备份。"
                    ) from None


def _tree(path):
    details = _info(path)
    if stat.S_ISDIR(details.st_mode):
        yield path, True
        for child in sorted(path.iterdir()):
            yield from _tree(child)
    elif stat.S_ISREG(details.st_mode):
        yield path, False
    else:
        raise CollectionError("项目包含无法安全备份的文件。")


def _project_entries(project, batches):
    root = project.root
    yield root / PROJECT_FILE, False
    registry = root / REGISTRY_DIRECTORY
    if os.path.lexists(registry):
        _identity(registry)
        yield registry, True
        # Keep persistent SQLite state, including a pending rollback journal or WAL.
        for suffix in ("", *_JOURNALS):
            path = registry / (REGISTRY_FILENAME + suffix)
            if os.path.lexists(path):
                if not stat.S_ISREG(_info(path).st_mode):
                    raise CollectionError("登记库不是普通文件。")
                yield path, False
    if batches:
        yield project.batches_dir, True
    for batch in batches:
        _identity(batch.root)
        yield batch.root, True
        yield batch.root / BATCH_FILE, False
        formal = batch.root / COLLECTION_MODE
        if os.path.lexists(formal):
            yield from _tree(formal)


def _digest(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def _copy_file(source, target):
    if not stat.S_ISREG(_info(source).st_mode):
        raise CollectionError("项目文件类型已变化。")
    with source.open("rb") as inp:
        with os.fdopen(
            os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb"
        ) as out:
            shutil.copyfileobj(inp, out)
            out.flush()
            os.fsync(out.fileno())


def _formal_entries(root, batches):
    for batch in batches:
        formal = root / "batches" / batch.id / COLLECTION_MODE
        if os.path.lexists(formal):
            _identity(formal)
            for entry in formal.iterdir():
                yield batch.id, entry


def _check_registry_files(root, batches, *, hashes=None):
    """Check the source before reserving a target, then the verified copy."""
    if hashes is None and os.path.lexists(root / REGISTRY_DIRECTORY):
        _identity(root / REGISTRY_DIRECTORY)

    def present(name):
        return name in hashes if hashes is not None else os.path.lexists(root / name)

    if present(_REGISTRY):
        return True
    if any(present(_REGISTRY + suffix) for suffix in _JOURNALS):
        raise CollectionError("项目有事务日志，但缺少配套的登记库，无法换机续采。")
    if any(_formal_entries(root, batches)):
        raise CollectionError("项目有采集记录，但缺少配套的登记库，无法换机续采。")
    return False


def _verify_enrollments(db, stage, batches):
    entries = list(_formal_entries(stage, batches))
    if not entries:
        return
    schema = db.execute(
        "SELECT 1 FROM sqlite_schema WHERE type='table' AND name='enrollments'"
    ).fetchone()
    rows = (
        db.execute(
            "SELECT batch_id, code, owner_key FROM enrollments "
            "JOIN participants USING (person_id)"
        )
        if schema
        else ()
    )
    owners = {(batch_id, code): key for batch_id, code, key in rows}
    if not owners:
        raise CollectionError("项目有采集记录，但登记库为空，无法换机续采。")
    for batch_id, entry in entries:
        if entry.is_dir():
            key = owners.get((batch_id, entry.name))
            if key is None:
                raise CollectionError(
                    "采集记录的批次或编号与登记不匹配，无法换机续采。"
                )
            verify_archive_owner(entry, key)
        else:
            # Reserve future codes too, including aliases on Windows restores.
            code = entry.name.rstrip(" .").upper()
            if (batch_id, code) in owners or re.fullmatch(r"S[0-9]{3,}", code):
                raise CollectionError("采集编号路径被普通文件占用，无法换机续采。")


def _recover_registry(stage, hashes, *, batches=()):
    """Normalize copied SQLite state; never open the source registry for recovery."""
    if not _check_registry_files(stage, batches, hashes=hashes):
        return
    database = stage / _REGISTRY
    try:
        with closing(sqlite3.connect(f"{database.as_uri()}?mode=rw", uri=True)) as db:
            if db.execute("PRAGMA journal_mode=DELETE").fetchone() != ("delete",):
                raise CollectionError("登记库事务日志未能合并。")
            if db.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
                raise CollectionError("登记库完整性校验未通过。")
            _verify_enrollments(db, stage, batches)
    except RegistrationError as exc:
        raise CollectionError(str(exc)) from None
    except sqlite3.Error as exc:
        raise CollectionError("备份副本的登记库无法恢复，未生成完整备份。") from exc
    # The database is now self-contained. A cold journal must not be published.
    for suffix in (*_JOURNALS, "-shm"):
        (stage / (_REGISTRY + suffix)).unlink(missing_ok=True)
        hashes.pop(_REGISTRY + suffix, None)
    with database.open("r+b") as stream:
        os.fsync(stream.fileno())
    hashes[_REGISTRY] = _digest(database)


_WINDOWS_PRIVATE_ACL = r"""
$ErrorActionPreference = 'Stop'
$allowed = @([Security.Principal.WindowsIdentity]::GetCurrent().User.Value; 'S-1-5-18'; 'S-1-5-32-544') | Select-Object -Unique
$acl = [Security.AccessControl.DirectorySecurity]::new()
$acl.SetAccessRuleProtection($true, $false)
foreach ($value in $allowed) {
    $sid = [Security.Principal.SecurityIdentifier]::new($value)
    $rule = [Security.AccessControl.FileSystemAccessRule]::new($sid, 'FullControl', 'ContainerInherit,ObjectInherit', 'None', 'Allow')
    $acl.AddAccessRule($rule)
}
[IO.Directory]::SetAccessControl($env:STROOP_BACKUP_ACL_PATH, $acl)
$actual = [IO.Directory]::GetAccessControl($env:STROOP_BACKUP_ACL_PATH)
$raw = [Security.AccessControl.RawSecurityDescriptor]::new($actual.GetSecurityDescriptorBinaryForm(), 0)
if (-not $actual.AreAccessRulesProtected -or $null -eq $raw.DiscretionaryAcl -or $raw.Owner.Value -notin $allowed) { exit 1 }
$rules = @($actual.GetAccessRules($true, $true, [Security.Principal.SecurityIdentifier]))
if ($rules.Count -ne @($allowed).Count) { exit 1 }
foreach ($rule in $rules) {
    if ($rule.IdentityReference.Value -notin $allowed -or $rule.AccessControlType -ne 'Allow' -or $rule.FileSystemRights -ne 'FullControl' -or [int]$rule.InheritanceFlags -ne 3 -or $rule.PropagationFlags -ne 'None' -or $rule.IsInherited) { exit 1 }
}
"""


def _protect_backup_directory(path):
    if os.name != "nt":
        if _info(path).st_mode & 0o077:
            raise CollectionError("目标文件系统无法限制备份目录的访问权限。")
        return
    try:
        powershell = (
            Path(os.environ["SystemRoot"])
            / "System32/WindowsPowerShell/v1.0/powershell.exe"
        )
        subprocess.run(
            [
                str(powershell),
                "-NoLogo",
                "-NoProfile",
                "-NonInteractive",
                "-Command",
                _WINDOWS_PRIVATE_ACL,
            ],
            env={**os.environ, "STROOP_BACKUP_ACL_PATH": str(path)},
            stdin=subprocess.DEVNULL,
            capture_output=True,
            check=True,
            timeout=20,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
    except (KeyError, OSError, subprocess.SubprocessError) as exc:
        raise CollectionError(
            "无法验证 Windows 备份目录权限。请选择受控的本地目录"
            "或实验室批准的加密 NTFS U 盘。未复制项目资料。"
        ) from exc


def backup_project(project, chosen, *, expected_identity):
    """Return the verified backup's project directory; never overwrite an old copy."""
    with project_change(project):
        project.verify(writable=False)
        if os.path.lexists(project.batches_dir):
            _identity(project.batches_dir)
        batches = project.batches(writable=False)
        _verify_idle(batches)
        _check_registry_files(project.root, batches)
        target, identity = backup_destination(project, chosen)
        if identity != expected_identity:
            raise CollectionError("目标已变化，请重新选择并确认。")
        prefix = f"stroop-backup-{datetime.now():%Y%m%d-%H%M%S}-"
        reserved = Path(mkdtemp(prefix=prefix, dir=target))
        reserved_id = _identity(reserved)
        stage = reserved / ".incomplete"
        result = reserved / "project"

        def check_target():
            if _identity(target) != identity or _identity(reserved) != reserved_id:
                raise CollectionError("备份位置已变化，请重新选择并确认。")

        stage_id = None
        try:
            check_target()
            _protect_backup_directory(reserved)
            check_target()
            stage.mkdir(mode=0o700)
            stage_id = _identity(stage)
            hashes = {}
            deferred_marker = stage / ".project-marker.partial"
            for source, directory in _project_entries(project, batches):
                check_target()
                if _identity(stage) != stage_id:
                    raise CollectionError("备份暂存目录已变化。")
                relative = source.relative_to(project.root)
                dest = (
                    deferred_marker
                    if relative.as_posix() == PROJECT_FILE
                    else stage / relative
                )
                if directory:
                    dest.mkdir(mode=0o700)
                else:
                    hashes[relative.as_posix()] = _digest(source)
                    _copy_file(source, dest)
            actual = {
                (
                    PROJECT_FILE
                    if path == deferred_marker
                    else path.relative_to(stage).as_posix()
                ): _digest(path)
                for path, directory in _tree(stage)
                if not directory
            }
            if actual != hashes:
                raise CollectionError("备份回读校验失败。")
            check_target()
            if _identity(stage) != stage_id:
                raise CollectionError("备份暂存目录已变化。")
            _recover_registry(stage, hashes, batches=batches)
            check_target()
            with (reserved / "backup-manifest.json").open(
                "x", encoding="utf-8", newline="\n"
            ) as stream:
                json.dump({"files_sha256": hashes}, stream, indent=2, sort_keys=True)
                stream.write("\n")
                stream.flush()
                os.fsync(stream.fileno())
            check_target()
            if os.path.lexists(result):
                raise CollectionError("目标已存在，未覆盖。")
            stage.rename(result)
            if _identity(result) != stage_id:
                raise CollectionError("备份暂存目录已变化。")
            (result / deferred_marker.name).rename(result / PROJECT_FILE)
        except (Exception, KeyboardInterrupt):
            try:
                check_target()
                pending = result if not os.path.lexists(stage) else stage
                if stage_id is None:
                    reserved.rmdir()
                elif _identity(pending) == stage_id:
                    shutil.rmtree(pending)
                    (reserved / "backup-manifest.json").unlink(missing_ok=True)
                    reserved.rmdir()
            except OSError:
                pass
            raise
        return result
