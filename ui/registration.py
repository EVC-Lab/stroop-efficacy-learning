"""Operator-only participant lookup and registration dialog."""

from PyQt6 import QtCore, QtWidgets

from stroop_efficacy.archive import MODES
from stroop_efficacy.registration import (
    SEX_OPTIONS,
    Identity,
    RegistrationError,
    find_registrations,
    register_participant,
)

from .common import confirm_action, plain_label


def request_registration(parent, root, mode):
    dialog = QtWidgets.QDialog(parent)
    dialog.setWindowTitle("参与者登记")
    dialog.setMinimumWidth(520)
    layout = QtWidgets.QVBoxLayout(dialog)
    layout.addWidget(plain_label(f"{MODES[mode]} · 核对身份后领取编号"))
    form = QtWidgets.QFormLayout()
    name = QtWidgets.QLineEdit()
    name.setObjectName("registration_name")
    name.setMaxLength(64)
    sex = QtWidgets.QComboBox()
    sex.setObjectName("registration_sex")
    sex.addItem("请选择", "")
    for option in SEX_OPTIONS:
        sex.addItem(option, option)
    birthday = QtWidgets.QLineEdit()
    birthday.setObjectName("registration_birthday")
    birthday.setPlaceholderText("YYYY-MM-DD")
    form.addRow("姓名", name)
    form.addRow("性别", sex)
    form.addRow("出生日期", birthday)
    layout.addLayout(form)

    status = plain_label("填写三项后点击「核对登记」。")
    status.setObjectName("registration_status")
    layout.addWidget(status)
    candidates = QtWidgets.QListWidget()
    candidates.setObjectName("registration_candidates")
    candidates.setAccessibleName("可能匹配的参与者")
    candidates.hide()
    layout.addWidget(candidates)
    actions = QtWidgets.QHBoxLayout()
    lookup = QtWidgets.QPushButton("核对登记")
    use = QtWidgets.QPushButton("使用所选登记")
    correct = QtWidgets.QPushButton("更正资料并使用")
    create = QtWidgets.QPushButton("登记并发号")
    cancel = QtWidgets.QPushButton("取消")
    for button in (lookup, use, correct, create, cancel):
        actions.addWidget(button)
    layout.addLayout(actions)

    identity = None
    matches = ()
    code = None

    def clear_lookup(*_):
        nonlocal identity, matches
        identity, matches = None, ()
        candidates.clear()
        candidates.hide()
        use.hide()
        correct.hide()
        create.hide()
        status.setText("填写三项后点击「核对登记」。")

    def update_selection():
        row = candidates.currentRow()
        selection = matches[row] if 0 <= row < len(matches) else None
        use.setEnabled(selection is not None)
        correct.setEnabled(selection is not None and selection.identity != identity)

    def check():
        nonlocal identity, matches
        clear_lookup()
        try:
            entered = Identity(name.text(), sex.currentData(), birthday.text().strip())
            matches = find_registrations(root, entered)
        except (ValueError, RegistrationError) as exc:
            status.setText(str(exc))
            return
        identity = entered
        for record in matches:
            contact = record.identity
            codes = " · ".join(
                f"{MODES[key]} {value}"
                for key in ("formal", "pilot")
                if (value := record.code_for(key))
            )
            match_type = "三项一致" if contact == entered else "部分资料一致"
            candidates.addItem(
                f"{contact.name} · {contact.sex} · {contact.birthday} · {codes} · {match_type}"
            )
        candidates.setVisible(bool(matches))
        use.setVisible(bool(matches))
        correct.setVisible(bool(matches))
        create.setText("登记为不同参与者" if matches else "登记并发号")
        create.show()
        status.setText(
            "发现可能的已有登记。请选中一条核对，或确认是不同参与者。"
            if matches
            else "未找到匹配登记。请确认信息后发号。"
        )
        update_selection()

    def save(*, existing=False, correct_data=False):
        nonlocal code
        if identity is None:
            return
        row = candidates.currentRow()
        if existing and not 0 <= row < len(matches):
            return
        selected = matches[row] if existing else None
        if selected is None and matches:
            if not confirm_action(
                dialog,
                "确认是不同参与者",
                "确认是不同参与者",
                "已有部分或全部资料一致。请确认是另一位参与者后再发新号。",
                "确认登记新人",
                back_label="返回核对",
            ):
                return
        if selected is not None:
            detail = []
            if selected.identity != identity:
                detail.append(
                    "将按上方输入更正资料，已有实验编号保留。"
                    if correct_data
                    else "输入资料与所选登记有差异。请确认是同一位参与者，登记资料将保留。"
                )
            if selected.code_for(mode) is None:
                detail.append(
                    f"此人已有另一模式的编号。确认符合研究方案后，发放{MODES[mode]}编号。"
                )
            if detail and not confirm_action(
                dialog,
                "确认使用已有登记",
                "请核对所选登记",
                "\n".join(detail),
                "确认继续",
                back_label="返回核对",
            ):
                return
        try:
            code = register_participant(
                root,
                mode,
                identity,
                reviewed=matches,
                selected=selected,
                correct=correct_data,
            )
        except (RegistrationError, ValueError) as exc:
            clear_lookup()
            status.setText(str(exc))
            return
        dialog.accept()

    clear_lookup()
    name.textChanged.connect(clear_lookup)
    sex.currentIndexChanged.connect(clear_lookup)
    birthday.textChanged.connect(clear_lookup)
    candidates.currentRowChanged.connect(update_selection)
    lookup.clicked.connect(check)
    use.clicked.connect(lambda: save(existing=True))
    correct.clicked.connect(lambda: save(existing=True, correct_data=True))
    create.clicked.connect(lambda: save())
    cancel.clicked.connect(dialog.reject)
    lookup.setDefault(True)
    name.setFocus(QtCore.Qt.FocusReason.OtherFocusReason)
    dialog.exec()
    return code
