"""
Refunds charged to the shift that pays them, the slip's figures, void rules and the
cashier's blind count.

Run from the project folder:   python -m unittest tests.test_paying_shift -v
"""
import unittest

from tests.test_cash_drawer import _user, _sale, U, K, C, CD      # shared throwaway data folder + helpers
from utils import receipt_formatter as F


def _settings(float_="100", count_by="supervisor"):
    C.set_many({"cash_drawer_float": float_, "cash_drawer_count_by": count_by})


def _refund(receipt, by, qty, paid_in, kind="partial"):
    it = K.get_receipt_by_id(receipt["id"])["items"][0]
    return K.refund_receipt(receipt["id"], by, "returned",
                            [{"receipt_item_id": it["id"], "quantity": qty}], kind, paid_session_id=paid_in)


def _close(sid, sup):
    U.close_session(sid, 0, closed_by=sup)


class PayingShift(unittest.TestCase):
    def setUp(self):
        _settings()
        self.cashier, self.sup = _user("cashier"), _user("supervisor")
        self.old = U.open_session(self.cashier)
        self.sale = _sale(self.cashier, self.old, 60)
        _close(self.old, self.sup)
        self.new = U.open_session(self.cashier)

    def cash(self, sid):
        return CD.session_cash_summary(U.get_session_by_id(sid))

    def test_refund_comes_out_of_the_paying_drawer_only(self):
        _refund(self.sale, self.sup, 1, self.new)
        self.assertEqual(self.cash(self.old)["expected"], 160)
        self.assertEqual(self.cash(self.new)["expected"], 70)

    def test_a_later_full_refund_is_not_subtracted_twice(self):
        _refund(self.sale, self.sup, 2, self.new, "full")
        self.assertEqual(self.cash(self.old)["expected"], 160)
        self.assertEqual(self.cash(self.new)["expected"], 40)
        self.assertEqual(K.session_totals(self.old)["total_sales"], 60)

    def test_gross_refunds_and_net(self):
        _refund(self.sale, self.sup, 1, self.new)
        _sale(self.cashier, self.new, 200, "card")
        m = K.session_money(self.new)
        self.assertEqual((m["gross"], m["refunds"], m["net"], m["cash"], m["card"]), (200, 30, 170, 0, 200))
        self.assertEqual(K.session_money(self.old)["net"], 60)

    def test_refunds_without_a_paying_shift_stay_with_the_sale(self):
        it = K.get_receipt_by_id(self.sale["id"])["items"][0]
        K.refund_receipt(self.sale["id"], self.sup, "old style", [{"receipt_item_id": it["id"], "quantity": 1}])
        self.assertEqual(self.cash(self.old)["expected"], 130)
        self.assertEqual(self.cash(self.new)["expected"], 100)

    def test_a_closed_shift_cannot_pay_a_refund(self):
        with self.assertRaises(ValueError):
            _refund(self.sale, self.sup, 1, self.old)

    def test_gct_follows_the_refunded_quantity(self):
        item = {"product_id": None, "barcode": "1", "product_name": "Taxed", "quantity": 2, "unit_price": 50,
                "gct_amount": 15, "line_total": 115, "discount_amount": 0}
        r = K.save_receipt(self.cashier, self.new, [item], 100, 15, 0, 115, "cash", 115, None, 0)
        _refund(r, self.sup, 1, self.new)
        m = K.session_money(self.new)
        self.assertEqual((m["gct_net"], m["net"]), (7.5, 57.5))


class Voids(unittest.TestCase):
    def setUp(self):
        _settings()
        self.cashier, self.sup = _user("cashier"), _user("supervisor")
        self.sid = U.open_session(self.cashier)
        self.sale = _sale(self.cashier, self.sid, 60)

    def test_void_in_the_open_shift(self):
        self.assertTrue(K.void_receipt(self.sale["id"], self.sup, "mistake"))
        self.assertEqual(K.session_money(self.sid)["gross"], 0)
        self.assertEqual(K.session_voided_receipts(self.sid)[0]["voided_by"], self.sup)

    def test_no_void_after_the_shift_closed(self):
        _close(self.sid, self.sup)
        with self.assertRaises(ValueError):
            K.void_receipt(self.sale["id"], self.sup, "late")
        self.assertEqual(K.get_receipt_by_id(self.sale["id"])["status"], "completed")

    def test_no_void_once_something_was_refunded(self):
        _refund(self.sale, self.sup, 1, self.sid)
        with self.assertRaises(ValueError):
            K.void_receipt(self.sale["id"], self.sup, "no")


