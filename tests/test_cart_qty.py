"""
The cart's Qty column: a box only when cashiers may edit it, plain text otherwise.

Run from the project folder:   python -m unittest tests.test_cart_qty -v
"""
import os
import sys
import tempfile
import unittest

_TMP = tempfile.mkdtemp(prefix="pos_cart_")
os.environ["MERCHANTPOS_HOME"] = _TMP
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.makedirs(os.path.join(_TMP, "data"), exist_ok=True)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PyQt6.QtWidgets import QApplication                                 # noqa: E402
_app = QApplication.instance() or QApplication([])

from core import init_all_databases                                      # noqa: E402
init_all_databases()
from core import db_config as C, db_users as U                           # noqa: E402
from ui.cashier.cashier_window import CashierWindow                      # noqa: E402

_n = [0]


def _till(allow: str):
    C.set_many({"allow_cart_qty_edit": allow})
    _n[0] += 1
    uid = U.add_user(f"Cart {_n[0]}", f"cart{_n[0]}", "pass1234", "cashier")
    w = CashierWindow(U.get_user_by_id(uid))
    w.carts[w.active_cart].append({"product_id": None, "barcode": "1", "name": "THING", "qty": 2.5,
                                   "price": 10.0, "gct": 0.0, "total": 25.0})
    w._refresh_table()
    return w


class CartQuantity(unittest.TestCase):
    def test_plain_text_when_editing_is_off(self):
        w = _till("0")
        self.assertIsNone(w.cart_table.cellWidget(0, 1))
        self.assertEqual(w.cart_table.item(0, 1).text(), "2.5")

    def test_a_box_when_editing_is_on(self):
        w = _till("1")
        self.assertEqual(w.cart_table.cellWidget(0, 1).value(), 2.5)


if __name__ == "__main__":
    unittest.main()
