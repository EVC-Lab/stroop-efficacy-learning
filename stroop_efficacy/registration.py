"""Local identity lookup and transactional participant-code assignment."""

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
    REHEARSAL_MODE,
    archive_owner,
    is_session_directory,
    participant_code,
)
from .runtime import DATA_DIR_ENV
from .session_data import RECOVERY_FILE, TABLE_FIELDS

REGISTRY_DIRECTORY = ".participant-registry"
REGISTRY_FILENAME = "participants.sqlite3"
_ARCHIVE_FILES = {REGISTRY_FILENAME, "meta.json", RECOVERY_FILE, *TABLE_FIELDS}
PREFIXES = {"formal": "S", "pilot": "P"}
SEX_OPTIONS = ("女", "男", "其他")
SCHEMA = """
CREATE TABLE IF NOT EXISTS participants (
    person_id INTEGER PRIMARY KEY,
    owner_key TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    name_key TEXT NOT NULL,
    sex TEXT NOT NULL,
    birthday TEXT NOT NULL,
    formal_code TEXT UNIQUE,
    pilot_code TEXT UNIQUE,
    CHECK (formal_code IS NOT NULL OR pilot_code IS NOT NULL)
)
"""
SELECT_REGISTRATION = (
    "SELECT person_id, name, sex, birthday, formal_code, pilot_code FROM participants"
)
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
        try:
            if (
                not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", self.birthday)
                or date.fromisoformat(self.birthday) > date.today()
            ):
                raise ValueError
        except ValueError:
            raise ValueError("请输入有效的出生日期，格式为 YYYY-MM-DD。") from None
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
    formal_code: str | None
    pilot_code: str | None

    def code_for(self, mode):
        return self.formal_code if mode == "formal" else self.pilot_code


def _column(mode):
    if mode not in PREFIXES:
        raise ValueError("请选择正式采集或预实验。")
    return f"{mode}_code"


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
    for mode in PREFIXES:
        try:
            if any(not _is_auxiliary_file(entry) for entry in (root / mode).iterdir()):
                return True
        except FileNotFoundError:
            continue
    return False


def _check_registration_root(root):
    managed = {
        REGISTRY_DIRECTORY,
        "quick",
        REHEARSAL_MODE,
        f".{REHEARSAL_MODE}-locks",
        *PREFIXES,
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
            f"或在启动前用 {DATA_DIR_ENV} 指定空数据目录。"
        )


@contextmanager
def _registry(root, *, write=False):
    root = Path(root)
    path = root / REGISTRY_DIRECTORY / REGISTRY_FILENAME
    try:
        try:
            path.lstat()
        except FileNotFoundError:
            if _has_staged_data(root):
                raise RegistrationError(STAGED_REGISTRY_ERROR)
            if not write:
                yield None
                return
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
                if write:
                    db.execute("BEGIN IMMEDIATE")
                columns = {
                    column[1]
                    for column in db.execute("PRAGMA table_info(participants)")
                }
                has_table = bool(columns)
                if has_table and "owner_key" not in columns:
                    raise RegistrationError(
                        "登记表格式与本版不一致。首次使用本版请选择空数据目录。"
                    )
                if _has_staged_data(root):
                    if (
                        not has_table
                        or db.execute(
                            SELECT_REGISTRATION + " WHERE name_key IS NOT NULL LIMIT 1"
                        ).fetchone()
                        is None
                    ):
                        raise RegistrationError(STAGED_REGISTRY_ERROR)
                if not has_table:
                    if not write:
                        yield None
                        return
                    _check_registration_root(root)
                    db.execute(SCHEMA)
                yield db
    except RegistrationError:
        raise
    except (OSError, sqlite3.Error):
        raise RegistrationError(
            "本地登记表暂不可用。请检查保存位置、权限和其他登记窗口后重试。"
        ) from None


def _registration(row):
    person_id, name, sex, birthday, formal, pilot = row
    return Registration(person_id, Identity(name, sex, birthday), formal, pilot)


def _find(db, identity):
    if db is None:
        return ()
    identity_key = (identity.name_key, identity.sex, identity.birthday)
    rows = db.execute(
        SELECT_REGISTRATION
        + """
        WHERE name_key = ? OR (sex = ? AND birthday = ?)
        ORDER BY (name_key = ? AND sex = ? AND birthday = ?) DESC, person_id
        """,
        identity_key * 2,
    )
    return tuple(map(_registration, rows))


