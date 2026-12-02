"""实验员界面共用的标签和目录入口。"""

from PyQt6 import QtCore, QtGui, QtWidgets


def open_folder(path, parent):
    if not QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(str(path))):
        QtWidgets.QMessageBox.warning(parent, "无法打开目录", str(path))


def plain_label(value):
    label = QtWidgets.QLabel(value)
    label.setTextFormat(QtCore.Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    return label


def confirm_action(parent, title, heading, summary, action, *, back_label="返回修改"):
    message = QtWidgets.QMessageBox(parent)
    message.setWindowTitle(title)
    message.setTextFormat(QtCore.Qt.TextFormat.PlainText)
    message.setText(heading)
    message.setInformativeText(summary)
    back = message.addButton(back_label, QtWidgets.QMessageBox.ButtonRole.RejectRole)
    begin = message.addButton(action, QtWidgets.QMessageBox.ButtonRole.AcceptRole)
    message.setDefaultButton(back)
    message.exec()
    return message.clickedButton() == begin
