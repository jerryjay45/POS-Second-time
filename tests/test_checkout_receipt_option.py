"""
Print receipt at checkout: a tick box that starts at a default, can be locked for cashiers, and when
unticked still opens the drawer on a cash sale, saves the text copy and prints the pickup ticket.

Run from the project folder:   python -m unittest tests.test_checkout_receipt_option -v
"""
import os
import sys
import tempfile
import unittest

_TMP = tempfile.mkdtemp(prefix="pos_rcptopt_")
os.environ["MERCHANTPOS_HOME"] = _TMP
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.makedirs(os.path.join(_TMP, "data"), exist_ok=True)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PyQt6.QtWidgets import QApplication                                   # noqa: E402
_app = QApplication.instance() or QApplication([])
from core import init_all_databases                                        # noqa: E402
init_all_databases()
from core import cashier_prefs as CP                                       # noqa: E402
from core.db_config import set_many                                        # noqa: E402
from utils import print_manager as PM                                      # noqa: E402

CASHIER = {"id": 701, "role": "cashier", "full_name": "C"}
SUPER = {"id": 702, "role": "supervisor", "full_name": "S"}


def _reset():
    set_many({"checkout_print_receipt_default": "1", "cashier_can_skip_receipt": "1"})
    for u in (701, 702):
        CP.save(u, print_receipt="default")


class TheRules(unittest.TestCase):
    def setUp(self):
        _reset()

    def test_by_default_it_starts_ticked_and_cashiers_can_change_it(self):
        self.assertEqual(CP.checkout_receipt_state(CASHIER), (True, True))

    def test_the_shop_default_can_start_it_unticked(self):
        set_many({"checkout_print_receipt_default": "0"})
        self.assertEqual(CP.checkout_receipt_state(CASHIER), (False, True))

    def test_a_cashiers_own_choice_wins_over_the_shop_default(self):
        set_many({"checkout_print_receipt_default": "1"})
        CP.save(701, print_receipt="off")
        self.assertEqual(CP.checkout_receipt_state(CASHIER), (False, True))
        set_many({"checkout_print_receipt_default": "0"})
        CP.save(701, print_receipt="on")
        self.assertEqual(CP.checkout_receipt_state(CASHIER), (True, True))

    def test_shop_setting_choice_follows_later_changes_to_the_shop_default(self):
        CP.save(701, print_receipt="default")
        set_many({"checkout_print_receipt_default": "0"})
        self.assertEqual(CP.checkout_receipt_state(CASHIER)[0], False)

    def test_a_locked_cashier_always_gets_the_shop_default_whatever_they_chose(self):
        CP.save(701, print_receipt="off")
        set_many({"cashier_can_skip_receipt": "0", "checkout_print_receipt_default": "1"})
        self.assertEqual(CP.checkout_receipt_state(CASHIER), (True, False))

    def test_supervisors_and_managers_are_never_locked(self):
        set_many({"cashier_can_skip_receipt": "0"})
        self.assertEqual(CP.checkout_receipt_state(SUPER)[1], True)
        self.assertFalse(CP.receipt_lock({"id": 1, "role": "manager"}))
        self.assertTrue(CP.receipt_lock(CASHIER))

    def test_the_pref_only_accepts_default_on_off(self):
        with self.assertRaises(ValueError):
            CP.save(701, print_receipt="maybe")


class SendsOnlyWhatIsNeeded(unittest.TestCase):
    def setUp(self):
        self.jobs, self.pickups, self.saved = [], [], []
        self._o = (PM._queue_job, PM._auto_print_background, PM._auto_print, PM.print_pickup, PM._save_text)
        PM._queue_job = lambda printer, text, build, cash_drawer=False, label="": self.jobs.append(
            ("queue", text, build, cash_drawer))
        PM._auto_print_background = lambda text, lines=None, cash_drawer=False, **kw: (
            self.jobs.append(("print", text, None, cash_drawer)), True)[1]
        PM._auto_print = lambda text, parent=None, lines=None, cash_drawer=False, copies=None, **kw: (
            self.jobs.append(("print", text, None, cash_drawer)), True)[1]
        PM.print_pickup = lambda receipt, test=False: (self.pickups.append(receipt), False)[1]
        PM._save_text = lambda folders, name, text: self.saved.append(name)
        import utils.receipt_formatter as RF
        self._fmt = RF.format_sale_lines
        RF.format_sale_lines = lambda receipt, biz, currency: [("A SALE", "normal")]
        set_many({"cash_drawer_kick_on_cash_sale": "1", "cash_drawer_kick_when": "before",
                  "receipt_printer_mode": "raw"})
        self.receipt = {"receipt_number": "#R1", "payment_method": "cash", "user_id": None}

    def tearDown(self):
        import utils.receipt_formatter as RF
        (PM._queue_job, PM._auto_print_background, PM._auto_print, PM.print_pickup, PM._save_text) = self._o
        RF.format_sale_lines = self._fmt
        set_many({"cash_drawer_kick_on_cash_sale": "0"})

    def test_ticked_prints_the_receipt_as_before(self):
        PM.print_receipt(self.receipt)
        self.assertEqual([j[0] for j in self.jobs], ["print"])
        self.assertEqual(self.jobs[0][3], "before")

    def test_unticked_prints_no_receipt_but_still_opens_the_drawer_on_cash(self):
        PM.print_receipt(self.receipt, print_it=False)
        self.assertEqual(self.jobs, [("queue", None, None, "before")])

    def test_unticked_split_sale_also_opens_the_drawer(self):
        self.receipt["payment_method"] = "split"
        PM.print_receipt(self.receipt, print_it=False)
        self.assertEqual(len(self.jobs), 1)

    def test_unticked_card_sale_does_nothing_at_the_printer(self):
        self.receipt["payment_method"] = "card"
        PM.print_receipt(self.receipt, print_it=False)
        self.assertEqual(self.jobs, [])

    def test_unticked_with_the_drawer_option_off_does_nothing_at_the_printer(self):
        set_many({"cash_drawer_kick_on_cash_sale": "0"})
        PM.print_receipt(self.receipt, print_it=False)
        self.assertEqual(self.jobs, [])

    def test_unticked_still_saves_the_text_copy_and_asks_for_the_pickup_ticket(self):
        PM.print_receipt(self.receipt, print_it=False)
        self.assertEqual(len(self.saved), 1)
        self.assertEqual(len(self.pickups), 1)

    def test_the_drawer_only_job_sends_a_pulse_and_no_receipt(self):
        class P:
            log = []

            def __enter__(s): return s
            def __exit__(s, *a): pass
            def print_bytes(s, d): P.log.append("print")
            def print_text(s, t): P.log.append("print")
            def kick_drawer(s): P.log.append("kick")
        PM._send_to_printer(P(), None, None, "before")
        self.assertEqual(P.log, ["kick"])


