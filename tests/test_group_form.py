"""
Item Groups form: creating and editing an alias or variant group, ticking products in and out.
The rules that decide what the till charges are tested first: who can be ticked, moving between
groups, what a product keeps when it leaves, stock moving into a variant group, and all-or-nothing.
Needs PyQt6 for the form tests; runs without a screen.

Run from the project folder:   python -m unittest tests.test_group_form -v
"""
import os
import sys
import tempfile
import unittest

_TMP = tempfile.mkdtemp(prefix="pos_groupform_")
os.environ["MERCHANTPOS_HOME"] = _TMP
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.makedirs(os.path.join(_TMP, "data"), exist_ok=True)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import init_all_databases                                      # noqa: E402
init_all_databases()
from core import db_products as P                                        # noqa: E402

_n = [0]


def _bc():
    _n[0] += 1
    return f"GFRM{_n[0]:05d}"


def _name(prefix="G"):
    return f"{prefix} {_bc()}"


def _prod(cost=1.0, price=2.0, stock=0, **extra):
    return P.save_product(None, dict(barcode=_bc(), name=_name("P"), cost=cost, selling_price=price,
                                     stock=stock, gct_applicable=1, **extra))["id"]


class CreateAndEdit(unittest.TestCase):
    def test_new_alias_group_with_products_sets_their_cost_and_price(self):
        a, b = _prod(1.0, 2.0), _prod(5.0, 9.0)
        r = P.save_item_group("alias", None, _name(), 3.0, 4.5, add_ids=[a, b])
        self.assertTrue(r["created"])
        self.assertEqual(r["added"], 2)
        for pid in (a, b):
            p = P.get_product_by_id(pid)
            self.assertEqual((p["effective_cost"], p["effective_selling_price"]), (3.0, 4.5))
            self.assertEqual(p["alias_group_id"], r["id"])

    def test_name_is_upper_cased_and_duplicates_are_refused(self):
        nm = _name("dup")
        P.save_item_group("alias", None, nm, 0, 0)
        with self.assertRaises(ValueError):
            P.save_item_group("alias", None, nm.lower(), 0, 0)
        P.save_item_group("variant", None, nm, 0, 0)       # other kind: its own list of names

    def test_a_group_with_products_needs_cost_and_price_and_nothing_is_saved_without_them(self):
        a = _prod()
        nm = _name()
        with self.assertRaises(ValueError):
            P.save_item_group("alias", None, nm, 0.0, 0.0, add_ids=[a])
        self.assertEqual(P.list_item_groups("alias", nm), [])
        self.assertIsNone(P.get_product_by_id(a)["alias_group_id"])

    def test_edit_changes_name_price_and_discounts_and_reprices_cases(self):
        g = P.save_item_group("alias", None, _name(), 1.0, 2.0)["id"]
        single = _prod(**{"alias_group_id": g})
        P.save_product(single, dict(barcode=P.get_product_by_id(single)["barcode"],
                                    name="S", cost=1.0, selling_price=2.0, alias_group_id=g, gct_applicable=1),
                       {"kind": "add_case", "units": 12, "case_barcode": _bc(), "case_name": "CASE",
                        "case_price_mode": "markup"})
        before = [c for c in P.get_products() if c["name"] == "CASE"][0]["selling_price"]
        r = P.save_item_group("alias", g, _name("RENAMED"), 2.0, 4.0,
                              discounts={1: {"qty": 3, "pct": 4.0}})
        self.assertEqual(len(r["cases"]), 1)
        after = [c for c in P.get_products() if c["name"] == "CASE"][0]["selling_price"]
        self.assertNotEqual(before, after)
        grp = P.get_alias_group_by_id(g)
        self.assertEqual((grp["inline_discount1_qty"], grp["inline_discount1_pct"]), (3, 4.0))
        self.assertTrue(grp["name"].startswith("RENAMED"))

    def test_a_discount_slot_can_be_a_saved_level_or_typed_but_not_both_and_can_be_cleared(self):
        g = P.save_item_group("alias", None, _name(), 1.0, 2.0, discounts={1: {"qty": 2, "pct": 5.0}})["id"]
        with self.assertRaises(ValueError):
            P.save_item_group("alias", g, "X" + _bc(), 1.0, 2.0, discounts={1: {"level_id": 1, "qty": 2, "pct": 5.0}})
        with self.assertRaises(ValueError):
            P.save_item_group("alias", g, "X" + _bc(), 1.0, 2.0, discounts={1: {"qty": 2}})
        P.save_item_group("alias", g, "KEEP" + _bc(), 1.0, 2.0, discounts={1: {}})
        grp = P.get_alias_group_by_id(g)
        self.assertEqual((grp["inline_discount1_qty"], grp["inline_discount1_pct"]), (None, None))

    def test_discounts_left_out_are_not_touched(self):
        g = P.save_item_group("alias", None, _name(), 1.0, 2.0, discounts={2: {"qty": 4, "pct": 6.0}})["id"]
        P.save_item_group("alias", g, "N" + _bc(), 1.5, 2.5)
        self.assertEqual(P.get_alias_group_by_id(g)["inline_discount2_pct"], 6.0)


