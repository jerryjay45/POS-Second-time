"""
The Add / Edit Product dialog's packaging options, driven the way a person would: tick Add Single
or Add Case, fill the panel, Save. Needs PyQt6; runs without a screen (offscreen).

Run from the project folder:   python -m unittest tests.test_packaging_dialog -v
"""
import os
import sys
import tempfile
import unittest

_TMP = tempfile.mkdtemp(prefix="pos_packui_")
os.environ["MERCHANTPOS_HOME"] = _TMP
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.makedirs(os.path.join(_TMP, "data"), exist_ok=True)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PyQt6.QtWidgets import QApplication, QMessageBox          # noqa: E402
_app = QApplication.instance() or QApplication([])

from core import init_all_databases                            # noqa: E402
init_all_databases()
from core import db_config as C, db_products as P              # noqa: E402
from ui.supervisor.product_dialog import ProductDialog          # noqa: E402
from ui.supervisor import product_dialog as PD                  # noqa: E402
from PyQt6.QtWidgets import QDialog                             # noqa: E402

USER = {"id": 1, "role": "supervisor", "full_name": "T"}
_n = [0]
SHOWN = []


def _bc():
    _n[0] += 1
    return f"U{_n[0]:05d}"


def _quiet(*a, **k):
    SHOWN.append(a[2] if len(a) > 2 else "")
    return QMessageBox.StandardButton.Yes


QMessageBox.information = QMessageBox.warning = QMessageBox.critical = QMessageBox.question = staticmethod(_quiet)


def fill(dlg, name, cost):
    dlg.f_barcode[1].setText(_bc())
    dlg.f_name[1].setText(name)
    dlg.f_cost[1].setText(str(cost))


