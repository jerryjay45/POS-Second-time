"""
Shift reports: payments, drawer, counts, then a SALES block that adds down to the total.

Run from the project folder:   python -m unittest tests.test_report_layout -v
"""
import os
import re
import sys
import tempfile
import unittest

_TMP = tempfile.mkdtemp(prefix="pos_rlay_")
os.environ["MERCHANTPOS_HOME"] = _TMP
os.makedirs(os.path.join(_TMP, "data"), exist_ok=True)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import init_all_databases                                      # noqa: E402
init_all_databases()
from utils import receipt_formatter as F                                # noqa: E402

SESSION = {"id": 9, "user_id": 1, "cashier_seq": 9, "status": "closed",
           "opened_at": "2026-12-25 08:00:00", "closed_at": "2026-12-25 18:15:00"}
TOTALS = {"transaction_count": 164, "voided_count": 3, "refunded_count": 1,
          "total_sales": 9739.40, "total_gct": 1379.40, "total_discount": 65.0}
MONEY = {"gross": 9739.40, "refunds": 139.80, "net": 9599.60, "gct_net": 1359.60, "discounts": 65.0,
         "cash": 3949.80, "card": 5789.60, "exchanges": 0, "gct_rate": 0.165,
         "no_sale_opens": 3, "first_receipt": "01-0001", "last_receipt": "01-0164"}
CASH = {"float": 200.0, "cash_sales": 3949.80, "cash_refunds": 139.80, "paid_outs": 0.0,
        "safe_drops": 800.0, "no_sale_opens": 3, "expected": 3210.0, "counted": 3205.0,
        "variance": -5.0, "counted_by": "", "cashier_count": None, "blind": False,
        "is_open": False, "pending": False, "count_on": True}
RECEIPTS = [{"receipt_number": "01-0001", "created_at": "2026-12-25 09:00:00", "status": "completed",
             "total": 100.0, "items": [{"product_name": "BREAD", "quantity": 1, "line_total": 100.0}]}]
REFUNDS = [{"receipt_number": "01-0119", "amount": 139.80, "reason": "Damaged", "by_name": "M"}]
DROPS = [{"kind": "safe_drop", "amount": 800.0, "reason": "Safe drop", "recorded_by_name": "M"}]


def _report(kind, width=40, **kw):
    args = dict(report_type=kind, width=width, money=MONEY, cash=CASH, refunds=REFUNDS,
                paid_outs=DROPS, all_receipts=RECEIPTS,
                group_totals=[{"group_name": "BAKERY", "item_count": 1, "total_sales": 100.0}],
                voided_receipts=[{"receipt_number": "01-0042", "created_at": "2026-12-25 10:00:00",
                                  "total": 95.0, "reason": "Changed mind"}])
    args.update(kw)
    return [t for t, _ in F.format_session_lines(SESSION, TOTALS, "J.MERCHANT", {}, **args)]


def _amount(rows, label, after=None):
    start = rows.index(after) if after else 0
    row = next(r for r in rows[start:] if r.startswith(label))
    return float(re.sub(r"[$,]", "", row.split()[-1]))


def _order(rows, *heads):
    return [rows.index(h) for h in heads]


class Summary(unittest.TestCase):
    def test_order_ends_with_sales_then_signatures(self):
        rows = _report("summary")
        at = _order(rows, "PAYMENTS", "CASH DRAWER", "SALES")
        self.assertEqual(at, sorted(at))
        total = max(i for i, r in enumerate(rows) if r.startswith("TOTAL:"))
        counts = next(i for i, r in enumerate(rows) if r.startswith("Transactions:"))
        sign = next(i for i, r in enumerate(rows) if r.startswith("Cashier: __"))
        self.assertTrue(rows.index("CASH DRAWER") < counts < rows.index("SALES") < total < sign)
        self.assertNotIn("REFUNDS PAID", " ".join(rows))        # detail belongs to the full report

    def test_each_block_adds_up(self):
        rows = _report("summary")
        gross = _amount(rows, "Gross sales", "SALES")
        net = _amount(rows, "Net sales:", "SALES")
        self.assertAlmostEqual(gross + _amount(rows, "Discounts:", "SALES")
                               + _amount(rows, "Returns", "SALES"), net, 2)
        self.assertAlmostEqual(net + _amount(rows, "GCT (16.5%):", "SALES"),
                               _amount(rows, "TOTAL:", "SALES"), 2)
        self.assertAlmostEqual(sum(_amount(rows, x, "PAYMENTS") for x in ("Cash:", "Card:", "Refunds paid:")),
                               _amount(rows, "Total:", "PAYMENTS"), 2)
        self.assertEqual(_amount(rows, "Total:", "PAYMENTS"), _amount(rows, "TOTAL:", "SALES"))
        self.assertEqual(_amount(rows, "SHORT:", "CASH DRAWER"), -5)

    def test_header_and_counts(self):
        text = "\n".join(_report("summary"))
        for bit in ("SHIFT SUMMARY", "C01-0009", "01-0001 to 01-0164", "08:00 AM-06:15 PM",
                    "No-sale opens:", "Voids:"):
            self.assertIn(bit, text)

    def test_fits_narrow_paper(self):
        for width in (32, 38, 40, 48):
            for kind in ("summary", "full", "products", "x"):
                long = [r for r in _report(kind, width) if len(r) > width]
                self.assertEqual(long, [], (kind, width))

    def test_without_a_float_safe_drops_are_still_listed(self):
        self.assertIn("CASH REMOVED", _report("summary", cash=None))


class FullAndProducts(unittest.TestCase):
    def test_full_order(self):
        rows = _report("full")
        at = _order(rows, "PAYMENTS", "CASH DRAWER", "REFUNDS PAID", "CASH REMOVED",
                    "VOIDED TRANSACTIONS", "LINE ITEMS", "SALES BY GROUP", "PRODUCT SUMMARY", "SALES")
        self.assertEqual(at, sorted(at))

    def test_products_report_is_products_then_sales(self):
        rows = _report("products")
        self.assertLess(rows.index("PRODUCT SUMMARY"), rows.index("SALES"))
        for gone in ("PAYMENTS", "CASH DRAWER", "VOIDED TRANSACTIONS"):
            self.assertNotIn(gone, rows)


class Figures(unittest.TestCase):
    def test_session_money_has_receipt_range_rate_and_drawer_opens(self):
        from core import db_checkout as K, db_users as U
        uid = U.add_user("R C", "rcash", "pass1234", "cashier")
        sid = U.open_session(uid)
        item = {"product_id": 1, "product_name": "X", "quantity": 1, "unit_price": 10,
                "line_total": 11.65, "discount_amount": 0, "gct_amount": 1.65}
        for _ in range(2):
            K.save_receipt(uid, sid, [dict(item, barcode="1")], 10, 1.65, 0, 11.65, "cash", 20, None, 8.35, gct_rate=0.165)
        m = K.session_money(sid)
        self.assertEqual((m["gct_rate"], m["no_sale_opens"]), (0.165, 0))
        self.assertTrue(m["first_receipt"].endswith("0001"))
        self.assertTrue(m["last_receipt"].endswith("0002"))


if __name__ == "__main__":
    unittest.main()
