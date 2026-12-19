"""Verify operator-facing failure handling and restart decisions."""

import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PyQt6 import QtCore, QtGui, QtTest, QtWidgets

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from stroop_efficacy.archive import ArchiveEntry  # noqa: E402
from stroop_efficacy.formal_progress import FormalProgress, ParticipantProgress  # noqa: E402
from stroop_efficacy.registration import RegistrationError  # noqa: E402
from ui import common, operator, rehearsal, session_browser, session_result  # noqa: E402


class FormalPreviewTests(unittest.TestCase):
    """Exercise real plan gates without Qt widgets, an event loop or file I/O."""

    @staticmethod
    def preview(plans, *, selected=None, direction="自动"):
        return operator.formal_preview(
            ParticipantProgress(plans),
            "S002",
            direction,
            selected=selected,
            start_label="开始任务",
        )

    def test_new_participant_starts_at_first_practice(self):
        preview = self.preview({})
        self.assertEqual(
            (preview.plan, preview.choices, preview.next_retest), (1, (), None)
        )
        self.assertIn("第 1 场 · 效能序列 B", preview.summary)
        self.assertIn("在「练习」中选择「按键」", preview.summary)
        self.assertTrue(preview.can_practice)
        self.assertFalse(preview.can_start)

    def test_multiple_plans_need_a_current_explicit_selection(self):
        ready = FormalProgress()
        ready.completed.update(["prac1", "prac2", "prac3"])
        plans = {3: ready, 1: FormalProgress()}
        for selected in (None, 2):
            with self.subTest(selected=selected):
                preview = self.preview(plans, selected=selected)
                self.assertEqual(preview.choices, (1, 3))
                self.assertIsNone(preview.plan)
                self.assertIsNone(preview.progress)
                self.assertIsNone(preview.next_retest)
                self.assertFalse(preview.can_start or preview.can_practice)
                self.assertIn("多个场次", preview.summary)
        preview = self.preview(plans, selected=3)
        self.assertIs(preview.progress, ready)
        self.assertEqual((preview.plan, preview.choices), (3, (1, 3)))
        self.assertTrue(preview.can_practice and preview.can_start)
        self.assertIn("选择「开始任务」", preview.summary)

    def test_only_matching_sequence_can_restart_confirmed_main(self):
        progress = FormalProgress(attempted={"main"}, confirmed_sequences={"B"})
        blocked = self.preview({2: progress}, direction="正向")
        self.assertIn("请选择序列 B", blocked.summary)
        self.assertFalse(blocked.can_start or blocked.can_practice)
        allowed = self.preview({2: progress}, direction="反向")
        self.assertTrue(allowed.can_start)
        self.assertFalse(allowed.can_practice)
        self.assertIn("核对并确认重跑", allowed.summary)

    def test_retest_requires_every_plan_to_be_verified(self):
        completed = FormalProgress()
        completed.completed["main"] = 1
        plans = {2: completed, 1: FormalProgress(unreadable_plan=True)}
        blocked = self.preview(plans, selected=2)
        self.assertEqual(blocked.plan, 1)
        self.assertIn("无法校验", blocked.summary)
        self.assertIsNone(blocked.next_retest)
        self.assertFalse(blocked.can_start or blocked.can_practice)
        preview = self.preview({2: completed})
        self.assertEqual((preview.plan, preview.next_retest), (2, 3))
        self.assertFalse(preview.can_start or preview.can_practice)


def fail_device_check(report):
    raise RuntimeError("test device error")


class OperatorResilienceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    @staticmethod
    def button(dialog, text):
        return next(
            button
            for button in dialog.findChildren(QtWidgets.QPushButton)
            if button.text() == text
        )

    def run_panel(
        self, action, *, start_session=None, check_devices=None, collection=None
    ):
        errors = []

        def drive():
            dialog = self.app.activeModalWidget()
            try:
                action(dialog)
            except BaseException as error:
                errors.append(error)
            finally:
                dialog.accept()

        QtCore.QTimer.singleShot(0, drive)
        operator.run_operator_panel(
            self.root,
            start_session=start_session or Mock(),
            check_devices=check_devices or Mock(),
            version="synthetic",
            collection=collection,
        )
        if errors:
            raise errors[0]

    def test_creating_first_rehearsal_expands_to_show_all_progress(self):
        def interact(dialog):
            toggle = dialog.findChild(QtWidgets.QToolButton, "rehearsal_toggle")
            toggle.click()
            dialog.resize(dialog.minimumWidth(), dialog.minimumHeight())
            self.app.processEvents()
            empty_height = dialog.height()
            with patch.object(
                QtWidgets.QInputDialog,
                "getItem",
                return_value=("A · 首段随机计分", True),
            ):
                self.button(dialog, "新建演练").click()
            self.app.processEvents()
            status = dialog.findChild(QtWidgets.QLabel, "rehearsal_progress")
            self.assertIn("下一步", status.text())
            self.assertGreater(dialog.height(), empty_height)
            self.assertGreaterEqual(
                status.height(), status.heightForWidth(status.width())
            )

        self.run_panel(interact)

    def test_rehearsal_record_errors_are_visible_and_do_not_start_a_run(self):
        launch = Mock()
        controls = rehearsal.RehearsalControls(self.root, launch)
        with patch.object(
            rehearsal, "list_rehearsals", side_effect=OSError("read failed")
        ):
            controls.reload()
        self.assertIn("无法读取演练记录", controls.status.text())
        self.assertFalse(controls.practice.isEnabled())
        self.assertFalse(controls.start.isEnabled())

        with patch.object(
            QtWidgets.QInputDialog,
            "getItem",
            return_value=("B · 首段按表现计分", True),
        ):
            with patch.object(
                rehearsal, "create_rehearsal", side_effect=OSError("write failed")
            ):
                controls.new_record()
            self.assertIn("无法新建演练", controls.status.text())
            controls.new_record()
        self.assertTrue(controls.practice.isEnabled())
        reopened = rehearsal.RehearsalControls(self.root, launch)
        reopened.reload()
        self.assertEqual(reopened.records.currentData(), controls.records.currentData())
        self.assertTrue(reopened.practice.isEnabled())
        with patch.object(
            rehearsal,
            "require_rehearsal_owner",
            side_effect=ValueError("missing owner"),
        ):
            controls.launch(choose_stage=True)
        self.assertIn("无法核对演练记录", controls.status.text())
        self.assertFalse(controls.practice.isEnabled())
        launch.assert_not_called()

    def test_device_failure_is_visible_after_window_restoration(self):
        def interact(dialog):
            self.button(dialog, "设备检查").click()
            self.assertTrue(dialog.isEnabled())
            self.assertTrue(
                any(
                    "设备检查未能完成" in label.text()
                    for label in dialog.findChildren(QtWidgets.QLabel)
                )
            )

        self.run_panel(interact, check_devices=fail_device_check)

    def test_device_cancel_uses_the_button_row_at_the_screen_height_limit(self):
        cancelled = "设备检查已取消。最后到达：启动检查进程。"
        project = SimpleNamespace(root=self.root)
        batch = SimpleNamespace(
            root=self.root / "batches" / ("a" * 32),
            description="第 1 批 · 2026-12-18",
        )
        collection = SimpleNamespace(
            override=False, restore=lambda: (project, batch, "")
        )

        def interact(dialog):
            self.app.processEvents()
            scroll = dialog.findChild(QtWidgets.QScrollArea)
            tail = dialog.findChild(QtWidgets.QToolButton, "development_toggle")
            path = dialog.findChild(QtWidgets.QTextEdit, "archive_path")
            inline = dialog.findChild(QtWidgets.QLabel, "device_cancelled_status")
            notice = dialog.findChild(QtWidgets.QLabel, "operator_notice")
            devices = self.button(dialog, "设备检查")
            size, viewport = dialog.size(), scroll.viewport()
            self.assertFalse(inline.isVisible())
            original = [widget.geometry() for widget in (path, tail, devices)]
            screen_limit = dialog.frameGeometry()
            with patch.object(dialog, "work_area", return_value=screen_limit):
                devices.click()
                self.app.processEvents()
            self.assertEqual(dialog.size(), size)
            self.assertEqual(
                [widget.geometry() for widget in (path, tail, devices)], original
            )
            self.assertEqual(scroll.verticalScrollBar().maximum(), 0)
            self.assertFalse(notice.isVisible())
            self.assertTrue(inline.isVisible())
            self.assertEqual(inline.text(), "设备检查已取消。")
            self.assertEqual(inline.toolTip(), cancelled)
            self.assertEqual(inline.accessibleDescription(), cancelled)
            self.assertGreater(inline.geometry().left(), devices.geometry().right())
            self.assertTrue(
                viewport.rect().contains(
                    QtCore.QRect(tail.mapTo(viewport, QtCore.QPoint()), tail.size())
                )
            )

        with (
            patch.object(operator, "app_data_root", return_value=self.root),
            patch.object(operator, "run_device_check", return_value=cancelled),
        ):
            self.run_panel(interact, collection=collection)

    def test_device_cancel_on_a_narrow_panel_does_not_reflow_buttons(self):
        cancelled = "设备检查已取消。最后到达：启动检查进程。"
        area = QtCore.QRect(8, 8, 390, 350)

        def interact(dialog):
            dialog.setFont(QtGui.QFont("Microsoft YaHei UI", 24))
            self.app.processEvents()
            scroll = dialog.findChild(QtWidgets.QScrollArea)
            devices = self.button(dialog, "设备检查")
            tail = dialog.findChild(QtWidgets.QToolButton, "development_toggle")
            inline = dialog.findChild(QtWidgets.QLabel, "device_cancelled_status")
            size = dialog.size()
            before = (
                devices.geometry(),
                tail.geometry(),
                scroll.verticalScrollBar().maximum(),
            )
            with patch.object(QtWidgets.QToolTip, "showText") as show_tooltip:
                devices.click()
                self.app.processEvents()
            show_tooltip.assert_called_once_with(
                devices.mapToGlobal(devices.rect().bottomLeft()), cancelled, devices
            )
            self.assertEqual(dialog.size(), size)
            self.assertEqual(
                (
                    devices.geometry(),
                    tail.geometry(),
                    scroll.verticalScrollBar().maximum(),
                ),
                before,
            )
            self.assertFalse(inline.isVisible())
            self.assertEqual(devices.toolTip(), cancelled)
            self.assertEqual(devices.accessibleDescription(), cancelled)

        with (
            patch.object(operator.OperatorDialog, "work_area", return_value=area),
            patch.object(operator, "run_device_check", return_value=cancelled),
        ):
            self.run_panel(interact)

    def test_device_failure_replaces_cancel_with_full_diagnostic(self):
        cancelled = "设备检查已取消。最后到达：启动检查进程。"
        diagnostic = "设备检查未能完成。\n" + "\n".join(
            ["请确认显示设备和键盘后再重试。"] * 3
        )

        def interact(dialog):
            self.app.processEvents()
            width, height = dialog.width(), dialog.height()
            scroll = dialog.findChild(QtWidgets.QScrollArea)
            notice = dialog.findChild(QtWidgets.QLabel, "operator_notice")
            inline = dialog.findChild(QtWidgets.QLabel, "device_cancelled_status")
            tail = dialog.findChild(QtWidgets.QToolButton, "development_toggle")
            device_button = self.button(dialog, "设备检查")
            device_button.click()
            self.app.processEvents()
            self.assertTrue(inline.isVisible())
            device_button.click()
            self.app.processEvents()
            self.assertFalse(inline.isVisible())
            self.assertEqual(inline.toolTip(), "")
            self.assertEqual(notice.text(), diagnostic)
            self.assertEqual(dialog.width(), width)
            self.assertGreater(dialog.height(), height)
            self.assertEqual(scroll.verticalScrollBar().maximum(), 0)
            viewport = scroll.viewport()
            self.assertTrue(
                viewport.rect().contains(
                    QtCore.QRect(tail.mapTo(viewport, QtCore.QPoint()), tail.size())
                )
            )
            self.assertGreaterEqual(
                notice.height(), notice.heightForWidth(notice.width())
            )

        with patch.object(
            operator, "run_device_check", side_effect=[cancelled, diagnostic]
        ):
            self.run_panel(interact)

    def test_cleared_notice_restores_manually_added_space(self):
        message = "\n".join(["设备检查未能完成，请重试。"] * 5)

        def interact(dialog):
            self.app.processEvents()
            dialog.resize(dialog.width(), dialog.minimumHeight() + 40)
            self.app.processEvents()
            width = min(dialog.maximumWidth(), dialog.width() + 60)
            dialog.resize(width, dialog.height())
            self.app.processEvents()
            manual_size = dialog.size()
            self.assertEqual(manual_size.width(), width)
            self.button(dialog, "设备检查").click()
            self.app.processEvents()
            self.assertGreater(dialog.height(), manual_size.height())
            self.assertEqual(dialog.width(), width)
            self.button(dialog, "设备检查").click()
            self.app.processEvents()
            self.assertEqual(dialog.size(), manual_size)

        with patch.object(operator, "run_device_check", side_effect=[message, ""]):
            self.run_panel(interact)

    def test_notice_does_not_restore_a_maximized_panel(self):
        dialog = operator.OperatorDialog()
        self.addCleanup(dialog.close)
        notice = common.plain_label("设备检查已取消。")
        dialog.content_layout.addWidget(notice)
        dialog.fit_content()
        dialog.show()
        self.app.processEvents()
        dialog.resize(dialog.width() + 60, dialog.height() + 40)
        self.app.processEvents()
        manual_size = dialog.size()

        dialog.showMaximized()
        self.app.processEvents()
        notice.setText("设备检查未能完成。\n请确认显示设备后再重试。")
        dialog.fit_content()
        self.app.processEvents()
        self.assertTrue(dialog.isMaximized())

        dialog.showNormal()
        self.app.processEvents()
        notice.setText("设备检查已取消。")
        dialog.fit_content()
        self.app.processEvents()
        self.assertEqual(dialog.size(), manual_size)

    def test_quick_run_restores_a_maximized_panel(self):
        start = Mock()
        while_running = []

        def interact(dialog):
            def run_while_minimized(*_args, **_kwargs):
                before = dialog.isMinimized()
                with patch.object(dialog, "work_area", wraps=dialog.work_area) as area:
                    dialog.fit_content()
                while_running.append((before, dialog.isMinimized(), area.called))

            start.side_effect = run_while_minimized
            dialog.showMaximized()
            self.app.processEvents()
            dialog.findChild(QtWidgets.QToolButton, "development_toggle").click()
            self.button(dialog, "启动快跑").click()
            self.app.processEvents()
            start.assert_called_once()
            self.assertEqual(while_running, [(True, True, False)])
            self.assertTrue(dialog.isMaximized())
            self.assertTrue(dialog.isEnabled())

        with patch.object(operator, "confirm_action", return_value=True):
            self.run_panel(interact, start_session=start)

    def test_compact_layout_preserves_access_to_actions(self):
        project = SimpleNamespace(root=self.root)
        batch = SimpleNamespace(
            root=self.root / "batches" / ("a" * 32),
            description="第 1 批 · 2026-12-18",
        )
        collection = SimpleNamespace(
            override=False, restore=lambda: (project, batch, "")
        )
        room = QtCore.QRect(8, 8, 790, 780)
        compact = QtCore.QRect(8, 8, 390, 350)

        def interact(dialog):
            scroll = dialog.findChild(QtWidgets.QScrollArea)
            direction = dialog.findChild(QtWidgets.QComboBox, "sequence_assignment")
            batch_label = dialog.findChild(QtWidgets.QLabel, "active_batch")
            backup = self.button(dialog, "备份项目到…")
            vp = scroll.viewport()

            def visible_after_scroll(widget):
                scroll.ensureWidgetVisible(widget, 0, 0)
                self.app.processEvents()
                rect = QtCore.QRect(widget.mapTo(vp, QtCore.QPoint()), widget.size())
                self.assertTrue(vp.rect().contains(rect), widget.objectName())

            # Larger text should reflow even if the monitor does not change.
            font = QtGui.QFont("Microsoft YaHei UI", 24)
            dialog.setFont(font)
            self.app.processEvents()
            with patch.object(dialog, "work_area", return_value=compact):
                dialog.schedule_geometry_update()
                self.app.processEvents()
                self.assertTrue(compact.contains(dialog.frameGeometry()))
                self.assertLess(
                    batch_label.mapTo(vp, QtCore.QPoint()).y(),
                    backup.mapTo(vp, QtCore.QPoint()).y(),
                )
                self.assertEqual(scroll.horizontalScrollBar().maximum(), 0)
                self.assertGreater(scroll.verticalScrollBar().maximum(), 0)
                for widget in (backup, direction, self.button(dialog, "设备检查")):
                    visible_after_scroll(widget)
                rehearsal_toggle = dialog.findChild(
                    QtWidgets.QToolButton, "rehearsal_toggle"
                )
                rehearsal_toggle.click()
                self.app.processEvents()
                self.assertEqual(scroll.horizontalScrollBar().maximum(), 0)
                visible_after_scroll(self.button(dialog, "打开演练目录"))
                rehearsal_toggle.click()
            dialog.setFont(QtGui.QFont("Microsoft YaHei UI", 10))
            dialog.schedule_geometry_update()
            self.app.processEvents()
            self.assertTrue(room.contains(dialog.frameGeometry()))
            self.assertEqual(dialog.width(), operator.OPERATOR_WIDTH)
            self.assertEqual(scroll.horizontalScrollBar().maximum(), 0)
            self.assertEqual(scroll.verticalScrollBar().maximum(), 0)
            self.assertTrue(
                vp.rect().contains(
                    QtCore.QRect(backup.mapTo(vp, QtCore.QPoint()), backup.size())
                )
            )

        with (
            patch.object(operator.OperatorDialog, "work_area", return_value=room),
            patch.object(operator, "app_data_root", return_value=self.root),
            patch.object(rehearsal, "list_rehearsals", return_value=["R-" + "X" * 45]),
        ):
            self.run_panel(interact, collection=collection)

    def test_registry_read_failure_blocks_launch(self):
        start = Mock()

        def interact(dialog):
            self.button(dialog, "登记参与者").click()
            self.assertTrue(
                any(
                    "登记不可用" in label.text()
                    for label in dialog.findChildren(QtWidgets.QLabel)
                )
            )
            self.assertFalse(self.button(dialog, "开始任务").isEnabled())

        with (
            patch.object(
                operator, "request_registration", return_value=("S001", False)
            ),
            patch.object(
                operator,
                "require_registered_code",
                side_effect=RegistrationError("登记不可用"),
            ),
        ):
            self.run_panel(interact, start_session=start)
        start.assert_not_called()

    def test_progress_read_failure_blocks_launch(self):
        def interact(dialog):
            self.button(dialog, "登记参与者").click()
            self.assertTrue(
                any(
                    "无法读取参与者采集进度" in label.text()
                    for label in dialog.findChildren(QtWidgets.QLabel)
                )
            )
            self.assertFalse(self.button(dialog, "开始任务").isEnabled())

        with (
            patch.object(
                operator, "request_registration", return_value=("S001", False)
            ),
            patch.object(operator, "require_registered_code"),
            patch.object(
                operator, "participant_progress", side_effect=OSError("cannot read")
            ),
        ):
            self.run_panel(interact)

    def test_stale_retest_plan_is_not_started(self):
        progress = SimpleNamespace(
            blocked_reason=lambda *_args, **_kwargs: "",
            summary=lambda **_kwargs: "已完成",
        )
        participant = SimpleNamespace(
            plan_candidates=lambda: [1],
            next_retest_plan=Mock(side_effect=[2, None]),
            for_plan=lambda _plan: progress,
        )
        start = Mock()

        def interact(dialog):
            self.button(dialog, "登记参与者").click()
            self.button(dialog, "安排复测").click()
            self.assertTrue(
                any(
                    "场次进度已更新" in label.text()
                    for label in dialog.findChildren(QtWidgets.QLabel)
                )
            )

        with (
            patch.object(
                operator, "request_registration", return_value=("S001", False)
            ),
            patch.object(operator, "require_registered_code"),
            patch.object(operator, "participant_progress", return_value=participant),
        ):
            self.run_panel(interact, start_session=start)
        start.assert_not_called()

    def test_declining_retest_does_not_start_new_session(self):
        progress = SimpleNamespace(
            blocked_reason=lambda *_args, **_kwargs: "",
            summary=lambda **_kwargs: "已完成",
        )
        participant = SimpleNamespace(
            plan_candidates=lambda: [1],
            next_retest_plan=lambda: 2,
            for_plan=lambda _plan: progress,
        )
        start = Mock()

        def interact(dialog):
            self.button(dialog, "登记参与者").click()
            retest = self.button(dialog, "安排复测")
            self.assertTrue(retest.isVisible())
            retest.click()
            self.assertTrue(dialog.isVisible())
            start.assert_not_called()

        with (
            patch.object(
                operator, "request_registration", return_value=("S001", False)
            ),
            patch.object(operator, "require_registered_code"),
            patch.object(operator, "participant_progress", return_value=participant),
            patch.object(operator, "confirm_action", return_value=False) as confirm,
        ):
            self.run_panel(interact, start_session=start)
        confirm.assert_called_once()
        self.assertEqual(confirm.call_args.args[1], "确认安排复测")
        self.assertIn("第 2 场", confirm.call_args.args[2])
        start.assert_not_called()

    def test_changed_plan_between_preview_and_launch_is_rejected(self):
        progress = SimpleNamespace(
            blocked_reason=lambda *_args, **_kwargs: "",
            summary=lambda **_kwargs: "可开始",
        )

        def participant(plan):
            return SimpleNamespace(
                plan_candidates=lambda: [plan],
                next_retest_plan=lambda: None,
                for_plan=lambda _plan: progress,
            )

        start = Mock()

        def interact(dialog):
            self.button(dialog, "登记参与者").click()
            self.button(dialog, "开始任务").click()
            self.assertTrue(
                any(
                    "场次进度已更新" in label.text()
                    for label in dialog.findChildren(QtWidgets.QLabel)
                )
            )

        with (
            patch.object(
                operator, "request_registration", return_value=("S001", False)
            ),
            patch.object(operator, "require_registered_code"),
            patch.object(
                operator,
                "participant_progress",
                side_effect=[participant(1), participant(2)],
            ),
        ):
            self.run_panel(interact, start_session=start)
        start.assert_not_called()

    def test_cancelled_practice_does_not_start_session(self):
        progress = SimpleNamespace(
            blocked_reason=lambda *_args, **_kwargs: "",
            summary=lambda **_kwargs: "可开始",
        )
        participant = SimpleNamespace(
            plan_candidates=lambda: [1],
            next_retest_plan=lambda: None,
            for_plan=lambda _plan: progress,
        )
        start = Mock()

        def interact(dialog):
            self.button(dialog, "登记参与者").click()
            self.button(dialog, "练习").click()

        with (
            patch.object(
                operator, "request_registration", return_value=("S001", False)
            ),
            patch.object(operator, "require_registered_code"),
            patch.object(operator, "participant_progress", return_value=participant),
            patch.object(operator, "choose_practice", return_value=None),
        ):
            self.run_panel(interact, start_session=start)
        start.assert_not_called()

    def test_stage_blocked_while_practice_choice_is_open_is_rejected(self):
        state = {"blocked": False}

        def blocked_reason(stage, **_kwargs):
            return "练习进度已更新" if state["blocked"] and stage == "prac1" else ""

        progress = SimpleNamespace(
            blocked_reason=blocked_reason,
            summary=lambda **_kwargs: "可开始",
        )
        participant = SimpleNamespace(
            plan_candidates=lambda: [1],
            next_retest_plan=lambda: None,
            for_plan=lambda _plan: progress,
        )
        start = Mock()

        def choose_practice(*_args):
            state["blocked"] = True
            return "prac1"

        def interact(dialog):
            self.button(dialog, "登记参与者").click()
            self.button(dialog, "练习").click()

        with (
            patch.object(
                operator, "request_registration", return_value=("S001", False)
            ),
            patch.object(operator, "require_registered_code"),
            patch.object(operator, "participant_progress", return_value=participant),
            patch.object(operator, "choose_practice", side_effect=choose_practice),
            patch.object(QtWidgets.QMessageBox, "warning") as warning,
        ):
            self.run_panel(interact, start_session=start)
        warning.assert_called_once()
        self.assertIn("练习进度已更新", warning.call_args.args[2])
        start.assert_not_called()

    def test_panel_uses_size_hint_when_layout_has_no_width_height(self):
        with patch.object(
            QtWidgets.QVBoxLayout, "totalHeightForWidth", return_value=-1
        ) as height:
            self.run_panel(lambda _dialog: None)
        self.assertGreater(height.call_count, 0)

    def test_retry_requires_explicit_confirmation(self):
        progress = SimpleNamespace(
            blocked_reason=lambda *_args, **_kwargs: "",
            has_unfinished_attempt=lambda stage: stage == "main",
            summary=lambda **_kwargs: "可重跑",
        )
        participant = SimpleNamespace(
            plan_candidates=lambda: [1],
            next_retest_plan=lambda: None,
            for_plan=lambda _plan: progress,
        )
        result = SimpleNamespace(
            status="interrupted", path=None, detail="", save_failed=False
        )
        start = Mock(return_value=result)

        def interact(dialog):
            self.button(dialog, "登记参与者").click()
            self.button(dialog, "开始任务").click()
            start.assert_not_called()
            self.button(dialog, "开始任务").click()

        with (
            patch.object(
                operator, "request_registration", return_value=("S001", False)
            ),
            patch.object(operator, "require_registered_code"),
            patch.object(operator, "participant_progress", return_value=participant),
            patch.object(operator, "confirm_action", side_effect=[False, True]),
        ):
            self.run_panel(interact, start_session=start)
        self.assertEqual(start.call_args.kwargs["retry"], "retry_main")
        self.assertEqual(start.call_args.kwargs["stage"], "main")

    def test_save_failure_warning_is_shown_for_quick_run(self):
        archive_path = self.root / ("archive-directory" + "x" * 144)
        result = SimpleNamespace(
            status="error", path=archive_path, detail="", save_failed=True
        )
        entry = SimpleNamespace(
            session_id="synthetic", snapshot="current", completed=0, summary=None
        )

        def interact(dialog):
            dialog.findChild(QtWidgets.QToolButton, "development_toggle").click()
            self.button(dialog, "启动快跑").click()
            self.app.processEvents()
            details = dialog.findChild(QtWidgets.QTextEdit, "session_result")
            self.assertIn("结束时的保存失败", details.toPlainText())
            self.assertIn(str(archive_path), details.toPlainText())
            self.assertEqual(details.verticalScrollBar().maximum(), 0)
            scroll = dialog.findChild(QtWidgets.QScrollArea)
            self.assertEqual(scroll.horizontalScrollBar().maximum(), 0)
            last_button = self.button(dialog, "开始任务")
            viewport = scroll.viewport()
            x = last_button.mapTo(viewport, QtCore.QPoint()).x()
            self.assertLessEqual(x + last_button.width(), viewport.width())

        with (
            patch.object(operator, "confirm_action", return_value=True),
            patch.object(operator, "describe_session", return_value=entry),
        ):
            self.run_panel(interact, start_session=Mock(return_value=result))

    def _assert_unreadable_result(self, archive_path):
        result = SimpleNamespace(
            status="completed",
            path=archive_path,
            detail="Synthetic run complete",
            save_failed=False,
        )

        def interact(dialog):
            dialog.findChild(QtWidgets.QToolButton, "development_toggle").click()
            self.button(dialog, "启动快跑").click()
            details = dialog.findChild(QtWidgets.QTextEdit, "session_result")
            content = details.toPlainText()
            self.assertIn(archive_path.name, content)
            self.assertIn(str(archive_path), content)
            self.assertIn("暂无法核验", content)
            self.assertIn("在「查找场次」重试", content)
            self.assertIn("Synthetic run complete", content)
            self.assertNotIn("完整区段数", content)

        with patch.object(operator, "confirm_action", return_value=True):
            self.run_panel(interact, start_session=Mock(return_value=result))

    def test_unreadable_result_keeps_path_when_lookup_raises(self):
        with patch.object(operator, "describe_session", side_effect=PermissionError):
            self._assert_unreadable_result(self.root / "saved-session")

    def test_unreadable_result_keeps_path_when_no_snapshot_can_be_verified(self):
        # This directory can be enumerated, but has neither a current snapshot
        # nor a recovery ZIP. The real lookup returns "unreadable", not an OSError.
        archive_path = self.root / ("a" * 32)
        archive_path.mkdir()
        self._assert_unreadable_result(archive_path)

    def test_open_folder_reports_failure_and_accepts_success(self):
        with (
            patch.object(common.QtGui.QDesktopServices, "openUrl", return_value=False),
            patch.object(common.QtWidgets.QMessageBox, "warning") as warning,
        ):
            common.open_folder(self.root, None)
        warning.assert_called_once()
        self.assertEqual(warning.call_args.args[1], "无法打开目录")
        with (
            patch.object(common.QtGui.QDesktopServices, "openUrl", return_value=True),
            patch.object(common.QtWidgets.QMessageBox, "warning") as warning,
        ):
            common.open_folder(self.root, None)
        warning.assert_not_called()

    def test_browser_reports_directory_read_failure(self):
        errors = []

        def dismiss():
            dialog = self.app.activeModalWidget()
            try:
                self.assertEqual(dialog.windowTitle(), "查找场次")
            except BaseException as error:
                errors.append(error)
            finally:
                dialog.accept()

        QtCore.QTimer.singleShot(0, dismiss)
        with (
            patch.object(
                session_browser, "list_sessions", side_effect=OSError("cannot read")
            ),
            patch.object(session_browser.QtWidgets.QMessageBox, "warning") as warning,
        ):
            session_browser.browse_sessions(self.root, "", None)
        if errors:
            raise errors[0]
        self.assertIn("cannot read", warning.call_args.args[2])

    def test_browser_filters_before_read_and_clears_stale_results_after_failure(self):
        old = ArchiveEntry(
            code="S001",
            mode="formal",
            session_id="p1-" + "a" * 32,
            status="completed",
            completed=288,
            started_at="",
            finished_at="",
            path=self.root / "old",
            snapshot="current",
            version="",
        )
        fresh = ArchiveEntry(
            code="QA-NEW",
            mode="quick",
            session_id="b" * 32,
            status="completed",
            completed=12,
            started_at="",
            finished_at="",
            path=self.root / "fresh",
            snapshot="current",
            version="",
        )
        errors = []

        def interact():
            dialog = self.app.activeModalWidget()
            try:
                table = dialog.findChild(QtWidgets.QTableWidget, "archive_sessions")
                code = dialog.findChild(QtWidgets.QLineEdit, "archive_code")
                mode = dialog.findChild(QtWidgets.QComboBox, "archive_mode_filter")
                folder = self.button(dialog, "打开场次目录")
                search = self.button(dialog, "查找")
                self.assertEqual(table.item(0, 0).text(), "S001")
                self.assertTrue(folder.isEnabled())
                mode.setCurrentIndex(mode.findData("quick"))
                code.setText("QA-NEW")
                QtTest.QTest.keyClick(code, QtCore.Qt.Key.Key_Return)
                self.assertEqual(read.call_count, 2)
                self.assertEqual(table.rowCount(), 0)
                self.assertFalse(folder.isEnabled())
                self.assertTrue(
                    any(
                        "查询失败" in label.text()
                        for label in dialog.findChildren(QtWidgets.QLabel)
                    )
                )
                folder.clicked.emit(False)
                open_folder.assert_not_called()
                search.click()
                self.assertEqual(table.item(0, 0).text(), "QA-NEW")
                self.assertTrue(folder.isEnabled())
                folder.click()
                self.assertEqual(open_folder.call_args.args[0], fresh.path)
                self.assertEqual(
                    read.call_args_list[0].kwargs["mode_roots"], {"formal": self.root}
                )
                self.assertEqual(
                    read.call_args_list[1].kwargs["mode_roots"], {"quick": self.root}
                )
                self.assertEqual(
                    read.call_args_list[2].kwargs["mode_roots"], {"quick": self.root}
                )
            except BaseException as error:
                errors.append(error)
            finally:
                dialog.accept()

        QtCore.QTimer.singleShot(0, interact)
        with (
            patch.object(
                session_browser,
                "list_sessions",
                side_effect=[[old], OSError("cannot read"), [fresh]],
            ) as read,
            patch.object(session_browser, "open_folder") as open_folder,
            patch.object(QtWidgets.QMessageBox, "warning") as warning,
        ):
            session_browser.browse_sessions(
                self.root, "S001", None, initial_mode="formal"
            )
        if errors:
            raise errors[0]
        self.assertIn("cannot read", warning.call_args.args[2])

    def test_browser_shows_plan_without_stage_for_unreadable_archive(self):
        entry = ArchiveEntry(
            code="S001",
            mode="formal",
            session_id="p1-" + "a" * 32,
            status="unverified",
            completed="—",
            started_at="",
            finished_at="",
            path=self.root,
            snapshot="unreadable",
            version="",
            planned_session=1,
        )
        errors = []

        def inspect_selection():
            dialog = self.app.activeModalWidget()
            try:
                location = next(
                    label
                    for label in dialog.findChildren(QtWidgets.QLabel)
                    if label.text().startswith("会话编号")
                )
                self.assertIn("计划采集场次  1\n任务版本", location.text())
                self.assertNotIn(" · ", location.text())
            except BaseException as error:
                errors.append(error)
            finally:
                dialog.accept()

        QtCore.QTimer.singleShot(0, inspect_selection)
        with patch.object(session_browser, "list_sessions", return_value=[entry]):
            session_browser.browse_sessions(self.root, "", None)
        if errors:
            raise errors[0]

    def test_summary_reports_no_assessable_responses(self):
        stats = SimpleNamespace(assessed=0)
        summary = SimpleNamespace(trials={"main": stats}, points=None)
        entry = SimpleNamespace(summary=summary, snapshot="current")
        self.assertEqual(
            session_result.performance_lines(entry, "main", completed=False),
            ["任务作答  暂无可评估作答"],
        )
        stats = SimpleNamespace(
            assessed=2,
            correct=1,
            incorrect=1,
            unanswered=0,
            median_correct_rt_ms=None,
        )
        summary.trials = {"main": stats}
        line = session_result.performance_lines(entry, "main", completed=False)[0]
        self.assertIn("正确率 50.0%", line)
        self.assertNotIn("正确反应时中位数", line)


if __name__ == "__main__":
    unittest.main()
