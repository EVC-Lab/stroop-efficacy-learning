"""Operator-only participant lookup and registration dialog."""

from PyQt6 import QtCore, QtWidgets

from stroop_efficacy.collection import PURPOSES
from stroop_efficacy.registration import (
    SEX_OPTIONS,
    Identity,
    RegistrationChanged,
    RegistrationError,
    correct_registration,
    find_correction_matches,
    find_registrations,
    get_registration,
    get_registration_by_code,
    register_participant,
)

from .common import confirm_action, plain_label


def _describe_identity(identity):
    return f"{identity.name} · {identity.sex} · {identity.birthday}"


def _describe_registration(record):
    label = record.code if record.code is not None else "本批未登记"
    other = "、".join(
        f"{name}（{PURPOSES[purpose]} {code}）"
        for name, purpose, code in record.other_batches
    )
    return f"{_describe_identity(record.identity)} · {label}" + (
        f" · 其他批次 {other}" if other else ""
    )


def request_registration(parent, root, *, current_code=None):
    details = current_code is not None
    record = None
    if details:
        try:
            record = get_registration_by_code(root, current_code)
            if record is None:
                raise RegistrationError("本批次找不到此参与者的登记。")
        except (RegistrationError, ValueError) as exc:
            QtWidgets.QMessageBox.warning(parent, "无法查看资料", str(exc))
            return None

    dialog = QtWidgets.QDialog(parent)
    dialog.setWindowTitle("参与者资料" if details else "参与者登记")
    dialog.setMinimumWidth(520)
    layout = QtWidgets.QVBoxLayout(dialog)
    code_search = QtWidgets.QWidget()
    code_row = QtWidgets.QHBoxLayout(code_search)
    code_row.setContentsMargins(0, 0, 0, 0)
    code_input = QtWidgets.QLineEdit()
    code_input.setObjectName("registration_code_search")
    code_input.setAccessibleName("已有编号")
    code_input.setPlaceholderText("已有编号")
    find_code = QtWidgets.QPushButton("查找编号")
    find_code.setAutoDefault(False)
    code_row.addWidget(code_input, 1)
    code_row.addWidget(find_code)
    layout.addWidget(code_search)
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
    cancel = QtWidgets.QPushButton("关闭" if details else "取消")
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
        button.setAutoDefault(False)
        actions.addWidget(button)
    layout.addLayout(actions)

    identity = None
    matches = ()
    code_match = None
    editing = None
    result = None

    def entered_identity():
        return Identity(name.text(), sex.currentData(), birthday.text().strip())

    def show_identity(identity):
        name.setText(identity.name)
        sex.setCurrentIndex(sex.findData(identity.sex))
        birthday.setText(identity.birthday)

    def clear_lookup(*_):
        nonlocal identity, matches, code_match
        if editing is not None or details:
            return
        identity, matches, code_match = None, (), None
        candidates.clear()
        candidates.hide()
        use.hide()
        correct.hide()
        create.hide()
        save_correction.hide()
        review_correction.hide()
        return_to_lookup.hide()
        lookup.show()
        code_search.show()
        status.setText("用已有编号查找，或填写三项资料后核对登记。")

    def selected_record():
        if code_match is not None:
            return code_match
        row = candidates.currentRow()
        return matches[row] if 0 <= row < len(matches) else None

    def update_selection():
        selected = selected_record()
        use.setEnabled(selected is not None)
        use.setText(
            "加入当前批次"
            if selected is not None and selected.code is None
            else "使用所选登记"
        )
        correct.setEnabled(selected is not None)

    def check():
        nonlocal identity, matches
        if details or editing is not None:  # pragma: no cover
            return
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

    def lookup_code():
        nonlocal code_match
        clear_lookup()
        try:
            code_match = get_registration_by_code(root, code_input.text())
            if code_match is None:
                raise RegistrationError("本批次没有这个编号。请核对编号和保存目录。")
        except (RegistrationError, ValueError) as exc:
            status.setText(str(exc))
            return
        candidates.addItem(_describe_registration(code_match))
        candidates.setCurrentRow(0)
        candidates.show()
        use.show()
        correct.show()
        status.setText("已找到该编号。请核对资料后选用。")

    def show_details(selected):
        nonlocal code_match
        code_match = selected
        code_search.hide()
        candidates.hide()
        for button in (
            lookup,
            use,
            create,
            save_correction,
            review_correction,
            return_to_lookup,
        ):
            button.hide()
        show_identity(selected.identity)
        name.setReadOnly(True)
        sex.setEnabled(False)
        birthday.setReadOnly(True)
        status.setText(f"参与者编号 {selected.code}")
        correct.setEnabled(True)
        correct.show()

    def accept_registration(code, *, newly_issued=False):
        nonlocal result
        result = code, newly_issued
        dialog.accept()

    def save(*, existing=False):
        selected = selected_record() if existing else None
        if existing and code_match is not None:
            try:
                current = get_registration_by_code(root, code_match.code)
            except RegistrationError as exc:
                status.setText(str(exc))
                return
            if current != code_match:
                lookup_code()
                status.setText("登记已更新。请重新核对后选择。")
                return
            accept_registration(code_match.code)
            return
        if identity is None or (existing and selected is None):  # pragma: no cover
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
        if (
            selected is not None
            and selected.code is None
            and not confirm_action(
                dialog,
                "确认加入本批次",
                _describe_registration(selected),
                "请按招募方案核对既往登记。加入本批后会另发编号，并从第一轮练习开始。",
                "确认加入本批",
                back_label="返回核对",
            )
        ):
            return
        try:
            code = register_participant(
                root,
                identity,
                reviewed=matches,
                selected=selected,
            )
        except (RegistrationError, ValueError) as exc:
            clear_lookup()
            status.setText(str(exc))
            return
        accept_registration(
            code, newly_issued=selected is None or selected.code is None
        )

    def begin_correction():
        nonlocal editing
        editing = selected_record()
        if editing is None:  # pragma: no cover
            return
        candidates.hide()
        code_search.hide()
        for button in (lookup, use, correct, create):
            button.hide()
        save_correction.setEnabled(True)
        save_correction.show()
        return_to_lookup.setText("取消更正" if details else "返回查找")
        return_to_lookup.show()
        name.setReadOnly(False)
        sex.setEnabled(True)
        birthday.setReadOnly(False)
        show_identity(editing.identity)
        caption = f"{editing.code} 的登记资料" if editing.code else "项目登记资料"
        status.setText(f"正在更正 {caption}。已有批次和编号会保留。")
        name.setFocus()

    def cancel_correction():
        nonlocal editing
        original_record = editing
        editing = None
        if details:
            show_details(original_record)
            return
        if code_match is not None:
            lookup_code()
            return
        original = original_record.identity
        show_identity(original)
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
        nonlocal editing
        try:
            corrected = entered_identity()
            reviewed = find_correction_matches(root, editing, corrected)
            original = editing.identity
            replaces_all = (
                original.name_key != corrected.name_key
                and original.sex != corrected.sex
                and original.birthday != corrected.birthday
            )
            comparison = (
                (
                    f"原登记  {_describe_registration(editing)}\n"
                    f"更正后  {_describe_identity(corrected)}"
                )
                if replaces_all
                else ""
            )
            if reviewed:
                matches_text = "\n".join(
                    _describe_registration(record) for record in reviewed
                )
                if not confirm_action(
                    dialog,
                    "核对更正后的匹配记录",
                    "更正后的资料与其他登记一致或相近",
                    f"{comparison}\n\n{matches_text}" if comparison else matches_text,
                    "确认是不同参与者",
                    back_label="返回更正",
                ):
                    return
            elif replaces_all and not confirm_action(
                dialog,
                "核对全部资料更正",
                "请核对这是同一位参与者。已有编号和场次会保留。",
                comparison,
                "确认更正",
                back_label="返回更正",
            ):
                return
            code = correct_registration(root, editing, corrected, reviewed=reviewed)
        except RegistrationChanged as exc:
            status.setText(str(exc))
            save_correction.setEnabled(False)
            review_correction.show()
            return
        except (RegistrationError, ValueError) as exc:
            status.setText(str(exc))
            return
        if code is None:
            editing = None
            check()
            status.setText("身份资料已更正。请核对是否加入当前批次。")
        else:
            accept_registration(code)

    if details:
        show_details(record)
    else:
        clear_lookup()
    code_input.textChanged.connect(clear_lookup)
    code_input.returnPressed.connect(lookup_code)
    find_code.clicked.connect(lookup_code)
    name.textChanged.connect(clear_lookup)
    sex.currentIndexChanged.connect(clear_lookup)
    birthday.textChanged.connect(clear_lookup)
    name.returnPressed.connect(check)
    birthday.returnPressed.connect(check)
    candidates.currentRowChanged.connect(update_selection)
    lookup.clicked.connect(check)
    use.clicked.connect(lambda: save(existing=True))
    correct.clicked.connect(begin_correction)
    save_correction.clicked.connect(commit_correction)
    review_correction.clicked.connect(review_updated_registration)
    return_to_lookup.clicked.connect(cancel_correction)
    create.clicked.connect(lambda: save())
    cancel.clicked.connect(dialog.reject)
    if details:
        cancel.setFocus(QtCore.Qt.FocusReason.OtherFocusReason)
    else:
        name.setFocus(QtCore.Qt.FocusReason.OtherFocusReason)
    dialog.exec()
    return result