class WhoCanBeTicked(unittest.TestCase):
    def test_cases_and_singles_that_follow_a_case_are_not_listed_and_are_refused(self):
        case = P.save_product(None, dict(barcode=_bc(), name=_name("CASEP"), cost=12.0, selling_price=20.0,
                                         gct_applicable=1),
                              {"kind": "add_single", "units": 12, "single_barcode": _bc(),
                               "single_name": _name("SINGLEP"), "single_price_mode": "follow",
                               "single_premium_pct": 10})
        cid, sid = case["id"], case["created_id"]
        ids = {p["id"] for p in P.list_groupable_products("alias")}
        self.assertNotIn(cid, ids)
        self.assertNotIn(sid, ids)
        for pid in (cid, sid):
            with self.assertRaises(ValueError):
                P.save_item_group("alias", None, _name(), 1.0, 2.0, add_ids=[pid])

    def test_a_single_whose_case_follows_the_single_can_be_ticked(self):
        s = _prod()
        P.save_product(s, dict(barcode=P.get_product_by_id(s)["barcode"], name="SX", cost=1.0,
                               selling_price=2.0, gct_applicable=1),
                       {"kind": "add_case", "units": 6, "case_barcode": _bc(), "case_name": _name("C"),
                        "case_price_mode": "markup"})
        self.assertIn(s, {p["id"] for p in P.list_groupable_products("variant")})

    def test_listing_marks_members_first_and_where_others_sit_now(self):
        a = _prod()
        ag = P.save_item_group("alias", None, _name("AL"), 1.0, 2.0, add_ids=[a])["id"]
        b = _prod()
        vg = P.save_item_group("variant", None, _name("VA"), 1.0, 2.0, add_ids=[b])["id"]
        rows = P.list_groupable_products("alias", ag)
        self.assertTrue(rows[0]["in_group"] and rows[0]["id"] == a)
        by = {r["id"]: r for r in rows}
        self.assertEqual((by[b]["other_kind"], by[b]["other_id"]), ("variant", vg))
        self.assertIsNone(by[a]["other_name"])

    def test_search_matches_name_or_barcode_ignoring_case(self):
        pid = P.save_product(None, dict(barcode="ZQXBAR123", name="Zqx Cola", cost=1, selling_price=2,
                                        gct_applicable=1))["id"]
        self.assertEqual([r["id"] for r in P.list_groupable_products("alias", search="zqx c")], [pid])
        self.assertEqual([r["id"] for r in P.list_groupable_products("alias", search="bar123")], [pid])