class Dialog(unittest.TestCase):
    def setUp(self):
        C.set("case_profit_pct", "0.10")
        SHOWN.clear()

    def test_add_single_to_a_new_case(self):
        d = ProductDialog(USER)
        fill(d, "COLA CASE 24", "24.00")
        d.t_add_single.setChecked(True)
        self.assertTrue(d.single_panel.isVisibleTo(d) and not d.addcase_panel.isVisibleTo(d))
        sp = d.single_panel
        sp.units.setValue(24); sp.name.setText("cola 330ml"); sp.barcode.setText(_bc())
        sp.rule.premium.setValue(20.0)
        self.assertIn("cost $1.00", sp.preview.text())
        self.assertIn("price $1.20", sp.preview.text())   # no markup group: case price = cost, / 24, + 20 %
        d._save()
        self.assertEqual(d.result(), 1)
        case = P.get_product_by_barcode(d.f_barcode[1].text())
        info = P.get_pack_info(case["id"])
        self.assertEqual((info["role"], case["case_qty"], case["case_master"]), ("case_master", 24, "case"))
        self.assertEqual((info["single"]["name"], info["single"]["cost"]), ("COLA 330ML", 1.00))

    def test_add_case_to_a_new_single_with_a_pack_discount(self):
        d = ProductDialog(USER)
        fill(d, "FANTA 330ML", "1.00")
        d.t_add_case.setChecked(True)
        ap = d.addcase_panel
        ap.units.setValue(24); ap.name.setText("fanta case"); ap.barcode.setText(_bc())
        ap.rule.combo.setCurrentIndex(ap.rule.combo.findData("pack_discount")); ap.rule.pct.setValue(5.0)
        d._save()
        self.assertEqual(d.result(), 1)
        single = P.get_product_by_barcode(d.f_barcode[1].text())
        self.assertEqual(P.get_pack_info(single["id"])["role"], "single_master")
        case = P.get_pack_info(single["id"])["cases"][0]
        self.assertEqual((case["name"], case["cost"], case["case_price_mode"], case["pack_discount_pct"]),
                         ("FANTA CASE", 24.00, "pack_discount", 5.0))

    def test_the_three_packaging_options_exclude_each_other(self):
        d = ProductDialog(USER)
        d.t_add_single.setChecked(True)
        d.t_add_case.setChecked(True)
        self.assertEqual((d.t_add_single.isChecked(), d.t_add_case.isChecked(), d.t_case.isChecked()), (False, True, False))
        d.t_case.setChecked(True)
        self.assertEqual((d.t_add_single.isChecked(), d.t_add_case.isChecked(), d.t_case.isChecked()), (False, False, True))
        self.assertFalse(d.single_panel.isVisibleTo(d) or d.addcase_panel.isVisibleTo(d))

    def test_missing_single_details_save_nothing(self):
        d = ProductDialog(USER)
        fill(d, "PEPSI CASE", "24.00")
        d.t_add_single.setChecked(True)             # no single name / barcode typed
        before = len(P.get_products(limit=1000))
        d._save()
        self.assertNotEqual(d.result(), 1)
        self.assertEqual(len(P.get_products(limit=1000)), before)

    def test_editing_a_case_changes_the_single_with_it(self):
        out = P.save_product(None, dict(barcode=_bc(), name="WATER CASE", cost=12.0, selling_price=15.0,
                                        gct_applicable=1),
                             {"kind": "add_single", "units": 12, "single_barcode": _bc(), "single_name": "WATER",
                              "single_price_mode": "follow", "single_premium_pct": 0.0})
        case, single = out["id"], out["created_id"]
        d = ProductDialog(USER, editing_id=case)
        self.assertTrue(d.t_add_single.isChecked() and d.single_panel.unlink_btn.isVisibleTo(d))
        self.assertFalse(d.t_add_single.isEnabled(), "a linked case can't be re-described, only edited")
        d.single_panel.units.setValue(6)
        d._save()
        self.assertEqual(d.result(), 1)
        self.assertEqual(P.get_product_by_id(single)["cost"], 2.00)            # 12.00 / 6

    def test_a_single_cut_from_a_case_is_edited_on_the_case(self):
        out = P.save_product(None, dict(barcode=_bc(), name="JUICE CASE", cost=24.0, selling_price=30.0,
                                        gct_applicable=1),
                             {"kind": "add_single", "units": 24, "single_barcode": _bc(), "single_name": "JUICE",
                              "single_price_mode": "follow", "single_premium_pct": 20.0})
        single = out["created_id"]
        d = ProductDialog(USER, editing_id=single)
        self.assertFalse(d.f_cost[1].isEnabled())
        self.assertIn("JUICE CASE", d.pack_note.text())
        d.f_name[1].setText("JUICE 250ML")
        d._save()
        s = P.get_product_by_id(single)
        self.assertEqual((s["name"], s["cost"], s["selling_price"]), ("JUICE 250ML", 1.00, 1.50), "cost/price untouched")

    def test_unlink_from_the_dialog(self):
        out = P.save_product(None, dict(barcode=_bc(), name="TEA CASE", cost=24.0, selling_price=30.0,
                                        gct_applicable=1),
                             {"kind": "add_single", "units": 24, "single_barcode": _bc(), "single_name": "TEA",
                              "single_price_mode": "follow", "single_premium_pct": 0.0})
        d = ProductDialog(USER, editing_id=out["id"])
        d._unlink()
        self.assertIsNone(P.get_pack_info(out["id"])["role"])
        self.assertIsNone(P.get_pack_info(out["created_id"])["role"])

    def test_case_item_of_an_existing_single_takes_a_price_mode(self):
        single = P.add_product(_bc(), "MILK 1L", 2.00, 3.00)
        d = ProductDialog(USER)
        fill(d, "MILK CASE 12", "0")
        d.t_case.setChecked(True)
        d.f_case_parent.set_value(single)
        d.f_case_qty.setValue(12)
        d.case_rule.combo.setCurrentIndex(d.case_rule.combo.findData("pack_discount")); d.case_rule.pct.setValue(10.0)
        d._save()
        self.assertEqual(d.result(), 1)
        case = P.get_product_by_barcode(d.f_barcode[1].text())
        self.assertEqual((case["cost"], case["selling_price"], case["case_price_mode"]), (24.00, 32.40, "pack_discount"))

    def test_editing_a_single_with_a_case_shows_the_case_and_follows_cost_changes(self):
        single = P.add_product(_bc(), "SODA 500ML", 1.00, 1.80)
        case = P.save_product(single, {}, {"kind": "add_case", "units": 6, "case_barcode": _bc(),
                                           "case_name": "SODA PACK 6", "case_price_mode": "markup"})["created_id"]
        d = ProductDialog(USER, editing_id=single)
        self.assertIn("SODA PACK 6", d.pack_note.text())
        d.f_cost[1].setText("2.00")
        d._save()
        self.assertEqual(P.get_product_by_id(case)["cost"], 12.00)


