"""免登记的内部演练记录，按完整任务流程独立归档。"""

import re
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory

from .archive import ARCHIVE_OWNER_PREFIX, REHEARSAL_MODE, archive_owner, new_session_id


_REHEARSAL_CODE = re.compile(r"R-\d{8}-\d{6}-[0-9A-F]{8}")


def create_rehearsal(root):
    directory = Path(root) / REHEARSAL_MODE
    directory.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    code = f"R-{stamp}-{new_session_id()[:8].upper()}"
    with TemporaryDirectory(prefix=".pending-", dir=directory) as staging:
        archive = Path(staging)
        (archive / f"{ARCHIVE_OWNER_PREFIX}{new_session_id()}").touch(mode=0o600)
        archive.rename(directory / code)
    return code


def list_rehearsals(root):
    directory = Path(root) / REHEARSAL_MODE
    try:
        return sorted(
            (
                path.name
                for path in directory.iterdir()
                if _REHEARSAL_CODE.fullmatch(path.name) and path.is_dir()
            ),
            reverse=True,
        )
    except FileNotFoundError:
        return []


def require_rehearsal_owner(root, code):
    if not _REHEARSAL_CODE.fullmatch(code):
        raise ValueError("请选择已有演练或新建演练。")
    directory = Path(root) / REHEARSAL_MODE / code
    try:
        owner = archive_owner(directory.iterdir())
    except FileNotFoundError:
        owner = None
    if owner is None:
        raise ValueError("无法核对该演练记录。请检查保存位置或新建演练。")
    return owner