class MovingBetweenGroups(unittest.TestCase):
    def test_a_product_in_another_group_is_refused_unless_moved_and_nothing_changes_on_refusal(self):
        a = _prod()
        g1 = P.save_item_group("alias", None, _name("G1"), 1.0, 2.0, add_ids=[a])["id"]
        g2n = _name("G2")
        with self.assertRaises(ValueError) as cm:
            P.save_item_group("alias", None, g2n, 3.0, 4.0, add_ids=[a])
        self.assertIn("move here", str(cm.exception))
        self.assertEqual(P.list_item_groups("alias", g2n), [])
        self.assertEqual(P.get_product_by_id(a)["alias_group_id"], g1)

    def test_moving_keeps_the_old_groups_values_on_the_product_until_the_new_group_takes_over(self):
        a = _prod(9.0, 9.0)
        g1 = P.save_item_group("alias", None, _name("G1"), 1.0, 2.0,
                               discounts={1: {"qty": 3, "pct": 4.0}}, add_ids=[a])["id"]
        g2 = P.save_item_group("alias", None, _name("G2"), 5.0, 6.0, add_ids=[a], move_ids=[a])
        p = P.get_product_by_id(a)
        self.assertEqual(p["alias_group_id"], g2["id"])
        self.assertEqual(g2["moved"], 1)
        self.assertEqual((p["effective_cost"], p["effective_selling_price"]), (5.0, 6.0))
        # the old group's discount was copied onto the product, so it still applies in the new group
        self.assertEqual((p["effective_inline_discount1_qty"], p["effective_inline_discount1_pct"]), (3, 4.0))
        self.assertEqual(P.get_group_members("alias", g1), [])

    def test_an_alias_member_can_move_to_a_variant_group_and_stays_in_one_group_only(self):
        a = _prod()
        ag = P.save_item_group("alias", None, _name("AL"), 1.0, 2.0, add_ids=[a])["id"]
        vg = P.save_item_group("variant", None, _name("VA"), 1.0, 2.0, add_ids=[a], move_ids=[a])["id"]
        p = P.get_product_by_id(a)
        self.assertEqual((p["alias_group_id"], p["variant_group_id"]), (None, vg))
        self.assertEqual(P.get_group_members("alias", ag), [])


class TakingProductsOut(unittest.TestCase):
    def test_a_removed_product_keeps_the_groups_cost_price_and_discount(self):
        a, b = _prod(), _prod()
        g = P.save_item_group("alias", None, _name(), 3.0, 4.5, discounts={1: {"qty": 3, "pct": 4.0}},
                              add_ids=[a, b])["id"]
        r = P.save_item_group("alias", g, P.get_alias_group_by_id(g)["name"], 3.0, 4.5, remove_ids=[a])
        self.assertEqual(r["removed"], 1)
        p = P.get_product_by_id(a)
        self.assertIsNone(p["alias_group_id"])
        self.assertEqual((p["effective_cost"], p["effective_selling_price"]), (3.0, 4.5))
        self.assertEqual((p["effective_inline_discount1_qty"], p["effective_inline_discount1_pct"]), (3, 4.0))
        self.assertEqual([m["id"] for m in P.get_group_members("alias", g)], [b])

    def test_removing_only_touches_the_chosen_products(self):
        a, b = _prod(), _prod()
        g = P.save_item_group("alias", None, _name(), 3.0, 4.5, add_ids=[a, b])["id"]
        P.save_item_group("alias", g, P.get_alias_group_by_id(g)["name"], 3.0, 4.5, remove_ids=[a])
        self.assertEqual(P.get_product_by_id(b)["alias_group_id"], g)

    def test_a_product_not_in_the_group_cannot_be_removed(self):
        a = _prod()
        g = P.save_item_group("alias", None, _name(), 1.0, 2.0)["id"]
        with self.assertRaises(ValueError):
            P.save_item_group("alias", g, P.get_alias_group_by_id(g)["name"], 1.0, 2.0, remove_ids=[a])

    def test_add_and_remove_the_same_product_is_refused(self):
        a = _prod()
        with self.assertRaises(ValueError):
            P.save_item_group("alias", None, _name(), 1.0, 2.0, add_ids=[a], remove_ids=[a])


