"""常驻实验员登记与场次结果界面。"""

import sys
from dataclasses import dataclass
from math import ceil
from pathlib import Path
from platform import python_version
from tempfile import gettempdir

from PyQt6 import QtCore, QtGui, QtWidgets
from psychopy.gui.qtgui import ensureQtApp

from stroop_efficacy.archive import (
    MODES,
    PRACTICE_STAGES,
    REHEARSAL_MODE,
    SNAPSHOT_STATUS,
    STAGED_MODES,
    STATUS,
    describe_session,
    new_session_id,
    performance_first,
)
from stroop_efficacy.formal_progress import (
    PRACTICE_BUTTON_LABELS,
    STAGE_LABELS,
    FormalProgress,
    ParticipantProgress,
    participant_progress,
)
from stroop_efficacy.collection import CollectionError
from stroop_efficacy.registration import RegistrationError, require_registered_code
from stroop_efficacy.runtime import (
    app_data_root,
    bundled_build_info,
    local_psychopy_in_matrix,
)

from .collection import request_collection
from .common import AdaptiveRow, compact_combo, confirm_action, open_folder, plain_label
from .device_check import (
    DEVICE_CHECK_CANCELLED,
    DEVICE_STILL_ACTIVE,
    device_check_pending,
    run_device_check,
)
from .project_backup import request_project_backup
from .registration import request_registration
from .rehearsal import RehearsalControls
from .session_browser import browse_sessions
from .session_result import performance_lines


class WrappingText(QtWidgets.QTextEdit):
    """按窗口宽度折行，保留可复制的完整路径和会话编号。"""

    def __init__(self, text=""):
        super().__init__()
        self.setReadOnly(True)
        self.setFocusPolicy(QtCore.Qt.FocusPolicy.ClickFocus)
        self.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        self.setStyleSheet("background: transparent;")
        self.setWordWrapMode(QtGui.QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        self.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.document().setDocumentMargin(0)
        policy = self.sizePolicy()
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)
        self.setPlainText(text)
        self.textChanged.connect(self.updateGeometry)

    def minimumSizeHint(self):
        return QtCore.QSize(0, self.fontMetrics().height())

    def sizeHint(self):
        return self.minimumSizeHint()

    def heightForWidth(self, width):
        document = self.document().clone()
        document.setTextWidth(width)
        return ceil(document.size().height())


OPERATOR_WIDTH = 490


