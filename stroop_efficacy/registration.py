"""Local identity lookup and transactional participant-code assignment."""

import csv
import os
import re
import sqlite3
import unicodedata
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from uuid import NAMESPACE_OID, uuid4, uuid5

from .archive import (
    ARCHIVE_OWNER_PREFIX,
    COLLECTION_MODE,
    REHEARSAL_MODE,
    archive_owner,
    is_session_directory,
    participant_code,
)
from .collection import PROJECT_FILE, Batch, CollectionError, Project, project_change
from .session_data import RECOVERY_FILE, TABLE_FIELDS

REGISTRY_DIRECTORY = ".participant-registry"
REGISTRY_FILENAME = "participants.sqlite3"
_ARCHIVE_FILES = {REGISTRY_FILENAME, "meta.json", RECOVERY_FILE, *TABLE_FIELDS}
SEX_OPTIONS = ("女", "男", "其他")
SCHEMA = """
CREATE TABLE IF NOT EXISTS participants (
    person_id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    name_key TEXT NOT NULL,
    sex TEXT NOT NULL,
    birthday TEXT NOT NULL
)
"""
ENROLLMENTS = """
CREATE TABLE IF NOT EXISTS enrollments (
    batch_id TEXT NOT NULL,
    person_id INTEGER NOT NULL REFERENCES participants(person_id),
    owner_key TEXT NOT NULL UNIQUE,
    code TEXT NOT NULL,
    label TEXT NOT NULL,
    PRIMARY KEY (batch_id, person_id),
    UNIQUE (batch_id, code)
)
"""
SELECT_REGISTRATION = """
SELECT p.person_id, p.name, p.sex, p.birthday, e.code
FROM participants p
LEFT JOIN enrollments e ON p.person_id = e.person_id AND e.batch_id = ?
"""
STALE_REGISTRATION = "登记已被其他窗口更新。请重新核对后再提交。"
STAGED_REGISTRY_ERROR = (
    "采集目录有场次数据，但缺少对应的登记表或登记表为空。请核对保存位置与备份。"
)


class RegistrationError(OSError):
    """An operator-facing error that omits identity data."""


class RegistrationChanged(RegistrationError):
    """The selected registration must be reviewed again before correction."""


@dataclass(frozen=True)
class Identity:
    name: str
    sex: str
    birthday: str

    def __post_init__(self):
        name = unicodedata.normalize("NFC", " ".join(self.name.split()))
        if not name or len(name) > 64:
            raise ValueError("请输入姓名（最多 64 字）。")
        if self.sex not in SEX_OPTIONS:
            raise ValueError("请选择性别。")
        if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", self.birthday):
            raise ValueError("请按 YYYY-MM-DD 格式填写出生日期。")
        try:
            birthday = date.fromisoformat(self.birthday)
        except ValueError:
            raise ValueError("该出生日期不存在，请核对年份、月份和日期。") from None
        if birthday > date.today():
            raise ValueError("出生日期不能晚于今天，请核对所填日期。")
        object.__setattr__(self, "name", name)

    @property
    def name_key(self):
        return unicodedata.normalize("NFC", self.name.casefold())

    def matches(self, other):
        return (self.name_key, self.sex, self.birthday) == (
            other.name_key,
            other.sex,
            other.birthday,
        )


@dataclass(frozen=True)
class Registration:
    person_id: int
    identity: Identity
    code: str | None
    other_batches: tuple[tuple[str, str], ...] = ()


def _batch_id(scope):
    return scope.id if isinstance(scope, Batch) else "local"


def _archive_root(scope):
    return scope.root if isinstance(scope, Batch) else Path(scope)


def _require_private(path):
    if path.is_symlink():
        raise RegistrationError("本地登记表及其目录须使用本地实际路径。")
    if os.name == "posix":
        details = path.stat()
        if details.st_uid != os.getuid() or details.st_mode & 0o077:
            raise RegistrationError("本地登记表及其目录须仅允许当前采集账户访问。")


