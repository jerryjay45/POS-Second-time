"""
The last round of fixes: readable confirmation boxes, tick boxes that show, a Price column in the group
product list, a searchable group picker for cases, role tags + refresh in Reports, and the Products
tab's filter.

Run from the project folder:   python -m unittest tests.test_final_fixes -v
"""
import os
import sys
import tempfile
import unittest
from collections import Counter

_TMP = tempfile.mkdtemp(prefix="pos_final_")
os.environ["MERCHANTPOS_HOME"] = _TMP
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.makedirs(os.path.join(_TMP, "data"), exist_ok=True)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PyQt6.QtCore import Qt                                              # noqa: E402
from PyQt6.QtGui import QColor, QPalette                                 # noqa: E402
from PyQt6.QtWidgets import QApplication, QLabel, QMessageBox, QPushButton, QWidget   # noqa: E402
_app = QApplication.instance() or QApplication([])

from core import init_all_databases                                      # noqa: E402
init_all_databases()
from core import db_products as P, db_users as U                         # noqa: E402
from ui.shared.msgbox_style import install_message_box_style, message_box_style   # noqa: E402
install_message_box_style(_app)

USER = {"id": 1, "role": "manager", "full_name": "M"}
_n = [0]


def _tag():
    _n[0] += 1
    return f"FX{_n[0]:04d}"


def _lum(rgb):
    def ch(v):
        v /= 255
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
    r, g, b = rgb
    return 0.2126 * ch(r) + 0.7152 * ch(g) + 0.0722 * ch(b)


def _contrast(widget, inside=None) -> float:
    """WCAG contrast between a widget's background (its commonest colour) and its text (the pixel
    furthest from the background): 1 = invisible, 21 = black on white. A widget with a transparent
    background must be measured `inside` the window it is drawn in, as the person sees it."""
    if inside is None:
        img = widget.grab().toImage()
    else:
        top_left = widget.mapTo(inside, widget.rect().topLeft())
        img = inside.grab().toImage().copy(top_left.x(), top_left.y(), widget.width(), widget.height())
    m = 5                       # leave out the rounded corners, where the dialog behind shows through
    px = [QColor(img.pixel(x, y)).getRgb()[:3]
          for x in range(m, img.width() - m) for y in range(m, img.height() - m)]
    bg = Counter(px).most_common(1)[0][0]
    fg = max(px, key=lambda c: abs(_lum(c) - _lum(bg)))
    hi, lo = max(_lum(bg), _lum(fg)), min(_lum(bg), _lum(fg))
    return (hi + 0.05) / (lo + 0.05)


# ─────────────────────────────────────────────────────────────────────────────

class ConfirmationBoxesAreReadable(unittest.TestCase):
    def setUp(self):
        # a dark desktop theme (white text on dark), the way the program is used on Linux / KDE
        self._saved_palette = QApplication.palette()
        pal = QPalette()
        for role, col in ((QPalette.ColorRole.Window, "#333333"), (QPalette.ColorRole.WindowText, "#ffffff"),
                          (QPalette.ColorRole.Button, "#4a4a4a"), (QPalette.ColorRole.ButtonText, "#ffffff"),
                          (QPalette.ColorRole.Text, "#ffffff"), (QPalette.ColorRole.Base, "#2b2b2b")):
            pal.setColor(role, QColor(col))
        QApplication.setPalette(pal)

    def tearDown(self):
        QApplication.setPalette(self._saved_palette)

    def _box(self):
        tab = QWidget()
        tab.setStyleSheet("background:#F5F0E8;")           # a tab's rule with no selector: it cascades
        box = QMessageBox(tab)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle("Delete alias group")
        box.setText("Delete the alias group DRINKS?\n\n4 products in it will become ordinary products.")
        box.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        box.setDefaultButton(QMessageBox.StandardButton.No)
        box._tab = tab
        box.show()
        _app.processEvents()
        return box

    def test_the_buttons_and_the_text_can_be_read(self):
        box = self._box()
        for b in box.findChildren(QPushButton):
            self.assertGreaterEqual(_contrast(b), 4.5, f"the {b.text()!r} button")
        labels = [l for l in box.findChildren(QLabel) if l.text().startswith("Delete the alias")]
        self.assertGreaterEqual(_contrast(labels[0], inside=box), 4.5)
        box.close()

    def test_every_kind_of_box_gets_it_not_just_this_one(self):
        for kind in (QMessageBox.Icon.Information, QMessageBox.Icon.Question, QMessageBox.Icon.Critical):
            parent = QWidget()                      # keep it: a box dies with its parent
            box = QMessageBox(parent)
            box.setIcon(kind); box.setText("x")
            box.show(); _app.processEvents()
            self.assertEqual(box.styleSheet().strip(), message_box_style().strip())
            box.close()

    def test_it_is_installed_when_the_program_starts(self):
        src = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "main.py")).read()
        self.assertIn("install_message_box_style(app)", src)


