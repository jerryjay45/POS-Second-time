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


if __name__ == "__main__":
    unittest.main()
