"""
Weighed products (sold by lb or kg): units, groups and cases, the weight box, the till and the slip.

Run from the project folder:   python -m unittest tests.test_weighed -v
"""
import os
import sys
import tempfile
import unittest
from unittest import mock

_TMP = tempfile.mkdtemp(prefix="pos_weighed_")
os.environ["MERCHANTPOS_HOME"] = _TMP
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.makedirs(os.path.join(_TMP, "data"), exist_ok=True)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PyQt6.QtWidgets import QApplication, QMessageBox                                # noqa: E402
_app = QApplication.instance() or QApplication([])

from core import init_all_databases                                        # noqa: E402
init_all_databases()
from core import db_products as P, db_users as U, db_checkout as C         # noqa: E402
from ui.cashier.cashier_window import CashierWindow                        # noqa: E402
from ui.cashier.weight_dialog import WeightDialog                          # noqa: E402
from ui.supervisor.product_dialog import ProductDialog                     # noqa: E402

_n = [0]
_cashier = U.get_user_by_id(U.add_user("Weigh Cashier", "weigh", "pass1234", "cashier"))


def _product(unit="lb", price=250.0, **kw):
    _n[0] += 1
    return P.add_product(f"W{_n[0]}", f"ITEM {_n[0]}", 100.0, price, sold_by=unit, **kw)


def _get(pid):
    return P.get_product_by_id(pid)


class Units(unittest.TestCase):
    def test_case_takes_the_unit_and_follows_changes(self):
        single = _product(stock=80)
        case = _product(None, is_case=True, case_qty=18.5, case_product_id=single)
        self.assertEqual(_get(case)["sold_by"], "lb")
        P.update_product(single, sold_by="kg")
        self.assertEqual(_get(case)["sold_by"], "kg")
        c = _get(case)
        P.describe_packs([c])
        self.assertEqual((c["pack_label"], c["sell_stock"]), ("CASE 18.5 kg", 4))

    def test_group_members_share_the_unit(self):
        gid = P.add_variant_group("CUTS", 100.0, 250.0)
        a = _product(variant_group_id=gid)
        b = _product(variant_group_id=gid)
        P.update_product(a, sold_by="kg")
        self.assertEqual(_get(b)["sold_by"], "kg")

    def test_mixed_units_are_refused(self):
        gid = P.add_variant_group("MIXED", 100.0, 250.0)
        _product(variant_group_id=gid)
        each = _product(None)
        with self.assertRaises(ValueError):
            P.save_item_group("variant", gid, "MIXED", 100.0, 250.0, add_ids=[each])
        with self.assertRaises(ValueError):
            P.save_product(each, {"variant_group_id": gid})

    def test_pieces_need_whole_cases(self):
        single = _product(None)
        with self.assertRaises(ValueError):
            P.save_product(None, {"barcode": "HALF", "name": "HALF", "is_case": 1,
                                  "case_qty": 2.5, "case_product_id": single})

    def test_stock_words(self):
        p = _get(_product(stock=12.5))
        P.describe_packs([p])
        self.assertEqual(P.stock_words(p), "12.5 lb")


class Box(unittest.TestCase):
    def test_converts_to_the_products_unit(self):
        d = WeightDialog("X", 250.0, "lb")
        d.set_entry_unit("kg")
        d.input.setText("1")
        d.ok.click()
        self.assertEqual(d.weight, 2.205)

    def test_refuses_nothing_and_barcodes(self):
        for bad in ("", "0", "-1", "nan", "7501031311309"):
            d = WeightDialog("X", 250.0, "lb")
            d.input.setText(bad)
            d.ok.click()
            self.assertIsNone(d.weight, bad)


