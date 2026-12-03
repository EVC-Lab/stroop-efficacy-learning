"""Persistent collection projects and immutable batch settings."""

import json
from dataclasses import asdict, dataclass
from pathlib import Path
from tempfile import TemporaryDirectory, TemporaryFile
from uuid import UUID, uuid4

from .archive import COLLECTION_MODE
from .design import run_settings
from .session_data import code_version, parameter_hash

PROJECT_FILE = "project.json"
BATCH_FILE = "batch.json"
PURPOSES = {"pilot": "预实验", "formal": "正式"}
ENTRYPOINT = Path(__file__).resolve().parent.parent / "run.py"


class CollectionError(OSError):
    """A project or batch cannot be used safely."""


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
class Protocol:
    version: str
    code_sha256: str
    parameter_sha256: str

    @classmethod
    def current(cls):
        version, entry, modules = code_version(ENTRYPOINT)
        return cls(
            version,
            parameter_hash({"entrypoint": entry, "modules": modules}),
            parameter_hash(run_settings(COLLECTION_MODE)),
        )


@dataclass(frozen=True)
class Project:
    root: Path
    id: str

    @classmethod
    def create(cls, root):
        root = Path(root).expanduser().resolve()
        project = cls(root, uuid4().hex)
        try:
            root.mkdir(parents=True, exist_ok=True)
            if any(root.iterdir()):
                raise CollectionError(
                    "新建项目请选择空文件夹。已有项目请用「打开项目」。"
                )
            _write_json(root / PROJECT_FILE, {"id": project.id})
        except CollectionError:
            raise
        except OSError:
            raise CollectionError(f"无法在此处新建采集项目。\n{root}") from None
        return project

    @classmethod
    def open(cls, root):
        root = Path(root).expanduser().resolve()
        try:
            project_id = _read_json(root / PROJECT_FILE)["id"]
            if not _valid_id(project_id):
                raise ValueError
        except (OSError, ValueError, KeyError, TypeError):
            raise CollectionError(
                f"找不到有效的采集项目。请重新定位项目文件夹。\n{root}"
            ) from None
        return cls(root, project_id)

    def verify(self):
        if self.open(self.root) != self:
            raise CollectionError("此位置已指向另一个采集项目。请重新选择项目。")
        check_writable(self.root)

    @property
    def batches_dir(self):
        return self.root / "batches"

    def batches(self):
        self.verify()
        if self.batches_dir.is_symlink() or (
            self.batches_dir.exists() and not self.batches_dir.is_dir()
        ):
            raise CollectionError("项目的批次保存目录无法使用。")
        if not self.batches_dir.exists():
            return ()
        return tuple(
            Batch.open(self, path.name)
            for path in sorted(self.batches_dir.iterdir())
            if not path.name.startswith(".")
        )


@dataclass(frozen=True)
class Batch:
    project: Project
    id: str
    label: str
    purpose: str
    protocol: Protocol
    allow_after_pilot: bool

    @property
    def root(self):
        return self.project.batches_dir / self.id

    @property
    def description(self):
        return f"{self.label} · {PURPOSES[self.purpose]}"

    @classmethod
    def create(cls, project, label, purpose, protocol, *, allow_after_pilot=False):
        label = label.strip()
        if not label or len(label) > 48 or purpose not in PURPOSES:
            raise CollectionError("请输入批次名称（最多 48 字）并选择用途。")
        batch = cls(project, uuid4().hex, label, purpose, protocol, allow_after_pilot)
        if any(item.label.casefold() == label.casefold() for item in project.batches()):
            raise CollectionError("已有同名批次，请使用其他名称。")
        try:
            project.batches_dir.mkdir(exist_ok=True)
            with TemporaryDirectory(
                prefix=".new-batch-", dir=project.batches_dir
            ) as staging:
                staged = Path(staging) / "batch"
                staged.mkdir()
                _write_json(staged / BATCH_FILE, batch._record())
                staged.rename(batch.root)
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
                or record["purpose"] not in PURPOSES
                or not isinstance(record["label"], str)
                or type(record["allow_after_pilot"]) is not bool
            ):
                raise ValueError
            record["protocol"] = Protocol(**record["protocol"])
            return cls(project, batch_id, **record)
        except (OSError, ValueError, KeyError, TypeError):
            raise CollectionError(
                "批次缺失或无法核验。请核对项目目录和配套备份。"
            ) from None

    def _record(self):
        return {
            "project_id": self.project.id,
            "id": self.id,
            "label": self.label,
            "purpose": self.purpose,
            "protocol": asdict(self.protocol),
            "allow_after_pilot": self.allow_after_pilot,
        }

    def verify(self, *, protocol=None):
        self.project.verify()
        if self.open(self.project, self.id) != self:
            raise CollectionError("批次配置已变化。请重新选择当前批次。")
        check_writable(self.root)
        if (
            self.purpose == "formal"
            and protocol is not None
            and (
                self.protocol.code_sha256 != protocol.code_sha256
                or self.protocol.parameter_sha256 != protocol.parameter_sha256
            )
        ):
            raise CollectionError(
                f"当前任务与正式批次锁定的版本或参数不一致（{self.protocol.version}）。"
                "请使用该批次确认的程序，或由导师建立新批次。"
            )
