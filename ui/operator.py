"""常驻实验员登记与场次结果界面。"""

from PyQt6 import QtCore, QtWidgets
from psychopy.gui.qtgui import ensureQtApp

from stroop_efficacy.archive import (
    MODES,
    PRACTICE_STAGES,
    SNAPSHOT_STATUS,
    STAGED_MODES,
    STATUS,
    describe_session,
    new_session_id,
    performance_first,
)
from stroop_efficacy.formal_progress import STAGE_LABELS, participant_progress
from stroop_efficacy.registration import RegistrationError, require_registered_code

from .common import confirm_action, open_folder, plain_label
from .registration import request_registration
from .session_browser import browse_sessions
from .session_result import performance_lines


class OperatorDialog(QtWidgets.QDialog):
    def keyPressEvent(self, event):
        if event.key() == QtCore.Qt.Key.Key_Escape:
            event.accept()
            return
        super().keyPressEvent(event)


def choose_practice(parent, progress):
    choices = QtWidgets.QDialog(parent)
    choices.setWindowTitle("选择练习")
    layout = QtWidgets.QVBoxLayout(choices)
    selection = None

    def select(stage):
        nonlocal selection
        selection = stage
        choices.accept()

    practice_labels = {"prac1": "按键", "prac2": "字色", "prac3": "连续作答"}
    for stage, label in practice_labels.items():
        button = QtWidgets.QPushButton(label)
        button.setObjectName(stage)
        reason = progress.blocked_reason(stage)
        button.setEnabled(not reason)
        button.clicked.connect(lambda checked=False, step=stage: select(step))
        layout.addWidget(button)
        if reason:
            layout.addWidget(plain_label(reason))
    back = QtWidgets.QPushButton("返回登记")
    back.clicked.connect(choices.reject)
    layout.addWidget(back)
    choices.exec()
    return selection


