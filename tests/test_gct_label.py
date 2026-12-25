"""
The receipt prints the GCT rate the sale was charged at.

Run from the project folder:   python -m unittest tests.test_gct_label -v
"""
import os
import sys
import tempfile
import unittest

_TMP = tempfile.mkdtemp(prefix="pos_gct_")
os.environ["MERCHANTPOS_HOME"] = _TMP
os.makedirs(os.path.join(_TMP, "data"), exist_ok=True)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import init_all_databases                                        # noqa: E402
init_all_databases()
from core import db_checkout as C, db_config as cfg                        # noqa: E402
from utils.receipt_formatter import format_sale_lines                      # noqa: E402


def _sale(**kw):
    item = {"product_id": 1, "barcode": "A", "product_name": "SOAP", "quantity": 1,
            "unit_price": 100.0, "discount_amount": 0.0, "gct_amount": 15.0, "line_total": 115.0}
    return C.save_receipt(1, 1, [item], 100.0, 15.0, 0.0, 115.0, cash_tendered=115.0, change_given=0.0, **kw)


def _text(receipt):
    return "\n".join(line[0] for line in format_sale_lines(receipt, {}, width=40))


class GctLabel(unittest.TestCase):
    def test_prints_the_rate_charged_even_after_it_changes(self):
        receipt = _sale(gct_rate=0.15)
        cfg.set_many({"gct_rate": "0.2"})
        text = _text(C.get_receipt_by_id(receipt["id"]))
        self.assertIn("GCT (15%):", text)
        self.assertNotIn("16.5", text)

    def test_older_sale_without_a_rate_has_no_percentage(self):
        self.assertIn("GCT:", _text(_sale()))
        self.assertNotIn("%", _text(_sale()))


if __name__ == "__main__":
    unittest.main()
