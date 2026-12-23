"""
Decimal quantities: 0.5 and 3.5 work in the till's Qty box, the cart, stock, refunds and the printed
receipt, and whole numbers behave exactly as before.

Run from the project folder:   python -m unittest tests.test_decimal_quantities -v
"""
import os
import sys
import tempfile
import unittest

_TMP = tempfile.mkdtemp(prefix="pos_qty_")
os.environ["MERCHANTPOS_HOME"] = _TMP
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.makedirs(os.path.join(_TMP, "data"), exist_ok=True)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PyQt6.QtWidgets import QApplication                                 # noqa: E402
from PyQt6.QtTest import QTest                                           # noqa: E402
from PyQt6.QtCore import Qt                                              # noqa: E402
_app = QApplication.instance() or QApplication([])

from core import init_all_databases                                      # noqa: E402
init_all_databases()
from core import db_checkout as K, db_products as P, db_users as U       # noqa: E402
from ui.shared.qty_spinbox import QtySpinBox                             # noqa: E402
from utils.quantity import clean_qty, fmt_qty, parse_qty                 # noqa: E402

_n = [0]


def _bc():
    _n[0] += 1
    return f"DQ{_n[0]:05d}"


class TheHelpers(unittest.TestCase):
    def test_clean_qty_keeps_wholes_as_ints_and_rounds_to_three_places(self):
        self.assertEqual(clean_qty(3.0), 3)
        self.assertIsInstance(clean_qty(3.0), int)
        self.assertEqual(clean_qty(0.5), 0.5)
        self.assertEqual(clean_qty(0.1 + 0.2), 0.3)
        self.assertEqual(clean_qty(1.23456), 1.235)
        self.assertEqual(clean_qty("2.50"), 2.5)
        self.assertEqual(clean_qty(None), 0)

    def test_fmt_qty_reads_the_way_people_write_it(self):
        self.assertEqual([fmt_qty(x) for x in (3, 3.0, 0.5, 3.5, 0.125, 0.1 + 0.2, "4")],
                         ["3", "3", "0.5", "3.5", "0.125", "0.3", "4"])

    def test_parse_qty_takes_a_point_or_a_comma(self):
        self.assertEqual((parse_qty("3.5"), parse_qty(" .5 "), parse_qty("3,5")), (3.5, 0.5, 3.5))
        self.assertEqual((parse_qty(""), parse_qty("."), parse_qty("abc")), (None, None, None))


class TheQtyBox(unittest.TestCase):
    def _typed(self, text):
        s = QtySpinBox()
        s.show()
        s.lineEdit().selectAll()
        QTest.keyClicks(s.lineEdit(), text)
        return s

    def test_decimals_can_be_typed(self):
        for text, want in (("0.5", 0.5), ("3.5", 3.5), ("12", 12), ("0.125", 0.125), (".5", 0.5), ("3,5", 3.5)):
            self.assertEqual(self._typed(text).value(), want, text)

    def test_it_shows_whole_numbers_without_a_decimal_point(self):
        s = QtySpinBox(value=3)
        self.assertEqual(s.text(), "3")
        s.setValue(3.5)
        self.assertEqual(s.text(), "3.5")

    def test_more_than_three_decimals_are_not_kept(self):
        self.assertEqual(self._typed("1.2345").value(), 1.234)

    def test_the_arrows_still_step_by_one(self):
        s = QtySpinBox(value=0.5)
        s.stepUp()
        self.assertEqual(s.value(), 1.5)