def run_operator_panel(root, *, start_session, check_devices, version):
    ensureQtApp()
    dialog = OperatorDialog()
    dialog.setWindowTitle("色词 Stroop · 实验员登记")
    dialog.setMinimumWidth(520)
    layout = QtWidgets.QVBoxLayout(dialog)

    form = QtWidgets.QGridLayout()
    form.setColumnStretch(1, 1)
    code_field = QtWidgets.QLineEdit()
    code_field.setObjectName("participant_code")
    code_field.setReadOnly(True)
    code_field.setPlaceholderText("尚未选择参与者")
    new_code = QtWidgets.QPushButton("登记参与者")
    view_profile = QtWidgets.QPushButton("查看资料")
    code_row = QtWidgets.QHBoxLayout()
    code_row.addWidget(code_field, 1)
    code_row.addWidget(new_code)
    code_row.addWidget(view_profile)
    direction_field = QtWidgets.QComboBox()
    direction_field.setObjectName("sequence_assignment")
    direction_field.addItem("自动（按编号最后一个数字）", "自动")
    direction_field.addItem("手动指定 A", "正向")
    direction_field.addItem("手动指定 B", "反向")
    path = plain_label(str(root))
    path.setObjectName("archive_path")
    for row, (caption, field) in enumerate(
        (
            ("参与者编码", code_field),
            ("序列分配", direction_field),
            ("场次保存位置", path),
            ("任务版本", plain_label(version)),
        )
    ):
        label = QtWidgets.QLabel(caption)
        label.setBuddy(field)
        form.addWidget(label, row, 0)
        if field is code_field:
            form.addLayout(code_row, row, 1)
        else:
            form.addWidget(field, row, 1)
    layout.addLayout(form)

    formal_layout = QtWidgets.QVBoxLayout()
    mode_tabs = QtWidgets.QTabBar()
    mode_tabs.setObjectName("collection_mode_tabs")
    mode_tabs.setAccessibleName("采集模式")
    mode_tabs.setDrawBase(False)
    mode_tabs.setExpanding(False)
    mode_tabs.setStyleSheet("""
        QTabBar::tab {
            background: palette(button);
            color: palette(button-text);
            border: 1px solid palette(mid);
            padding: 4px 14px;
        }
        QTabBar::tab:first {
            border-top-left-radius: 5px;
            border-bottom-left-radius: 5px;
        }
        QTabBar::tab:last {
            border-left: 0;
            border-top-right-radius: 5px;
            border-bottom-right-radius: 5px;
        }
        QTabBar::tab:selected {
            background: palette(highlight);
            color: palette(highlighted-text);
            font-weight: bold;
        }
        QTabBar::tab:selected:focus {
            border-color: palette(highlighted-text);
        }
    """)
    for mode in STAGED_MODES:
        mode_tabs.setTabData(mode_tabs.addTab(MODES[mode]), mode)
    formal_layout.addWidget(mode_tabs, alignment=QtCore.Qt.AlignmentFlag.AlignLeft)

    plan_choice = QtWidgets.QComboBox()
    plan_choice.setObjectName("formal_plan_choice")
    plan_choice.setAccessibleName("要继续的采集场次")
    formal_layout.addWidget(plan_choice)
    progress_widget = QtWidgets.QWidget()
    progress_widget.setObjectName("formal_progress")
    progress_layout = QtWidgets.QVBoxLayout(progress_widget)
    progress_layout.setContentsMargins(0, 0, 0, 0)
    progress_layout.setSpacing(2)
    progress_lines = [plain_label("") for _ in range(len(STAGE_LABELS) + 5)]
    for line in progress_lines:
        line.setWordWrap(False)
        progress_layout.addWidget(line)
    formal_layout.addWidget(progress_widget)
    formal_buttons = QtWidgets.QHBoxLayout()
    practice = QtWidgets.QPushButton("练习")
    start = QtWidgets.QPushButton("开始正式任务")
    formal_buttons.addWidget(practice)
    formal_buttons.addWidget(start)
    retest = QtWidgets.QPushButton("安排复测")
    retest.setAutoDefault(False)
    formal_buttons.addWidget(retest)
    formal_layout.addLayout(formal_buttons)
    layout.addLayout(formal_layout)

    buttons = QtWidgets.QHBoxLayout()
    history = QtWidgets.QPushButton("查找场次")
    devices = QtWidgets.QPushButton("设备检查")
    buttons.addWidget(history)
    buttons.addWidget(devices)
    buttons.addStretch()
    layout.addLayout(buttons)

    development_toggle = QtWidgets.QToolButton()
    development_toggle.setObjectName("development_toggle")
    development_toggle.setText("开发与验证")
    development_toggle.setToolButtonStyle(
        QtCore.Qt.ToolButtonStyle.ToolButtonTextBesideIcon
    )
    development_toggle.setArrowType(QtCore.Qt.ArrowType.RightArrow)
    development_toggle.setCheckable(True)
    layout.addWidget(development_toggle, alignment=QtCore.Qt.AlignmentFlag.AlignLeft)

    development = QtWidgets.QWidget()
    development.setObjectName("development_controls")
    dev_layout = QtWidgets.QFormLayout(development)
    dev_layout.setContentsMargins(16, 0, 0, 0)
    quick_root = root / "quick"
    dev_path = plain_label(str(quick_root))
    dev_path.setObjectName("development_archive_path")
    dev_start = QtWidgets.QPushButton("启动快跑")
    dev_start.setAutoDefault(False)
    dev_layout.addRow("测试编号", plain_label("自动生成"))
    dev_layout.addRow("保存位置", dev_path)
    dev_layout.addRow(dev_start)
    layout.addWidget(development)
    development.hide()

    notice = plain_label("")
    layout.addWidget(notice)
    latest = QtWidgets.QGroupBox("最近一场")
    latest_layout = QtWidgets.QVBoxLayout(latest)
    result_label = plain_label("")
    result_label.setObjectName("session_result")
    result_label.setTextInteractionFlags(
        QtCore.Qt.TextInteractionFlag.TextSelectableByMouse
    )
    latest_layout.addWidget(result_label)
    folder = QtWidgets.QPushButton("打开场次目录")
    latest_layout.addWidget(folder, alignment=QtCore.Qt.AlignmentFlag.AlignLeft)
    layout.addWidget(latest)
    latest.hide()
    layout.addStretch()
    last_path = None
    selected_code = displayed_code = displayed_plan = next_retest = None

    def collection_mode():
        return mode_tabs.tabData(mode_tabs.currentIndex())

    def switch_collection():
        nonlocal last_path, selected_code
        start.setText(
            "开始预实验任务" if collection_mode() == "pilot" else "开始正式任务"
        )
        last_path = None
        latest.hide()
        notice.clear()
        selected_code = None
        code_field.clear()
        with QtCore.QSignalBlocker(direction_field):
            direction_field.setCurrentIndex(0)
        update_preview()

    def run_in_task_window(action, *args, **kwargs):
        dialog.setEnabled(False)
        dialog.showMinimized()
        try:
            return action(*args, **kwargs)
        finally:
            dialog.setEnabled(True)
            dialog.showNormal()
            dialog.raise_()
            dialog.activateWindow()

    def show_device_check():
        try:
            notice.setText(run_in_task_window(check_devices))
        except (Exception, KeyboardInterrupt) as exc:
            notice.setText(f"设备检查未能完成。请检查显示和 PTB 键盘后重试。{exc}")

    def show_result(result, code, mode, *, plan=None, stage=None):
        nonlocal last_path
        last_path = result.path
        outcome = (
            "启动失败" if result.status == "startup_failed" else STATUS[result.status]
        )
        lines = [f"{code} · {MODES[mode]} · {outcome}"]
        if plan is not None:
            lines.append(f"计划采集场次  {plan} · {STAGE_LABELS[stage]}")
        if last_path is None:
            lines.append("本场没有可校验的存档。")
        else:
            entry = describe_session(
                last_path, code, mode, include_summary=mode in STAGED_MODES
            )
            lines += [
                f"会话编号  {entry.session_id}",
                f"保存状态  {SNAPSHOT_STATUS[entry.snapshot]}",
            ]
            if stage not in PRACTICE_STAGES:
                lines.append(f"完整区段数  {entry.completed}")
            lines += performance_lines(
                entry,
                stage,
                completed=result.status == "completed" and not result.save_failed,
            )
            lines.append(f"保存位置  {last_path}")
            if result.save_failed:
                lines.append("结束时的保存失败。上方状态仅反映当前可读取的记录。")
        if result.detail:
            lines.append(result.detail)
        result_label.setText("\n".join(lines))
        folder.setVisible(last_path is not None)
        latest.show()
        update_preview()
        if plan is not None:
            new_code.setFocus()

    def show_history():
        browse_sessions(
            root,
            selected_code or "",
            dialog,
            initial_mode="pilot" if collection_mode() == "pilot" else "",
        )
        update_preview()

    def fit_content():
        # The default Qt minimum can clip labels after the dialog grows.
        layout.activate()
        height = layout.totalHeightForWidth(dialog.width())
        if height < 0:
            height = layout.sizeHint().height()
        dialog.setMinimumHeight(height)
        return height

    def set_development_visible(visible):
        previous_height = fit_content()
        previous_size = dialog.size()
        development_toggle.setArrowType(
            QtCore.Qt.ArrowType.DownArrow if visible else QtCore.Qt.ArrowType.RightArrow
        )
        development.setVisible(visible)
        height = fit_content()
        dialog.resize(
            previous_size.width(),
            previous_size.height() + height - previous_height,
        )

    def open_registration(*, view_current=False):
        nonlocal last_path, selected_code
        if view_current and selected_code is None:
            return
        result = request_registration(
            dialog,
            root,
            collection_mode(),
            current_code=selected_code if view_current else None,
        )
        if result is None:
            return
        code, newly_issued = result
        if newly_issued or code != selected_code:
            with QtCore.QSignalBlocker(direction_field):
                direction_field.setCurrentIndex(0)
            last_path = None
            latest.hide()
            notice.clear()
        selected_code = code
        code_field.setText(code)
        update_preview()

    def update_preview():
        nonlocal displayed_code, displayed_plan, next_retest
        code = selected_code
        view_profile.setEnabled(code is not None)
        mode = collection_mode()
        collection_path = root / mode
        path.setText(str(collection_path / code if code else collection_path))
        selected = plan_choice.currentData() if code == displayed_code else None
        displayed_code, displayed_plan, next_retest = code, None, None
        choices = []
        progress = None
        sequence = None
        if code is None:
            summary = "点击「登记参与者」，选择已有参与者或登记新人。"
        else:
            try:
                require_registered_code(root, mode, code)
                participant = participant_progress(root, code, mode=mode)
            except RegistrationError as exc:
                summary = str(exc)
            except OSError:
                summary = f"无法读取{MODES[mode]}进度。请检查保存位置。"
            else:
                candidates = participant.plan_candidates()
                next_retest = participant.next_retest_plan()
                if len(candidates) == 1:
                    displayed_plan = candidates[0]
                else:
                    choices = candidates
                    if selected in candidates:
                        displayed_plan = selected
                    summary = "有多个场次待处理。请核对后选择要继续的场次。"
                if displayed_plan is not None:
                    progress = participant.for_plan(displayed_plan)
                    direction = direction_field.currentData()
                    sequence = "B" if performance_first(code, direction) else "A"
                    summary = (
                        f"第 {displayed_plan} 场 · 效能序列 {sequence}\n"
                        f"{progress.summary(sequence=sequence, start_label=start.text())}"
                    )

        with QtCore.QSignalBlocker(plan_choice):
            plan_choice.clear()
            if choices:
                plan_choice.addItem("请选择要继续的场次", None)
                for number in choices:
                    plan_choice.addItem(f"第 {number} 场", number)
                if displayed_plan is not None:
                    plan_choice.setCurrentIndex(plan_choice.findData(displayed_plan))
        plan_choice.setVisible(bool(choices))
        retest.setVisible(next_retest is not None)
        lines = summary.splitlines()
        for index, label in enumerate(progress_lines):
            label.setVisible(index < len(lines))
            if index < len(lines):
                label.setText(lines[index])
        practice.setEnabled(
            progress is not None and not progress.blocked_reason("prac1")
        )
        start.setEnabled(
            progress is not None
            and not progress.blocked_reason("main", sequence=sequence)
        )
        # Apply row visibility before the disclosure uses the dialog's size hint.
        progress_layout.activate()
        progress_widget.updateGeometry()
        fit_content()
        return progress

    def selected_info():
        if selected_code is None:
            return None
        return {"被试编号": selected_code, "漂移方向": direction_field.currentData()}

    def launch_formal(choose_stage=False):
        info = selected_info()
        if info is None:
            return
        code = info["被试编号"]
        plan = displayed_plan
        progress = update_preview()
        if plan is None or plan != displayed_plan or progress is None:
            notice.setText("场次进度已更新。请核对登记页后再启动。")
            return
        stage = choose_practice(dialog, progress) if choose_stage else "main"
        if stage is None:
            return
        sequence = "B" if performance_first(code, info["漂移方向"]) else "A"
        reason = progress.blocked_reason(stage, sequence=sequence)
        if reason:
            QtWidgets.QMessageBox.warning(dialog, "请核对练习进度", reason)
            return
        retry = progress.retry_action(stage)
        if retry:
            action, next_step = {
                "retry_main": (
                    "确认重跑任务",
                    "该场次已确认进入过完整任务。确认重跑后将从首段重新开始。",
                ),
                "retry_prac3": (
                    "确认重做第三轮练习",
                    "第三轮有未完成的记录。确认后将从第三轮首段重新开始。",
                ),
            }[retry]
            heading = f"{code} · 第 {plan} 场"
            if retry == "retry_main":
                heading += f" · 效能序列 {sequence}"
            if not confirm_action(
                dialog,
                "确认重跑",
                heading,
                next_step,
                action,
            ):
                return
        run_formal_stage(info, plan, stage, retry=retry)

    def launch_retest():
        info = selected_info()
        if info is None:
            return
        plan = next_retest
        update_preview()
        if plan is None or plan != next_retest:
            notice.setText("场次进度已更新。请先核对登记页，再安排复测。")
            return
        code = info["被试编号"]
        if confirm_action(
            dialog,
            "确认安排复测",
            f"{code} · 新建第 {plan} 场",
            "新场次会单独记录进度，并从练习 1「颜色与按键」开始。",
            "确认并开始练习",
        ):
            run_formal_stage(info, plan, "prac1", new_plan=True)

    def run_formal_stage(info, plan, stage, *, retry=None, new_plan=False):
        notice.clear()
        mode = collection_mode()
        result = run_in_task_window(
            start_session,
            info,
            mode,
            plan=plan,
            stage=stage,
            retry=retry,
            new_plan=new_plan,
        )
        show_result(result, info["被试编号"], mode, plan=plan, stage=stage)

    def launch_quick():
        code = f"QA-{new_session_id()[:16].upper()}"
        direction = direction_field.currentData()
        info = {"被试编号": code, "漂移方向": direction}
        sequence = "B" if performance_first(code, direction) else "A"
        if confirm_action(
            dialog,
            "确认启动",
            f"{code} · {MODES['quick']} · 效能序列 {sequence}",
            f"窗口模式，12 个区段，仅供检查流程。\n保存位置  {quick_root / code}",
            "确认启动",
        ):
            result = run_in_task_window(start_session, info, "quick")
            show_result(result, code, "quick")

    new_code.clicked.connect(lambda: open_registration())
    view_profile.clicked.connect(lambda: open_registration(view_current=True))
    mode_tabs.currentChanged.connect(switch_collection)
    plan_choice.currentIndexChanged.connect(update_preview)
    direction_field.currentIndexChanged.connect(update_preview)
    development_toggle.toggled.connect(set_development_visible)
    history.clicked.connect(show_history)
    devices.clicked.connect(show_device_check)
    folder.clicked.connect(lambda: open_folder(last_path, dialog))
    start.clicked.connect(lambda: launch_formal())
    practice.clicked.connect(lambda: launch_formal(choose_stage=True))
    retest.clicked.connect(launch_retest)
    dev_start.clicked.connect(launch_quick)
    new_code.setFocus()
    update_preview()
    dialog.exec()
