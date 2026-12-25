"""
Cash drawer timing: the drawer opens BEFORE the receipt prints by default (so the cashier can take the
money out while it prints), or after, as set in the printer settings. A failed kick never stops the receipt.

Run from the project folder:   python -m unittest tests.test_drawer_timing -v
"""
import os
import sys
import tempfile
import unittest

_TMP = tempfile.mkdtemp(prefix="pos_drawer_")
os.environ["MERCHANTPOS_HOME"] = _TMP
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.makedirs(os.path.join(_TMP, "data"), exist_ok=True)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PyQt6.QtWidgets import QApplication                                  # noqa: E402
_app = QApplication.instance() or QApplication([])
from core import init_all_databases                                       # noqa: E402
init_all_databases()
from core.db_config import get as cfg_get, set_many                       # noqa: E402
from utils import print_manager as PM                                     # noqa: E402
from utils import receipt_layout as RL                                    # noqa: E402


class FakePrinter:
    def __init__(self, fail_kick=False):
        self.log, self.fail_kick = [], fail_kick

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass

    def print_bytes(self, data):
        self.log.append("print")

    def print_text(self, text):
        self.log.append("print")

    def kick_drawer(self):
        if self.fail_kick:
            raise RuntimeError("no drawer")
        self.log.append("kick")


def _run(cash_drawer, **kw):
    p = FakePrinter(**kw)
    PM._send_to_printer(p, "text", lambda: b"bytes", cash_drawer)
    return p.log


class OrderOfKickAndReceipt(unittest.TestCase):
    def test_before_kicks_first_then_prints(self):
        self.assertEqual(_run("before"), ["kick", "print"])

    def test_after_prints_first_then_kicks(self):
        self.assertEqual(_run("after"), ["print", "kick"])

    def test_true_still_means_after_for_older_callers(self):
        self.assertEqual(_run(True), ["print", "kick"])

    def test_no_drawer_just_prints(self):
        self.assertEqual(_run(False), ["print"])

    def test_a_failed_kick_never_stops_the_receipt(self):
        self.assertEqual(_run("before", fail_kick=True), ["print"])
        self.assertEqual(_run("after", fail_kick=True), ["print"])

    def test_plain_text_path_follows_the_same_order(self):
        p = FakePrinter()
        PM._send_to_printer(p, "text", None, "before")
        self.assertEqual(p.log, ["kick", "print"])


class TheSetting(unittest.TestCase):
    def tearDown(self):
        set_many({"cash_drawer_kick_when": "before"})

    def test_the_default_is_before(self):
        self.assertEqual(cfg_get("cash_drawer_kick_when", "x"), "before")
        self.assertEqual(PM._drawer_when(True), "before")

    def test_after_is_read_from_the_settings(self):
        set_many({"cash_drawer_kick_when": "after"})
        self.assertEqual(PM._drawer_when(True), "after")

    def test_drawer_off_means_no_kick_whatever_the_timing(self):
        set_many({"cash_drawer_kick_when": "after"})
        self.assertIs(PM._drawer_when(False), False)

    def test_an_unknown_value_falls_back_to_before(self):
        set_many({"cash_drawer_kick_when": "sideways"})
        self.assertEqual(PM._drawer_when(True), "before")

    def test_it_is_part_of_the_receipt_setup_and_only_accepts_before_or_after(self):
        self.assertTrue(RL.validate_value("cash_drawer_kick_when", "after")[0])
        self.assertFalse(RL.validate_value("cash_drawer_kick_when", "never")[0])

    def test_a_sale_hands_the_job_the_chosen_timing(self):
        """print_receipt -> the queued/auto job carries 'before' or 'after'."""
        seen = []
        orig = PM._auto_print_background
        PM._auto_print_background = lambda text, lines=None, cash_drawer=False, **kw: (seen.append(cash_drawer), True)[1]
        orig_pick = PM.print_pickup
        PM.print_pickup = lambda receipt, test=False: False
        import utils.receipt_formatter as RF
        orig_fmt = RF.format_sale_lines
        RF.format_sale_lines = lambda receipt, biz, currency: [("A SALE", "normal")]   # the layout is not under test
        set_many({"cash_drawer_kick_on_cash_sale": "1", "receipt_printer_mode": "raw"})
        receipt = {"receipt_number": "#GD1", "payment_method": "cash", "user_id": None, "items": [],
                   "subtotal": 1.0, "total": 1.0, "tax": 0.0, "amount_tendered": 1.0, "change": 0.0}
        try:
            PM.print_receipt(receipt)
            set_many({"cash_drawer_kick_when": "after"})
            PM.print_receipt(receipt)
            receipt["payment_method"] = "card"
            PM.print_receipt(receipt)
        finally:
            PM._auto_print_background, PM.print_pickup, RF.format_sale_lines = orig, orig_pick, orig_fmt
            set_many({"cash_drawer_kick_on_cash_sale": "0"})
        self.assertEqual(seen, ["before", "after", False])


class SettingsScreens(unittest.TestCase):
    def tearDown(self):
        set_many({"cash_drawer_kick_when": "before"})

    def test_the_printer_setup_screen_shows_and_saves_the_timing(self):
        from ui.shared.printer_setup_tab import PrinterSetupTab
        set_many({"cash_drawer_kick_when": "after"})
        tab = PrinterSetupTab()
        self.assertEqual(tab.r_drawer_when.currentData(), "after")
        tab.r_drawer_when.setCurrentIndex(0)
        self.assertEqual(tab._receipt_values()["cash_drawer_kick_when"], "before")


if __name__ == "__main__":
    unittest.main()