class AtTheTill(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from ui.cashier.cashier_window import CashierWindow
        cls.uid = U.add_user("Qty Cashier", f"qtyc{_bc()}", "pass1234", "cashier")
        cls.sid = U.open_session(cls.uid)
        cls.win = CashierWindow(U.get_user_by_id(cls.uid))
        cls.win.show()

    def _scan(self, qty_text, barcode):
        w = self.win
        w.qty_spinbox.lineEdit().selectAll()
        QTest.keyClicks(w.qty_spinbox.lineEdit(), qty_text)
        w.search_input.setText(barcode)
        w._handle_search_enter()

    def _line(self, qty):
        """What a line of `qty` at $10.00 costs at this till: the price plus its GCT, times the quantity."""
        gct = round(10.00 * self.win._gct_rate, 2)
        return round((10.00 + gct) * qty, 2)

    def setUp(self):
        self.win.cart.clear()
        self.win.qty_spinbox.setValue(1)
        self.pid = P.add_product(_bc(), f"CHEESE {_bc()}", 4.00, 10.00)
        self.code = P.get_product_by_id(self.pid)["barcode"]

    def test_half_a_unit_goes_in_the_cart_at_half_the_price(self):
        self._scan("0.5", self.code)
        item = self.win.cart[0]
        self.assertEqual(item["qty"], 0.5)
        self.assertEqual(item["total"], self._line(0.5))
        self.assertLess(item["total"], self._line(1))

    def test_three_and_a_half(self):
        self._scan("3.5", self.code)
        self.assertEqual((self.win.cart[0]["qty"], self.win.cart[0]["total"]), (3.5, self._line(3.5)))

    def test_scanning_the_same_product_again_adds_to_the_line(self):
        self._scan("0.5", self.code)
        self._scan("3.5", self.code)
        self.assertEqual(len(self.win.cart), 1)
        self.assertEqual(self.win.cart[0]["qty"], 4)
        self.assertIsInstance(self.win.cart[0]["qty"], int, "a whole total is stored as a whole number")

    def test_the_cart_row_shows_and_edits_decimals(self):
        self.win._allow_qty_edit = True          # the box is only there when cashiers may edit
        self._scan("2", self.code)
        spin = self.win.cart_table.cellWidget(0, 1)
        self.assertEqual(spin.text(), "2")
        spin.setValue(1.5)
        self.assertEqual(self.win.cart[0]["qty"], 1.5)
        self.assertEqual(self.win.cart[0]["total"], self._line(1.5))

    def test_the_qty_box_goes_back_to_one_after_each_item(self):
        self._scan("3.5", self.code)
        self.assertEqual(self.win.qty_spinbox.value(), 1)

    def test_whole_numbers_work_as_before(self):
        self._scan("3", self.code)
        self.assertEqual((self.win.cart[0]["qty"], self.win.cart[0]["total"]), (3, self._line(3)))

    def test_a_decimal_quantity_gets_the_quantity_discount_at_its_threshold(self):
        self._scan("2.5", self.code)          # 2.5 is below a 3-unit threshold, 3.5 is above
        item = self.win.cart[0]
        item.update(inline_disc1_qty=3, inline_disc1_pct=10.0)
        self.win._apply_discount(item)
        self.assertEqual(item["discount_applied"], 0.0)
        item["qty"] = 3.5
        self.win._apply_discount(item)
        self.assertGreater(item["discount_applied"], 0.0)


class StockAndSales(unittest.TestCase):
    def _sale(self, lines):
        """Save a sale of [(product_id, qty, unit_price)] the way the checkout does."""
        uid = U.add_user("Sale Cashier", f"sc{_bc()}", "pass1234", "cashier")
        sid = U.open_session(uid)
        items, total = [], 0.0
        for pid, qty, price in lines:
            p = P.get_product_by_id(pid)
            line = round(price * qty, 2)
            total += line
            items.append({"product_id": pid, "barcode": p["barcode"], "product_name": p["name"], "quantity": qty,
                          "unit_price": price, "gct_amount": 0.0, "discount_amount": 0.0, "line_total": line})
        r = K.save_receipt(uid, sid, items, total, 0.0, 0.0, total, "cash", total, None, 0.0)
        P.decrement_stock_batch([(i["product_id"], i["quantity"]) for i in items])
        return uid, r

    def _product(self, stock=10):
        pid = P.add_product(_bc(), f"STOCK ITEM {_bc()}", 4.0, 10.0)
        P.adjust_stock(pid, stock, "Restock")
        return pid

    def test_a_saved_receipt_keeps_the_decimal_quantity(self):
        pid = self._product()
        _uid, r = self._sale([(pid, 0.5, 10.0), (pid, 3.5, 10.0)])
        got = K.get_receipt_by_id(r["id"])
        self.assertEqual([i["quantity"] for i in got["items"]], [0.5, 3.5])
        self.assertEqual(got["total"], 40.00)

    def test_stock_goes_down_by_the_decimal_amount_and_stays_clean(self):
        pid = self._product(10)
        self._sale([(pid, 3.5, 10.0)])
        self.assertEqual(P.get_product_by_id(pid)["stock"], 6.5)
        self._sale([(pid, 0.5, 10.0)])
        stock = P.get_product_by_id(pid)["stock"]
        self.assertEqual(stock, 6)
        self.assertIsInstance(stock, int, "back to a whole number, shown as 6")

    def test_floating_point_dust_does_not_collect_in_stock(self):
        pid = self._product(1)
        for _ in range(3):
            self._sale([(pid, 0.1, 10.0)])
        self.assertEqual(P.get_product_by_id(pid)["stock"], 0.7)

    def test_a_variant_group_takes_the_decimal_amount_off_its_shared_stock(self):
        vg = P.add_variant_group(f"DQ VG {_bc()}", 1.0, 2.0, 10)
        m = P.save_product(None, dict(barcode=_bc(), name=f"DQ MEMBER {_bc()}", cost=0, selling_price=0,
                                      gct_applicable=1, variant_group_id=vg))["id"]
        self._sale([(m, 2.5, 2.0)])
        self.assertEqual(P.get_variant_group_by_id(vg)["stock"], 7.5)

    def test_half_a_case_takes_half_a_cases_worth_of_units(self):
        single = self._product(48)
        case = P.save_product(single, {}, {"kind": "add_case", "units": 24, "case_barcode": _bc(),
                                           "case_name": f"DQ CASE {_bc()}", "case_price_mode": "markup"})["created_id"]
        self._sale([(case, 0.5, 20.0)])
        self.assertEqual(P.get_product_by_id(single)["stock"], 36)


class VoidsAndRefunds(unittest.TestCase):
    def setUp(self):
        self.helper = StockAndSales()
        self.pid = self.helper._product(10)
        self.uid, self.receipt = self.helper._sale([(self.pid, 3.5, 10.0)])
        self.item = K.get_receipt_by_id(self.receipt["id"])["items"][0]

    def test_a_partial_refund_of_a_decimal_quantity(self):
        self.assertEqual(K.get_remaining_refundable_qty(self.item["id"]), 3.5)
        self.assertTrue(K.refund_receipt(self.receipt["id"], self.uid, "returned some",
                                         [{"receipt_item_id": self.item["id"], "quantity": 1.5}]))
        self.assertEqual(K.get_remaining_refundable_qty(self.item["id"]), 2)
        self.assertEqual(K.get_receipt_by_id(self.receipt["id"])["status"], "completed")

    def test_refunding_more_than_is_left_says_so_in_plain_numbers(self):
        K.refund_receipt(self.receipt["id"], self.uid, "some", [{"receipt_item_id": self.item["id"], "quantity": 1.5}])
        with self.assertRaisesRegex(ValueError, r"Cannot refund 2\.5 .* only 2 of 3\.5 remain"):
            K.refund_receipt(self.receipt["id"], self.uid, "too many",
                             [{"receipt_item_id": self.item["id"], "quantity": 2.5}])

    def test_refunding_the_rest_marks_the_receipt_refunded(self):
        K.refund_receipt(self.receipt["id"], self.uid, "some", [{"receipt_item_id": self.item["id"], "quantity": 1.5}])
        K.refund_receipt(self.receipt["id"], self.uid, "rest", [{"receipt_item_id": self.item["id"], "quantity": 2}])
        self.assertEqual(K.get_receipt_by_id(self.receipt["id"])["status"], "refunded")
        self.assertEqual(K.get_remaining_refundable_qty(self.item["id"]), 0)

    def test_a_void_puts_the_decimal_stock_back(self):
        self.assertEqual(P.get_product_by_id(self.pid)["stock"], 6.5)
        self.assertTrue(K.void_receipt(self.receipt["id"], self.uid, "wrong customer"))
        P.increment_stock_batch([(self.pid, 3.5)])         # what the void screen does after the record is saved
        self.assertEqual(P.get_product_by_id(self.pid)["stock"], 10)


class OnThePrintedReceipt(unittest.TestCase):
    def test_quantities_print_as_people_write_them(self):
        import re
        from utils.receipt_formatter import format_sale_lines
        helper = StockAndSales()
        pid = helper._product(10)
        _uid, r = helper._sale([(pid, 0.5, 10.0), (pid, 3.5, 10.0), (pid, 2, 10.0)])
        lines = [t for t, _k in format_sale_lines(K.get_receipt_by_id(r["id"]), {"business_name": "Shop"}, "$")]
        qty_cells = [m.group(1) for t in lines for m in [re.match(r"^\s*(\d+(?:\.\d+)?)\s+\$10\.00", t)] if m]
        self.assertEqual(qty_cells, ["0.5", "3.5", "2"])


if __name__ == "__main__":
    unittest.main()