class VariantStock(unittest.TestCase):
    def test_a_products_own_stock_moves_into_the_group_and_is_logged(self):
        a, b = _prod(stock=7), _prod(stock=5)
        r = P.save_item_group("variant", None, _name("VS"), 1.0, 2.0, add_ids=[a, b], adjusted_by=1)
        self.assertEqual(r["stock_moved_in"], 12)
        self.assertEqual(P.get_variant_group_by_id(r["id"])["stock"], 12)
        self.assertEqual(P.get_product_by_id(a)["effective_stock"], 12)
        con = P._conn().__enter__()
        n = con.execute("SELECT COUNT(*) FROM stock_adjustments WHERE variant_group_id = ?", (r["id"],)).fetchone()[0]
        self.assertEqual(n, 2)

    def test_taking_a_member_out_leaves_the_group_stock_alone_and_the_product_at_zero(self):
        a = _prod(stock=4)
        r = P.save_item_group("variant", None, _name("VS"), 1.0, 2.0, add_ids=[a])
        P.save_item_group("variant", r["id"], P.get_variant_group_by_id(r["id"])["name"], 1.0, 2.0, remove_ids=[a])
        self.assertEqual(P.get_variant_group_by_id(r["id"])["stock"], 4)
        self.assertEqual(P.get_product_by_id(a)["stock"], 0)

    def test_notes_for_the_confirmation_count_stock_moves_and_removals(self):
        a, b = _prod(stock=3), _prod()
        vg = P.save_item_group("variant", None, _name("VS"), 1.0, 2.0, add_ids=[b])["id"]
        x = _prod()
        og = P.save_item_group("alias", None, _name("OG"), 1.0, 2.0, add_ids=[x])["id"]
        notes = P.item_group_change_notes("variant", vg, add_ids=[a, x], move_ids=[x], remove_ids=[b])
        self.assertEqual(notes["stock_in"], 3)
        self.assertEqual(notes["removed_lose_stock"], 1)
        self.assertEqual(len(notes["moved"]), 1)
        del og

    def test_a_case_made_of_the_whole_group_is_still_repriced_when_the_group_price_changes(self):
        a = _prod()
        g = P.save_item_group("variant", None, _name("VC"), 1.0, 2.0, add_ids=[a])["id"]
        P.save_product(None, dict(barcode=_bc(), name="GC", cost=0, selling_price=0, gct_applicable=1),
                       {"kind": "add_group_case", "variant_group_id": g, "units": 12,
                        "case_barcode": _bc(), "case_name": _name("GCASE"), "case_price_mode": "markup"})
        r = P.save_item_group("variant", g, P.get_variant_group_by_id(g)["name"], 2.0, 4.0)
        self.assertEqual(len(r["cases"]), 1)


class AllOrNothing(unittest.TestCase):
    def test_a_refused_member_rolls_back_the_new_group_and_the_other_members(self):
        good = _prod()
        case = P.save_product(None, dict(barcode=_bc(), name=_name("CP"), cost=12.0, selling_price=20.0,
                                         gct_applicable=1),
                              {"kind": "add_single", "units": 12, "single_barcode": _bc(),
                               "single_name": _name("SP"), "single_price_mode": "follow",
                               "single_premium_pct": 10})
        nm = _name("ROLL")
        with self.assertRaises(ValueError):
            P.save_item_group("alias", None, nm, 1.0, 2.0, add_ids=[good, case["id"]])
        self.assertEqual(P.list_item_groups("alias", nm), [])
        self.assertIsNone(P.get_product_by_id(good)["alias_group_id"])


from PyQt6.QtCore import Qt                                              # noqa: E402
from PyQt6.QtWidgets import QApplication, QMessageBox                    # noqa: E402
_app = QApplication.instance() or QApplication([])
from ui.supervisor.group_form_dialog import GroupFormDialog              # noqa: E402
from ui.supervisor.item_groups_tab import ItemGroupsTab                  # noqa: E402

USER = {"id": 1, "role": "supervisor", "full_name": "T"}


def _answer(button):
    """Every QMessageBox answers `button` without showing; returns (texts shown, undo info)."""
    seen = []
    orig = QMessageBox.exec
    QMessageBox.exec = lambda box: (seen.append(box.text()), button)[1]
    return seen, orig


