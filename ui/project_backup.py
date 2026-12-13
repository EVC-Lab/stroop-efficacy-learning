"""Ask the operator to confirm a complete and restricted project backup."""

import sys
import traceback

from PyQt6 import QtCore, QtWidgets

from stroop_efficacy.collection import CollectionError
from stroop_efficacy.project_backup import backup_destination, backup_project

from .common import confirm_action


class _BackupWorker(QtCore.QThread):
    def __init__(self, project, target, identity, parent):
        super().__init__(parent)
        self.args = project, target
        self.identity = identity
        self.path = None
        self.error = None

    def run(self):
        try:
            self.path = backup_project(*self.args, expected_identity=self.identity)
        except OSError as exc:
            self.error = exc
        except (Exception, KeyboardInterrupt) as exc:
            # Capture the source stack without the exception text or local data.
            print(
                f"Unexpected project backup failure: {type(exc).__name__}",
                file=sys.stderr,
            )
            traceback.print_tb(exc.__traceback__)
            self.error = CollectionError(
                f"项目备份意外中止（{type(exc).__name__}）。未确认备份成功。"
            )


class _BackupProgress(QtWidgets.QDialog):
    def reject(self):
        # Do not interrupt a live copy when Escape is pressed.
        pass

    def closeEvent(self, event):
        event.ignore()


def _copy_with_progress(parent, project, target, identity):
    progress = _BackupProgress(parent)
    progress.setWindowTitle("正在备份项目")
    progress.setWindowFlag(QtCore.Qt.WindowType.WindowCloseButtonHint, False)
    layout = QtWidgets.QVBoxLayout(progress)
    layout.addWidget(QtWidgets.QLabel("正在复制并核验，请勿拔盘或关闭程序。"))
    indicator = QtWidgets.QProgressBar(progress)
    indicator.setRange(0, 0)
    layout.addWidget(indicator)
    worker = _BackupWorker(project, target, identity, progress)
    worker.finished.connect(progress.accept)
    QtCore.QTimer.singleShot(0, worker.start)
    progress.exec()
    worker.wait()
    if worker.error is not None:
        raise worker.error
    return worker.path


def request_project_backup(parent, project, version):
    chosen = QtWidgets.QFileDialog.getExistingDirectory(parent, "备份项目到…")
    if not chosen:
        return
    try:
        target, identity = backup_destination(project, chosen)
        if not confirm_action(
            parent,
            "确认完整项目备份",
            f"当前项目 · {version}",
            f"源项目：{project.root}\n目标位置：{target}\n\n"
            "备份包含身份登记库及所有批次。请确认该位置仅授权人员可访问；"
            "如使用 U 盘，请使用实验室批准的加密盘。程序不会验证加密状态。",
            "确认备份",
            back_label="取消",
        ):
            return
        path = _copy_with_progress(parent, project, target, identity)
    except OSError as exc:
        detail = str(exc)
        if not isinstance(exc, CollectionError):
            detail += "\n请检查连接、空间和权限后重试。"
        QtWidgets.QMessageBox.warning(parent, "备份未完成", detail)
        return
    QtWidgets.QMessageBox.information(
        parent,
        "项目备份完成",
        f"已复制并回读核验：\n{path}\n\n"
        "换机时用相同版本，在新电脑的受限本地目录打开项目副本。"
        "如使用 U 盘，请通过系统安全弹出。",
    )
