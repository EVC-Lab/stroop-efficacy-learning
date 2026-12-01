"""Operator-only participant lookup and registration dialog."""

from PyQt6 import QtCore, QtWidgets

from stroop_efficacy.archive import MODES
from stroop_efficacy.registration import (
    SEX_OPTIONS,
    Identity,
    RegistrationChanged,
    RegistrationError,
    correct_registration,
    find_correction_matches,
    find_registrations,
    get_registration,
    register_participant,
)

from .common import confirm_action, plain_label


def _describe_registration(record):
    identity = record.identity
    codes = " · ".join(
        f"{MODES[mode]} {code}"
        for mode in ("formal", "pilot")
        if (code := record.code_for(mode))
    )
    return f"{identity.name} · {identity.sex} · {identity.birthday} · {codes}"


def request_registration(parent, root, mode):
    dialog = QtWidgets.QDialog(parent)
    dialog.setWindowTitle("参与者登记")
    dialog.setMinimumWidth(520)
    layout = QtWidgets.QVBoxLayout(dialog)
    layout.addWidget(plain_label(f"{MODES[mode]} · 核对身份后领取编号"))
    form = QtWidgets.QFormLayout()
    name = QtWidgets.QLineEdit()
    name.setObjectName("registration_name")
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
    correct = QtWidgets.QPushButton("更正资料")
    save_correction = QtWidgets.QPushButton("保存更正")
    review_correction = QtWidgets.QPushButton("重新核对原登记")
    return_to_lookup = QtWidgets.QPushButton("返回查找")
    create = QtWidgets.QPushButton("登记并发号")
    cancel = QtWidgets.QPushButton("取消")
    for button in (
        lookup,
        use,
        correct,
        create,
        save_correction,
        review_correction,
        return_to_lookup,
        cancel,
    ):
        actions.addWidget(button)
    layout.addLayout(actions)

    identity = None
    matches = ()
    editing = None
    result = None

    def entered_identity():
        return Identity(name.text(), sex.currentData(), birthday.text().strip())

    def clear_lookup(*_):
        nonlocal identity, matches
        if editing is not None:
            return
        identity, matches = None, ()
        candidates.clear()
        candidates.hide()
        use.hide()
        correct.hide()
        create.hide()
        save_correction.hide()
        review_correction.hide()
        return_to_lookup.hide()
        lookup.show()
        status.setText("填写三项后点击「核对登记」。")

    def selected_record():
        row = candidates.currentRow()
        return matches[row] if 0 <= row < len(matches) else None

    def update_selection():
        selected = selected_record() is not None
        use.setEnabled(selected)
        correct.setEnabled(selected)

    def check():
        nonlocal identity, matches
        clear_lookup()
        try:
            entered = entered_identity()
            matches = find_registrations(root, entered)
        except (ValueError, RegistrationError) as exc:
            status.setText(str(exc))
            return
        identity = entered
        for record in matches:
            match_type = (
                "三项一致" if record.identity.matches(entered) else "部分资料一致"
            )
            candidates.addItem(f"{_describe_registration(record)} · {match_type}")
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

    def confirm_mode(selected):
        if selected.code_for(mode) is not None:
            return True
        return confirm_action(
            dialog,
            "确认跨模式登记",
            "此人已有另一模式的编号",
            f"确认符合研究方案后，发放{MODES[mode]}编号。",
            "确认继续",
            back_label="返回核对",
        )

    def accept_registration(code, previous_code):
        nonlocal result
        result = code, previous_code is None
        dialog.accept()

    def save(*, existing=False):
        selected = selected_record() if existing else None
        if identity is None or (existing and selected is None):
            return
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
            if not selected.identity.matches(identity) and not confirm_action(
                dialog,
                "确认使用已有登记",
                "请核对所选登记",
                "输入资料与所选登记有差异。请确认是同一位参与者。登记资料将保留。",
                "确认继续",
                back_label="返回核对",
            ):
                return
            if not confirm_mode(selected):
                return
        try:
            code = register_participant(
                root,
                mode,
                identity,
                reviewed=matches,
                selected=selected,
            )
        except (RegistrationError, ValueError) as exc:
            clear_lookup()
            status.setText(str(exc))
            return
        accept_registration(
            code, selected.code_for(mode) if selected is not None else None
        )

    def begin_correction():
        nonlocal editing
        editing = selected_record()
        if editing is None:
            return
        candidates.hide()
        for button in (lookup, use, correct, create):
            button.hide()
        save_correction.setEnabled(True)
        save_correction.show()
        return_to_lookup.show()
        name.setText(editing.identity.name)
        sex.setCurrentIndex(sex.findData(editing.identity.sex))
        birthday.setText(editing.identity.birthday)
        codes = " · ".join(
            code for code in (editing.formal_code, editing.pilot_code) if code
        )
        status.setText(f"正在更正 {codes} 的登记资料。已有编号会保留。")
        name.setFocus()

    def cancel_correction():
        nonlocal editing
        original = editing.identity
        editing = None
        name.setText(original.name)
        sex.setCurrentIndex(sex.findData(original.sex))
        birthday.setText(original.birthday)
        check()

    def review_updated_registration():
        nonlocal editing
        try:
            current = get_registration(root, editing.person_id)
        except RegistrationError as exc:
            status.setText(str(exc))
            return
        if current is None:
            status.setText("原登记已无法找到。请返回查找。")
            return
        if confirm_action(
            dialog,
            "核对更新后的原登记",
            _describe_registration(current),
            "请确认这仍是要更正的参与者。当前编辑内容会保留。",
            "确认原登记",
            back_label="返回更正",
        ):
            editing = current
            review_correction.hide()
            save_correction.setEnabled(True)
            status.setText("已重新核对原登记。请检查草稿并保存更正。")

    def commit_correction():
        try:
            corrected = entered_identity()
            reviewed = find_correction_matches(root, editing, corrected)
            if reviewed and not confirm_action(
                dialog,
                "核对更正后的匹配记录",
                "更正后的资料与其他登记一致或相近",
                "\n".join(_describe_registration(record) for record in reviewed),
                "确认是不同参与者",
                back_label="返回更正",
            ):
                return
            if not confirm_mode(editing):
                return
            code = correct_registration(
                root, mode, editing, corrected, reviewed=reviewed
            )
        except RegistrationChanged as exc:
            status.setText(str(exc))
            save_correction.setEnabled(False)
            review_correction.show()
            return
        except (RegistrationError, ValueError) as exc:
            status.setText(str(exc))
            return
        accept_registration(code, editing.code_for(mode))

    clear_lookup()
    name.textChanged.connect(clear_lookup)
    sex.currentIndexChanged.connect(clear_lookup)
    birthday.textChanged.connect(clear_lookup)
    candidates.currentRowChanged.connect(update_selection)
    lookup.clicked.connect(check)
    use.clicked.connect(lambda: save(existing=True))
    correct.clicked.connect(begin_correction)
    save_correction.clicked.connect(commit_correction)
    review_correction.clicked.connect(review_updated_registration)
    return_to_lookup.clicked.connect(cancel_correction)
    create.clicked.connect(lambda: save())
    cancel.clicked.connect(dialog.reject)
    lookup.setDefault(True)
    name.setFocus(QtCore.Qt.FocusReason.OtherFocusReason)
    dialog.exec()
    return result