class TickBoxesShow(unittest.TestCase):
    def test_an_unticked_box_is_drawn(self):
        from ui.supervisor.group_form_dialog import GroupFormDialog
        tag = _tag()
        for i in range(3):
            P.add_product(f"{tag}{i}", f"{tag} ITEM {i}", 1.0, 2.0)
        d = GroupFormDialog("alias", None, USER)
        d.search.setText(tag)
        d.reload_products()
        d.resize(860, 640); d.show(); _app.processEvents()
        self.assertGreaterEqual(d.table.rowCount(), 3)
        item = d.table.item(0, 0)
        self.assertEqual(item.checkState(), Qt.CheckState.Unchecked)
        rect = d.table.visualItemRect(item)
        img = d.table.viewport().grab().toImage().copy(rect.left(), rect.top(), 40, rect.height())
        from ui.shared import theme
        border = QColor(theme.BORDER).getRgb()[:3]
        near = sum(1 for x in range(img.width()) for y in range(img.height())
                   if all(abs(a - b) < 14 for a, b in zip(QColor(img.pixel(x, y)).getRgb()[:3], border)))
        self.assertGreaterEqual(near, 20, "the box outline should be on screen")

    def test_a_ticked_box_shows_a_check_mark_in_the_accent_colour(self):
        from ui.supervisor.group_form_dialog import GroupFormDialog
        tag = _tag()
        P.add_product(f"{tag}0", f"{tag} ITEM", 1.0, 2.0)
        d = GroupFormDialog("alias", None, USER)
        d.search.setText(tag); d.reload_products()
        d.table.item(0, 0).setCheckState(Qt.CheckState.Checked)
        d.resize(860, 640); d.show(); _app.processEvents()
        rect = d.table.visualItemRect(d.table.item(0, 0))
        img = d.table.viewport().grab().toImage().copy(rect.left(), rect.top(), 40, rect.height())
        from ui.shared import theme
        amber = QColor(theme.AMBER).getRgb()[:3]
        near = sum(1 for x in range(img.width()) for y in range(img.height())
                   if all(abs(a - b) < 20 for a, b in zip(QColor(img.pixel(x, y)).getRgb()[:3], amber)))
        self.assertGreaterEqual(near, 40)

    def test_the_other_checkable_tables_carry_the_same_style(self):
        from ui.shared.checkbox import table_checkbox_style
        from ui.manager.backup_tab import _table_css
        self.assertIn("QTableWidget::indicator", table_checkbox_style())
        self.assertIn("QTableWidget::indicator:checked", _table_css())
        src = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                "ui", "supervisor", "price_tag_tab.py")).read()
        self.assertIn("table_checkbox_style()", src)


class GroupProductListShowsPrices(unittest.TestCase):
    def test_the_query_returns_the_price_a_product_sells_at_now(self):
        tag = _tag()
        solo = P.add_product(f"{tag}S", f"{tag} SOLO", 3.0, 7.5)
        ag = P.add_alias_group(f"{tag} AG", 4.0, 9.0)
        member = P.save_product(None, dict(barcode=f"{tag}M", name=f"{tag} MEMBER", cost=0, selling_price=0,
                                           gct_applicable=1, alias_group_id=ag))["id"]
        rows = {r["id"]: r for r in P.list_groupable_products("variant", None, tag)}
        self.assertEqual(rows[solo]["price"], 7.5)
        self.assertEqual(rows[member]["price"], 9.0, "a member sells at its group's price")

    def test_the_list_has_a_price_column(self):
        from ui.supervisor.group_form_dialog import GroupFormDialog
        tag = _tag()
        P.add_product(f"{tag}0", f"{tag} ITEM", 10.0, 25.5)
        d = GroupFormDialog("variant", None, USER)
        d.search.setText(tag); d.reload_products()
        heads = [d.table.horizontalHeaderItem(i).text() for i in range(d.table.columnCount())]
        self.assertEqual(heads, ["In group", "Product", "Stock", "Price", "Now in"])
        self.assertEqual(d.table.item(0, 3).text(), "$25.50")


