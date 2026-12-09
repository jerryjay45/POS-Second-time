"""
The cashier's Code / Name / Hybrid search. Needs no screen and no PyQt6.

Run from the project folder:   python -m unittest tests.test_cashier_search -v
"""
import os
import sys
import tempfile
import unittest

_TMP = tempfile.mkdtemp(prefix="pos_search_")
os.environ["MERCHANTPOS_HOME"] = _TMP
os.makedirs(os.path.join(_TMP, "data"), exist_ok=True)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import init_all_databases                            # noqa: E402
init_all_databases()
from core import db_products as P, cashier_prefs as CP         # noqa: E402


class CashierSearchTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        if not P.get_product_by_barcode("750100"):
            P.add_product("750100", "COLA 330ML", 1.0, 2.0)
            P.add_product("750101", "COLA 2L", 2.0, 4.0)
            P.add_product("AB1", "SOAP 750100 PACK", 1.0, 2.0)

    def search(self, text, mode):
        exact, found = P.cashier_search(text, mode)
        return (exact["barcode"] if exact else None), sorted(p["barcode"] for p in found)

    def test_exact_barcode(self):
        self.assertEqual(self.search("750100", "code"), ("750100", []))
        self.assertEqual(self.search("750100", "hybrid"), ("750100", []))

    def test_code_never_searches(self):
        self.assertEqual(self.search("cola", "code"), (None, []))
        self.assertEqual(self.search("7501", "code"), (None, []))

    def test_name_never_reads_a_barcode(self):
        # long (FTS) and short (LIKE) terms
        self.assertEqual(self.search("750100", "name"), (None, ["AB1"]))
        self.assertEqual(self.search("75", "name"), (None, ["AB1"]))
        self.assertEqual(self.search("cola", "name"), (None, ["750100", "750101"]))
        self.assertEqual(self.search("co", "name"), (None, ["750100", "750101"]))

    def test_hybrid_searches_barcodes_and_names(self):
        self.assertEqual(self.search("7501", "hybrid"), (None, ["750100", "750101", "AB1"]))
        self.assertEqual(self.search("cola", "hybrid"), (None, ["750100", "750101"]))


class PackLabelTests(unittest.TestCase):

    def labels(self, text):
        return {p["barcode"]: p["pack_label"] for p in P.cashier_search(text, "name")[1]}

    def test_case_single_and_regular(self):
        single = P.add_product("PK1", "JUICE CAN", 1.0, 2.0)
        P.add_product("PK2", "JUICE CASE", 20.0, 30.0, is_case=True, case_qty=24,
                      case_product_id=single)
        P.add_product("PK3", "JUICE BOTTLE", 1.0, 2.0)
        self.assertEqual(self.labels("juice"),
                         {"PK1": "SINGLE", "PK2": "CASE x24", "PK3": ""})

    def test_case_of_a_whole_variant_group(self):
        group = P.add_variant_group("PUNCH", 1.0, 2.0)
        P.add_product("PK4", "PUNCH RED", 1.0, 2.0, variant_group_id=group)
        P.add_product("PK5", "PUNCH MIXED CASE", 10.0, 15.0, is_case=True, case_qty=12,
                      case_variant_group_id=group)
        self.assertEqual(self.labels("punch"), {"PK4": "SINGLE", "PK5": "CASE x12"})


class SearchAndSelectTests(unittest.TestCase):

    def test_words_in_any_order(self):
        P.add_product("WO1", "SODA DIET 2L", 1.0, 2.0)
        for text in ("soda 2l", "2l soda", "diet so"):
            self.assertEqual([p["barcode"] for p in P.cashier_search(text, "name")[1]], ["WO1"])
        self.assertEqual(P.cashier_search("soda 5l", "name")[1], [])

    def test_case_sits_after_its_single_and_shares_stock(self):
        single = P.add_product("FM1", "MALT ZED BOTTLE", 1.0, 2.0, stock=50)
        P.add_product("FM2", "MALT MIDDLE", 1.0, 2.0, stock=3)
        P.add_product("FM3", "MALT A CASE", 20.0, 30.0, is_case=True, case_qty=24,
                      case_product_id=single)
        found = P.cashier_search("malt", "name")[1]
        self.assertEqual([p["barcode"] for p in found], ["FM1", "FM3", "FM2"])
        self.assertEqual([p["sell_stock"] for p in found], [50, 2, 3])

    def test_line_name(self):
        self.assertEqual(P.line_name({"name": "COLA", "pack_label": "CASE x24"}),
                         "COLA [CASE x24]")
        self.assertEqual(P.line_name({"name": "BREAD"}), "BREAD")


class CashierPrefsTests(unittest.TestCase):

    def test_defaults(self):
        self.assertEqual(CP.load(900), {"search_mode": "hybrid", "after_add": "keep",
                                        "return_mode": "hybrid", "print_receipt": "default"})

    def test_each_cashier_has_their_own(self):
        CP.save(901, search_mode="name")
        self.assertEqual(CP.load(901)["search_mode"], "name")
        self.assertEqual(CP.load(902)["search_mode"], "hybrid")

    def test_starting_mode(self):
        CP.save(903, search_mode="name")
        self.assertEqual(CP.starting_mode(CP.load(903)), "name")
        CP.save(903, after_add="return", return_mode="code")
        self.assertEqual(CP.starting_mode(CP.load(903)), "code")

    def test_bad_value_is_refused(self):
        with self.assertRaises(ValueError):
            CP.save(904, search_mode="nope")


if __name__ == "__main__":
    unittest.main()
