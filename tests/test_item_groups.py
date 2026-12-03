"""
Item Groups: deleting alias and variant groups keeps what they gave their products (cost, price,
discounts), a variant group that a case is made of cannot be deleted, and the Item Groups tab lists
and deletes groups. Needs PyQt6; runs without a screen.

Run from the project folder:   python -m unittest tests.test_item_groups -v
"""
import os
import sys
import tempfile
import unittest

_TMP = tempfile.mkdtemp(prefix="pos_groups_")
os.environ["MERCHANTPOS_HOME"] = _TMP
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.makedirs(os.path.join(_TMP, "data"), exist_ok=True)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PyQt6.QtWidgets import QApplication, QMessageBox, QPushButton      # noqa: E402
from PyQt6.QtCore import Qt                                              # noqa: E402
from PyQt6.QtTest import QTest                                           # noqa: E402
_app = QApplication.instance() or QApplication([])

from core import init_all_databases                                      # noqa: E402
init_all_databases()
from core import db_products as P                                        # noqa: E402
from ui.shared.group_delete import delete_message                        # noqa: E402
from ui.supervisor.item_groups_tab import ItemGroupsTab, SEARCH_DELAY_MS  # noqa: E402
from ui.shared.tab_registry import areas_for                             # noqa: E402

USER = {"id": 1, "role": "supervisor", "full_name": "T"}
_n = [0]


def _bc():
    _n[0] += 1
    return f"ITGRP{_n[0]:05d}"


def _name(prefix):
    return f"{prefix} {_bc()}"


def _member(group_col, gid, name="M"):
    return P.save_product(None, dict(barcode=_bc(), name=name, cost=0.0, selling_price=0.0,
                                     gct_applicable=1, **{group_col: gid}))["id"]


def _answer(button):
    """Make every QMessageBox answer `button` without showing; returns the list of texts shown."""
    seen = []
    orig_exec, orig_warn = QMessageBox.exec, QMessageBox.warning
    QMessageBox.exec = lambda box: (seen.append(box.text()), button)[1]
    QMessageBox.warning = staticmethod(lambda parent, title, text, *a, **k: seen.append(text))
    return seen, (orig_exec, orig_warn)


def _restore(orig):
    QMessageBox.exec, QMessageBox.warning = orig


class GroupDiscountsSurviveDeletion(unittest.TestCase):
    def test_a_variant_groups_typed_discount_goes_to_its_members(self):
        vg = P.add_variant_group(_name("VD"), 1.0, 2.0, 5)
        P.update_variant_group(vg, inline_discount1_qty=3, inline_discount1_pct=4.0)
        m = _member("variant_group_id", vg)
        self.assertEqual(P.get_product_by_id(m)["effective_inline_discount1_pct"], 4.0)
        P.delete_variant_group(vg)
        p = P.get_product_by_id(m)
        self.assertEqual((p["effective_inline_discount1_qty"], p["effective_inline_discount1_pct"]), (3, 4.0))
        self.assertEqual((p["effective_cost"], p["effective_selling_price"]), (1.0, 2.0))

    def test_an_alias_groups_discount_levels_go_to_its_members(self):
        lv = P.add_discount_level("DL " + _bc(), 3, 5.0) if hasattr(P, "add_discount_level") else None
        self.assertIsNotNone(lv, "needs a way to make a discount level")
        ag = P.add_alias_group(_name("AD"), 1.0, 2.0, discount_level1_id=lv)
        m = _member("alias_group_id", ag)
        self.assertEqual(P.get_product_by_id(m)["effective_discount_level1_id"], lv)
        P.delete_alias_group(ag)
        self.assertEqual(P.get_product_by_id(m)["effective_discount_level1_id"], lv)

    def test_a_group_with_no_discount_does_not_wipe_a_members_own(self):
        ag = P.add_alias_group(_name("AN"), 1.0, 2.0)
        m = P.save_product(None, dict(barcode=_bc(), name="OWN", cost=0.0, selling_price=0.0, gct_applicable=1,
                                      alias_group_id=ag, inline_discount1_qty=2, inline_discount1_pct=7.0))["id"]
        P.delete_alias_group(ag)
        self.assertEqual(P.get_product_by_id(m)["inline_discount1_pct"], 7.0)

    def test_the_message_mentions_discounts_only_when_the_group_has_one(self):
        with_d = delete_message("alias", "A", {"members": 2, "stock": 0, "cases": 0, "has_discounts": True})
        without = delete_message("alias", "A", {"members": 2, "stock": 0, "cases": 0, "has_discounts": False})
        self.assertIn("cost and price and discounts", with_d)
        self.assertNotIn("discounts", without)

    def test_usage_reports_whether_the_group_has_a_discount(self):
        a = P.add_alias_group(_name("UA"), 1.0, 2.0)
        self.assertFalse(P.group_usage("alias", a)["has_discounts"])
        P.update_alias_group(a, inline_discount1_qty=3, inline_discount1_pct=4.0)
        self.assertTrue(P.group_usage("alias", a)["has_discounts"])


