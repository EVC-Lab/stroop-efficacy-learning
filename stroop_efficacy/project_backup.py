"""Verified offline backups of restorable collection projects."""

import hashlib
import json
import os
import shutil
import stat
from datetime import datetime
from pathlib import Path
from tempfile import mkdtemp

from .collection import BATCH_FILE, PROJECT_FILE, CollectionError, project_change
from .file_lock import FileLockBusy, lock_file
from .registration import REGISTRY_DIRECTORY, REGISTRY_FILENAME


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


def _verify_idle(project):
    # The project gate prevents new formal runs from acquiring a session lock.
    for batch in project.batches(writable=False):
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


def _project_entries(project):
    root = project.root
    yield root / PROJECT_FILE, False
    registry = root / REGISTRY_DIRECTORY
    if os.path.lexists(registry):
        _identity(registry)
        yield registry, True
        # Keep persistent SQLite state, including a pending rollback journal or WAL.
        for suffix in ("", "-journal", "-wal"):
            path = registry / (REGISTRY_FILENAME + suffix)
            if os.path.lexists(path):
                if not stat.S_ISREG(_info(path).st_mode):
                    raise CollectionError("登记库不是普通文件。")
                yield path, False
    batches = project.batches(writable=False)
    if not (registry / REGISTRY_FILENAME).is_file() and any(
        (batch.root / "formal").is_dir() and any((batch.root / "formal").iterdir())
        for batch in batches
    ):
        raise CollectionError("项目有采集记录，但缺少配套的登记库，无法换机续采。")
    if batches:
        yield project.batches_dir, True
    for batch in batches:
        _identity(batch.root)
        yield batch.root, True
        yield batch.root / BATCH_FILE, False
        formal = batch.root / "formal"
        if os.path.lexists(formal):
            yield from _tree(formal)


def _digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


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


def backup_project(project, chosen, *, expected_identity):
    """Return the verified backup's project directory; never overwrite an old copy."""
    with project_change(project):
        project.verify(writable=False)
        _verify_idle(project)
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
            stage.mkdir(mode=0o700)
            stage_id = _identity(stage)
            hashes = {}
            deferred_marker = stage / ".project-marker.partial"
            for source, directory in _project_entries(project):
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
        except OSError:
            try:
                check_target()
                pending = result if not os.path.lexists(stage) else stage
                if stage_id is not None and _identity(pending) == stage_id:
                    shutil.rmtree(pending)
                    (reserved / "backup-manifest.json").unlink(missing_ok=True)
                    reserved.rmdir()
            except OSError:
                pass
            raise
        return result