class CashierCount(unittest.TestCase):
    def setUp(self):
        _settings(count_by="cashier")
        self.cashier, self.sup = _user("cashier"), _user("supervisor")
        self.sid = U.open_session(self.cashier)

    def summary(self):
        return CD.session_cash_summary(U.get_session_by_id(self.sid))

    def test_saved_once_then_supervisor_confirms(self):
        _close(self.sid, self.sup)
        self.assertTrue(self.summary()["blind"])
        U.set_cashier_count(self.sid, 95, self.cashier)
        s = self.summary()
        self.assertEqual((s["cashier_count"], s["counted"], s["pending"], s["blind"]), (95, None, True, False))
        with self.assertRaises(ValueError):
            U.set_cashier_count(self.sid, 100, self.cashier)
        U.set_session_count(self.sid, 98, self.sup)
        s = self.summary()
        self.assertEqual((s["cashier_count"], s["counted"], s["variance"]), (95, 98, -2))

    def test_only_the_shifts_own_cashier_and_only_after_closing(self):
        with self.assertRaises(ValueError):
            U.set_cashier_count(self.sid, 1, self.cashier)
        _close(self.sid, self.sup)
        with self.assertRaises(PermissionError):
            U.set_cashier_count(self.sid, 1, _user("cashier"))

    def test_off_unless_the_shop_chose_it(self):
        _settings(count_by="supervisor")
        _close(self.sid, self.sup)
        with self.assertRaises(ValueError):
            U.set_cashier_count(self.sid, 1, self.cashier)

    def test_blind_slip_shows_no_expected_cash(self):
        _sale(self.cashier, self.sid, 60)
        text = "\n".join(t for t, _k in F.format_session_lines(
            U.get_session_by_id(self.sid), K.session_totals(self.sid), "C", {}, report_type="x",
            cash=self.summary(), money=K.session_money(self.sid), width=42))
        self.assertNotIn("Expected", text)
        self.assertNotIn("Cash sales", text)


class FloatSettings(unittest.TestCase):
    def test_no_float_still_tracks_expected_cash(self):
        _settings(float_="0")
        cashier = _user("cashier")
        sid = U.open_session(cashier)
        _sale(cashier, sid, 60)
        self.assertEqual(CD.session_cash_summary(U.get_session_by_id(sid))["expected"], 60)

    def test_upgrade_keeps_what_the_shop_had(self):
        for enabled, count, float_in, expect in (("0", "1", "80", ("nobody", 0.0)),
                                                 ("1", "1", "80", ("supervisor", 80.0)),
                                                 ("1", "0", "80", ("nobody", 80.0))):
            C.set_many({"cash_drawer_enabled": enabled, "cash_drawer_count_enabled": count,
                        "cash_drawer_float": float_in})
            with C._conn() as con:
                con.execute("DELETE FROM settings WHERE key = 'cash_drawer_count_by'")
                con.commit()
            C.init_db()
            self.assertEqual((CD.count_by(), CD.standard_float()), expect)

    def test_float_confirmation(self):
        _settings()
        cashier, sup = _user("cashier"), _user("supervisor")
        sid = U.open_session(cashier)
        self.assertTrue(CD.float_needs_confirming(U.get_session_by_id(sid)))
        U.confirm_session_float(sid, cashier)
        self.assertFalse(CD.float_needs_confirming(U.get_session_by_id(sid)))
        other = U.open_session(_user("cashier"), opened_by=sup, float_amount=50)
        self.assertFalse(CD.float_needs_confirming(U.get_session_by_id(other)))


if __name__ == "__main__":
    unittest.main()


class OfficeRefunds(unittest.TestCase):
    """Paid from the office / safe: no drawer and no shift is charged."""

    def setUp(self):
        _settings()
        C.set_many({"supervisor_office_refunds": "0"})
        self.cashier, self.sup, self.mgr = _user("cashier"), _user("supervisor"), _user("manager")
        self.sid = U.open_session(self.cashier)
        self.sale = _sale(self.cashier, self.sid, 60)
        _close(self.sid, self.sup)

    def test_manager_can_and_no_shift_changes(self):
        _refund(self.sale, self.mgr, 1, K.OFFICE_PAID)
        self.assertEqual(CD.session_cash_summary(U.get_session_by_id(self.sid))["expected"], 160)
        self.assertEqual(K.session_money(self.sid)["refunds"], 0)
        mine = [r for r in K.office_refunds() if r["receipt_number"] == self.sale["receipt_number"]]
        self.assertEqual([(r["amount"], r["cash"], r["user_id"]) for r in mine], [(30, 30, self.mgr)])
        self.assertEqual(K.office_refunds("2000-01-01"), [])

    def test_supervisor_only_when_the_manager_allows_it(self):
        with self.assertRaises(PermissionError):
            _refund(self.sale, self.sup, 1, K.OFFICE_PAID)
        C.set_many({"supervisor_office_refunds": "1"})
        _refund(self.sale, self.sup, 1, K.OFFICE_PAID)
        self.assertFalse(K.may_refund_from_office(self.cashier))