def _is_auxiliary_file(entry):
    return (
        not entry.is_symlink()
        and entry.is_file()
        and entry.name.casefold() not in _ARCHIVE_FILES
    )


def _has_staged_data(root):
    try:
        return any(
            not _is_auxiliary_file(entry)
            for entry in (root / COLLECTION_MODE).iterdir()
        )
    except FileNotFoundError:
        return False


def _check_registration_root(root):
    managed = {
        REGISTRY_DIRECTORY,
        "quick",
        REHEARSAL_MODE,
        f".{REHEARSAL_MODE}-locks",
        COLLECTION_MODE,
    }
    try:
        entries = tuple(root.iterdir())
    except FileNotFoundError:
        return
    for entry in entries:
        if not entry.is_symlink():
            name = entry.name.casefold()
            if entry.name in managed and entry.is_dir():
                continue
            if name not in managed and _is_auxiliary_file(entry):
                continue
        raise RegistrationError(
            f"首次登记发现已有归档或非预期目录。请核对 {root}，"
            "或选择空数据目录新建项目。"
        )


@contextmanager
def _registry(scope, *, write=False, for_history=False):
    try:
        project = None
        if write:
            if isinstance(scope, Batch):
                project = scope.project
            elif os.path.lexists(Path(scope) / PROJECT_FILE):
                project = Project.open(scope)
        if project is not None:
            with (
                project_change(project),
                _registry_transaction(scope, write=True) as db,
            ):
                yield db
        else:
            with _registry_transaction(
                scope, write=write, for_history=for_history
            ) as db:
                yield db
    except CollectionError as exc:
        raise RegistrationError(str(exc)) from None


@contextmanager
def _registry_transaction(scope, *, write=False, for_history=False):
    batch = scope if isinstance(scope, Batch) else None
    root = batch.project.root if batch else Path(scope)
    path = root / REGISTRY_DIRECTORY / REGISTRY_FILENAME
    try:
        if batch:
            batch.verify(writable=write or not for_history)
        staged_roots = batch.project.batches_dir.iterdir() if batch else (root,)
        staged_data = any(_has_staged_data(directory) for directory in staged_roots)
        try:
            path.lstat()
        except FileNotFoundError:
            if staged_data:
                raise RegistrationError(STAGED_REGISTRY_ERROR)
            if not write:
                yield None
                return
            if not batch:
                _check_registration_root(root)
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            _require_private(path.parent)
            try:
                handle = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            except FileExistsError:
                pass  # Another window initialized the file first.
            else:
                os.close(handle)

        _require_private(path.parent)
        _require_private(path)
        access = "rw" if write else "ro"
        with closing(
            sqlite3.connect(
                f"{path.resolve().as_uri()}?mode={access}", uri=True, timeout=3
            )
        ) as db:
            with db:
                db.execute("PRAGMA foreign_keys = ON")
                db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                columns = {
                    column[1]
                    for column in db.execute("PRAGMA table_info(participants)")
                }
                has_table = bool(columns)
                if has_table and (
                    "code" in columns
                    or not db.execute("PRAGMA table_info(enrollments)").fetchall()
                ):
                    raise RegistrationError(
                        "登记表格式与本版不一致。首次使用本版请选择空数据目录。"
                    )
                if staged_data and (
                    not has_table
                    or db.execute("SELECT 1 FROM enrollments LIMIT 1").fetchone()
                    is None
                ):
                    raise RegistrationError(STAGED_REGISTRY_ERROR)
                if not has_table:
                    if not write:
                        yield None
                        return
                    if not batch:
                        _check_registration_root(root)
                    db.execute(SCHEMA)
                    db.execute(ENROLLMENTS)
                yield db
    except RegistrationError:
        raise
    except CollectionError as exc:
        raise RegistrationError(str(exc)) from None
    except (OSError, sqlite3.Error):
        raise RegistrationError(
            "本地登记表暂不可用。请检查保存位置、权限和其他登记窗口后重试。"
        ) from None