class GroupPackaging(unittest.TestCase):
    """Variant groups in the packaging dialog: a mixed case of the whole group, and a single cut from
    a case joining a group (the group takes over)."""

    def setUp(self):
        C.set("case_profit_pct", "0.10")
        SHOWN.clear()
        self._exec = PD.JoinGroupDialog.exec
        self.dialogs = []

        def fake_exec(dlg):                      # stands in for the user pressing the button
            self.dialogs.append(dlg)
            return QDialog.DialogCode.Accepted if self.accept_join else QDialog.DialogCode.Rejected
        self.accept_join = True
        PD.JoinGroupDialog.exec = fake_exec

    def tearDown(self):
        PD.JoinGroupDialog.exec = self._exec

    def test_add_case_offers_the_whole_group_only_for_a_variant_member(self):
        d = ProductDialog(USER)
        d.t_add_case.setChecked(True)
        self.assertFalse(d.addcase_panel.of_combo.isVisibleTo(d))
        vg = P.add_variant_group(f"SCENTS {_bc()}", 1.00, 1.80, 60)
        d.f_variant_group.set_value(vg)
        d.f_variant_group.selectionChanged.emit(vg, "SCENTS")      # what picking it from the list does
        self.assertTrue(d.addcase_panel.of_combo.isVisibleTo(d))
        self.assertEqual(d.addcase_panel.of_combo.count(), 2)

    def test_add_a_mixed_case_of_the_whole_group(self):
        vg = P.add_variant_group(f"SCENTS {_bc()}", 1.00, 1.80, 60)
        d = ProductDialog(USER)
        fill(d, "LAVENDER", "1.00")
        d.f_variant_group.set_value(vg)
        d.t_add_case.setChecked(True)
        ap = d.addcase_panel
        ap.of_combo.setCurrentIndex(ap.of_combo.findData("group"))
        ap.units.setValue(12); ap.name.setText("mixed scents 12"); ap.barcode.setText(_bc())
        self.assertIn("cost $12.00", ap.preview.text())
        d._save()
        self.assertEqual(d.result(), 1)
        case = P.get_product_by_barcode(ap.barcode.text())
        self.assertEqual((case["case_variant_group_id"], case["case_product_id"], case["case_qty"]), (vg, None, 12))
        self.assertEqual(P.get_pack_info(case["id"])["role"], "case_of_variant_group")
        P.decrement_stock(case["id"], 1)
        self.assertEqual(P.get_variant_group_by_id(vg)["stock"], 48)

    def _follower(self, stock=0):
        out = P.save_product(None, dict(barcode=_bc(), name="SOAP CASE", cost=24.0, selling_price=30.0,
                                        gct_applicable=1),
                             {"kind": "add_single", "units": 24, "single_barcode": _bc(), "single_name": "SOAP BAR",
                              "single_price_mode": "follow", "single_premium_pct": 20.0})
        if stock:
            P.adjust_stock(out["created_id"], stock, "Restock")
        return out["id"], out["created_id"]

    def test_a_follower_can_pick_a_group_and_the_group_takes_over(self):
        case, single = self._follower(stock=24)
        vg = P.add_variant_group(f"SOAPS {_bc()}", 1.25, 2.00, 10)
        d = ProductDialog(USER, editing_id=single)
        self.assertTrue(d.f_variant_group.isEnabled(), "a follower may now be put in a group")
        d.f_variant_group.set_value(vg)
        d._save()
        self.assertEqual(len(self.dialogs), 1, "the confirmation was shown")
        self.assertIn("30.00", self.dialogs[0].info.text())          # the case's new cost
        self.assertEqual(d.result(), 1)
        c = P.get_product_by_id(case)
        self.assertEqual((c["case_master"], c["cost"], c["selling_price"]), (None, 30.00, 33.00))
        self.assertEqual(P.get_product_by_id(single)["variant_group_id"], vg)
        self.assertEqual(P.get_variant_group_by_id(vg)["stock"], 34)
        self.assertEqual(P.get_pack_info(case)["role"], "case_of_single")

    def test_cancelling_the_confirmation_saves_nothing(self):
        case, single = self._follower(stock=24)
        vg = P.add_variant_group(f"SOAPS {_bc()}", 1.25, 2.00, 10)
        d = ProductDialog(USER, editing_id=single)
        d.f_variant_group.set_value(vg)
        self.accept_join = False
        d._save()
        self.assertNotEqual(d.result(), 1)
        self.assertEqual(P.get_product_by_id(case)["case_master"], "case")
        self.assertIsNone(P.get_product_by_id(single)["variant_group_id"])
        self.assertEqual(P.get_variant_group_by_id(vg)["stock"], 10)

    def test_the_confirmation_lets_you_pick_how_the_case_is_priced(self):
        case, single = self._follower()
        vg = P.add_variant_group(f"SOAPS {_bc()}", 1.25, 2.00, 0)
        d = ProductDialog(USER, editing_id=single)
        d.f_variant_group.set_value(vg)
        orig = PD.JoinGroupDialog.exec

        def pick(dlg):
            dlg.rule.combo.setCurrentIndex(dlg.rule.combo.findData("pack_discount")); dlg.rule.pct.setValue(5.0)
            return QDialog.DialogCode.Accepted
        PD.JoinGroupDialog.exec = pick
        try:
            d._save()
        finally:
            PD.JoinGroupDialog.exec = orig
        c = P.get_product_by_id(case)
        self.assertEqual((c["case_price_mode"], c["selling_price"]), ("pack_discount", 45.60))

    def test_a_follower_saved_without_a_group_still_changes_nothing_about_groups(self):
        case, single = self._follower()
        d = ProductDialog(USER, editing_id=single)
        d.f_name[1].setText("SOAP BAR 100G")
        d._save()
        self.assertEqual(self.dialogs, [])
        self.assertEqual(P.get_product_by_id(case)["case_master"], "case")


