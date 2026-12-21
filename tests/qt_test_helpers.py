"""Helpers for exercising real Qt dialogs in synchronous tests."""

from PyQt6 import QtCore, QtWidgets


def button(widget, text):
    for child in widget.findChildren(QtWidgets.QPushButton):
        if child.text().replace("&", "") == text:
            return child
    raise AssertionError(f"{widget.windowTitle()!r}: missing button {text!r}")


def drive_modal(title, open_dialog, interact):
    """Run one interaction inside Qt's nested exec(), propagating failures to the test."""
    errors = []
    opened = False

    def drive():
        nonlocal opened
        opened = True
        dialog = QtWidgets.QApplication.activeModalWidget()
        try:
            assert dialog is not None and title in dialog.windowTitle(), (
                title,
                dialog.windowTitle() if dialog else None,
            )
            interact(dialog)
            assert not dialog.isVisible(), f"{title}: dialog did not close"
        except BaseException as error:
            errors.append(error)
            if dialog is not None:
                dialog.reject()

    # An unexpectedly disabled trigger must not leave a callback for the next test.
    timer = QtCore.QTimer()
    timer.setSingleShot(True)
    timer.timeout.connect(drive)
    timer.start(0)
    try:
        result = open_dialog()
    finally:
        timer.stop()
    if errors:
        raise errors[0]
    assert opened, f"{title}: dialog did not open"
    return result