class Till(unittest.TestCase):
    def setUp(self):
        self.win = CashierWindow(_cashier)
        self.win.cart.clear()

    def test_weights_add_up_on_one_line(self):
        pid = _product(gct_applicable=False)
        with mock.patch.object(self.win, "_ask_weight", side_effect=[2.35, 1.1]):
            self.win._add_to_cart(_get(pid))
            self.win._add_to_cart(_get(pid))
        self.assertEqual(len(self.win.cart), 1)
        self.assertEqual((self.win.cart[0]["qty"], self.win.cart[0]["sold_by"]), (3.45, "lb"))
        self.assertEqual(self.win.cart_table.item(0, 1).text() if not self.win._allow_qty_edit
                         else self.win.cart_table.cellWidget(0, 1).text(), "3.45 lb")

    def test_discount_uses_the_total_weight(self):
        pid = _product(gct_applicable=False, inline_discount1_qty=3, inline_discount1_pct=10.0)
        with mock.patch.object(self.win, "_ask_weight", side_effect=[2.0, 1.0]):
            self.win._add_to_cart(_get(pid))
            self.win._add_to_cart(_get(pid))
        self.assertEqual(self.win.cart[0]["total"], 675.0)

    def test_cancel_adds_nothing(self):
        with mock.patch.object(self.win, "_ask_weight", return_value=None):
            self.win._add_to_cart(_get(_product()))
        self.assertEqual(self.win.cart, [])

    def test_a_case_is_not_weighed(self):
        case = _product(None, is_case=True, case_qty=40, case_product_id=_product())
        with mock.patch.object(self.win, "_ask_weight") as ask:
            self.win._add_to_cart(_get(case))
        ask.assert_not_called()
        self.assertIsNone(self.win.cart[0]["sold_by"])


class Form(unittest.TestCase):
    def test_shows_the_saved_unit_and_locks_it_on_a_linked_case(self):
        single = _product("kg")
        case = _product(None, is_case=True, case_qty=18.5, case_product_id=single)
        sup = U.get_user_by_id(U.add_user(f"S{_n[0]}", f"sup{_n[0]}", "pass1234", "supervisor"))
        d = ProductDialog(sup, editing_id=single)
        self.assertEqual(d.f_sold_by.currentData(), "kg")
        d = ProductDialog(sup, editing_id=case)
        self.assertEqual((d.f_sold_by.currentData(), d.f_sold_by.isEnabled()), ("kg", False))
        self.assertEqual(d.f_case_qty.value(), 18.5)


class Slip(unittest.TestCase):
    def test_receipt_keeps_the_unit(self):
        from utils.receipt_formatter import _item_cells
        r = C.save_receipt(_cashier["id"], 1, [{
            "product_id": 1, "barcode": "B", "product_name": "CHICKEN", "quantity": 2.35, "unit": "lb",
            "unit_price": 250.0, "discount_amount": 0.0, "gct_amount": 0.0, "line_total": 587.5}], 587.5, 0, 0, 587.5)
        self.assertEqual(r["items"][0]["unit"], "lb")
        self.assertEqual(_item_cells(r["items"][0], "$")[0], "2.35lb")


class NoCost(unittest.TestCase):
    def test_saving_keeps_the_price(self):
        pid = P.add_product("NOCOST", "NO COST", 0.0, 80.0)
        sup = U.get_user_by_id(U.add_user("Keep Sup", "keepsup", "pass1234", "supervisor"))
        d = ProductDialog(sup, editing_id=pid)
        with mock.patch.object(QMessageBox, "information"):
            d._save()
        self.assertEqual(_get(pid)["effective_selling_price"], 80.0)


class NoCostMarkup(unittest.TestCase):
    def test_changing_a_groups_markup_leaves_prices_without_a_cost(self):
        gid = P.add_group("IMPORTED")
        no_cost = P.add_product("IMP1", "IMPORTED ITEM", 0.0, 80.0, group_id=gid)
        with_cost = P.add_product("IMP2", "COSTED ITEM", 100.0, 110.0, group_id=gid)
        P.update_group_margin(gid, 0.25)
        P.recalculate_selling_prices(gid)
        self.assertEqual(_get(no_cost)["selling_price"], 80.0)
        self.assertEqual(_get(with_cost)["selling_price"], 125.0)


if __name__ == "__main__":
    unittest.main()