def _row_of(dlg, pid):
    for r in range(dlg.table.rowCount()):
        if dlg.table.item(r, 0).data(Qt.ItemDataRole.UserRole) == pid:
            return r
    return None


def _tick(dlg, pid, on=True):
    dlg.table.item(_row_of(dlg, pid), 0).setCheckState(Qt.CheckState.Checked if on else Qt.CheckState.Unchecked)


class FormDialogTests(unittest.TestCase):
    def tearDown(self):
        QMessageBox.exec = self._orig if hasattr(self, "_orig") else QMessageBox.exec

    def _yes(self):
        seen, self._orig = _answer(QMessageBox.StandardButton.Yes)
        return seen

    def _no(self):
        seen, self._orig = _answer(QMessageBox.StandardButton.No)
        return seen

    def test_new_group_ticks_products_and_saves_with_a_typed_discount(self):
        a, b = _prod(), _prod()
        dlg = GroupFormDialog("alias", None, USER)
        dlg.f_name.setText(_name("FORM"))
        dlg.f_cost.setValue(3.0)
        d = dlg._disc[1]
        d["combo"].setCurrentIndex(d["combo"].findData("custom"))
        d["qty"].setValue(3); d["pct"].setValue(4.0)
        _tick(dlg, a); _tick(dlg, b)
        dlg.save()
        self.assertEqual(dlg.result(), GroupFormDialog.DialogCode.Accepted)
        gid = dlg.saved_id
        self.assertEqual({m["id"] for m in P.get_group_members("alias", gid)}, {a, b})
        g = P.get_alias_group_by_id(gid)
        self.assertEqual((g["inline_discount1_qty"], g["inline_discount1_pct"]), (3, 4.0))

    def test_ticks_survive_a_search_that_hides_the_row(self):
        a = P.save_product(None, dict(barcode=_bc(), name="Qwzx Alpha", cost=1, selling_price=2, gct_applicable=1))["id"]
        dlg = GroupFormDialog("alias", None, USER)
        dlg.search.setText("qwzx alpha")
        _tick(dlg, a)
        dlg.search.setText("nothing matches this")
        self.assertEqual(dlg.table.rowCount(), 0)
        dlg.search.setText("")
        dlg.f_name.setText(_name("KEEP")); dlg.f_cost.setValue(1)
        dlg.save()
        self.assertEqual([m["id"] for m in P.get_group_members("alias", dlg.saved_id)], [a])

    def test_a_product_in_another_group_asks_first_and_stays_out_on_no(self):
        a = _prod()
        g1 = P.save_item_group("alias", None, _name("G1"), 1.0, 2.0, add_ids=[a])["id"]
        seen = self._no()
        dlg = GroupFormDialog("alias", None, USER)
        _tick(dlg, a)
        self.assertTrue(any("already in the alias group" in t for t in seen))
        self.assertEqual(dlg.table.item(_row_of(dlg, a), 0).checkState(), Qt.CheckState.Unchecked)
        dlg.f_name.setText(_name("G2")); dlg.f_cost.setValue(1)
        dlg.save()
        self.assertEqual(P.get_product_by_id(a)["alias_group_id"], g1)

    def test_saying_yes_to_the_move_moves_it(self):
        a = _prod()
        g1 = P.save_item_group("alias", None, _name("G1"), 1.0, 2.0, add_ids=[a])["id"]
        self._yes()
        dlg = GroupFormDialog("alias", None, USER)
        _tick(dlg, a)
        dlg.f_name.setText(_name("G2")); dlg.f_cost.setValue(5)
        dlg.save()
        self.assertEqual(P.get_product_by_id(a)["alias_group_id"], dlg.saved_id)
        self.assertEqual(P.get_group_members("alias", g1), [])

    def test_edit_shows_members_ticked_and_unticking_takes_them_out(self):
        a, b = _prod(), _prod()
        g = P.save_item_group("alias", None, _name("ED"), 3.0, 4.5, add_ids=[a, b])["id"]
        seen = self._yes()
        dlg = GroupFormDialog("alias", g, USER)
        self.assertEqual(dlg.f_cost.value(), 3.0)
        self.assertEqual(dlg.table.item(0, 0).checkState(), Qt.CheckState.Checked)   # members come first
        _tick(dlg, a, False)
        dlg.save()
        self.assertTrue(any("taken out will become ordinary products" in t for t in seen))
        self.assertEqual([m["id"] for m in P.get_group_members("alias", g)], [b])
        self.assertIsNone(P.get_product_by_id(a)["alias_group_id"])

    def test_edit_keeps_a_saved_discount_level_selected(self):
        lvl = P.add_discount_level("GFL" + _bc(), 2, 0.1)
        g = P.save_item_group("alias", None, _name("LV"), 1.0, 2.0, discounts={2: {"level_id": lvl}})["id"]
        dlg = GroupFormDialog("alias", g, USER)
        self.assertEqual(dlg._disc[2]["combo"].currentData(), lvl)
        self.assertEqual(dlg.discounts()[2], {"level_id": lvl})
        self.assertEqual(dlg.discounts()[1], {})

    def test_an_error_stays_in_the_form_and_saves_nothing(self):
        a = _prod()
        dlg = GroupFormDialog("alias", None, USER)
        nm = _name("BAD")
        dlg.f_name.setText(nm)                 # no cost or price, but a product ticked
        _tick(dlg, a)
        dlg.save()
        self.assertFalse(dlg.error.isHidden())
        self.assertIn("cost and price", dlg.error.text())
        self.assertNotEqual(dlg.result(), GroupFormDialog.DialogCode.Accepted)
        self.assertEqual(P.list_item_groups("alias", nm), [])

    def test_variant_save_warns_about_stock_before_saving(self):
        a = _prod(stock=6)
        seen = self._yes()
        dlg = GroupFormDialog("variant", None, USER)
        dlg.f_name.setText(_name("VW")); dlg.f_cost.setValue(1)
        _tick(dlg, a)
        dlg.save()
        self.assertTrue(any("6 units" in t for t in seen))
        self.assertEqual(P.get_variant_group_by_id(dlg.saved_id)["stock"], 6)

    def test_cancel_changes_nothing(self):
        a = _prod()
        dlg = GroupFormDialog("alias", None, USER)
        dlg.f_name.setText(_name("CAN")); dlg.f_cost.setValue(1)
        _tick(dlg, a)
        dlg.reject()
        self.assertIsNone(P.get_product_by_id(a)["alias_group_id"])


