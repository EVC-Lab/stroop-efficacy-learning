"""Build and refresh the operator's collection progress section."""

from dataclasses import dataclass

from PyQt6 import QtCore, QtWidgets

from stroop_efficacy.archive import MODES, performance_first
from stroop_efficacy.collection import CollectionError
from stroop_efficacy.formal_progress import (
    STAGE_LABELS,
    FormalProgress,
    ParticipantProgress,
    participant_progress,
)
from stroop_efficacy.registration import RegistrationError, require_registered_code

from .common import AdaptiveRow, compact_combo, plain_label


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


class FormalProgressSection:
    """Own the preview and its widgets; the operator still controls session launch."""

    def __init__(self, view_profile):
        self.view_profile = view_profile
        self.displayed_code = None
        self.current = FormalPreview("")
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
        self.layout = formal_layout
        self.action_row = formal_buttons
        self.plan_choice = plan_choice
        self.progress_widget = progress_widget
        self.progress_layout = progress_layout
        self.progress_lines = progress_lines
        self.practice = practice
        self.start = start
        self.retest = retest

    def _read(self, code, scope, archive_root, direction, *, needs_batch):
        if needs_batch:
            return FormalPreview("在「采集设置」中选择项目和批次后，即可登记参与者。")
        if code is None:
            return FormalPreview("点击「登记参与者」，选择已有参与者或登记新人。")
        try:
            require_registered_code(scope, code)
            participant = participant_progress(archive_root, code, mode="formal")
        except (CollectionError, RegistrationError) as exc:
            return FormalPreview(str(exc))
        except OSError:
            return FormalPreview(f"无法读取{MODES['formal']}进度。请检查保存位置。")
        return formal_preview(
            participant,
            code,
            direction,
            selected=self.plan_choice.currentData()
            if code == self.displayed_code
            else None,
            start_label=self.start.text(),
        )

    def refresh(self, code, scope, archive_root, direction, *, needs_batch):
        preview = self._read(
            code, scope, archive_root, direction, needs_batch=needs_batch
        )
        self.displayed_code = code
        self.current = preview
        self.view_profile.setEnabled(code is not None)
        with QtCore.QSignalBlocker(self.plan_choice):
            self.plan_choice.clear()
            if preview.choices:
                self.plan_choice.addItem("请选择要继续的场次", None)
                for number in preview.choices:
                    self.plan_choice.addItem(f"第 {number} 场", number)
                if preview.plan is not None:
                    self.plan_choice.setCurrentIndex(
                        self.plan_choice.findData(preview.plan)
                    )
        self.plan_choice.setToolTip(self.plan_choice.currentText())
        self.plan_choice.setVisible(bool(preview.choices))
        self.retest.setVisible(preview.next_retest is not None)
        lines = preview.summary.splitlines()
        for index, label in enumerate(self.progress_lines):
            label.setVisible(index < len(lines))
            if index < len(lines):
                label.setText(lines[index])
        self.practice.setEnabled(preview.can_practice)
        self.start.setEnabled(preview.can_start)
        # Apply row visibility before the disclosure uses the dialog's size hint.
        self.progress_layout.activate()
        self.progress_widget.updateGeometry()
        return preview