class TypeBar(unittest.TestCase):
    """Regular item | Case at the top of the dialog, and what a case is made of."""

    def setUp(self):
        C.set("case_profit_pct", "0.10")
        SHOWN.clear()

    def test_it_opens_as_a_regular_item(self):
        d = ProductDialog(USER)
        self.assertTrue(d.type_regular.isChecked() and not d.type_case.isChecked())
        self.assertFalse(d.made_of.isVisibleTo(d))
        self.assertTrue(d.group_box.isVisibleTo(d) and d.t_add_case.isVisibleTo(d))

    def test_choosing_case_shows_made_of_and_hides_what_a_case_cannot_have(self):
        d = ProductDialog(USER)
        d.f_variant_group.set_value(P.add_variant_group(f"G {_bc()}", 1.0, 1.8, 5))
        d.type_case.click()
        self.assertTrue(d.type_case.isChecked() and not d.type_regular.isChecked())
        self.assertTrue(d.made_of.isVisibleTo(d))
        self.assertFalse(d.group_box.isVisibleTo(d) or d.t_add_case.isVisibleTo(d))
        self.assertIsNone(d.f_variant_group.selected_id(), "a case can't be in a group")
        self.assertEqual(d.f_cost[0].text(), "Cost of the whole case")
        d.type_regular.click()
        self.assertTrue(d.group_box.isVisibleTo(d) and d.t_add_case.isVisibleTo(d))
        self.assertEqual(d.f_cost[0].text(), "Cost")

    def test_each_made_of_choice_shows_its_own_panel(self):
        d = ProductDialog(USER)
        d.type_case.click()
        self.assertTrue(d.single_panel.isVisibleTo(d) and not d.case_box.isVisibleTo(d))     # a new single
        d.made_of.setCurrentIndex(1); d._on_made_of_changed()
        self.assertTrue(d.case_box.isVisibleTo(d) and d.case_mode1_frame.isVisibleTo(d))     # an existing single
        self.assertFalse(d.single_panel.isVisibleTo(d))
        d.made_of.setCurrentIndex(2); d._on_made_of_changed()
        self.assertTrue(d.case_mode2_frame.isVisibleTo(d) and not d.case_mode1_frame.isVisibleTo(d))   # a variant group
        d.made_of.setCurrentIndex(0); d._on_made_of_changed()
        self.assertTrue(d.single_panel.isVisibleTo(d) and not d.case_box.isVisibleTo(d))

    def test_save_a_case_made_of_a_new_single(self):
        d = ProductDialog(USER)
        fill(d, "TONIC CASE 24", "24.00")
        d.type_case.click()
        d.single_panel.name.setText("tonic 300ml"); d.single_panel.barcode.setText(_bc())
        d.single_panel.rule.premium.setValue(20.0)
        d._save()
        self.assertEqual(d.result(), 1)
        case = P.get_product_by_barcode(d.f_barcode[1].text())
        self.assertEqual(P.get_pack_info(case["id"])["role"], "case_master")

    def test_save_a_case_made_of_an_existing_single(self):
        single = P.add_product(_bc(), "BEER 330ML", 1.50, 2.50)
        d = ProductDialog(USER)
        fill(d, "BEER CASE 24", "0")
        d.type_case.click()
        d.made_of.setCurrentIndex(1); d._on_made_of_changed()
        d.f_case_parent.set_value(single); d.f_case_qty.setValue(24)
        d._save()
        self.assertEqual(d.result(), 1)
        case = P.get_product_by_barcode(d.f_barcode[1].text())
        self.assertEqual((case["case_product_id"], case["cost"]), (single, 36.00))

    def test_save_a_case_made_of_a_variant_group(self):
        vg = P.add_variant_group(f"SODAS {_bc()}", 1.00, 1.80, 48)
        d = ProductDialog(USER)
        fill(d, "SODA MIX 12", "0")
        d.type_case.click()
        d.made_of.setCurrentIndex(2); d._on_made_of_changed()
        c = d.f_case_variant_group_combo
        c.set_value(vg); d._on_case_variant_group_changed(); d.f_case_qty2.setValue(12)
        d._save()
        self.assertEqual(d.result(), 1)
        case = P.get_product_by_barcode(d.f_barcode[1].text())
        self.assertEqual((case["case_variant_group_id"], case["case_qty"], case["cost"]), (vg, 12, 12.00))

    def test_regular_item_with_an_also_add_case(self):
        d = ProductDialog(USER)
        fill(d, "JUICE 1L", "2.00")
        d.t_add_case.setChecked(True)
        d.addcase_panel.units.setValue(12); d.addcase_panel.name.setText("juice case"); d.addcase_panel.barcode.setText(_bc())
        d._save()
        self.assertEqual(d.result(), 1)
        single = P.get_product_by_barcode(d.f_barcode[1].text())
        self.assertEqual(P.get_pack_info(single["id"])["role"], "single_master")

    def test_editing_a_linked_case_locks_the_type_but_not_the_whole_form(self):
        out = P.save_product(None, dict(barcode=_bc(), name="WATER CASE", cost=12.0, selling_price=15.0, gct_applicable=1),
                             {"kind": "add_single", "units": 12, "single_barcode": _bc(), "single_name": "WATER",
                              "single_price_mode": "follow", "single_premium_pct": 0.0})
        d = ProductDialog(USER, editing_id=out["id"])
        self.assertTrue(d.type_case.isChecked())
        self.assertFalse(d.type_case.isEnabled() or d.type_regular.isEnabled() or d.made_of.isEnabled())
        self.assertEqual(d.made_of.currentData(), "single_new")
        d = ProductDialog(USER, editing_id=out["created_id"])           # the single cut from it
        self.assertTrue(d.type_regular.isChecked())
        self.assertFalse(d.type_case.isEnabled() or d.t_add_case.isEnabled())

    def test_a_single_with_cases_cannot_become_a_case(self):
        single = P.add_product(_bc(), "MILK 1L", 2.0, 3.0)
        P.save_product(single, {}, {"kind": "add_case", "units": 6, "case_barcode": _bc(), "case_name": "MILK 6",
                                    "case_price_mode": "markup"})
        d = ProductDialog(USER, editing_id=single)
        self.assertTrue(d.type_regular.isChecked())
        self.assertFalse(d.type_case.isEnabled())
        self.assertTrue(d.t_add_case.isEnabled(), "it can still get another case")

    def test_a_case_of_an_existing_single_cannot_be_remade_as_a_new_single(self):
        single = P.add_product(_bc(), "COLA 330ML", 1.0, 1.8)
        case = P.save_product(single, {}, {"kind": "add_case", "units": 24, "case_barcode": _bc(), "case_name": "COLA 24",
                                           "case_price_mode": "markup"})["created_id"]
        d = ProductDialog(USER, editing_id=case)
        self.assertEqual(d.made_of.currentData(), "single_existing")
        self.assertFalse(d.made_of.model().item(0).isEnabled())
        self.assertTrue(d.made_of.model().item(1).isEnabled())


if __name__ == "__main__":
    unittest.main()
