"""Ask the operator to confirm a complete and restricted project backup."""

from PyQt6 import QtWidgets

from stroop_efficacy.project_backup import backup_destination, backup_project

from .common import confirm_action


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
        path = backup_project(project, target, expected_identity=identity)
    except OSError as exc:
        QtWidgets.QMessageBox.warning(
            parent, "备份未完成", f"{exc}\n请检查连接、空间和权限后重试。"
        )
        return
    QtWidgets.QMessageBox.information(
        parent,
        "项目备份完成",
        f"已复制并回读核验：\n{path}\n\n"
        "换机时用相同版本，在新电脑的受限本地目录打开项目副本。"
        "如使用 U 盘，请通过系统安全弹出。",
    )
