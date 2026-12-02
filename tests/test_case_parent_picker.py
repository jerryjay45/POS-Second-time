"""
The Case Item "Parent Single Product" picker: it may now choose a variant-group member (the case then
takes the group's cost and stock), and what it leaves out is decided in the database query, so a long
run of excluded products can no longer hide every valid one behind it.

Run from the project folder:   python -m unittest tests.test_case_parent_picker -v
"""
import os
import sys
import tempfile
import unittest

_TMP = tempfile.mkdtemp(prefix="pos_picker_")
os.environ["MERCHANTPOS_HOME"] = _TMP
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.makedirs(os.path.join(_TMP, "data"), exist_ok=True)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PyQt6.QtWidgets import QApplication, QMessageBox                    # noqa: E402
_app = QApplication.instance() or QApplication([])

from core import init_all_databases                                      # noqa: E402
init_all_databases()
from core import db_config as C, db_products as P                        # noqa: E402
from ui.shared.searchable_product_combo import SearchableProductCombo    # noqa: E402
from ui.supervisor.product_dialog import ProductDialog                   # noqa: E402

QMessageBox.information = QMessageBox.warning = QMessageBox.critical = QMessageBox.question = \
    staticmethod(lambda *a, **k: QMessageBox.StandardButton.Ok)
USER = {"id": 1, "role": "supervisor", "full_name": "T"}
_n = [0]


def _bc():
    _n[0] += 1
    return f"PK{_n[0]:05d}"


def _crowded(tag, members=60, singles=3):
    """A variant group of many flavours whose names sort BEFORE a few ordinary singles."""
    vg = P.add_variant_group(f"{tag} FLAVOURS", 1.00, 1.80, 100)
    for i in range(members):
        P.save_product(None, dict(barcode=_bc(), name=f"{tag} A{i:02d}", cost=0, selling_price=0,
                                  gct_applicable=1, variant_group_id=vg))
    ones = [P.add_product(_bc(), f"{tag} Z SINGLE {i}", 1.00, 1.80) for i in range(singles)]
    return vg, ones


def _search(combo, text):
    combo._search.setText(text)
    combo._run_search()
    return [combo._list.item(i).text() for i in range(combo._list.count())][1:]      # minus the None row


class TheQueryDoesTheExcluding(unittest.TestCase):
    def test_excluded_products_never_take_up_the_page(self):
        tag = f"QA{_bc()}"
        vg, ones = _crowded(tag)
        got = P.get_products(search=tag, limit=50, exclude_variant_members=True)
        self.assertEqual(sorted(p["id"] for p in got), sorted(ones))
        self.assertEqual(len(P.get_products(search=tag, limit=50)), 50, "without it the first 50 are all members")

    def test_a_case_and_the_product_itself_can_be_left_out_too(self):
        tag = f"QB{_bc()}"
        single = P.add_product(_bc(), f"{tag} SINGLE", 1.0, 1.8)
        case = P.save_product(single, {}, {"kind": "add_case", "units": 6, "case_barcode": _bc(),
                                           "case_name": f"{tag} CASE", "case_price_mode": "markup"})["created_id"]
        other = P.add_product(_bc(), f"{tag} OTHER", 1.0, 1.8)
        ids = [p["id"] for p in P.get_products(search=tag, exclude_cases=True, exclude_id=single)]
        self.assertEqual(ids, [other])
        self.assertIn(case, [p["id"] for p in P.get_products(search=tag)])


class ThePicker(unittest.TestCase):
    def test_the_old_behaviour_no_longer_hides_valid_products(self):
        tag = f"QC{_bc()}"
        _crowded(tag)
        c = SearchableProductCombo()                       # members excluded, as before
        self.assertEqual(len(_search(c, tag)), 3)
        self.assertEqual(c._hint.text(), "3 results")

    def test_it_can_offer_variant_members_and_says_which_group(self):
        tag = f"QD{_bc()}"
        _crowded(tag)
        c = SearchableProductCombo(exclude_variant_members=False)
        rows = _search(c, f"{tag} A07")
        self.assertEqual(len(rows), 1)
        self.assertIn(f"in group {tag} FLAVOURS", rows[0])
        self.assertIn("$1.00", rows[0], "it shows the group's cost, not the member's own 0.00")

    def test_it_still_leaves_out_the_product_being_edited_and_other_cases(self):
        tag = f"QE{_bc()}"
        me = P.add_product(_bc(), f"{tag} ME", 1.0, 1.8)
        P.save_product(me, {}, {"kind": "add_case", "units": 6, "case_barcode": _bc(),
                                "case_name": f"{tag} CASE", "case_price_mode": "markup"})
        P.add_product(_bc(), f"{tag} OTHER", 1.0, 1.8)
        c = SearchableProductCombo(exclude_variant_members=False)
        c.exclude_id(me)
        names = _search(c, tag)
        self.assertEqual(len(names), 1)
        self.assertIn("OTHER", names[0])

    def test_quick_keys_still_get_everything(self):
        tag = f"QF{_bc()}"
        vg, ones = _crowded(tag, members=2, singles=1)
        c = SearchableProductCombo(exclude_cases=False, exclude_variant_members=False)
        self.assertEqual(len(_search(c, tag)), 3)


