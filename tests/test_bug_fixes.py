"""
Bug-log fixes: Enter in the product dialog, a new variant/alias group taking its first member's cost,
deleting groups, and the cashier's name on printed receipts. Needs PyQt6; runs without a screen.

Run from the project folder:   python -m unittest tests.test_bug_fixes -v
"""
import os
import sys
import tempfile
import unittest

_TMP = tempfile.mkdtemp(prefix="pos_bugs_")
os.environ["MERCHANTPOS_HOME"] = _TMP
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.makedirs(os.path.join(_TMP, "data"), exist_ok=True)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PyQt6.QtWidgets import QApplication, QMessageBox, QPushButton      # noqa: E402
from PyQt6.QtTest import QTest                                           # noqa: E402
from PyQt6.QtCore import Qt                                              # noqa: E402
_app = QApplication.instance() or QApplication([])

from core import init_all_databases                                      # noqa: E402
init_all_databases()
from core import db_products as P, db_checkout as K, db_users as U       # noqa: E402
from ui.supervisor.product_dialog import ProductDialog                   # noqa: E402
from ui.shared.searchable_group_combo import SearchableGroupCombo        # noqa: E402

USER = {"id": 1, "role": "supervisor", "full_name": "T"}
_n = [0]


def _bc():
    _n[0] += 1
    return f"B{_n[0]:05d}"


def _focus_hint(d):
    w = _app.focusWidget()
    return w.placeholderText() if hasattr(w, "placeholderText") else type(w).__name__


class EnterMovesToTheNextField(unittest.TestCase):
    def _dialog(self):
        d = ProductDialog(USER)
        d.resize(960, 720); d.show(); _app.processEvents()
        return d

    def test_no_button_is_the_default_so_enter_cannot_press_one(self):
        d = self._dialog()
        self.assertEqual([b.text() for b in d.findChildren(QPushButton) if b.isDefault() or b.autoDefault()], [])

    def test_enter_in_barcode_goes_to_name_then_cost_not_to_the_group_picker(self):
        d = self._dialog()
        d.f_barcode[1].setFocus(); d.f_barcode[1].setText("12345")
        QTest.keyClick(d.f_barcode[1], Qt.Key.Key_Return)
        self.assertIs(_app.focusWidget(), d.f_name[1])
        d.f_name[1].setText("COLA")
        QTest.keyClick(d.f_name[1], Qt.Key.Key_Return)
        self.assertIs(_app.focusWidget(), d.f_cost[1])
        self.assertTrue(d.isVisible(), "Enter must not close or save the dialog")

    def test_the_numeric_keypad_enter_does_the_same(self):
        d = self._dialog()
        d.f_barcode[1].setFocus()
        QTest.keyClick(d.f_barcode[1], Qt.Key.Key_Enter)
        self.assertIs(_app.focusWidget(), d.f_name[1])

    def test_enter_in_the_case_panels_barcode_moves_on_too(self):
        d = self._dialog()
        d.t_add_case.setChecked(True); _app.processEvents()
        bar = d.addcase_panel.barcode
        bar.setFocus(); bar.setText("C1")
        QTest.keyClick(bar, Qt.Key.Key_Return)
        self.assertIsNot(_app.focusWidget(), d.f_alias_group._trigger)
        self.assertNotEqual(_app.focusWidget(), bar)

    def test_the_group_picker_never_takes_the_default(self):
        self.assertFalse(SearchableGroupCombo("alias")._trigger.autoDefault())


