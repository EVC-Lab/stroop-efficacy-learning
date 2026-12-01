"""Local identity lookup and transactional participant-code assignment."""

import re
import sqlite3
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from .archive import is_session_directory

REGISTRY_DIRECTORY = ".participant-registry"
PREFIXES = {"formal": "S", "pilot": "P"}
SEX_OPTIONS = ("女", "男", "其他")
SCHEMA = """
CREATE TABLE IF NOT EXISTS participants (
    person_id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    sex TEXT NOT NULL,
    birthday TEXT NOT NULL,
    formal_code TEXT UNIQUE,
    pilot_code TEXT UNIQUE,
    CHECK (formal_code IS NOT NULL OR pilot_code IS NOT NULL)
)
"""


class RegistrationError(OSError):
    """An operator-facing error that omits identity data."""


@dataclass(frozen=True)
class Identity:
    name: str
    sex: str
    birthday: str

    def __post_init__(self):
        name = " ".join(self.name.split())
        if not name or len(name) > 64:
            raise ValueError("请输入姓名（最多 64 字）。")
        if self.sex not in SEX_OPTIONS:
            raise ValueError("请选择性别。")
        try:
            valid_date = re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", self.birthday)
            if not valid_date or date.fromisoformat(self.birthday) > date.today():
                raise ValueError
        except ValueError:
            raise ValueError("请输入有效的出生日期，格式为 YYYY-MM-DD。") from None
        object.__setattr__(self, "name", name)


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


@contextmanager
def _registry(root, *, write=False):
    path = Path(root) / REGISTRY_DIRECTORY / "participants.sqlite3"
    try:
        if write:
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        else:
            try:
                path.stat()
            except FileNotFoundError:
                yield None
                return
        access = "rwc" if write else "ro"
        with closing(
            sqlite3.connect(
                f"{path.resolve().as_uri()}?mode={access}", uri=True, timeout=3
            )
        ) as db:
            with db:
                if write:
                    db.execute(SCHEMA)
                    db.execute("BEGIN IMMEDIATE")
                yield db
    except (OSError, sqlite3.Error) as exc:
        if isinstance(exc, RegistrationError):
            raise
        raise RegistrationError(
            "本地登记表暂不可用。请检查保存位置、权限和其他登记窗口后重试。"
        ) from None


def _find(db, identity):
    if db is None:
        return ()
    rows = db.execute(
        """
        SELECT person_id, name, sex, birthday, formal_code, pilot_code
        FROM participants
        WHERE name = ? COLLATE NOCASE OR (sex = ? AND birthday = ?)
        ORDER BY (name = ? AND sex = ? AND birthday = ?) DESC, person_id
        """,
        (identity.name, identity.sex, identity.birthday) * 2,
    )
    return tuple(
        Registration(person_id, Identity(name, sex, birthday), formal, pilot)
        for person_id, name, sex, birthday, formal, pilot in rows
    )


def find_registrations(root, identity):
    """Read possible matches across both collection modes."""
    with _registry(root) as db:
        return _find(db, identity)


def code_available_for_session(root, mode, code):
    """Only a local registration or an existing session can be resumed by code."""
    column = _column(mode)
    reserved_code = re.fullmatch(r"([SP])[0-9]{3,}", code)
    if reserved_code and reserved_code[1] != PREFIXES[mode]:
        return False
    # Continuing an existing archive needs no identity information.
    try:
        if any(
            is_session_directory(path) for path in (Path(root) / mode / code).iterdir()
        ):
            return True
    except FileNotFoundError:
        pass
    with _registry(root) as db:
        return (
            db is not None
            and db.execute(
                f"SELECT 1 FROM participants WHERE {column} = ?", (code,)
            ).fetchone()
            is not None
        )


def require_registered_code(root, mode, code):
    if not code_available_for_session(root, mode, code):
        raise RegistrationError(
            "此编号在当前模式没有登记或存档。请核对编号，或使用「登记参与者」。"
        )


def _next_code(db, root, mode, column):
    prefix = PREFIXES[mode]
    issued = db.execute(
        f"SELECT {column} FROM participants WHERE {column} IS NOT NULL "
        f"ORDER BY LENGTH({column}) DESC, {column} DESC LIMIT 1"
    ).fetchone()
    highest = int(issued[0][1:]) if issued else 0
    try:
        for path in (Path(root) / mode).iterdir():
            match = re.fullmatch(rf"{prefix}([0-9]{{3,}})", path.name.upper())
            if match and path.is_dir():
                highest = max(highest, int(match[1]))
    except FileNotFoundError:
        pass
    return f"{prefix}{highest + 1:03d}"


def register_participant(
    root, mode, identity, *, reviewed, selected=None, correct=False
):
    """Recheck the reviewed matches and save the chosen registration atomically."""
    column = _column(mode)
    if selected is not None and selected not in reviewed:
        raise ValueError("请先选择并核对已有登记。")
    if correct and selected is None:
        raise ValueError("请先选择要更正的登记。")
    with _registry(root, write=True) as db:
        if _find(db, identity) != reviewed:
            raise RegistrationError("登记已被其他窗口更新。请重新核对后再提交。")
        if selected is None:
            code = _next_code(db, root, mode, column)
            db.execute(
                f"INSERT INTO participants (name, sex, birthday, {column}) VALUES (?, ?, ?, ?)",
                (identity.name, identity.sex, identity.birthday, code),
            )
        else:
            code = selected.code_for(mode)
            if correct:
                db.execute(
                    "UPDATE participants SET name = ?, sex = ?, birthday = ? WHERE person_id = ?",
                    (
                        identity.name,
                        identity.sex,
                        identity.birthday,
                        selected.person_id,
                    ),
                )
            if code is None:
                code = _next_code(db, root, mode, column)
                db.execute(
                    f"UPDATE participants SET {column} = ? WHERE person_id = ?",
                    (code, selected.person_id),
                )
    return code