class OperatorDialog(QtWidgets.QDialog):
    def __init__(self):
        super().__init__()
        self.content = QtWidgets.QWidget()
        self.content_layout = QtWidgets.QVBoxLayout(self.content)
        self.reflow = []
        self.preferred_width = OPERATOR_WIDTH
        self.extra_height = 0
        self.fitting = False
        self.state_transition = False
        self.scroll = QtWidgets.QScrollArea()
        self.scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        self.scroll.setWidgetResizable(True)
        self.scroll.setWidget(self.content)
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.scroll)
        self.geometry_update = QtCore.QTimer(self)
        self.geometry_update.setSingleShot(True)
        self.geometry_update.timeout.connect(self.fit_content)
        self.screen_connections = ()
        self.resize(min(OPERATOR_WIDTH, self.work_area().width()), self.height())

    def showEvent(self, event):
        super().showEvent(event)
        # 窗口显示后，Qt 才能提供标题栏和边框的实际尺寸。
        if not self.screen_connections:
            handle = self.windowHandle()
            handle.screenChanged.connect(self.watch_screen)
            self.watch_screen(handle.screen())
        else:
            self.schedule_geometry_update()

    def watch_screen(self, screen):
        if screen is None:
            return
        for connection in self.screen_connections:
            QtCore.QObject.disconnect(connection)
        self.screen_connections = (
            screen.availableGeometryChanged.connect(self.schedule_geometry_update),
            screen.logicalDotsPerInchChanged.connect(self.schedule_geometry_update),
        )
        self.schedule_geometry_update()

    def schedule_geometry_update(self):
        self.geometry_update.start(0)

    def work_area(self):
        return self.screen().availableGeometry().adjusted(8, 8, -8, -8)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QtCore.QEvent.Type.WindowStateChange:
            self.state_transition = True
        if event.type() in (
            QtCore.QEvent.Type.FontChange,
            QtCore.QEvent.Type.StyleChange,
            QtCore.QEvent.Type.WindowStateChange,
        ):
            self.schedule_geometry_update()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.fitting or not self.isVisible() or not event.oldSize().isValid():
            return
        width_changed = event.size().width() != event.oldSize().width()
        if not (
            self.state_transition
            or self.isMinimized()
            or self.isMaximized()
            or self.isFullScreen()
        ):
            if width_changed:
                self.preferred_width = self.width()
            if event.size().height() != event.oldSize().height():
                self.extra_height = max(0, self.height() - self.minimumHeight())
        if width_changed:
            self.schedule_geometry_update()

    def measure_content(self, width):
        margins = self.content_layout.contentsMargins()
        for reflow in self.reflow:
            reflow(width - margins.left() - margins.right())
        self.content_layout.activate()
        height = self.content_layout.totalHeightForWidth(width)
        return height if height >= 0 else self.content_layout.sizeHint().height()

    def content_height(self, width, available_height):
        height = self.measure_content(width)
        if height > available_height:
            # A vertical scrollbar can add another line to wrapped content.
            extent = self.scroll.verticalScrollBar().sizeHint().width()
            height = self.measure_content(max(1, width - extent))
        return height

    def fit_content(self):
        if self.isMinimized():
            return
        if self.isMaximized() or self.isFullScreen():
            self.content.setMinimumHeight(
                self.content_height(self.width(), self.height())
            )
            return
        area = self.work_area()
        borders = self.frameGeometry().size() - self.size()
        limit = area.size() - borders
        self.fitting = True
        try:
            self.setMaximumSize(limit)
            minimum_width = min(OPERATOR_WIDTH, limit.width())
            width = min(limit.width(), max(minimum_width, self.preferred_width))
            height = self.content_height(width, limit.height())
            self.content.setMinimumHeight(height)
            self.setMinimumSize(minimum_width, min(height, limit.height()))
            self.resize(width, min(height + self.extra_height, limit.height()))
        finally:
            self.fitting = False
            self.state_transition = False

        if not self.isVisible():
            return
        frame = self.frameGeometry()
        x = max(area.left(), min(frame.x(), area.right() + 1 - frame.width()))
        y = max(area.top(), min(frame.y(), area.bottom() + 1 - frame.height()))
        if frame.topLeft() != QtCore.QPoint(x, y):
            self.move(x, y)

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

    hint = ""
    for stage in PRACTICE_STAGES:
        label = PRACTICE_BUTTON_LABELS[stage]
        button = QtWidgets.QPushButton(label)
        button.setObjectName(stage)
        reason = progress.blocked_reason(stage)
        button.setEnabled(not reason)
        button.clicked.connect(lambda checked=False, step=stage: select(step))
        layout.addWidget(button)
        if reason:
            hint = hint or reason
        elif progress.has_unfinished_attempt(stage):
            hint = f"「{label}」上次未完成，本次从头开始。"
    if hint:
        layout.addWidget(plain_label(hint))
    back = QtWidgets.QPushButton("返回")
    back.clicked.connect(choices.reject)
    layout.addWidget(back)
    choices.exec()
    return selection


@dataclass(frozen=True)
class FormalPreview:
    """登记页的一次预览，不代替启动时的进度复核。"""

    summary: str
    choices: tuple[int, ...] = ()
    plan: int | None = None
    next_retest: int | None = None
    progress: FormalProgress | None = None
    can_practice: bool = False
    can_start: bool = False


def formal_preview(
    participant: ParticipantProgress, code, direction, *, selected, start_label
) -> FormalPreview:
    """从已读取的进度计算下一步；多个待处理场次不能默认选中任何一场。"""
    candidates = tuple(participant.plan_candidates())
    if len(candidates) == 1:
        plan = candidates[0]
        choices = ()
    elif selected in candidates:
        plan = selected
        choices = candidates
    else:
        return FormalPreview(
            "有多个场次待处理。请核对后选择要继续的场次。", choices=candidates
        )

    progress = participant.for_plan(plan)
    sequence = "B" if performance_first(code, direction) else "A"
    return FormalPreview(
        summary=(
            f"第 {plan} 场 · 效能序列 {sequence}\n"
            f"{progress.summary(sequence=sequence, start_label=start_label)}"
        ),
        choices=choices,
        plan=plan,
        next_retest=participant.next_retest_plan(),
        progress=progress,
        can_practice=not progress.blocked_reason("prac1"),
        can_start=not progress.blocked_reason("main", sequence=sequence),
    )


