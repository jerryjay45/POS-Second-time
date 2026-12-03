"""
Editing a group member in the product dialog: the cost and price it shows are its GROUP's, so the
edit is compared with those. (It used to be compared with the member's own columns, which are not
kept in step, so an edit that matched the stale value, such as 48 -> 50 on one member and then back
to 48 on another, changed nothing and was lost silently.)

Run from the project folder:   python -m unittest tests.test_group_price_sync -v
"""
import os
import sys
import tempfile
import unittest

_TMP = tempfile.mkdtemp(prefix="pos_gsync_")
os.environ["MERCHANTPOS_HOME"] = _TMP
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.makedirs(os.path.join(_TMP, "data"), exist_ok=True)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PyQt6.QtWidgets import QApplication, QMessageBox                    # noqa: E402
_app = QApplication.instance() or QApplication([])

from core import init_all_databases                                      # noqa: E402
init_all_databases()
from core import db_config as C, db_products as P                        # noqa: E402
from ui.supervisor.product_dialog import ProductDialog                   # noqa: E402

QMessageBox.information = QMessageBox.warning = QMessageBox.critical = QMessageBox.question = \
    staticmethod(lambda *a, **k: QMessageBox.StandardButton.Ok)
USER = {"id": 1, "role": "supervisor", "full_name": "T"}
_n = [0]


def _tag():
    _n[0] += 1
    return f"GS{_n[0]:04d}"


def _family(kind):
    """A group at 48.00 with two members (each with its own 48.00 columns) and a case of the first."""
    t = _tag()
    if kind == "variant":
        g = P.add_variant_group(f"{t} GROUP", 48.0, 48.0, 100)
        key = "variant_group_id"
    else:
        g = P.add_alias_group(f"{t} GROUP", 48.0, 48.0)
        key = "alias_group_id"
    mk = lambda n: P.save_product(None, dict(barcode=f"{t}{n}", name=f"{t} {n}", cost=48.0, selling_price=48.0,
                                             gct_applicable=1, **{key: g}))["id"]
    a, b = mk("A"), mk("B")
    case = P.save_product(a, {}, {"kind": "add_case", "units": 2, "case_barcode": f"{t}C", "case_name": f"{t} CASE",
                                  "case_price_mode": "markup"})["created_id"]
    return g, a, b, case


def _edit(pid, cost):
    d = ProductDialog(USER, editing_id=pid)
    d.f_cost[1].setText(str(cost))
    d._save()
    return d


class AnEditThatMatchesAStaleOwnValue(unittest.TestCase):
    def setUp(self):
        C.set("case_profit_pct", "0.10")

    def _check(self, kind):
        get = P.get_variant_group_by_id if kind == "variant" else P.get_alias_group_by_id
        g, a, b, case = _family(kind)
        self.assertEqual(P.get_product_by_id(case)["cost"], 96.00)
        _edit(a, 50)                                                  # 48 -> 50 on one member
        self.assertEqual(get(g)["cost"], 50.0)
        self.assertEqual(P.get_product_by_id(case)["cost"], 100.00)
        self.assertEqual(P.get_product_by_id(b)["cost"], 48.0, "B's own column is stale, still 48")
        d = _edit(b, 48)                                              # and back to 48 on ANOTHER member
        self.assertEqual(d.result(), 1)
        self.assertEqual(get(g)["cost"], 48.0, "the edit must reach the group")
        self.assertEqual(P.get_product_by_id(b)["effective_cost"], 48.0)
        self.assertEqual((P.get_product_by_id(case)["cost"], P.get_product_by_id(case)["selling_price"]), (96.00, 105.60))

    def test_variant_group(self):
        self._check("variant")

    def test_alias_group(self):
        self._check("alias")

    def test_saving_without_changing_anything_still_leaves_the_group_alone(self):
        g, a, b, case = _family("variant")
        _edit(a, 50)
        d = ProductDialog(USER, editing_id=b)                         # shows 50, saved as shown
        d._save()
        self.assertEqual(P.get_variant_group_by_id(g)["cost"], 50.0)
        self.assertEqual(P.get_product_by_id(case)["cost"], 100.00)

    def test_a_standalone_product_is_unaffected(self):
        t = _tag()
        pid = P.add_product(f"{t}S", f"{t} SOLO", 1.0, 1.8)
        d = _edit(pid, 2)
        self.assertEqual(d.result(), 1)
        self.assertEqual(P.get_product_by_id(pid)["cost"], 2.0)


if __name__ == "__main__":
    unittest.main()