class VariantGroupOfACase(unittest.TestCase):
    def _group_with_case(self):
        vg = P.add_variant_group(_name("CV"), 1.0, 1.8, 10)
        _member("variant_group_id", vg)
        case = P.save_product(None, dict(barcode=_bc(), name="MIX BOX", cost=0.0, selling_price=0.0, gct_applicable=1),
                              {"kind": "add_group_case", "variant_group_id": vg, "units": 6,
                               "case_barcode": _bc(), "case_name": "MIX BOX 6", "case_price_mode": "markup"}
                              )["created_id"]
        return vg, case

    def test_it_cannot_be_deleted_and_nothing_changes(self):
        vg, case = self._group_with_case()
        self.assertIn("MIX BOX 6", P.delete_block_reason("variant", vg))
        with self.assertRaises(ValueError) as cm:
            P.delete_variant_group(vg)
        self.assertIn("MIX BOX 6", str(cm.exception))
        self.assertIsNotNone(P.get_variant_group_by_id(vg))
        self.assertEqual(P.get_product_by_id(case)["case_variant_group_id"], vg)
        self.assertEqual(P.group_usage("variant", vg)["members"], 1)

    def test_it_can_be_deleted_once_the_case_is_gone(self):
        vg, case = self._group_with_case()
        P.delete_product(case)
        self.assertIsNone(P.delete_block_reason("variant", vg))
        P.delete_variant_group(vg)
        self.assertIsNone(P.get_variant_group_by_id(vg))

    def test_an_alias_group_is_never_blocked(self):
        self.assertIsNone(P.delete_block_reason("alias", P.add_alias_group(_name("NB"), 1.0, 2.0)))

    def test_the_screen_explains_the_refusal_and_does_not_ask(self):
        from ui.shared.group_delete import confirm_and_delete
        vg, _case = self._group_with_case()
        seen, orig = _answer(QMessageBox.StandardButton.Yes)
        try:
            self.assertFalse(confirm_and_delete(None, "variant", vg, "X"))
        finally:
            _restore(orig)
        self.assertEqual(len(seen), 1)
        self.assertIn("different variant group", seen[0])
        self.assertIsNotNone(P.get_variant_group_by_id(vg))


class ListingGroups(unittest.TestCase):
    def test_rows_show_members_cost_price_and_stock_by_name(self):
        tag = _bc()
        soda = P.add_variant_group(f"SODA {tag}", 3.0, 4.5, 12)
        P.add_variant_group(f"SOAP {tag}", 1.0, 2.0, 0)
        _member("variant_group_id", soda)
        _member("variant_group_id", soda)
        rows = P.list_item_groups("variant", tag)
        self.assertEqual([r["name"] for r in rows], [f"SOAP {tag}", f"SODA {tag}"])
        soda_row = rows[1]
        self.assertEqual((soda_row["members"], soda_row["cost"], soda_row["selling_price"], soda_row["stock"]),
                         (2, 3.0, 4.5, 12))

    def test_search_ignores_case_and_treats_wildcards_as_letters(self):
        tag = _bc()
        P.add_alias_group(f"FANTA {tag}", 1.0, 2.0)
        self.assertEqual(len(P.list_item_groups("alias", f"fanta {tag.lower()}")), 1)
        self.assertEqual(P.list_item_groups("alias", "FAN_A"), [])
        self.assertEqual(P.list_item_groups("alias", "%"), [])

    def test_alias_groups_have_no_stock(self):
        a = P.add_alias_group(_name("NS"), 1.0, 2.0)
        row = [r for r in P.list_item_groups("alias") if r["id"] == a][0]
        self.assertIsNone(row["stock"])