def find_registrations(root, identity):
    """Read possible matches across both collection modes."""
    with _registry(root) as db:
        return _find(db, identity)


def _get_registration(db, person_id):
    if db is None:
        return None
    row = db.execute(
        SELECT_REGISTRATION + " WHERE person_id = ?", (person_id,)
    ).fetchone()
    return _registration(row) if row is not None else None


def get_registration(root, person_id):
    with _registry(root) as db:
        return _get_registration(db, person_id)


def get_registration_by_code(root, mode, value):
    """Look up a participant by an existing code in the selected mode."""
    column = _column(mode)
    code = participant_code(value)
    with _registry(root) as db:
        if db is None:
            return None
        row = db.execute(
            SELECT_REGISTRATION + f" WHERE {column} = ?", (code,)
        ).fetchone()
    return _registration(row) if row is not None else None


def _check_archive_owner(directory, mode, marker):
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
    if any(is_session_directory(entry, mode) for entry in entries):
        raise RegistrationError("此编号的场次缺少归属标记。请核对配套备份。")
    return False


def require_registered_code(root, mode, code, *, prepare_archive=False):
    """Verify the code and its archive before preview, or bind it before saving."""
    column = _column(mode)
    with _registry(root) as db:
        row = (
            db.execute(
                f"SELECT owner_key FROM participants WHERE {column} = ?", (code,)
            ).fetchone()
            if db is not None
            else None
        )
    if row is None:
        raise RegistrationError(
            "此编号在当前模式未登记。请核对编号，或使用「登记参与者」。"
        )
    directory = Path(root) / mode / code
    token = uuid5(NAMESPACE_OID, f"{row[0]}:{mode}").hex
    marker = directory / f"{ARCHIVE_OWNER_PREFIX}{token}"
    bound = _check_archive_owner(directory, mode, marker)
    if prepare_archive and not bound:
        directory.mkdir(parents=True, exist_ok=True)
        marker.touch(mode=0o600, exist_ok=True)
        _check_archive_owner(directory, mode, marker)
    return token


def _next_code(db, root, mode, column):
    issued = db.execute(
        f"SELECT {column} FROM participants WHERE {column} IS NOT NULL "
        f"ORDER BY LENGTH({column}) DESC, {column} DESC LIMIT 1"
    ).fetchone()
    highest = int(issued[0][1:]) if issued else 0
    code = f"{PREFIXES[mode]}{highest + 1:03d}"
    if os.path.lexists(Path(root) / mode / code):
        raise RegistrationError(
            "待发编号已有归档目录。请核对登记表与场次数据是否来自同一份备份。"
        )
    return code


def _use_registration(db, root, mode, column, selected):
    code = selected.code_for(mode)
    if code is None:
        code = _next_code(db, root, mode, column)
        db.execute(
            f"UPDATE participants SET {column} = ? WHERE person_id = ?",
            (code, selected.person_id),
        )
    return code


def register_participant(root, mode, identity, *, reviewed, selected=None):
    """Recheck the reviewed matches and save the chosen registration atomically."""
    column = _column(mode)
    if selected is not None and selected not in reviewed:
        raise ValueError("请先选择并核对已有登记。")
    with _registry(root, write=True) as db:
        if _find(db, identity) != reviewed:
            raise RegistrationError(STALE_REGISTRATION)
        if selected is not None:
            return _use_registration(db, root, mode, column, selected)
        code = _next_code(db, root, mode, column)
        db.execute(
            f"INSERT INTO participants (owner_key, name, name_key, sex, birthday, {column}) VALUES (?, ?, ?, ?, ?, ?)",
            (
                uuid4().hex,
                identity.name,
                identity.name_key,
                identity.sex,
                identity.birthday,
                code,
            ),
        )
    return code


def _other_registrations(records, person_id):
    return tuple(record for record in records if record.person_id != person_id)


def find_correction_matches(root, original, identity):
    return _other_registrations(find_registrations(root, identity), original.person_id)


def correct_registration(root, mode, original, identity, *, reviewed):
    """Save the reviewed correction only while both registry snapshots still match."""
    column = _column(mode)
    with _registry(root, write=True) as db:
        if _get_registration(db, original.person_id) != original:
            raise RegistrationChanged(STALE_REGISTRATION)
        if _other_registrations(_find(db, identity), original.person_id) != reviewed:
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
        return _use_registration(db, root, mode, column, original)