def show_local_environment(parent):
    import psychopy
    import psychtoolbox

    details = QtWidgets.QMessageBox(parent)
    details.setWindowTitle("本机 PsychoPy 环境")
    details.setTextFormat(QtCore.Qt.TextFormat.PlainText)
    details.setText(
        f"当前使用 Python {python_version()} · PsychoPy {psychopy.__version__}"
    )
    details.setInformativeText(
        f"{sys.executable}\n"
        f"Qt {QtCore.qVersion()} / PyQt {QtCore.PYQT_VERSION_STR} / "
        f"Psychtoolbox {getattr(psychtoolbox, '__version__', 'unknown')}\n\n"
        "如需更换，请关闭本窗口和实验程序，再通过轻量版的 "
        "--choose-python 选项启动。"
    )
    details.exec()


def run_operator_panel(root, *, start_session, check_devices, version, collection=None):
    ensureQtApp()
    project = batch = None
    startup_notice = ""
    if collection is not None:
        project, batch, startup_notice = collection.restore()
        root = project.root if project else None
    rehearsal_root = app_data_root() if collection is not None else root
    formal_root = batch.root if batch else root
    quick_archive_root = Path(gettempdir()) / f"stroop-efficacy-{new_session_id()}"
    quick_root = quick_archive_root / "quick"

    dialog = OperatorDialog()
    dialog.setWindowTitle("色词 Stroop · 实验员登记")
    layout = dialog.content_layout

    form = QtWidgets.QFormLayout()
    form.setRowWrapPolicy(QtWidgets.QFormLayout.RowWrapPolicy.WrapLongRows)
    form.setFieldGrowthPolicy(
        QtWidgets.QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow
    )
    form.setLabelAlignment(QtCore.Qt.AlignmentFlag.AlignLeft)
    code_field = QtWidgets.QLineEdit()
    code_field.setObjectName("participant_code")
    code_field.setReadOnly(True)
    code_field.setPlaceholderText("尚未选择参与者")
    new_code = QtWidgets.QPushButton("登记参与者")
    view_profile = QtWidgets.QPushButton("查看资料")
    code_row = AdaptiveRow()
    code_row.addWidget(code_field, 1)
    code_actions = AdaptiveRow()
    code_actions.addWidget(new_code)
    code_actions.addWidget(view_profile)
    code_row.addLayout(code_actions)
    direction_field = QtWidgets.QComboBox()
    direction_field.setObjectName("sequence_assignment")
    compact_combo(direction_field)
    direction_field.addItem("自动（按编号最后一个数字）", "自动")
    direction_field.setAccessibleDescription("自动按参与者编号的最后一个数字分配序列。")
    direction_field.addItem("手动指定 A", "正向")
    direction_field.addItem("手动指定 B", "反向")
    path = WrappingText(str(root) if root is not None else "尚未选择项目")
    path.setObjectName("archive_path")
    version_field = WrappingText(version)
    version_field.setObjectName("operator_version")
    captions = []
    for caption, field in (
        ("参与者编码", code_field),
        ("序列分配", direction_field),
        ("保存位置" if collection is not None else "本批保存目录", path),
        ("任务版本", version_field),
    ):
        label = QtWidgets.QLabel(caption)
        label.setBuddy(field)
        captions.append(label)
        form.addRow(label, code_row if field is code_field else field)

    def fit_code_row(width):
        caption_width = max(label.sizeHint().width() for label in captions)
        code_row.fit_width(width - caption_width - form.horizontalSpacing())

    dialog.reflow.append(fit_code_row)
    if collection is not None:
        batch_label = plain_label("")
        batch_label.setObjectName("active_batch")
        config_row = AdaptiveRow()
        config_row.addWidget(batch_label, 1)
        config_actions = AdaptiveRow()
        config_row.addLayout(config_actions)
        dialog.reflow.append(config_row.fit_width)
        config = QtWidgets.QPushButton("采集设置")
        config.setAutoDefault(False)
        open_archive = QtWidgets.QPushButton("打开目录")
        open_archive.setAutoDefault(False)
        config_actions.addWidget(config)
        config_actions.addWidget(open_archive)
        backup = QtWidgets.QPushButton("备份项目到…")
        backup.setAutoDefault(False)
        config_actions.addWidget(backup)
        for top, below in ((open_archive, new_code), (backup, view_profile)):
            width = max(top.sizeHint().width(), below.sizeHint().width())
            top.setMinimumWidth(width)
            below.setMinimumWidth(width)
        layout.addLayout(config_row)
    layout.addLayout(form)

    formal_layout = QtWidgets.QVBoxLayout()
    plan_choice = QtWidgets.QComboBox()
    plan_choice.setObjectName("formal_plan_choice")
    plan_choice.setAccessibleName("要继续的采集场次")
    compact_combo(plan_choice)
    formal_layout.addWidget(plan_choice)
    progress_widget = QtWidgets.QWidget()
    progress_widget.setObjectName("formal_progress")
    progress_layout = QtWidgets.QVBoxLayout(progress_widget)
    progress_layout.setContentsMargins(0, 0, 0, 0)
    progress_layout.setSpacing(2)
    progress_lines = [plain_label("") for _ in range(len(STAGE_LABELS) + 5)]
    for line in progress_lines:
        progress_layout.addWidget(line)
    formal_layout.addWidget(progress_widget)
    formal_buttons = AdaptiveRow()
    dialog.reflow.append(formal_buttons.fit_width)
    practice = QtWidgets.QPushButton("练习")
    start = QtWidgets.QPushButton("开始任务")
    for action in (practice, start):
        action.setMinimumWidth(96)
        formal_buttons.addWidget(action)
    primary_font = start.font()
    primary_font.setBold(True)
    start.setFont(primary_font)
    retest = QtWidgets.QPushButton("安排复测")
    retest.setAutoDefault(False)
    formal_buttons.addWidget(retest)
    formal_buttons.addStretch(1)
    formal_layout.addLayout(formal_buttons)
    layout.addLayout(formal_layout)

    buttons = AdaptiveRow()
    history = QtWidgets.QPushButton("查找场次")
    devices = QtWidgets.QPushButton("设备检查")
    buttons.addWidget(history)
    buttons.addWidget(devices)
    info = bundled_build_info()
    if info and info.get("package_kind") == "local_psychopy":
        import psychopy

        if not local_psychopy_in_matrix(python_version(), psychopy.__version__):
            warning = plain_label(
                f"Python {python_version()} · PsychoPy {psychopy.__version__} "
                "未纳入本平台自动测试，兼容性未确认。可继续使用，采集前请先检查设备并演练。"
            )
            warning.setObjectName("local_environment_warning")
            layout.insertWidget(0, warning)
        local_environment = QtWidgets.QPushButton("本机环境…")
        local_environment.setAutoDefault(False)
        local_environment.clicked.connect(lambda: show_local_environment(dialog))
        buttons.addWidget(local_environment)
    cancelled_status = plain_label(DEVICE_CHECK_CANCELLED)
    cancelled_status.setWordWrap(False)
    cancelled_status.setObjectName("device_cancelled_status")
    cancelled_status.hide()
    tools_row = QtWidgets.QHBoxLayout()
    tools_row.addLayout(buttons)
    tools_row.addWidget(cancelled_status)
    tools_row.addStretch()
    layout.addLayout(tools_row)

    def fit_tools(width):
        buttons.fit_width(width)
        inline_width = (
            buttons.row_width()
            + tools_row.spacing()
            + cancelled_status.sizeHint().width()
        )
        cancelled_status.setVisible(
            bool(cancelled_status.toolTip()) and inline_width <= width
        )

    dialog.reflow.append(fit_tools)
    notice = plain_label(startup_notice)
    notice.setObjectName("operator_notice")
    layout.addWidget(notice)
    notice.setVisible(bool(startup_notice))

    def set_notice(message, *, cancelled=False):
        detail = message if cancelled else ""
        cancelled_status.setToolTip(detail)
        cancelled_status.setAccessibleDescription(detail)
        devices.setToolTip(detail)
        devices.setAccessibleDescription(detail)
        if cancelled:
            message = ""
        notice.setText(message)
        notice.setVisible(bool(message))
        dialog.fit_content()

    def add_disclosure(title, name, contents, *, on_open=None):
        toggle = QtWidgets.QToolButton()
        toggle.setObjectName(f"{name}_toggle")
        toggle.setText(title)
        toggle.setToolButtonStyle(QtCore.Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        toggle.setArrowType(QtCore.Qt.ArrowType.RightArrow)
        toggle.setCheckable(True)
        layout.addWidget(toggle, alignment=QtCore.Qt.AlignmentFlag.AlignLeft)
        layout.addWidget(contents)
        contents.hide()

        def show_contents(visible):
            if visible and on_open is not None:
                on_open()
            toggle.setArrowType(
                QtCore.Qt.ArrowType.DownArrow
                if visible
                else QtCore.Qt.ArrowType.RightArrow
            )
            contents.setVisible(visible)
            dialog.fit_content()

        toggle.toggled.connect(show_contents)

    rehearsal = RehearsalControls(
        rehearsal_root,
        lambda info, progress, choose_stage: launch_stage(
            info, REHEARSAL_MODE, 1, progress, choose_stage
        ),
    )
    dialog.reflow.append(rehearsal.fit_width)
    add_disclosure("内部演练", "rehearsal", rehearsal, on_open=rehearsal.reload)

    development = QtWidgets.QWidget()
    development.setObjectName("development_controls")
    dev_layout = QtWidgets.QFormLayout(development)
    dev_layout.setContentsMargins(16, 0, 0, 0)
    dev_layout.setFieldGrowthPolicy(
        QtWidgets.QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow
    )
    dev_path = WrappingText(str(quick_root))
    dev_path.setObjectName("development_archive_path")
    dev_start = QtWidgets.QPushButton("启动快跑")
    dev_start.setAutoDefault(False)
    dev_layout.addRow("测试编号", plain_label("自动生成"))
    dev_layout.addRow("临时保存位置", dev_path)
    dev_actions = QtWidgets.QHBoxLayout()
    dev_actions.addWidget(dev_start)
    dev_actions.addStretch(1)
    dev_layout.addRow(dev_actions)
    add_disclosure("开发与验证", "development", development)

    latest = QtWidgets.QGroupBox("最近一场")
    latest_layout = QtWidgets.QVBoxLayout(latest)
    result_text = WrappingText()
    result_text.setObjectName("session_result")
    latest_layout.addWidget(result_text)
    folder = QtWidgets.QPushButton("打开场次目录")
    latest_layout.addWidget(folder, alignment=QtCore.Qt.AlignmentFlag.AlignLeft)
    layout.addWidget(latest)
    latest.hide()
    layout.addStretch()
    last_path = None
    selected_code = displayed_code = displayed_plan = next_retest = None

    def run_in_task_window(action, *args, **kwargs):
        if device_check_pending(dialog):
            set_notice(DEVICE_STILL_ACTIVE)
            return None
        state = dialog.windowState()
        dialog.setEnabled(False)
        dialog.showMinimized()
        try:
            return action(*args, **kwargs)
        finally:
            dialog.setEnabled(True)
            dialog.setWindowState(state)
            dialog.show()
            dialog.raise_()
            dialog.activateWindow()

    def start_current(info, mode, **kwargs):
        if collection is not None:
            if mode == REHEARSAL_MODE:
                kwargs["archive_root"] = rehearsal_root
            else:
                try:
                    project.verify()
                except CollectionError as exc:
                    set_notice(str(exc))
                    return None
                kwargs["archive_root"] = root
                kwargs["batch"] = batch
        return run_in_task_window(start_session, info, mode, **kwargs)

    def show_device_check():
        message = run_device_check(dialog, check_devices)
        cancelled = message.startswith(DEVICE_CHECK_CANCELLED)
        set_notice(message, cancelled=cancelled)
        dialog.raise_()
        dialog.activateWindow()
        if cancelled and cancelled_status.isHidden():
            QtWidgets.QToolTip.showText(
                devices.mapToGlobal(devices.rect().bottomLeft()), message, devices
            )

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
            try:
                entry = describe_session(
                    last_path, code, mode, include_summary=mode in STAGED_MODES
                )
            except OSError:
                entry = None
            if entry is None or entry.snapshot == "unreadable":
                lines += [
                    f"会话编号  {last_path.name}",
                    "保存状态  暂无法核验。请检查保存位置后在「查找场次」重试。",
                ]
            else:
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
                lines.append("结束时的保存失败。请在「查找场次」核对可读取的记录。")
        if result.detail:
            lines.append(result.detail)
        result_text.setPlainText("\n".join(lines))
        folder.setVisible(last_path is not None)
        latest.show()
        update_preview()
        if mode == "formal":
            new_code.setFocus()

    def show_history():
        scope = {"quick_root": quick_archive_root}
        if collection is not None:
            scope.update(batch=batch, rehearsal_root=rehearsal_root)
        browse_sessions(root, selected_code or "", dialog, **scope)
        update_preview()

    def show_collection():
        nonlocal project, batch, root, formal_root, selected_code, last_path
        selected = request_collection(dialog, collection, project, batch)
        if selected is None:
            return
        if selected != (project, batch):
            project, batch = selected
            root = project.root
            formal_root = batch.root if batch else root
            selected_code = last_path = None
            code_field.clear()
            with QtCore.QSignalBlocker(direction_field):
                direction_field.setCurrentIndex(0)
            latest.hide()
        set_notice("")
        refresh_collection()
        update_preview()

    def refresh_collection():
        batch_label.setText(
            f"当前批次  {batch.description}" if batch else "当前批次  未选择"
        )
        shown_root = formal_root or root
        caption = str(shown_root) if shown_root else "尚未选择项目"
        if collection.override:
            caption += " · 环境变量指定项目"
        path.setPlainText(caption)
        open_archive.setEnabled(root is not None)
        backup.setEnabled(project is not None)
        new_code.setEnabled(batch is not None)

    def open_registration(*, view_current=False):
        nonlocal last_path, selected_code
        if view_current and selected_code is None:  # pragma: no cover
            return
        result = request_registration(
            dialog,
            batch or root,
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
            set_notice("")
        selected_code = code
        code_field.setText(code)
        update_preview()

    def read_preview():
        if collection is not None and batch is None:
            return FormalPreview("在「采集设置」中选择项目和批次后，即可登记参与者。")
        if selected_code is None:
            return FormalPreview("点击「登记参与者」，选择已有参与者或登记新人。")
        try:
            require_registered_code(batch or root, selected_code)
            participant = participant_progress(
                formal_root, selected_code, mode="formal"
            )
        except (CollectionError, RegistrationError) as exc:
            return FormalPreview(str(exc))
        except OSError:
            return FormalPreview(f"无法读取{MODES['formal']}进度。请检查保存位置。")
        return formal_preview(
            participant,
            selected_code,
            direction_field.currentData(),
            selected=plan_choice.currentData()
            if selected_code == displayed_code
            else None,
            start_label=start.text(),
        )

    def update_preview():
        nonlocal displayed_code, displayed_plan, next_retest
        preview = read_preview()
        displayed_code = selected_code
        displayed_plan = preview.plan
        next_retest = preview.next_retest
        view_profile.setEnabled(selected_code is not None)
        with QtCore.QSignalBlocker(plan_choice):
            plan_choice.clear()
            if preview.choices:
                plan_choice.addItem("请选择要继续的场次", None)
                for number in preview.choices:
                    plan_choice.addItem(f"第 {number} 场", number)
                if displayed_plan is not None:
                    plan_choice.setCurrentIndex(plan_choice.findData(displayed_plan))
        plan_choice.setToolTip(plan_choice.currentText())
        plan_choice.setVisible(bool(preview.choices))
        retest.setVisible(next_retest is not None)
        lines = preview.summary.splitlines()
        for index, label in enumerate(progress_lines):
            label.setVisible(index < len(lines))
            if index < len(lines):
                label.setText(lines[index])
        practice.setEnabled(preview.can_practice)
        start.setEnabled(preview.can_start)
        # Apply row visibility before the disclosure uses the dialog's size hint.
        progress_layout.activate()
        progress_widget.updateGeometry()
        dialog.fit_content()
        return preview.progress

    def selected_info():
        if selected_code is None:  # pragma: no cover
            return None
        return {"被试编号": selected_code, "漂移方向": direction_field.currentData()}

    def launch_formal(choose_stage=False):
        info = selected_info()
        if info is None:  # pragma: no cover
            return
        plan = displayed_plan
        progress = update_preview()
        if plan is None or plan != displayed_plan or progress is None:
            set_notice("场次进度已更新。请核对登记页后再启动。")
            return
        launch_stage(info, "formal", plan, progress, choose_stage)

    def launch_stage(info, mode, plan, progress, choose_stage):
        code = info["被试编号"]
        stage = choose_practice(dialog, progress) if choose_stage else "main"
        if stage is None:
            return
        sequence = "B" if performance_first(code, info["漂移方向"]) else "A"
        reason = progress.blocked_reason(stage, sequence=sequence)
        if reason:
            QtWidgets.QMessageBox.warning(dialog, "请核对练习进度", reason)
            return
        retry = None
        if stage == "main" and progress.has_unfinished_attempt(stage):
            if not confirm_action(
                dialog,
                "确认重跑",
                f"{code} · 第 {plan} 场 · 效能序列 {sequence}",
                "该场次已确认进入过完整任务。确认重跑后将从首段重新开始。",
                "确认重跑任务",
            ):
                return
            retry = "retry_main"
        run_stage(info, mode, plan, stage, retry=retry)

    def launch_retest():
        info = selected_info()
        if info is None:  # pragma: no cover
            return
        plan = next_retest
        update_preview()
        if plan is None or plan != next_retest:
            set_notice("场次进度已更新。请先核对登记页，再安排复测。")
            return
        code = info["被试编号"]
        if confirm_action(
            dialog,
            "确认安排复测",
            f"{code} · 新建第 {plan} 场",
            "新场次会单独记录进度，并从练习 1「颜色与按键」开始。",
            "确认并开始练习",
        ):
            run_stage(info, "formal", plan, "prac1", new_plan=True)

    def run_stage(info, mode, plan, stage, *, retry=None, new_plan=False):
        set_notice("")
        result = start_current(
            info,
            mode,
            plan=plan,
            stage=stage,
            retry=retry,
            new_plan=new_plan,
        )
        if result is not None:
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
            f"窗口模式，12 个区段，仅供检查流程。\n临时保存位置  {quick_root / code}",
            "确认启动",
        ):
            result = run_in_task_window(
                start_session, info, "quick", archive_root=quick_archive_root
            )
            if result is not None:
                show_result(result, code, "quick")

    rehearsal.status_changed.connect(dialog.fit_content)
    new_code.clicked.connect(lambda: open_registration())
    view_profile.clicked.connect(lambda: open_registration(view_current=True))
    plan_choice.currentIndexChanged.connect(update_preview)
    direction_field.currentIndexChanged.connect(update_preview)
    history.clicked.connect(show_history)
    devices.clicked.connect(show_device_check)
    folder.clicked.connect(lambda: open_folder(last_path, dialog))
    start.clicked.connect(lambda: launch_formal())
    practice.clicked.connect(lambda: launch_formal(choose_stage=True))
    retest.clicked.connect(launch_retest)
    dev_start.clicked.connect(launch_quick)
    if collection is not None:
        config.clicked.connect(show_collection)
        backup.clicked.connect(lambda: request_project_backup(dialog, project, version))
        open_archive.clicked.connect(lambda: open_folder(formal_root or root, dialog))
        refresh_collection()
        (new_code if batch else config).setFocus()
    else:
        new_code.setFocus()
    update_preview()
    dialog.fit_content()
    dialog.exec()