class CaseVariantGroupPicker(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tag = _tag()
        for i in range(120):
            P.add_variant_group(f"{cls.tag} GROUP {i:03d}", 1.0, 2.0, 0)

    def _dialog(self):
        from ui.supervisor.product_dialog import ProductDialog
        d = ProductDialog(USER)
        d.type_case.click()
        d.made_of.setCurrentIndex(2); d._on_made_of_changed()
        return d

    def test_it_is_a_searchable_list_not_a_drop_down(self):
        from ui.shared.searchable_group_combo import SearchableGroupCombo
        c = self._dialog().f_case_variant_group_combo
        self.assertIsInstance(c, SearchableGroupCombo)

    def test_it_loads_one_page_and_says_so(self):
        c = self._dialog().f_case_variant_group_combo
        c._search.setText(self.tag)
        c._refresh_list(self.tag)
        self.assertEqual(c._list.count(), 51)                 # the "none" row + the first 50
        self.assertFalse(c._more_lbl.isHidden())
        self.assertIn("50", c._more_lbl.text())

    def test_typing_narrows_it_and_a_click_chooses_the_group(self):
        d = self._dialog()
        c = d.f_case_variant_group_combo
        c._refresh_list(f"{self.tag} GROUP 117")
        self.assertEqual(c._list.count(), 2)
        self.assertTrue(c._more_lbl.isHidden())
        c._on_item_clicked(c._list.item(1))
        self.assertEqual(P.get_variant_group_by_id(c.selected_id())["name"], f"{self.tag} GROUP 117")

    def test_choosing_only_there_is_no_new_or_delete_in_the_list(self):
        c = self._dialog().f_case_variant_group_combo
        self.assertTrue(c._new_btn.isHidden() and c._del_btn.isHidden())

    def test_the_product_form_pickers_still_create_and_delete(self):
        from ui.shared.searchable_group_combo import SearchableGroupCombo
        c = SearchableGroupCombo("variant")
        self.assertFalse(c._new_btn.isHidden() or c._del_btn.isHidden())

    def test_a_saved_case_of_a_group_shows_its_group_again(self):
        from ui.supervisor.product_dialog import ProductDialog
        vg = P.add_variant_group(f"{_tag()} SAVED", 1.0, 2.0, 10)
        case = P.save_product(None, dict(barcode=f"{_tag()}C", name=f"{_tag()} MIX", cost=0, selling_price=0,
                                         gct_applicable=1),
                              {"kind": "add_group_case", "variant_group_id": vg, "units": 6,
                               "case_barcode": f"{_tag()}K", "case_name": f"{_tag()} MIX 6",
                               "case_price_mode": "markup"})["created_id"]
        d = ProductDialog(USER, editing_id=case)
        self.assertEqual(d.f_case_variant_group_combo.selected_id(), vg)


class ReportsUsersListHasRoleTags(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from ui.supervisor.supervisor_window import SupervisorWindow
        cls.tag = _tag()
        cls.sup = U.add_user(f"{cls.tag} Sup", f"{cls.tag}s", "pass1234", "supervisor")
        cls.cash = U.add_user(f"{cls.tag} Cash", f"{cls.tag}c", "pass1234", "cashier")
        cls.mgr = U.add_user(f"{cls.tag} Boss", f"{cls.tag}m", "pass1234", "manager")
        cls.win = SupervisorWindow(U.get_user_by_id(cls.sup))

    def _rows(self):
        t = self.win.rpt_cashier_list
        return {t.item(r, 0).text(): t.item(r, 1).text() for r in range(t.rowCount())}

    def test_every_name_has_its_role_beside_it(self):
        self.win.rpt_cashier_search.setText("")
        rows = self._rows()
        names = {n.upper(): role for n, role in rows.items()}          # names may be stored in capitals
        self.assertEqual(names[f"{self.tag.upper()} CASH"], "CASHIER")
        self.assertEqual(names[f"{self.tag.upper()} SUP"], "SUPERVISOR")
        self.assertEqual(names[f"{self.tag.upper()} BOSS"], "MANAGER")

    def test_the_search_finds_by_role_too(self):
        self.win.rpt_cashier_search.setText("manager")
        self.assertTrue(self._rows() and set(self._rows().values()) == {"MANAGER"})
        self.win.rpt_cashier_search.setText("")

    def test_refresh_picks_up_a_new_user_and_keeps_the_search_and_selection(self):
        w = self.win
        w.rpt_cashier_search.setText(self.tag)
        t = w.rpt_cashier_list
        t.selectRow(0)
        chosen = w._rpt_selected_cashier_id
        late = U.add_user(f"{self.tag} Late", f"{self.tag}l", "pass1234", "cashier")
        self.assertNotIn(late, [t.item(r, 0).data(Qt.ItemDataRole.UserRole) for r in range(t.rowCount())])
        w.rpt_users_refresh_btn.click()
        ids = [t.item(r, 0).data(Qt.ItemDataRole.UserRole) for r in range(t.rowCount())]
        self.assertIn(late, ids)
        self.assertEqual(w.rpt_cashier_search.text(), self.tag, "the search stays")
        self.assertEqual(w._rpt_selected_cashier_id, chosen)
        self.assertEqual(t.item(t.currentRow(), 0).data(Qt.ItemDataRole.UserRole), chosen, "and so does the highlight")
        w.rpt_cashier_search.setText("")


class ProductListFilters(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        t = cls.tag = _tag()
        mk = lambda n, **f: P.save_product(None, dict(barcode=f"{t}{n}", name=f"{t} {n}", gct_applicable=f.pop("gct", 1),
                                                      cost=f.pop("cost", 1.0), selling_price=f.pop("price", 2.0), **f))["id"]
        cls.plain = mk("PLAIN")                                    # GCT, in no group
        cls.nogct = mk("NOGCT", gct=0)
        cls.empty = mk("EMPTY", cost=0.0, price=0.0)               # no cost, no price
        cls.single = mk("SINGLE")
        cls.case = P.save_product(cls.single, {}, {"kind": "add_case", "units": 6, "case_barcode": f"{t}CASE",
                                                   "case_name": f"{t} CASE", "case_price_mode": "markup"})["created_id"]
        ag = P.add_alias_group(f"{t} AG", 1.0, 2.0)
        vg = P.add_variant_group(f"{t} VG", 1.0, 2.0, 0)             # shared stock 0
        cls.alias = mk("ALIAS", alias_group_id=ag)
        cls.variant = mk("VARIANT", variant_group_id=vg)
        cls.stocked = mk("STOCKED")
        P.adjust_stock(cls.stocked, 5, "Restock")

    def _ids(self, key):
        return {p["id"] for p in P.get_products(search=self.tag, limit=100, filter_key=key)}

    def test_each_filter_shows_the_right_products(self):
        s = self
        every = {s.plain, s.nogct, s.empty, s.single, s.case, s.alias, s.variant, s.stocked}
        self.assertEqual(self._ids("all"), every)
        self.assertEqual(self._ids("gct"), every - {s.nogct})
        self.assertEqual(self._ids("no_gct"), {s.nogct})
        self.assertEqual(self._ids("cases"), {s.case})
        self.assertEqual(self._ids("not_cases"), every - {s.case})
        self.assertEqual(self._ids("has_case"), {s.single})
        self.assertEqual(self._ids("alias"), {s.alias})
        self.assertEqual(self._ids("variant"), {s.variant})
        self.assertEqual(self._ids("no_group"), every - {s.case, s.alias, s.variant})
        self.assertEqual(self._ids("out_of_stock"), every - {s.case, s.stocked})
        self.assertEqual(self._ids("no_cost"), {s.empty})
        self.assertEqual(self._ids("no_price"), {s.empty})

    def test_the_count_for_paging_agrees_with_the_list(self):
        for key, _label in P.PRODUCT_FILTERS:
            self.assertEqual(P.count_products(search=self.tag, filter_key=key), len(self._ids(key)), key)

    def test_a_filter_and_a_search_work_together(self):
        got = {p["id"] for p in P.get_products(search=f"{self.tag} NO", limit=100, filter_key="no_gct")}
        self.assertEqual(got, {self.nogct})
        self.assertEqual(P.get_products(search=f"{self.tag} ALIAS", filter_key="cases"), [])

    def test_an_unknown_filter_is_refused(self):
        with self.assertRaises(ValueError):
            P.get_products(filter_key="nonsense")

    def test_the_products_tab_filters_and_pages_with_it(self):
        from ui.supervisor.supervisor_window import SupervisorWindow
        win = SupervisorWindow(U.get_user_by_id(U.add_user(f"{_tag()} V", f"{_tag()}v", "pass1234", "supervisor")))
        page = win._build_products_tab()           # keep the page alive: the widgets live in it
        keys = [win.product_filter.itemData(i) for i in range(win.product_filter.count())]
        self.assertEqual(keys, [k for k, _ in P.PRODUCT_FILTERS])
        win.product_search.setText(self.tag)
        win._search_products()
        self.assertEqual(win.product_table.rowCount(), 8)
        win.product_filter.setCurrentIndex(keys.index("cases"))
        self.assertEqual(win.product_table.rowCount(), 1)
        self.assertEqual(win.product_table.item(0, 0).text(), f"{self.tag} CASE")
        self.assertIn("1 product  ·  Cases", win._pg_label.text())
        self.assertIn("font-weight:600", win.product_filter.styleSheet(), "a filter that is on looks different")
        win.product_filter.setCurrentIndex(keys.index("gct"))
        self.assertEqual(win.product_table.rowCount(), 7)
        win.product_filter.setCurrentIndex(0)
        self.assertEqual(win.product_table.rowCount(), 8)
        self.assertNotIn("·", win._pg_label.text())


if __name__ == "__main__":
    unittest.main()