def _markup(name, margin):
    g = P.add_group(name + _bc())
    P.update_group_margin(g, margin)
    return g


class PriceIsCalculated(unittest.TestCase):
    def test_markup_price_is_cost_times_one_plus_margin_or_the_cost_with_none(self):
        g = _markup("M25", 0.25)
        self.assertEqual(P.markup_price(8.0, g), 10.0)
        self.assertEqual(P.markup_price(1.2345, None), 1.23)
        self.assertEqual(P.markup_price(0, g), 0.0)

    def test_the_price_field_cannot_be_typed_in_and_follows_cost_and_markup(self):
        g = _markup("M50", 0.5)
        dlg = GroupFormDialog("alias", None, USER)
        self.assertTrue(dlg.f_price.isReadOnly())
        dlg.f_cost.setValue(10.0)
        self.assertEqual(dlg.f_price.text(), "10.00")                 # no markup group: price is the cost
        dlg.f_markup.setCurrentIndex(dlg.f_markup.findData(g))
        self.assertEqual(dlg.f_price.text(), "15.00")
        dlg.f_cost.setValue(20.0)
        self.assertEqual(dlg.f_price.text(), "30.00")

    def test_saving_stores_the_calculated_price_and_puts_members_in_the_markup_group(self):
        g = _markup("MS", 0.5)
        a = _prod()
        seen = []
        orig = QMessageBox.exec
        QMessageBox.exec = lambda box: (seen.append(box.text()), QMessageBox.StandardButton.Yes)[1]
        try:
            dlg = GroupFormDialog("alias", None, USER)
            dlg.f_name.setText(_name("MP")); dlg.f_cost.setValue(10.0)
            dlg.f_markup.setCurrentIndex(dlg.f_markup.findData(g))
            _tick(dlg, a)
            dlg.save()
        finally:
            QMessageBox.exec = orig
        self.assertTrue(any("markup group" in t for t in seen))
        self.assertEqual(P.get_alias_group_by_id(dlg.saved_id)["selling_price"], 15.0)
        p = P.get_product_by_id(a)
        self.assertEqual(p["group_id"], g)
        self.assertEqual(p["effective_selling_price"], 15.0)

    def test_the_markup_group_the_ticked_products_share_is_picked_for_you_until_you_choose(self):
        g = _markup("MSH", 0.2)
        a = _prod(group_id=g)
        dlg = GroupFormDialog("alias", None, USER)
        _tick(dlg, a)
        self.assertEqual(dlg.f_markup.currentData(), g)
        dlg2 = GroupFormDialog("alias", None, USER)
        dlg2.f_markup.setCurrentIndex(0)
        dlg2._markup_touched = True
        _tick(dlg2, a)
        self.assertIsNone(dlg2.f_markup.currentData())

    def test_editing_without_touching_cost_or_markup_keeps_the_stored_price(self):
        g = P.save_item_group("alias", None, _name("OLD"), 48.0, 60.0)["id"]    # a price no markup would give
        dlg = GroupFormDialog("alias", g, USER)
        self.assertEqual(dlg.f_price.text(), "60.00")
        dlg.save()
        self.assertEqual(P.get_alias_group_by_id(g)["selling_price"], 60.0)

    def test_core_leaves_markup_groups_alone_when_none_is_given(self):
        mg = _markup("MK", 0.1)
        a = _prod(group_id=mg)
        P.save_item_group("alias", None, _name("NM"), 1.0, 2.0, add_ids=[a])
        self.assertEqual(P.get_product_by_id(a)["group_id"], mg)


