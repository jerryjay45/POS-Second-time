"""
A case made of a variant group: the dialog fills price and discount from the group, the case can follow
the group's discount or carry its own, and editing the case reopens on the variant-group panel.
Needs PyQt6; runs without a screen (offscreen).

Run from the project folder:   python -m unittest tests.test_case_variant_group -v
"""
import os
import sys
import tempfile
import unittest

_TMP = tempfile.mkdtemp(prefix="pos_casevg_")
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


def _bc():
    _n[0] += 1
    return f"G{_n[0]:05d}"


QMessageBox.information = QMessageBox.warning = QMessageBox.critical = QMessageBox.question = \
    staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes)


def make_group(name, cost=1.00, price=1.50, **disc):
    gid = P.add_variant_group(name, cost, price)
    if disc:
        P.update_variant_group(gid, **disc)
    return gid


def new_group_case(gid, units=24, follow=False):
    d = ProductDialog(USER)
    d.f_barcode[1].setText(_bc()); d.f_name[1].setText(f"CASE {gid}"); d.f_cost[1].setText("0")
    d.type_case.click()
    d.made_of.setCurrentIndex(2); d._on_made_of_changed()
    d.f_case_variant_group_combo.setCurrentIndex(d.f_case_variant_group_combo.findData(gid))
    d.f_case_qty2.setValue(units)
    if follow:
        d.f_case_disc_src.setCurrentIndex(d.f_case_disc_src.findData("group"))
    return d