class ItemGroupsTabTests(unittest.TestCase):
    def _delete_button(self, tab, gid):
        """The Delete button of the group with this id in the kind the tab shows. Alias and variant
        ids come from separate tables and overlap, so the kind matters. The list is paged, so find the
        group the way a person would: by searching for its name."""
        g = (P.get_alias_group_by_id if tab._kind == "alias" else P.get_variant_group_by_id)(gid)
        if g:
            tab.search.setText(g["name"])
            tab.run_search()
        for r in range(tab.table.rowCount()):
            if tab.table.item(r, 0).data(Qt.ItemDataRole.UserRole) == gid:
                return tab.table.cellWidget(r, 5)
        return None

    def test_the_page_is_in_the_inventory_area_for_supervisors_and_managers(self):
        for role in ("supervisor", "manager"):
            inv = [a for a in areas_for(role) if a.key == "inventory"][0]
            self.assertIn("itemgroups", [p.key for p in inv.pages])
        self.assertEqual([a for a in areas_for("cashier")], [])

    def test_it_lists_both_kinds_and_deletes_after_asking(self):
        a = P.add_alias_group(_name("TA"), 1.0, 2.0)
        v = P.add_variant_group(_name("TV"), 1.0, 2.0, 3)
        tab = ItemGroupsTab(USER)
        self.assertIsNotNone(self._delete_button(tab, a))
        names = [tab.table.item(r, 0).text() for r in range(tab.table.rowCount())]
        self.assertNotIn(P.get_variant_group_by_id(v)["name"], names, "variant groups are not in the alias list")
        tab.set_kind("variant")
        self.assertIsNotNone(self._delete_button(tab, v))
        seen, orig = _answer(QMessageBox.StandardButton.Yes)
        try:
            self._delete_button(tab, v).click()
        finally:
            _restore(orig)
        self.assertIn("Delete the variant group", seen[0])
        self.assertIsNone(P.get_variant_group_by_id(v))
        self.assertIsNone(self._delete_button(tab, v))
        self.assertIn("Deleted the variant group", tab.status.text())

    def test_saying_no_deletes_nothing(self):
        a = P.add_alias_group(_name("TN"), 1.0, 2.0)
        tab = ItemGroupsTab(USER)
        seen, orig = _answer(QMessageBox.StandardButton.No)
        try:
            self._delete_button(tab, a).click()
        finally:
            _restore(orig)
        self.assertIsNotNone(P.get_alias_group_by_id(a))
        self.assertEqual(tab.status.text(), "")

    def test_a_variant_group_used_by_a_case_stays_and_the_tab_says_why(self):
        vg, _c = VariantGroupOfACase()._group_with_case()
        tab = ItemGroupsTab(USER)
        tab.set_kind("variant")
        seen, orig = _answer(QMessageBox.StandardButton.Yes)
        try:
            self._delete_button(tab, vg).click()
        finally:
            _restore(orig)
        self.assertIn("Open the case", seen[0])
        self.assertIsNotNone(P.get_variant_group_by_id(vg))
        self.assertIsNotNone(self._delete_button(tab, vg))

    def test_search_filters_and_an_empty_result_says_so(self):
        tag = _bc()
        P.add_alias_group(f"JUICE {tag}", 1.0, 2.0)
        tab = ItemGroupsTab(USER)
        tab.search.setText(f"juice {tag}")
        tab.run_search()
        self.assertEqual(tab.table.rowCount(), 1)
        tab.search.setText("zzzz-nothing")
        tab.run_search()
        self.assertEqual(tab.table.rowCount(), 0)
        self.assertIn("No alias groups match", tab.empty.text())

    def test_every_alias_group_shows_a_dash_for_stock(self):
        a = P.add_alias_group(_name("TD"), 1.5, 2.5)
        tab = ItemGroupsTab(USER)
        tab.search.setText(P.get_alias_group_by_id(a)["name"])
        tab.run_search()
        for r in range(tab.table.rowCount()):
            if tab.table.item(r, 0).data(Qt.ItemDataRole.UserRole) == a:
                self.assertEqual(tab.table.item(r, 4).text(), "—")
                return
        self.fail("group not listed")