def _registration(db, row, batch_id):
    person_id, name, sex, birthday, code = row
    history = tuple(
        db.execute(
            "SELECT label, code FROM enrollments "
            "WHERE person_id = ? AND batch_id <> ? ORDER BY batch_id",
            (person_id, batch_id),
        )
    )
    return Registration(person_id, Identity(name, sex, birthday), code, history)


def _find(db, identity, batch_id):
    if db is None:
        return ()
    identity_key = (identity.name_key, identity.sex, identity.birthday)
    rows = db.execute(
        SELECT_REGISTRATION
        + """
        WHERE p.name_key = ? OR (p.sex = ? AND p.birthday = ?)
        ORDER BY (p.name_key = ? AND p.sex = ? AND p.birthday = ?) DESC, p.person_id
        """,
        (batch_id, *identity_key, *identity_key),
    )
    return tuple(_registration(db, row, batch_id) for row in rows)


def find_registrations(root, identity):
    """Read possible identity matches across the project."""
    with _registry(root) as db:
        return _find(db, identity, _batch_id(root))


def _get_registration(db, batch_id, person_id):
    if db is None:
        return None
    row = db.execute(
        SELECT_REGISTRATION + " WHERE p.person_id = ?", (batch_id, person_id)
    ).fetchone()
    return _registration(db, row, batch_id) if row is not None else None


def get_registration(root, person_id):
    with _registry(root) as db:
        return _get_registration(db, _batch_id(root), person_id)


def get_registration_by_code(root, value):
    """Look up a participant by code in the current batch."""
    code = participant_code(value)
    batch_id = _batch_id(root)
    with _registry(root) as db:
        if db is None:
            return None
        row = db.execute(
            SELECT_REGISTRATION + " WHERE e.code = ?", (batch_id, code)
        ).fetchone()
        return _registration(db, row, batch_id) if row is not None else None


def _check_archive_owner(directory, marker):
    try:
        entries = tuple(directory.iterdir())
    except FileNotFoundError:
        return False
    try:
        actual = archive_owner(entries)
    except ValueError:
        raise RegistrationError("此编号的归属标记无法校验。请核对配套备份。") from None
    if actual is not None:
        if f"{ARCHIVE_OWNER_PREFIX}{actual}" == marker.name:
            return True
        raise RegistrationError("登记表与此编号的场次归属不符。请核对配套备份。")
    if any(is_session_directory(entry, COLLECTION_MODE) for entry in entries):
        raise RegistrationError("此编号的场次缺少归属标记。请核对配套备份。")
    return False


def _owner_token(key):
    return uuid5(NAMESPACE_OID, key).hex


def verify_archive_owner(directory, owner_key):
    """Check a copied archive against its enrollment without creating a marker."""
    marker = directory / f"{ARCHIVE_OWNER_PREFIX}{_owner_token(owner_key)}"
    _check_archive_owner(directory, marker)


def _owner_tokens(db, batch_id, code):
    if db is None:
        return {}
    query = "SELECT code, owner_key FROM enrollments WHERE batch_id = ?"
    params = (batch_id,)
    if code is not None:
        query += " AND code = ?"
        params += (code,)
    return {name: _owner_token(key) for name, key in db.execute(query, params)}


def history_owners(scope, code=""):
    """Read only enrollment codes and ownership for this history query."""
    try:
        with _registry(scope, for_history=True) as db:
            return _owner_tokens(db, _batch_id(scope), code.upper() or None)
    except RegistrationError:
        # An empty lookup must still be checked: no formal archive is verified.
        return {}


def require_registered_code(root, code, *, prepare_archive=False):
    """Verify the code and its archive before preview, or bind it before saving."""
    with _registry(root) as db:
        token = _owner_tokens(db, _batch_id(root), code).get(code)
    if token is None:
        raise RegistrationError(
            "此编号在本批次未登记。请核对编号，或使用「登记参与者」。"
        )
    directory = _archive_root(root) / COLLECTION_MODE / code
    marker = directory / f"{ARCHIVE_OWNER_PREFIX}{token}"
    bound = _check_archive_owner(directory, marker)
    if prepare_archive and not bound:
        directory.mkdir(parents=True, exist_ok=True)
        marker.touch(mode=0o600, exist_ok=True)
        _check_archive_owner(directory, marker)
    return token


