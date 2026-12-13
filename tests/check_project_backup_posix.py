"""Standard-library-only checks for private backups on POSIX filesystems."""

import os
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from stroop_efficacy import project_backup, registration
from stroop_efficacy.collection import Batch, CollectionError, Project


def verify_posix_privacy(root):
    project = Project.create(root / "source")
    target = root / "destination"
    target.mkdir()
    target, identity = project_backup.backup_destination(project, target)
    real_reserve = project_backup.mkdtemp

    def reserve_with_broad_permissions(*args, **kwargs):
        path = Path(real_reserve(*args, **kwargs))
        path.chmod(0o755)
        return str(path)

    with patch.object(
        project_backup, "mkdtemp", side_effect=reserve_with_broad_permissions
    ):
        try:
            project_backup.backup_project(project, target, expected_identity=identity)
        except CollectionError as exc:
            assert "访问权限" in str(exc)
        else:
            raise AssertionError("A publicly readable backup directory was accepted.")
    assert not tuple(target.iterdir())

    result = project_backup.backup_project(project, target, expected_identity=identity)
    assert result.parent.stat().st_mode & 0o077 == 0
    assert result.stat().st_mode & 0o077 == 0
    assert (result / "project.json").stat().st_mode & 0o077 == 0
    assert Project.open(result).id == project.id

    batch = Batch.create(project)
    person = registration.Identity("Synthetic Participant", "其他", "2000-01-01")
    registration.register_participant(batch, person, reviewed=())
    formal = batch.root / "formal"
    formal.mkdir()
    # Linux preserves a trailing dot/space, which aliases S001 on Windows.
    alias = formal / "s001. "
    alias.touch()
    try:
        project_backup.backup_project(project, target, expected_identity=identity)
    except CollectionError as exc:
        assert "路径被普通文件占用" in str(exc)
    else:
        raise AssertionError(
            "A Windows alias for a participant directory was accepted."
        )
    assert alias.is_file() and len(tuple(target.iterdir())) == 1
    alias.unlink()
    os.mkfifo(formal / "not-a-regular-file")
    try:
        project_backup.backup_project(project, target, expected_identity=identity)
    except CollectionError as exc:
        assert "无法安全备份" in str(exc)
    else:
        raise AssertionError("A special file was copied as project data.")
    assert len(tuple(target.iterdir())) == 1


if __name__ == "__main__" and os.name == "posix":
    with TemporaryDirectory() as directory:
        verify_posix_privacy(Path(directory))
    print("POSIX backup permission and empty project checks passed.")
