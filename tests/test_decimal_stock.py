"""
Decimal quantities in the stock boxes: Stock tab, variant group rows, product window.

Run from the project folder:   python -m unittest tests.test_decimal_stock -v
"""
import os
import sys
import tempfile
import unittest

_TMP = tempfile.mkdtemp(prefix="pos_dstock_")
os.environ["MERCHANTPOS_HOME"] = _TMP
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.makedirs(os.path.join(_TMP, "data"), exist_ok=True)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PyQt6.QtWidgets import QApplication, QMessageBox                    # noqa: E402
_app = QApplication.instance() or QApplication([])

from core import init_all_databases                                      # noqa: E402
init_all_databases()
from core import db_products as P, db_users as U                         # noqa: E402
from ui.shared.qty_spinbox import QtySpinBox                             # noqa: E402
from ui.supervisor.product_dialog import ProductDialog                   # noqa: E402
from ui.supervisor.stock_tab import StockAdjustDialog, StockTab          # noqa: E402

_n = [0]
_sup = U.get_user_by_id(U.add_user("Dec Sup", "decsup", "pass1234", "supervisor"))


def _product():
    _n[0] += 1
    return P.add_product(f"77{_n[0]:06d}", f"RICE {_n[0]}", 4.00, 10.00)


def _stock(pid):
    return P.get_product_by_id(pid)["stock"]


class StockBoxes(unittest.TestCase):
    def setUp(self):
        self._ask = QMessageBox.question
        QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes)

    def tearDown(self):
        QMessageBox.question = self._ask

    def test_stock_tab_adjust_window(self):
        pid = _product()
        d = StockAdjustDialog(_sup, pid, "RICE", 5)
        d.qty.setValue(2.5); d._do_add()
        d.qty.setValue(0.125); d._do_remove()
        self.assertEqual(_stock(pid), 2.375)
        self.assertEqual(d.stock_value_lbl.text(), "2.375 units")
        self.assertEqual(d.feedback.text(), "✓  Removed 0.125 units")

    def test_product_window(self):
        pid = _product()
        d = ProductDialog(_sup, editing_id=pid)
        d.stock_qty.setValue(3.5); d._stock_add()
        d.stock_qty.setValue(1.25); d._stock_remove()
        self.assertEqual(_stock(pid), 2.25)
        self.assertIn("2.25 units", d.stock_current_lbl.text())

    def test_variant_group_rows(self):
        gid = P.add_variant_group("DEC GROUP", cost=1, selling_price=2, stock=1.5)
        tab = StockTab(_sup)
        tab._load_pool_table()
        row = next(r for r in range(tab.pool_table.rowCount())
                   if "DEC GROUP" in tab.pool_table.item(r, 0).text())
        for col in (2, 3):
            self.assertIsInstance(tab.pool_table.cellWidget(row, col).findChild(QtySpinBox), QtySpinBox)
        spin = tab.pool_table.cellWidget(row, 2).findChild(QtySpinBox)
        spin.setValue(0.5)
        tab._pool_adjust(gid, spin.value(), _sup["id"])
        self.assertEqual(next(g for g in P.get_variant_groups() if g["id"] == gid)["stock"], 2)


if __name__ == "__main__":
    unittest.main()