class AnEmptyGroupTakesItsFirstMembersCost(unittest.TestCase):
    def test_variant_group_with_no_members_gets_the_first_products_cost_and_price(self):
        vg = P.add_variant_group(f"NEW VG {_bc()}", 0.0, 0.0, 0)
        pid = P.save_product(None, dict(barcode=_bc(), name="ORANGE", cost=1.25, selling_price=2.00,
                                        gct_applicable=1, variant_group_id=vg))["id"]
        g = P.get_variant_group_by_id(vg)
        self.assertEqual((g["cost"], g["selling_price"]), (1.25, 2.00))
        p = P.get_product_by_id(pid)
        self.assertEqual((p["effective_cost"], p["effective_selling_price"]), (1.25, 2.00))

    def test_alias_group_too(self):
        ag = P.add_alias_group(f"NEW AG {_bc()}")
        pid = P.save_product(None, dict(barcode=_bc(), name="GRAPE", cost=0.80, selling_price=1.50,
                                        gct_applicable=1, alias_group_id=ag))["id"]
        self.assertEqual(P.get_alias_group_by_id(ag)["cost"], 0.80)
        self.assertEqual(P.get_product_by_id(pid)["effective_selling_price"], 1.50)

    def test_a_group_that_already_has_a_cost_is_not_overwritten(self):
        vg = P.add_variant_group(f"SET VG {_bc()}", 1.00, 1.80, 0)
        P.save_product(None, dict(barcode=_bc(), name="LIME", cost=9.99, selling_price=19.99,
                                  gct_applicable=1, variant_group_id=vg))
        g = P.get_variant_group_by_id(vg)
        self.assertEqual((g["cost"], g["selling_price"]), (1.00, 1.80))

    def test_a_product_with_no_cost_leaves_the_group_alone(self):
        vg = P.add_variant_group(f"ZERO VG {_bc()}", 0.0, 0.0, 0)
        P.save_product(None, dict(barcode=_bc(), name="PLAIN", cost=0.0, selling_price=0.0,
                                  gct_applicable=1, variant_group_id=vg))
        self.assertEqual(P.get_variant_group_by_id(vg)["cost"], 0.0)

    def test_a_case_of_a_new_group_member_is_priced_once_the_group_has_a_cost(self):
        vg = P.add_variant_group(f"CASE VG {_bc()}", 0.0, 0.0, 0)
        m = P.save_product(None, dict(barcode=_bc(), name="PEACH", cost=1.00, selling_price=1.80,
                                      gct_applicable=1, variant_group_id=vg))["id"]
        case = P.save_product(m, {}, {"kind": "add_case", "units": 24, "case_barcode": _bc(),
                                      "case_name": "PEACH 24", "case_price_mode": "markup"})["created_id"]
        self.assertEqual(P.get_product_by_id(case)["cost"], 24.00)


class DeletingGroups(unittest.TestCase):
    def test_deleting_a_variant_group_frees_its_members_at_the_price_they_had(self):
        vg = P.add_variant_group(f"DEL VG {_bc()}", 1.25, 2.00, 30)
        a = P.save_product(None, dict(barcode=_bc(), name="A", cost=0.0, selling_price=0.0,
                                      gct_applicable=1, variant_group_id=vg))["id"]
        self.assertEqual(P.group_usage("variant", vg), {"members": 1, "stock": 30, "cases": 0})
        P.delete_variant_group(vg)
        p = P.get_product_by_id(a)
        self.assertIsNone(p["variant_group_id"])
        self.assertEqual((p["effective_cost"], p["effective_selling_price"]), (1.25, 2.00))
        self.assertIsNone(P.get_variant_group_by_id(vg))

    def test_deleting_an_alias_group_keeps_each_members_price(self):
        ag = P.add_alias_group(f"DEL AG {_bc()}", 0.50, 1.00)
        a = P.save_product(None, dict(barcode=_bc(), name="B", cost=0.0, selling_price=0.0,
                                      gct_applicable=1, alias_group_id=ag))["id"]
        P.delete_alias_group(ag)
        p = P.get_product_by_id(a)
        self.assertIsNone(p["alias_group_id"])
        self.assertEqual((p["effective_cost"], p["effective_selling_price"]), (0.50, 1.00))

    def test_cases_made_of_the_whole_group_stay_as_cases(self):
        vg = P.add_variant_group(f"DEL CASE {_bc()}", 1.00, 1.80, 10)
        P.save_product(None, dict(barcode=_bc(), name="M", cost=0.0, selling_price=0.0,
                                  gct_applicable=1, variant_group_id=vg))
        m = P.get_variant_group_by_id(vg)
        case = P.save_product(None, dict(barcode=_bc(), name="MIX", cost=0.0, selling_price=0.0, gct_applicable=1),
                              {"kind": "add_group_case", "variant_group_id": vg, "units": 6,
                               "case_barcode": _bc(), "case_name": "MIX 6", "case_price_mode": "markup"}
                              )["created_id"]
        self.assertEqual(P.group_usage("variant", vg)["cases"], 1)
        P.delete_variant_group(vg)
        c = P.get_product_by_id(case)
        self.assertEqual((c["is_case"], c["case_variant_group_id"]), (1, None))
        self.assertEqual(c["cost"], 6.00)

    def test_the_picker_deletes_the_highlighted_group_after_asking(self):
        vg = P.add_variant_group(f"PICK {_bc()}", 1.0, 1.8, 0)
        combo = SearchableGroupCombo("variant")
        combo.set_value(vg)
        combo._show_popup()
        for i in range(combo._list.count()):
            if combo._list.item(i).data(Qt.ItemDataRole.UserRole) == vg:
                combo._list.setCurrentRow(i)
        self.assertTrue(combo._del_btn.isEnabled())
        seen = []
        orig = QMessageBox.exec
        QMessageBox.exec = lambda box: (seen.append(box.text()),
                                        QMessageBox.StandardButton.Yes)[1]
        got = []
        combo.selectionChanged.connect(lambda gid, nm: got.append(gid))
        try:
            combo._delete_highlighted()
        finally:
            QMessageBox.exec = orig
        self.assertIn("No products are in it", seen[0])
        self.assertIsNone(P.get_variant_group_by_id(vg))
        self.assertEqual((combo.selected_id(), got), (None, [None]))

    def test_saying_no_deletes_nothing(self):
        vg = P.add_variant_group(f"KEEP {_bc()}", 1.0, 1.8, 0)
        combo = SearchableGroupCombo("variant"); combo._show_popup()
        for i in range(combo._list.count()):
            if combo._list.item(i).data(Qt.ItemDataRole.UserRole) == vg:
                combo._list.setCurrentRow(i)
        orig = QMessageBox.exec
        QMessageBox.exec = lambda box: QMessageBox.StandardButton.No
        try:
            combo._delete_highlighted()
        finally:
            QMessageBox.exec = orig
        self.assertIsNotNone(P.get_variant_group_by_id(vg))

    def test_none_cannot_be_deleted(self):
        combo = SearchableGroupCombo("alias"); combo._show_popup()
        combo._list.setCurrentRow(0)
        self.assertFalse(combo._del_btn.isEnabled())