class FormPaintsItsOwnBackground(unittest.TestCase):
    def test_the_form_stays_white_when_the_app_paints_every_dialog_dark(self):
        """A global style that makes dialogs dark grey left the labels unreadable; the form must not follow it."""
        app = QApplication.instance()
        old = app.styleSheet()
        app.setStyleSheet("QDialog{background:#333333;} QWidget{background:#333333;}")
        try:
            dlg = GroupFormDialog("variant", None, USER)
            dlg.show()
            app.processEvents()
            img = dlg.grab().toImage()
            px = img.pixelColor(img.width() // 2, 8)       # the hint text row, away from any widget
            self.assertGreater(px.red() + px.green() + px.blue(), 3 * 200)
            dlg.close()
        finally:
            app.setStyleSheet(old)


class TabButtonsTests(unittest.TestCase):
    def test_the_tab_has_new_and_an_edit_button_per_row_and_still_a_delete_button(self):
        g = P.save_item_group("alias", None, _name("TB"), 1.0, 2.0)["id"]
        tab = ItemGroupsTab(USER)
        rows = [r for r in range(tab.table.rowCount()) if tab.table.item(r, 0).data(Qt.ItemDataRole.UserRole) == g]
        self.assertEqual(len(rows), 1)
        self.assertEqual(tab.table.cellWidget(rows[0], 5).text(), "Delete…")
        self.assertEqual(tab.table.cellWidget(rows[0], 6).text(), "Edit")
        self.assertEqual(tab.new_btn.text(), "＋ New group")

    def test_new_group_opens_a_form_for_the_kind_shown(self):
        seen = {}
        orig = GroupFormDialog.exec
        GroupFormDialog.exec = lambda dlg: (seen.update(kind=dlg.kind, gid=dlg.group_id), 0)[1]
        try:
            tab = ItemGroupsTab(USER)
            tab.set_kind("variant")
            tab.new_group()
        finally:
            GroupFormDialog.exec = orig
        self.assertEqual(seen, {"kind": "variant", "gid": None})


if __name__ == "__main__":
    unittest.main()
