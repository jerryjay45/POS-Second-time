"""
The sale receipt keeps its Qty / Price / GCT / Total table when a weight or a large amount is on it.

Run from the project folder:   python -m unittest tests.test_receipt_columns -v
"""
import os
import sys
import tempfile
import unittest

_TMP = tempfile.mkdtemp(prefix="pos_rcols_")
os.environ["MERCHANTPOS_HOME"] = _TMP
os.makedirs(os.path.join(_TMP, "data"), exist_ok=True)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from utils import receipt_formatter as F                                # noqa: E402


def _item(qty, price, total, gct=0, unit=None, name="THING"):
    return {"product_name": name, "quantity": qty, "unit": unit, "unit_price": price,
            "gct_amount": gct, "line_total": total, "discount_amount": 0}


def _text(items, width):
    return [t for t, _ in F._items_section(items, "$", width)]


FLOUR = _item(42.531, 80, 3164.23, unit="lb", name="FLOUR POUND [SINGLE]")
CASE  = _item(3, 1050.62, 3671.91, gct=520.05, name="1 C/S COOL FRUIT 24X200ML [CASE x24]")


class ReceiptColumns(unittest.TestCase):
    def test_weight_and_case_stay_in_the_table(self):
        for width in (38, 40, 42, 48):
            rows = _text([FLOUR, CASE], width)
            self.assertEqual(rows[0].split(), ["Qty", "Price", "GCT", "Total"], width)
            values = [r for r in rows if "$" in r]
            self.assertEqual(values[0].split(), ["42.531lb", "$80.00", "$0.00", "$3,164.23"])
            self.assertEqual(values[1].split(), ["3", "$1,050.62", "$520.05", "$3,671.91"])
            for r in values + [rows[0]]:
                self.assertEqual(len(r), width, r)          # columns still end at the paper edge

    def test_receipts_that_already_fit_are_unchanged(self):
        rows = _text([_item(3, 100, 337.5, gct=49.5)], 40)
        self.assertEqual(rows[0], " Qty       Price         GCT       Total")
        self.assertEqual(rows[-1], "   3     $100.00      $49.50     $337.50")

    def test_amounts_too_wide_for_the_paper_still_stack(self):
        rows = _text([_item(1234.567, 123456.78, 9999999.99, gct=99999.99, unit="lb")], 32)
        self.assertIn("Qty x Price", rows[0])
        self.assertTrue(all(len(r) <= 32 for r in rows))


if __name__ == "__main__":
    unittest.main()