class CashierNameOnReceipts(unittest.TestCase):
    def _receipt(self):
        uid = U.add_user("Jane Cashier", f"jane{_bc()}", "pass1234", "cashier")
        sid = U.open_session(uid)
        item = {"product_id": None, "barcode": "1", "product_name": "Thing", "quantity": 1,
                "unit_price": 5.0, "gct_amount": 0, "line_total": 5.0, "discount_amount": 0}
        return uid, K.save_receipt(uid, sid, [item], 5.0, 0, 0, 5.0, "cash", 5.0, None, 0)

    def test_a_saved_receipt_carries_the_cashiers_name(self):
        _uid, r = self._receipt()
        self.assertEqual(r["cashier_name"], "JANE CASHIER")
        self.assertEqual(K.get_receipt_by_number(r["receipt_number"])["cashier_name"], "JANE CASHIER")

    def test_the_printed_sale_has_a_cashier_line(self):
        from utils.receipt_formatter import format_sale_lines
        _uid, r = self._receipt()
        text = "\n".join(t for t, _k in format_sale_lines(r, {"business_name": "Shop"}, "$"))
        self.assertIn("Cashier:", text)
        self.assertIn("JANE CASHIER", text)

    def test_a_receipt_without_the_name_gets_it_before_printing(self):
        from utils.print_manager import _with_cashier_name
        uid, r = self._receipt()
        bare = {k: v for k, v in r.items() if k != "cashier_name"}
        self.assertEqual(_with_cashier_name(bare)["cashier_name"], "JANE CASHIER")
        self.assertNotIn("cashier_name", bare, "the caller's dict is left alone")
        self.assertEqual(_with_cashier_name({"user_id": None}), {"user_id": None})

    def test_the_pickup_ticket_shows_the_cashier_too(self):
        from utils import pickup_ticket as T
        _uid, r = self._receipt()
        lines = T.format_pickup_lines(r, {**T.load_settings(), "pickup_show_cashier": "1"}, 32)
        self.assertTrue(any("JANE CASHIER" in t for t, _k in lines))


if __name__ == "__main__":
    unittest.main()