class ItemGroupsPaging(unittest.TestCase):
    """The list is paged in the database (50 a page), searches from page 1, and the X button clears
    the search and reloads, like the Products tab."""

    @classmethod
    def setUpClass(cls):
        cls.tag = _bc()
        for i in range(120):
            P.add_alias_group(f"PAGED {cls.tag} {i:03d}", 1.0, 2.0)

    def _tab(self, search=None):
        tab = ItemGroupsTab(USER)
        tab.search.setText(self.tag if search is None else search)
        tab.run_search()
        return tab

    def _names(self, tab):
        return [tab.table.item(r, 0).text() for r in range(tab.table.rowCount())]

    def test_the_database_returns_one_page_at_a_time_in_name_order(self):
        self.assertEqual(P.count_item_groups("alias", self.tag), 120)
        p1 = P.list_item_groups("alias", self.tag, limit=50, offset=0)
        p2 = P.list_item_groups("alias", self.tag, limit=50, offset=50)
        p3 = P.list_item_groups("alias", self.tag, limit=50, offset=100)
        self.assertEqual((len(p1), len(p2), len(p3)), (50, 50, 20))
        names = [g["name"] for g in p1 + p2 + p3]
        self.assertEqual(names, sorted(names))
        self.assertEqual(len(set(names)), 120, "no group appears on two pages")
        self.assertEqual(len(P.list_item_groups("alias", self.tag)), 120, "no limit still means all of them")
        self.assertEqual(P.count_item_groups("alias", "no such group anywhere"), 0)

    def test_the_tab_shows_50_rows_and_pages_through_the_rest(self):
        tab = self._tab()
        self.assertEqual(tab.table.rowCount(), 50)
        self.assertEqual(tab.page_label.text(), "Page 1 of 3  (120 groups match)")
        self.assertFalse(tab.prev_btn.isEnabled())
        self.assertTrue(tab.next_btn.isEnabled())
        first = self._names(tab)
        tab.next_btn.click()
        self.assertEqual((tab.table.rowCount(), tab.page_label.text()), (50, "Page 2 of 3  (120 groups match)"))
        self.assertTrue(tab.prev_btn.isEnabled() and tab.next_btn.isEnabled())
        self.assertFalse(set(first) & set(self._names(tab)))
        tab.next_btn.click()
        self.assertEqual(tab.table.rowCount(), 20)
        self.assertFalse(tab.next_btn.isEnabled())
        tab.prev_btn.click()
        self.assertEqual(tab.page_label.text(), "Page 2 of 3  (120 groups match)")

    def test_a_new_search_goes_back_to_page_one(self):
        tab = self._tab()
        tab.next_btn.click(); tab.next_btn.click()
        tab.search.setText(f"{self.tag} 00")
        tab.run_search()
        self.assertEqual(tab.page_label.text()[:9], "Page 1 of")
        self.assertEqual(tab.table.rowCount(), 10)

    def test_switching_between_alias_and_variant_goes_back_to_page_one(self):
        tab = self._tab()
        tab.next_btn.click()
        tab.set_kind("variant")
        tab.set_kind("alias")
        self.assertTrue(tab.page_label.text().startswith("Page 1 of"))

    def test_typing_searches_after_a_pause_and_enter_searches_at_once(self):
        tab = self._tab(search="")
        tab.search.setText(f"{self.tag} 119")
        self.assertGreater(tab.table.rowCount(), 1, "not yet: the list waits for a pause in typing")
        QTest.qWait(SEARCH_DELAY_MS + 200)
        self.assertEqual(tab.table.rowCount(), 1)
        self.assertEqual(tab.page_label.text(), "Page 1 of 1  (1 group matches)")
        tab.search.setText(f"{self.tag} 118")
        QTest.keyClick(tab.search, Qt.Key.Key_Return)
        self.assertEqual(self._names(tab), [f"PAGED {self.tag} 118"])

    def test_the_x_button_clears_the_search_and_reloads_from_page_one(self):
        tab = self._tab()
        tab.next_btn.click()
        late = P.add_alias_group(f"AAA ADDED AFTER {self.tag}", 1.0, 2.0)       # made elsewhere meanwhile
        tab.clear_btn.click()
        self.assertEqual(tab.search.text(), "")
        self.assertTrue(tab.page_label.text().startswith("Page 1 of"))
        self.assertEqual(tab.status.text(), "")
        self.assertIn(P.get_alias_group_by_id(late)["name"], self._names(tab), "the clear also reloaded the list")

    def test_clear_cancels_a_pending_search(self):
        tab = self._tab(search="")
        tab.search.setText("zzz-typed-then-cleared")
        tab.clear_btn.click()
        QTest.qWait(SEARCH_DELAY_MS + 200)
        self.assertEqual(tab.search.text(), "")
        self.assertGreater(tab.table.rowCount(), 0)

    def test_refresh_keeps_the_page_and_picks_up_changes_made_elsewhere(self):
        tab = self._tab()
        tab.next_btn.click()
        extra = P.add_alias_group(f"PAGED {self.tag} 999", 1.0, 2.0)
        tab.refresh()
        self.assertTrue(tab.page_label.text().startswith("Page 2 of 3  (121 groups match)"))
        P.delete_alias_group(extra)

    def test_deleting_the_last_row_of_the_last_page_steps_back_a_page(self):
        tag = _bc()
        for i in range(51):
            P.add_alias_group(f"LASTROW {tag} {i:02d}", 1.0, 2.0)
        tab = self._tab(search=tag)
        tab.next_btn.click()
        self.assertEqual(tab.table.rowCount(), 1)
        seen, orig = _answer(QMessageBox.StandardButton.Yes)
        try:
            tab.table.cellWidget(0, 5).click()
        finally:
            _restore(orig)
        self.assertEqual((tab.table.rowCount(), tab.page_label.text()), (50, "Page 1 of 1  (50 groups match)"))
        self.assertFalse(tab.next_btn.isEnabled() or tab.prev_btn.isEnabled())

    def test_the_counts_read_properly(self):
        from ui.supervisor.item_groups_tab import _count_text
        self.assertEqual(_count_text(0, False), "0 groups")
        self.assertEqual(_count_text(1, False), "1 group")
        self.assertEqual(_count_text(1, True), "1 group matches")
        self.assertEqual(_count_text(12, True), "12 groups match")


if __name__ == "__main__":
    unittest.main()
