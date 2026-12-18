"""Exercise registration decisions and stale-record handling with synthetic data."""

import sys
import unittest
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from PyQt6 import QtCore, QtWidgets

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from stroop_efficacy.collection import Batch, Project  # noqa: E402
from stroop_efficacy.registration import (  # noqa: E402
    Identity,
    Registration,
    RegistrationChanged,
    RegistrationError,
    get_registration_by_code,
    register_participant,
)
from ui import registration as registration_ui  # noqa: E402


class RegistrationDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        self.temporary = TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)

    def run_dialog(self, action, *, current_code=None, batch=None):
        errors = []

        def drive():
            dialog = self.app.activeModalWidget()
            try:
                action(dialog)
            except BaseException as error:
                errors.append(error)
            finally:
                if dialog.isVisible():
                    dialog.reject()

        QtCore.QTimer.singleShot(0, drive)
        result = registration_ui.request_registration(
            None, self.root if batch is None else batch, current_code=current_code
        )
        if errors:
            raise errors[0]
        return result

    def button(self, dialog, text):
        return next(
            button
            for button in dialog.findChildren(QtWidgets.QPushButton)
            if button.text() == text
        )

    def fill_identity(self, dialog, identity):
        dialog.findChild(QtWidgets.QLineEdit, "registration_name").setText(
            identity.name
        )
        sex = dialog.findChild(QtWidgets.QComboBox, "registration_sex")
        sex.setCurrentIndex(sex.findData(identity.sex))
        dialog.findChild(QtWidgets.QLineEdit, "registration_birthday").setText(
            identity.birthday
        )

    def test_birthday_error_explains_what_to_correct(self):
        def interact(dialog):
            self.fill_identity(dialog, Identity("Synthetic", "其他", "2000-02-29"))
            field = dialog.findChild(QtWidgets.QLineEdit, "registration_birthday")
            status = dialog.findChild(QtWidgets.QLabel, "registration_status")
            check = self.button(dialog, "核对登记")
            create = self.button(dialog, "登记并发号")
            for birthday, message in (
                ("2000/02/29", "请按 YYYY-MM-DD 格式填写出生日期。"),
                ("2001-02-29", "该出生日期不存在，请核对年份、月份和日期。"),
                ("2088-11-23", "出生日期不能晚于今天，请核对所填日期。"),
            ):
                with self.subTest(birthday=birthday):
                    field.setText(birthday)
                    check.click()
                    self.assertEqual(status.text(), message)
                    self.assertFalse(create.isVisible())
            field.setText(date.today().isoformat())
            check.click()
            self.assertTrue(create.isVisible())
            self.assertTrue(create.isEnabled())

        self.run_dialog(interact)

    def test_cross_batch_correction_returns_to_review_before_issuing_number(self):
        project = Project.create(self.root / "project")
        first, second = Batch.create(project), Batch.create(project)
        original = Identity("Synthetic first", "其他", "2000-01-01")
        corrected = Identity("Synthetic corrected", original.sex, original.birthday)
        other = Identity("Synthetic second", "女", "2000-02-02")
        self.assertEqual(register_participant(first, original, reviewed=()), "S001")
        self.assertEqual(register_participant(second, other, reviewed=()), "S001")

        def interact(dialog):
            self.fill_identity(dialog, original)
            self.button(dialog, "核对登记").click()
            candidates = dialog.findChild(
                QtWidgets.QListWidget, "registration_candidates"
            )
            self.assertIn("第 1 批（S001）", candidates.item(0).text())
            candidates.setCurrentRow(0)
            self.button(dialog, "更正资料").click()
            self.fill_identity(dialog, corrected)
            self.button(dialog, "保存更正").click()
            status = dialog.findChild(QtWidgets.QLabel, "registration_status")
            self.assertIn("身份资料已更正", status.text())
            self.assertTrue(dialog.isVisible())
            candidates.setCurrentRow(0)

            join = self.button(dialog, "加入当前批次")
            join.click()
            self.assertTrue(dialog.isVisible())
            self.assertIsNone(get_registration_by_code(second, "S002"))
            join.click()

        with patch.object(registration_ui, "confirm_action", side_effect=[False, True]):
            self.assertEqual(self.run_dialog(interact, batch=second), ("S002", True))
        prior = get_registration_by_code(first, "S001")
        joined = get_registration_by_code(second, "S002")
        self.assertEqual(prior.person_id, joined.person_id)
        self.assertEqual(prior.identity, corrected)
        self.assertEqual(joined.identity, corrected)

    def test_existing_code_changed_after_lookup_requires_reconfirmation(self):
        original = Registration(
            1,
            Identity("Synthetic", "其他", "2000-01-01"),
            "S001",
        )
        updated = Registration(
            1,
            Identity("Synthetic updated", "其他", "2000-01-01"),
            "S001",
        )

        def interact(dialog):
            dialog.findChild(QtWidgets.QLineEdit, "registration_code_search").setText(
                "S001"
            )
            self.button(dialog, "查找编号").click()
            self.button(dialog, "使用所选登记").click()
            status = dialog.findChild(QtWidgets.QLabel, "registration_status")
            self.assertIn("登记已更新", status.text())
            self.assertTrue(dialog.isVisible())
            self.button(dialog, "使用所选登记").click()

        with patch.object(
            registration_ui,
            "get_registration_by_code",
            side_effect=[original, updated, updated, updated],
        ):
            self.assertEqual(self.run_dialog(interact), ("S001", False))

    def test_partial_match_requires_confirmation_before_using_existing_number(self):
        entered = Identity("Synthetic", "其他", "2000-01-01")
        existing = Registration(1, Identity("Synthetic", "其他", "2000-01-02"), "S001")

        def interact(dialog):
            self.fill_identity(dialog, entered)
            self.button(dialog, "核对登记").click()
            dialog.findChild(
                QtWidgets.QListWidget, "registration_candidates"
            ).setCurrentRow(0)
            self.button(dialog, "使用所选登记").click()
            register.assert_not_called()
            self.assertTrue(dialog.isVisible())
            self.button(dialog, "使用所选登记").click()

        with (
            patch.object(
                registration_ui, "find_registrations", return_value=(existing,)
            ),
            patch.object(
                registration_ui, "confirm_action", side_effect=[False, True]
            ) as confirm,
            patch.object(
                registration_ui, "register_participant", return_value="S001"
            ) as register,
        ):
            self.assertEqual(self.run_dialog(interact), ("S001", False))
        self.assertEqual(confirm.call_count, 2)
        register.assert_called_once_with(
            self.root, entered, reviewed=(existing,), selected=existing
        )

    def test_exact_match_reuses_number_without_additional_confirmation(self):
        identity = Identity("Synthetic", "其他", "2000-01-01")
        existing = Registration(1, identity, "S001")

        def interact(dialog):
            self.fill_identity(dialog, identity)
            self.button(dialog, "核对登记").click()
            dialog.findChild(
                QtWidgets.QListWidget, "registration_candidates"
            ).setCurrentRow(0)
            self.button(dialog, "使用所选登记").click()

        with (
            patch.object(
                registration_ui, "find_registrations", return_value=(existing,)
            ),
            patch.object(registration_ui, "confirm_action") as confirm,
            patch.object(
                registration_ui, "register_participant", return_value="S001"
            ) as register,
        ):
            self.assertEqual(self.run_dialog(interact), ("S001", False))
        confirm.assert_not_called()
        register.assert_called_once_with(
            self.root, identity, reviewed=(existing,), selected=existing
        )

    def test_registration_error_keeps_dialog_open(self):
        identity = Identity("Synthetic", "其他", "2000-01-01")

        def interact(dialog):
            self.fill_identity(dialog, identity)
            self.button(dialog, "核对登记").click()
            self.button(dialog, "登记并发号").click()
            self.assertTrue(dialog.isVisible())
            self.assertIn(
                "登记失败",
                dialog.findChild(QtWidgets.QLabel, "registration_status").text(),
            )

        with (
            patch.object(registration_ui, "find_registrations", return_value=()),
            patch.object(
                registration_ui,
                "register_participant",
                side_effect=RegistrationError("登记失败"),
            ),
        ):
            self.assertIsNone(self.run_dialog(interact))

    def test_existing_code_recheck_failure_is_shown(self):
        record = Registration(
            1,
            Identity("Synthetic", "其他", "2000-01-01"),
            "S001",
        )

        def interact(dialog):
            dialog.findChild(QtWidgets.QLineEdit, "registration_code_search").setText(
                "S001"
            )
            self.button(dialog, "查找编号").click()
            self.button(dialog, "使用所选登记").click()
            self.assertTrue(dialog.isVisible())
            self.assertIn(
                "读取失败",
                dialog.findChild(QtWidgets.QLabel, "registration_status").text(),
            )

        with patch.object(
            registration_ui,
            "get_registration_by_code",
            side_effect=[record, RegistrationError("读取失败")],
        ):
            self.assertIsNone(self.run_dialog(interact))

    def test_replacing_all_identity_fields_requires_confirmation(self):
        original = Registration(
            1,
            Identity("Synthetic", "其他", "2000-01-01"),
            "S001",
        )
        corrected = Identity("Different synthetic", "男", "2001-02-02")

        def interact(dialog):
            dialog.findChild(QtWidgets.QLineEdit, "registration_code_search").setText(
                "S001"
            )
            self.button(dialog, "查找编号").click()
            self.button(dialog, "更正资料").click()
            dialog.findChild(QtWidgets.QLineEdit, "registration_birthday").setText(
                "invalid"
            )
            self.button(dialog, "保存更正").click()
            self.assertIn(
                "出生日期",
                dialog.findChild(QtWidgets.QLabel, "registration_status").text(),
            )
            self.fill_identity(dialog, corrected)
            self.button(dialog, "保存更正").click()
            self.assertTrue(dialog.isVisible())
            self.button(dialog, "保存更正").click()

        with (
            patch.object(
                registration_ui, "get_registration_by_code", return_value=original
            ),
            patch.object(registration_ui, "find_correction_matches", return_value=()),
            patch.object(registration_ui, "confirm_action", side_effect=[False, True]),
            patch.object(
                registration_ui, "correct_registration", return_value="S001"
            ) as correct,
        ):
            self.assertEqual(self.run_dialog(interact), ("S001", False))
        correct.assert_called_once_with(self.root, original, corrected, reviewed=())

    def test_new_participant_with_possible_match_requires_confirmation(self):
        identity = Identity("Synthetic", "其他", "2000-01-01")
        existing = Registration(
            1,
            Identity("Synthetic", "其他", "2000-01-02"),
            "S001",
        )

        def interact(dialog):
            self.fill_identity(dialog, identity)
            self.button(dialog, "核对登记").click()
            self.button(dialog, "登记为不同参与者").click()
            self.assertTrue(dialog.isVisible())
            self.button(dialog, "登记为不同参与者").click()

        with (
            patch.object(
                registration_ui, "find_registrations", return_value=(existing,)
            ),
            patch.object(registration_ui, "confirm_action", side_effect=[False, True]),
            patch.object(
                registration_ui, "register_participant", return_value="S002"
            ) as register,
        ):
            self.assertEqual(self.run_dialog(interact), ("S002", True))
        register.assert_called_once_with(
            self.root, identity, reviewed=(existing,), selected=None
        )

    def test_correction_of_changed_record_requires_review(self):
        original = Registration(
            1,
            Identity("Synthetic", "其他", "2000-01-01"),
            "S001",
        )
        current = Registration(
            1,
            Identity("Synthetic updated", "其他", "2000-01-01"),
            "S001",
        )
        corrected = Identity("Synthetic corrected", "其他", "2000-01-01")

        def interact(dialog):
            dialog.findChild(QtWidgets.QLineEdit, "registration_code_search").setText(
                "S001"
            )
            self.button(dialog, "查找编号").click()
            self.button(dialog, "更正资料").click()
            self.fill_identity(dialog, corrected)
            self.button(dialog, "保存更正").click()
            review = self.button(dialog, "重新核对原登记")
            self.assertTrue(review.isVisible())
            self.assertFalse(self.button(dialog, "保存更正").isEnabled())
            review.click()
            self.assertIn(
                "无法找到",
                dialog.findChild(QtWidgets.QLabel, "registration_status").text(),
            )
            review.click()
            self.assertIn(
                "登记读取失败",
                dialog.findChild(QtWidgets.QLabel, "registration_status").text(),
            )
            review.click()
            self.assertTrue(review.isVisible())
            self.assertFalse(self.button(dialog, "保存更正").isEnabled())
            self.assertEqual(correct.call_count, 1)
            self.assertEqual(
                dialog.findChild(QtWidgets.QLineEdit, "registration_name").text(),
                corrected.name,
            )
            review.click()
            self.assertTrue(self.button(dialog, "保存更正").isEnabled())
            self.assertEqual(
                dialog.findChild(QtWidgets.QLineEdit, "registration_name").text(),
                corrected.name,
            )
            self.button(dialog, "保存更正").click()

        with (
            patch.object(
                registration_ui, "get_registration_by_code", return_value=original
            ),
            patch.object(registration_ui, "find_correction_matches", return_value=()),
            patch.object(
                registration_ui,
                "get_registration",
                side_effect=[None, RegistrationError("登记读取失败"), current, current],
            ),
            patch.object(registration_ui, "confirm_action", side_effect=[False, True]),
            patch.object(
                registration_ui,
                "correct_registration",
                side_effect=[RegistrationChanged("登记已更新"), "S001"],
            ) as correct,
        ):
            self.assertEqual(self.run_dialog(interact), ("S001", False))
        self.assertEqual(correct.call_count, 2)
        self.assertEqual(correct.call_args.args[1:3], (current, corrected))

    def test_cancel_correction_restores_original_details(self):
        record = Registration(
            1,
            Identity("Synthetic", "其他", "2000-01-01"),
            "S001",
        )
        for route in ("details", "code", "identity"):
            with self.subTest(route=route):

                def interact(dialog):
                    if route == "code":
                        dialog.findChild(
                            QtWidgets.QLineEdit, "registration_code_search"
                        ).setText("S001")
                        self.button(dialog, "查找编号").click()
                    elif route == "identity":
                        self.fill_identity(dialog, record.identity)
                        self.button(dialog, "核对登记").click()
                        dialog.findChild(
                            QtWidgets.QListWidget, "registration_candidates"
                        ).setCurrentRow(0)
                    self.button(dialog, "更正资料").click()
                    dialog.findChild(QtWidgets.QLineEdit, "registration_name").setText(
                        "Draft"
                    )
                    self.button(
                        dialog, "取消更正" if route == "details" else "返回查找"
                    ).click()
                    if route == "details":
                        name = dialog.findChild(
                            QtWidgets.QLineEdit, "registration_name"
                        )
                        self.assertEqual(name.text(), record.identity.name)
                        self.assertTrue(name.isReadOnly())
                    else:
                        self.assertIn(
                            "Synthetic",
                            dialog.findChild(
                                QtWidgets.QListWidget, "registration_candidates"
                            )
                            .item(0)
                            .text(),
                        )

                with (
                    patch.object(
                        registration_ui, "get_registration_by_code", return_value=record
                    ),
                    patch.object(
                        registration_ui, "find_registrations", return_value=(record,)
                    ),
                    patch.object(registration_ui, "correct_registration") as correct,
                ):
                    self.assertIsNone(
                        self.run_dialog(
                            interact,
                            current_code="S001" if route == "details" else None,
                        )
                    )
                    correct.assert_not_called()

    def test_missing_current_record_warns_without_opening_dialog(self):
        with (
            patch.object(
                registration_ui, "get_registration_by_code", return_value=None
            ),
            patch.object(registration_ui.QtWidgets.QMessageBox, "warning") as warning,
        ):
            self.assertIsNone(
                registration_ui.request_registration(
                    None, self.root, current_code="S001"
                )
            )
        self.assertIn("找不到", warning.call_args.args[2])


if __name__ == "__main__":
    unittest.main()
