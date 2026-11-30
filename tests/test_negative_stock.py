"""
Stock may go below zero (oversold), so sales, refunds and restocks always balance.

Run from the project folder:   python -m unittest tests.test_negative_stock -v
"""
import os
import sys
import tempfile
import unittest

_TMP = tempfile.mkdtemp(prefix="pos_neg_")
os.environ["MERCHANTPOS_HOME"] = _TMP
os.makedirs(os.path.join(_TMP, "data"), exist_ok=True)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import init_all_databases                            # noqa: E402
init_all_databases()
from core import db_products as P                              # noqa: E402

_n = [0]


def _make(**kw):
    _n[0] += 1
    return P.add_product(f"NEG{_n[0]}", f"NEG ITEM {_n[0]}", 1.0, 2.0, **kw)


def _stock(pid):
    return P.get_product_by_id(pid)["effective_stock"]


class NegativeStockTests(unittest.TestCase):

    def test_sell_refund_restock(self):
        pid = _make()
        P.decrement_stock_batch([(pid, 3)])
        self.assertEqual(_stock(pid), -3)
        P.increment_stock_batch([(pid, 3)])
        self.assertEqual(_stock(pid), 0)
        P.decrement_stock(pid, 1)
        P.adjust_stock(pid, 24, "Restock")
        self.assertEqual(_stock(pid), 23)

    def test_manual_removal_never_raises_stock(self):
        pid = _make()
        P.decrement_stock(pid, 3)
        P.adjust_stock(pid, -2, "Damaged")
        self.assertEqual(_stock(pid), -5)

    def test_group_stock(self):
        group = P.add_variant_group("NEG GROUP", 1.0, 2.0)
        member = _make(variant_group_id=group)
        P.decrement_stock(member, 2)
        P.adjust_variant_group_stock(group, -1)
        self.assertEqual(_stock(member), -3)
        P.increment_stock(member, 2)
        self.assertEqual(_stock(member), -1)

    def test_case_takes_shared_stock_below_zero(self):
        single = _make()
        case = _make(is_case=True, case_qty=24, case_product_id=single)
        P.decrement_stock(case, 1)
        self.assertEqual(_stock(single), -24)
        row = P.get_product_by_id(case)
        P.describe_packs([row])
        self.assertEqual(P.stock_words(row), "oversold")
        P.increment_stock(case, 1)
        self.assertEqual(_stock(single), 0)

    def test_oversold_counts_as_out(self):
        pid = _make()
        P.decrement_stock(pid, 1)
        name = P.get_product_by_id(pid)["name"]
        self.assertEqual(P.count_low_stock_products(0, name, out_only=True), 1)


if __name__ == "__main__":
    unittest.main()