class CaseOfAVariantGroup(unittest.TestCase):
    def setUp(self):
        C.set("case_profit_pct", "0.10")

    def test_picking_the_group_fills_cost_and_shows_its_discount(self):
        gid = make_group("PEPSI A", 1.00, 1.50, inline_discount1_qty=3, inline_discount1_pct=10.0)
        d = new_group_case(gid, follow=True)
        self.assertEqual(float(d.f_cost[1].text()), 24.0)
        self.assertIn("$24.0000", d.case_grp_info_lbl.text())
        self.assertIn("26.40", d.f_price.text(), "the price box shows the case price that will be saved")
        self.assertEqual((d.f_disc1.currentData(), d.f_disc1_qty.value(), d.f_disc1_pct.value()), ("custom", 3, 10.0))
        self.assertFalse(d.f_disc1.isEnabled(), "the group's discount is shown, not edited, on the case")

    def test_save_follows_the_group_and_reopens_on_the_group_panel(self):
        gid = make_group("PEPSI B", 1.00, 1.50, inline_discount1_qty=3, inline_discount1_pct=10.0)
        d = new_group_case(gid, follow=True)
        d._save()
        self.assertEqual(d.result(), 1)
        case = P.get_product_by_barcode(d.f_barcode[1].text())
        self.assertEqual((case["case_variant_group_id"], case["case_qty"], case["cost"], case["selling_price"]),
                         (gid, 24, 24.0, 26.4))                       # markup rule: 24.00 + 10 %
        self.assertEqual(case["inline_discount1_qty"], None, "no discount of its own is stored")
        self.assertEqual((case["discount_follows_group"], case["effective_inline_discount1_qty"],
                          case["effective_inline_discount1_pct"]), (1, 3, 10.0))
        e = ProductDialog(USER, editing_id=case["id"])
        self.assertTrue(e.case_mode2_frame.isVisibleTo(e), "variant-group panel shows on edit")
        self.assertFalse(e.case_mode1_frame.isVisibleTo(e), "the single-parent field stays hidden")
        self.assertEqual(e.made_of.currentData(), "group")
        self.assertEqual((e.f_case_variant_group_combo.currentData(), e.f_case_qty2.value()), (gid, 24))
        self.assertEqual(e.f_case_disc_src.currentData(), "group")
        self.assertEqual(e.f_disc1_qty.value(), 3)

    def test_the_case_discount_moves_when_the_group_discount_moves(self):
        gid = make_group("PEPSI C", 1.00, 1.50, inline_discount1_qty=3, inline_discount1_pct=10.0)
        d = new_group_case(gid, follow=True); d._save()
        case_id = P.get_product_by_barcode(d.f_barcode[1].text())["id"]
        P.update_variant_group(gid, inline_discount1_qty=6, inline_discount1_pct=15.0)
        c = P.get_product_by_id(case_id)
        self.assertEqual((c["effective_inline_discount1_qty"], c["effective_inline_discount1_pct"]), (6, 15.0))

    def test_a_custom_discount_stays_and_does_not_follow(self):
        gid = make_group("PEPSI D", 1.00, 1.50, inline_discount1_qty=3, inline_discount1_pct=10.0)
        d = new_group_case(gid)
        self.assertEqual(d.f_case_disc_src.currentData(), "custom", "Custom is the default")
        self.assertTrue(d.f_disc1.isEnabled())
        d.f_disc1.setCurrentIndex(d.f_disc1.findData("custom"))
        d.f_disc1_qty.setValue(2); d.f_disc1_pct.setValue(5.0)
        d._save()
        c = P.get_product_by_barcode(d.f_barcode[1].text())
        self.assertEqual((c["discount_follows_group"], c["effective_inline_discount1_qty"],
                          c["effective_inline_discount1_pct"]), (0, 2, 5.0))
        P.update_variant_group(gid, inline_discount1_qty=9, inline_discount1_pct=20.0)
        c = P.get_product_by_id(c["id"])
        self.assertEqual((c["effective_inline_discount1_qty"], c["effective_inline_discount1_pct"]), (2, 5.0))
        e = ProductDialog(USER, editing_id=c["id"])
        self.assertEqual((e.f_case_disc_src.currentData(), e.f_disc1.currentData(), e.f_disc1_qty.value()),
                         ("custom", "custom", 2))
        self.assertTrue(e.f_disc1.isEnabled())

    def test_custom_with_no_discount_stays_without_one(self):
        gid = make_group("PEPSI F", 1.00, 1.50, inline_discount1_qty=3, inline_discount1_pct=10.0)
        d = new_group_case(gid)                       # default Custom, no discount typed
        d._save()
        c = P.get_product_by_barcode(d.f_barcode[1].text())
        self.assertEqual(c["discount_follows_group"], 0)
        self.assertFalse(c["effective_inline_discount1_qty"] and c["effective_inline_discount1_pct"],
                         "the group's discount does not leak onto a case set to Custom")
        e = ProductDialog(USER, editing_id=c["id"])
        self.assertEqual((e.f_case_disc_src.currentData(), e.f_disc1.currentData()), ("custom", None))
        self.assertTrue(e.f_disc1.isEnabled())

    def test_editing_shows_the_saved_case_price_not_the_cost(self):
        gid = make_group("PEPSI G", 48.00, 48.00)
        d = new_group_case(gid)
        d.case_rule2.combo.setCurrentIndex(d.case_rule2.combo.findData("pack_discount"))
        d.case_rule2.pct.setValue(4.0)
        d._save()
        c = P.get_product_by_barcode(d.f_barcode[1].text())
        self.assertEqual(c["selling_price"], 1105.92)
        e = ProductDialog(USER, editing_id=c["id"])
        self.assertIn("1,105.92", e.f_price.text())

    def test_the_price_box_survives_a_product_group_with_a_profit_margin(self):
        import sqlite3
        from config import DB_PRODUCTS
        gr = P.add_group("FOODS TEST")
        con = sqlite3.connect(DB_PRODUCTS); con.execute("UPDATE groups SET profit_margin=0.25 WHERE id=?", (gr,))
        con.commit(); con.close()
        gid = make_group("PEPSI H", 48.00, 48.00)
        d = new_group_case(gid)
        d.f_group.setCurrentIndex(d.f_group.findData(gr))
        d.case_rule2.combo.setCurrentIndex(d.case_rule2.combo.findData("pack_discount"))
        d.case_rule2.pct.setValue(4.0)
        d._save()
        c = P.get_product_by_barcode(d.f_barcode[1].text())
        e = ProductDialog(USER, editing_id=c["id"])
        self.assertEqual(c["selling_price"], 1105.92)
        self.assertIn("1,105.92", e.f_price.text(), "the box must not be redrawn from cost x group margin")

    def test_a_pack_discount_price_is_saved_and_follows_the_group_price(self):
        gid = make_group("PEPSI E", 1.00, 2.00)
        d = new_group_case(gid)
        d.case_rule2.combo.setCurrentIndex(d.case_rule2.combo.findData("pack_discount"))
        d.case_rule2.pct.setValue(10.0)
        d._save()
        c = P.get_product_by_barcode(d.f_barcode[1].text())
        self.assertEqual((c["case_price_mode"], c["pack_discount_pct"], c["selling_price"]),
                         ("pack_discount", 10.0, 43.2))               # 24 x 2.00 less 10 %
        P.update_variant_group(gid, selling_price=2.50)
        self.assertEqual(P.get_product_by_id(c["id"])["selling_price"], 54.0)
        e = ProductDialog(USER, editing_id=c["id"])
        self.assertEqual((e.case_rule2.mode(), e.case_rule2.pct.value()), ("pack_discount", 10.0))

    def test_a_case_of_one_product_still_opens_on_the_single_parent_field(self):
        pid = P.add_product(_bc(), "SINGLE X", 1.0, 1.5)
        out = P.save_product(None, dict(barcode=_bc(), name="CASE OF X", cost=24.0, selling_price=30.0,
                                        gct_applicable=1, is_case=1, case_qty=24, case_product_id=pid), None)
        e = ProductDialog(USER, editing_id=out["id"])
        self.assertTrue(e.case_mode1_frame.isVisibleTo(e) and not e.case_mode2_frame.isVisibleTo(e))


if __name__ == "__main__":
    unittest.main()