from ui.cashier.checkout_dialog import CheckoutDialog                       # noqa: E402
from ui.cashier.search_settings_dialog import SearchSettingsDialog          # noqa: E402
from PyQt6.QtCore import Qt                                                 # noqa: E402
from PyQt6.QtGui import QKeySequence, QShortcut                             # noqa: E402

_CART = [{"id": 1, "price": 10.0, "qty": 1, "gct": 1.65, "name": "X"}]


class TheCheckoutBox(unittest.TestCase):
    def setUp(self):
        _reset()

    def test_it_starts_ticked_by_default_and_follows_the_shop_default(self):
        self.assertTrue(CheckoutDialog(_CART, CASHIER, 1).print_receipt_cb.isChecked())
        set_many({"checkout_print_receipt_default": "0"})
        self.assertFalse(CheckoutDialog(_CART, CASHIER, 1).print_receipt_cb.isChecked())

    def test_every_sale_starts_from_the_default_not_from_the_last_sale(self):
        d = CheckoutDialog(_CART, CASHIER, 1)
        d.print_receipt_cb.setChecked(False)
        self.assertTrue(CheckoutDialog(_CART, CASHIER, 1).print_receipt_cb.isChecked())

    def test_ctrl_p_toggles_it_and_it_never_takes_the_keyboard_focus(self):
        d = CheckoutDialog(_CART, CASHIER, 1)
        self.assertEqual(d.print_receipt_cb.focusPolicy(), Qt.FocusPolicy.NoFocus)
        sc = [s for s in d.findChildren(QShortcut) if s.key() == QKeySequence("Ctrl+P")]
        self.assertEqual(len(sc), 1)
        sc[0].activated.emit()
        self.assertFalse(d.print_receipt_cb.isChecked())
        sc[0].activated.emit()
        self.assertTrue(d.print_receipt_cb.isChecked())

    def test_a_locked_cashier_sees_it_greyed_out_with_no_shortcut(self):
        set_many({"cashier_can_skip_receipt": "0"})
        d = CheckoutDialog(_CART, CASHIER, 1)
        self.assertFalse(d.print_receipt_cb.isEnabled())
        self.assertEqual([s for s in d.findChildren(QShortcut) if s.key() == QKeySequence("Ctrl+P")], [])
        sup = CheckoutDialog(_CART, SUPER, 1)
        self.assertTrue(sup.print_receipt_cb.isEnabled())

    def test_the_boxs_state_is_what_is_passed_to_print_receipt(self):
        """The completed sale hands print_it to print_receipt."""
        import inspect
        src = inspect.getsource(CheckoutDialog)
        self.assertIn("print_it=self.print_receipt_cb.isChecked()", src)


class TheCashierSettingsDialog(unittest.TestCase):
    def setUp(self):
        _reset()

    def _dlg(self, **kw):
        return SearchSettingsDialog(CP.load(701), "C", **kw)

    def test_it_offers_the_three_choices_and_saves_the_pick(self):
        d = self._dlg()
        off = [b for b in d._receipt_btns if b.property("value") == "off"][0]
        off.click()
        self.assertEqual(d.values()["print_receipt"], "off")

    def test_it_opens_on_the_saved_choice(self):
        CP.save(701, print_receipt="on")
        d = self._dlg()
        self.assertEqual(d.receipt_group.checkedButton().property("value"), "on")

    def test_when_locked_it_is_disabled_and_not_saved(self):
        d = self._dlg(receipt_locked=True)
        self.assertTrue(all(not b.isEnabled() for b in d._receipt_btns))
        self.assertNotIn("print_receipt", d.values())


if __name__ == "__main__":
    unittest.main()
