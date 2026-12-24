"""
Stock by case in the Stock tab: add or remove by units or cases, for singles, variant groups and
weighed goods.

Run from the project folder:   python -m unittest tests.test_stock_by_case -v
"""
import os
import sys
import tempfile
import unittest

_TMP = tempfile.mkdtemp(prefix="pos_cstock_")
os.environ["MERCHANTPOS_HOME"] = _TMP
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.makedirs(os.path.join(_TMP, "data"), exist_ok=True)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PyQt6.QtWidgets import QApplication, QMessageBox                    # noqa: E402
_app = QApplication.instance() or QApplication([])

from core import init_all_databases                                      # noqa: E402
init_all_databases()
from core import db_products as P, db_users as U                         # noqa: E402
from ui.supervisor import stock_tab as S                                 # noqa: E402

_n = [0]
_sup = U.get_user_by_id(U.add_user("Case Sup", "casesup", "pass1234", "supervisor"))


def _code():
    _n[0] += 1
    return f"88{_n[0]:06d}"


def _single(stock=0, **kw):
    pid = P.add_product(_code(), f"ITEM {_n[0]}", 4, 10, **kw)
    if stock:
        P.adjust_stock(pid, stock)
    return pid


def _case(units, of=None, group=None, **kw):
    code = _code()
    pid = P.add_product(code, f"ITEM CASE {_n[0]}", 40, 90, is_case=True, case_qty=units,
                        case_product_id=of, case_variant_group_id=group, **kw)
    return pid, code


def _stock(pid):
    return P.get_product_by_id(pid)["effective_stock"]


def _sizes(dlg):
    return [dlg.add_by.itemText(i) for i in range(dlg.add_by.count())]


def _pick(dlg, label):
    dlg.add_by.setCurrentIndex(_sizes(dlg).index(label))


class StockByCase(unittest.TestCase):
    def setUp(self):
        self._ask = QMessageBox.question
        self.asked = []
        QMessageBox.question = staticmethod(
            lambda _p, _t, text, *a, **k: self.asked.append(text) or QMessageBox.StandardButton.Yes)

    def tearDown(self):
        QMessageBox.question = self._ask

    def test_add_and_remove_cases_of_a_single(self):
        pid = _single(stock=10)
        _case(24, of=pid); _case(48, of=pid)
        d = S.StockAdjustDialog(_sup, pid, "ITEM", 5)
        self.assertEqual(_sizes(d), ["Units", "Case of 24", "Case of 48"])
        _pick(d, "Case of 24")
        d.qty.setValue(3)
        self.assertEqual(d.preview_lbl.text(), "3 cases × 24 = 72 units.  Stock 10 → 82")
        d._do_add()
        self.assertEqual(_stock(pid), 82)
        self.assertIn("Stock 10 → 82", self.asked[-1])
        d.qty.setValue(1); d._do_remove()
        self.assertEqual(_stock(pid), 58)
        reasons = [a["reason"] for a in P.get_stock_adjustments(pid)]
        self.assertIn("Restock: 3 cases × 24", reasons)
        self.assertIn("Restock: 1 case × 24", reasons)
        self.assertIn("2 cases of 24 + 10", d.stock_note_lbl.text())
        self.assertIn("1 case of 48 + 10", d.stock_note_lbl.text())

    def test_product_without_a_case_only_offers_units(self):
        pid = _single(stock=2)
        d = S.StockAdjustDialog(_sup, pid, "ITEM", 5)
        self.assertEqual(_sizes(d), ["Units"])
        d.qty.setValue(2.5); d._do_add()
        self.assertEqual(_stock(pid), 4.5)
        self.assertEqual(P.get_stock_adjustments(pid)[0]["reason"], "Restock")

    def test_case_count_is_whole(self):
        pid = _single()
        _case(12, of=pid)
        d = S.StockAdjustDialog(_sup, pid, "ITEM", 5)
        d.qty.setValue(2.5)
        _pick(d, "Case of 12")
        self.assertEqual(d.qty.value(), 2)
        self.assertEqual(d.qty.decimals(), 0)
        _pick(d, "Units")
        self.assertEqual(d.qty.decimals(), 3)

    def test_weighed_case(self):
        pid = _single(sold_by="lb")
        _case(18.5, of=pid)
        d = S.StockAdjustDialog(_sup, pid, "CHICKEN", 5)
        self.assertEqual(_sizes(d), ["lb", "Case of 18.5 lb"])
        _pick(d, "Case of 18.5 lb"); d.qty.setValue(2)
        self.assertEqual(d.preview_lbl.text(), "2 cases × 18.5 lb = 37 lb.  Stock 0 → 37")
        d._do_add()
        self.assertEqual(_stock(pid), 37)
        self.assertEqual(d.stock_value_lbl.text(), "37 lb")

    def test_variant_group_and_its_history(self):
        gid = P.add_variant_group("SODA MIX", cost=1, selling_price=2, stock=4)
        a = P.add_product(_code(), "SODA RED", 1, 2, variant_group_id=gid)
        _case(24, group=gid)
        d = S.StockAdjustDialog(_sup, None, "SODA MIX", 5, group_id=gid)
        _pick(d, "Case of 24"); d.qty.setValue(2); d._do_add()
        self.assertEqual(P.get_variant_group_by_id(gid)["stock"], 52)
        # a member's history is the group's history
        member = S.HistoryDialog(a, "SODA RED")
        self.assertEqual(member.table.item(0, 1).text(), "Restock: 2 cases × 24")
        group = S.HistoryDialog(None, "SODA MIX", group_id=gid)
        self.assertEqual(group.table.item(0, 0).text(), "＋48")

    def test_scanning_a_case_opens_its_contents(self):
        pid = _single()
        _, code = _case(24, of=pid)
        tab = S.StockTab(_sup)
        opened = []
        tab._open_adjust_dialog = lambda *a, **k: opened.append((a, k))
        tab.search_inp.setText(code); tab._on_search_enter()
        self.assertEqual(opened[0][0][0], pid)
        self.assertEqual(opened[0][1]["case_size"], 24)

    def test_group_is_opened_from_its_row(self):
        P.add_variant_group("ROW GROUP", cost=1, selling_price=2)
        tab = S.StockTab(_sup)
        opened = []
        tab._open_adjust_dialog = lambda *a, **k: opened.append((a, k))
        self.assertFalse(tab.pool_open_btn.isEnabled())
        row = next(r for r in range(tab.pool_table.rowCount())
                   if tab.pool_table.item(r, 0).text() == "ROW GROUP")
        tab.pool_table.selectRow(row)
        tab.pool_open_btn.click()
        self.assertEqual(opened[0][0][1], "ROW GROUP")
        self.assertIsNotNone(opened[0][1]["group_id"])

    def test_searching_lists_cases_and_shows_stock_both_ways(self):
        pid = _single(stock=82)
        cid, _ = _case(24, of=pid)
        tab = S.StockTab(_sup)

        def rows():
            t = tab.stock_table
            return {t.item(r, 0).text(): t.item(r, 2).text() for r in range(t.rowCount())}

        single = P.get_product_by_id(pid)["name"]
        case = P.get_product_by_id(cid)["name"] + " [CASE x24]"
        self.assertEqual(rows()[single], "82\n3 cases + 10")
        self.assertNotIn(case, rows())                       # the plain list stays as it was
        tab.search_inp.setText("ITEM"); tab._search()
        self.assertEqual(rows()[case], "3 cases")


if __name__ == "__main__":
    unittest.main()
