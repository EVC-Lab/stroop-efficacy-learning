"""Persistent collection projects and immutable batch settings."""

import json
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory, TemporaryFile
from uuid import UUID, uuid4

from .archive import REHEARSAL_MODE
from .file_lock import FileLockBusy, lock_file
from .runtime import app_data_root, validate_archive_root

PROJECT_FILE = "project.json"
BATCH_FILE = "batch.json"


class CollectionError(OSError):
    """A project or batch cannot be used safely."""


@contextmanager
def project_change(project):
    """Gate backup, batch and registry changes, and new formal runs."""
    with ExitStack() as stack:
        try:
            stack.enter_context(lock_file(project.root / ".project-change.lock"))
        except FileLockBusy:
            raise CollectionError("项目正在备份或更新，请稍后重试。") from None
        except OSError:
            raise CollectionError(
                "无法锁定采集项目。请检查项目目录权限和磁盘空间后重试。"
            ) from None
        yield


def _project_directory(root):
    try:
        directory = validate_archive_root(root)
        rehearsal = (app_data_root() / REHEARSAL_MODE).resolve()
    except (OSError, RuntimeError) as exc:
        raise CollectionError(str(exc)) from None
    if directory.is_relative_to(rehearsal) or rehearsal.is_relative_to(directory):
        raise CollectionError("请选择独立的采集项目文件夹。内部演练有自己的保存目录。")
    return directory


def _valid_id(value):
    return isinstance(value, str) and len(value) == 32 and UUID(value).hex == value


def _write_json(path, value):
    with path.open("x", encoding="utf-8") as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2)


def _read_json(path):
    if path.is_symlink() or path.parent.is_symlink():
        raise CollectionError("项目和批次须使用实际目录。")
    return json.loads(path.read_text(encoding="utf-8"))


def check_writable(directory):
    try:
        with TemporaryFile(dir=directory) as probe:
            probe.write(b"ok")
            probe.flush()
    except OSError:
        raise CollectionError(
            f"保存位置不可写。请检查目录权限和磁盘空间。\n{directory}"
        ) from None


@dataclass(frozen=True)
class Project:
    root: Path
    id: str

    @classmethod
    def inspect(cls, root):
        """Return the selected directory and its project, if already initialized."""
        root = _project_directory(root)
        marker = root / PROJECT_FILE
        try:
            if marker.exists() or marker.is_symlink():
                project = cls.open(root)
                project.verify()
                return root, project
            if root.exists() and any(root.iterdir()):
                raise CollectionError(
                    "文件夹内已有其他文件。请选择已有项目或空文件夹。"
                )
        except CollectionError:
            raise
        except OSError:
            raise CollectionError(
                f"无法读取此文件夹。请核对路径和权限。\n{root}"
            ) from None
        return root, None

    @classmethod
    def create(cls, root):
        root = _project_directory(root)
        project = cls(root, uuid4().hex)
        try:
            root.mkdir(parents=True, exist_ok=True)
            if any(root.iterdir()):
                raise CollectionError("新建项目需要空文件夹。请另选一个空文件夹。")
            _write_json(root / PROJECT_FILE, {"id": project.id})
        except CollectionError:
            raise
        except OSError:
            raise CollectionError(f"无法在此处新建采集项目。\n{root}") from None
        return project

    @classmethod
    def open(cls, root):
        root = _project_directory(root)
        try:
            project_id = _read_json(root / PROJECT_FILE)["id"]
            if not _valid_id(project_id):
                raise ValueError
        except (OSError, ValueError, KeyError, TypeError):
            raise CollectionError(
                f"找不到有效的采集项目。请重新定位项目文件夹。\n{root}"
            ) from None
        return cls(root, project_id)

    def verify(self, *, writable=True):
        if self.open(self.root) != self:
            raise CollectionError("此位置已指向另一个采集项目。请重新选择项目。")
        if writable:
            check_writable(self.root)

    @property
    def batches_dir(self):
        return self.root / "batches"

    def batches(self, *, writable=True):
        self.verify(writable=writable)
        try:
            if self.batches_dir.is_symlink():
                raise CollectionError("批次保存目录须使用实际目录。")
            paths = tuple(self.batches_dir.iterdir())
        except FileNotFoundError:
            return ()
        except CollectionError:
            raise
        except OSError:
            raise CollectionError(
                "无法读取批次。请检查批次目录及其读取权限。"
            ) from None
        batches = (
            Batch.open(self, path.name)
            for path in paths
            if not path.name.startswith(".")
        )
        return tuple(sorted(batches, key=lambda batch: batch.number))


@dataclass(frozen=True)
class Batch:
    project: Project
    id: str
    number: int
    created_at: str

    @property
    def root(self):
        return self.project.batches_dir / self.id

    @property
    def label(self):
        return f"第 {self.number} 批"

    @property
    def description(self):
        return f"{self.label} · {self.created_at[:10]}"

    @classmethod
    def create(cls, project):
        project.verify()
        try:
            with (
                project_change(project),
                lock_file(project.root / ".batch-creation.lock"),
            ):
                existing = project.batches()
                batch = cls(
                    project,
                    uuid4().hex,
                    existing[-1].number + 1 if existing else 1,
                    datetime.now().astimezone().isoformat(timespec="seconds"),
                )
                project.batches_dir.mkdir(exist_ok=True)
                with TemporaryDirectory(
                    prefix=".new-batch-", dir=project.batches_dir
                ) as staging:
                    staged = Path(staging) / "batch"
                    staged.mkdir()
                    _write_json(staged / BATCH_FILE, batch._record())
                    staged.rename(batch.root)
        except FileLockBusy:
            raise CollectionError("另一个窗口正在新建批次。请稍后重试。") from None
        except CollectionError:
            raise
        except OSError:
            raise CollectionError("无法新建批次。请检查项目保存位置。") from None
        return batch

    @classmethod
    def open(cls, project, batch_id):
        try:
            if not _valid_id(batch_id) or project.batches_dir.is_symlink():
                raise ValueError
            record = _read_json(project.batches_dir / batch_id / BATCH_FILE)
            if (
                record.pop("project_id") != project.id
                or record.pop("id") != batch_id
                or type(record["number"]) is not int
                or record["number"] < 1
            ):
                raise ValueError
            datetime.fromisoformat(record["created_at"])
            return cls(project, batch_id, **record)
        except (OSError, ValueError, KeyError, TypeError):
            raise CollectionError(
                "批次缺失或无法核验。请核对项目目录和配套备份。"
            ) from None

    def _record(self):
        return {
            "project_id": self.project.id,
            "id": self.id,
            "number": self.number,
            "created_at": self.created_at,
        }

    def verify(self, *, writable=True):
        """History needs the same project and batch checks without write probes."""
        self.project.verify(writable=writable)
        if self.open(self.project, self.id) != self:
            raise CollectionError("批次配置已变化。请重新选择当前批次。")
        if writable:
            check_writable(self.root)