class InTheProductDialog(unittest.TestCase):
    def setUp(self):
        C.set("case_profit_pct", "0.10")

    def _case_dialog(self, member_name, qty=24):
        # names carry the test's own tag: every test module shares one database, and other modules
        # search for words like "cola"
        d = ProductDialog(USER)
        d.f_barcode[1].setText(_bc()); d.f_name[1].setText(member_name.split(" A")[0].split(" PLAIN")[0] + " CASE")
        d.type_case.click()
        d.made_of.setCurrentIndex(1); d._on_made_of_changed()
        d.f_case_qty.setValue(qty)
        d.f_case_parent._search.setText(member_name); d.f_case_parent._run_search()
        return d

    def test_a_variant_member_can_be_picked_as_the_parent(self):
        tag = f"QG{_bc()}"
        vg, _ones = _crowded(tag, members=3, singles=0)
        d = self._case_dialog(f"{tag} A01")
        lst = d.f_case_parent._list
        self.assertEqual(lst.count(), 2)                              # None + the member
        d.f_case_parent._on_item_clicked(lst.item(1))
        self.assertIn(f"in the variant group {tag} FLAVOURS", d.f_case_cost_hint.text())
        self.assertIn("$1.0000 × 24", d.f_case_cost_hint.text())

    def test_the_stock_line_and_restock_use_the_groups_stock(self):
        tag = f"QH{_bc()}"
        vg, _ones = _crowded(tag, members=2, singles=0)
        d = self._case_dialog(f"{tag} A00")
        d.f_case_parent._on_item_clicked(d.f_case_parent._list.item(1))
        self.assertIn(f"Group stock ({tag} FLAVOURS): 100 units", d.case_stock_lbl.text())
        self.assertIn("~4 cases available", d.case_stock_lbl.text())
        d.case_restock_qty.setValue(2)
        d._case_restock_add()
        self.assertEqual(P.get_variant_group_by_id(vg)["stock"], 148)
        self.assertIn("148 units", d.case_stock_lbl.text())
        self.assertIn("the group's stock", d.case_restock_feedback.text())
        d._case_restock_remove()
        self.assertEqual(P.get_variant_group_by_id(vg)["stock"], 100)

    def test_a_plain_parent_still_says_parent_stock(self):
        tag = f"QI{_bc()}"
        single = P.add_product(_bc(), f"{tag} PLAIN", 1.0, 1.8)
        P.adjust_stock(single, 30, "Restock")
        d = self._case_dialog(f"{tag} PLAIN")
        d.f_case_parent._on_item_clicked(d.f_case_parent._list.item(1))
        self.assertIn("Parent stock: 30 units", d.case_stock_lbl.text())

    def test_saving_a_case_of_a_member_takes_the_groups_cost_and_follows_it(self):
        tag = f"QJ{_bc()}"
        vg, _ones = _crowded(tag, members=2, singles=0)
        d = self._case_dialog(f"{tag} A01")
        member = d.f_case_parent._list.item(1).data(0x100)            # Qt.UserRole
        d.f_case_parent._on_item_clicked(d.f_case_parent._list.item(1))
        d._save()
        self.assertEqual(d.result(), 1)
        case = P.get_product_by_barcode(d.f_barcode[1].text())
        self.assertEqual((case["case_product_id"], case["cost"], case["selling_price"]), (member, 24.00, 26.40))
        P.update_variant_group(vg, cost=1.50)
        self.assertEqual(P.get_product_by_id(case["id"])["cost"], 36.00)
        P.decrement_stock(case["id"], 1)
        self.assertEqual(P.get_variant_group_by_id(vg)["stock"], 76)


if __name__ == "__main__":
    unittest.main()