def _next_code(db, root):
    issued = db.execute(
        "SELECT code FROM enrollments WHERE batch_id = ? "
        "ORDER BY LENGTH(code) DESC, code DESC LIMIT 1",
        (_batch_id(root),),
    ).fetchone()
    highest = int(issued[0][1:]) if issued else 0
    code = f"S{highest + 1:03d}"
    if os.path.lexists(_archive_root(root) / COLLECTION_MODE / code):
        raise RegistrationError(
            "待发编号已有归档目录。请核对登记表与场次数据是否来自同一份备份。"
        )
    return code


def register_participant(root, identity, *, reviewed, selected=None):
    """Recheck the reviewed matches and save the batch enrollment atomically."""
    if selected is not None and selected not in reviewed:
        raise ValueError("请先选择并核对已有登记。")
    batch_id = _batch_id(root)
    batch = root if isinstance(root, Batch) else None
    with _registry(root, write=True) as db:
        if _find(db, identity, batch_id) != reviewed:
            raise RegistrationError(STALE_REGISTRATION)
        if selected is not None:
            if selected.code is not None:
                return selected.code
            person_id = selected.person_id
        else:
            person_id = db.execute(
                "INSERT INTO participants (name, name_key, sex, birthday) VALUES (?, ?, ?, ?)",
                (identity.name, identity.name_key, identity.sex, identity.birthday),
            ).lastrowid
        code = _next_code(db, root)
        db.execute(
            "INSERT INTO enrollments (batch_id, person_id, owner_key, code, label) "
            "VALUES (?, ?, ?, ?, ?)",
            (
                batch_id,
                person_id,
                uuid4().hex,
                code,
                batch.label if batch else "",
            ),
        )
    return code


def export_batch_links(batch, other, destination):
    """Export only the enrollment codes for people present in both batches."""
    if batch.project != other.project or batch.id == other.id:
        raise RegistrationError("请选择同一项目的两个不同批次。")
    other.verify()
    with _registry(batch) as db:
        pairs = (
            db.execute(
                """SELECT a.code, b.code
                   FROM enrollments a JOIN enrollments b ON a.person_id = b.person_id
                   WHERE a.batch_id = ? AND b.batch_id = ? ORDER BY a.code""",
                (batch.id, other.id),
            ).fetchall()
            if db is not None
            else ()
        )
    output = Path(destination)
    stream = output.open("x", encoding="utf-8-sig", newline="")
    try:
        with stream:
            writer = csv.writer(stream)
            writer.writerow(
                ("batch_id_1", "participant_code_1", "batch_id_2", "participant_code_2")
            )
            writer.writerows(
                (batch.id, first, other.id, second) for first, second in pairs
            )
    except OSError:
        output.unlink(missing_ok=True)
        raise
    return len(pairs)


def _other_registrations(records, person_id):
    return tuple(record for record in records if record.person_id != person_id)


def find_correction_matches(root, original, identity):
    return _other_registrations(find_registrations(root, identity), original.person_id)


def correct_registration(root, original, identity, *, reviewed):
    """Save the reviewed correction only while both registry snapshots still match."""
    with _registry(root, write=True) as db:
        if _get_registration(db, _batch_id(root), original.person_id) != original:
            raise RegistrationChanged(STALE_REGISTRATION)
        if (
            _other_registrations(
                _find(db, identity, _batch_id(root)), original.person_id
            )
            != reviewed
        ):
            raise RegistrationError("可能匹配的登记已更新。请再次核对后提交。")
        db.execute(
            "UPDATE participants SET name = ?, name_key = ?, sex = ?, birthday = ? WHERE person_id = ?",
            (
                identity.name,
                identity.name_key,
                identity.sex,
                identity.birthday,
                original.person_id,
            ),
        )
    return original.code
