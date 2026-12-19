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


def compact_combo(combo):
    """Long choice labels can open in the menu without widening the panel."""
    combo.setSizeAdjustPolicy(
        QtWidgets.QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
    )
    combo.setMinimumContentsLength(8)
    combo.currentTextChanged.connect(combo.setToolTip)


class AdaptiveRow(QtWidgets.QHBoxLayout):
    """Keep controls in a row until their minimum widths do not fit."""

    def row_width(self):
        widths = []
        for index in range(self.count()):
            item = self.itemAt(index)
            child = item.layout()
            if isinstance(child, AdaptiveRow):
                widths.append(child.row_width())
            elif not item.isEmpty():
                widths.append(item.minimumSize().width())
        margins = self.contentsMargins()
        return (
            margins.left()
            + margins.right()
            + sum(widths)
            + max(0, len(widths) - 1) * self.spacing()
        )

    def fit_width(self, width):
        stacked = self.row_width() > width
        direction = (
            QtWidgets.QBoxLayout.Direction.TopToBottom
            if stacked
            else QtWidgets.QBoxLayout.Direction.LeftToRight
        )
        if self.direction() != direction:
            self.setDirection(direction)
        margins = self.contentsMargins()
        for index in range(self.count()):
            child = self.itemAt(index).layout()
            if isinstance(child, AdaptiveRow):
                child.fit_width(width - margins.left() - margins.right())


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
