"""
Cases and singles: the two directions of pricing, the family rules, and that saving a pair is
all-or-nothing.

Run from the project folder:   python -m unittest tests.test_packaging -v

Uses a throwaway data folder (MERCHANTPOS_HOME), so it never touches real data. The numbers in
CaseSinglePricing are the shared examples: the Rust app's tests must give the same answers.
"""
import os
import sqlite3
import sys
import tempfile
import unittest

_TMP = tempfile.mkdtemp(prefix="pos_pack_")
os.environ["MERCHANTPOS_HOME"] = _TMP
os.makedirs(os.path.join(_TMP, "data"), exist_ok=True)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import init_all_databases                       # noqa: E402
init_all_databases()

from core import case_pricing as cp, db_config as C, db_products as P   # noqa: E402

_n = [0]


def _bc():
    _n[0] += 1
    return f"T{_n[0]:05d}"


def product(name="X", cost=1.00, price=1.80, **kw):
    return P.add_product(_bc(), name, cost, price, **kw)


def row(pid):
    return P.get_product_by_id(pid)


def add_single_spec(**kw):
    return {"kind": "add_single", "units": 24, "single_barcode": _bc(), "single_name": "COLA 330ML",
            "single_price_mode": "follow", "single_premium_pct": 20.0, **kw}


def add_case_spec(**kw):
    return {"kind": "add_case", "units": 24, "case_barcode": _bc(), "case_name": "COLA CASE 24",
            "case_price_mode": "markup", **kw}


def case_fields(name="COLA CASE 24", cost=24.00, price=30.00, **kw):
    d = dict(barcode=_bc(), name=name, cost=cost, selling_price=price, gct_applicable=1)
    d.update(kw)
    return d


class CaseSinglePricing(unittest.TestCase):
    """Shared examples (also in tests of the Rust app)."""

    def test_case_from_single(self):
        self.assertEqual(cp.price_case(0, 0, 1.00, 1.80, 24, None, None, 0.10), (24.00, 26.40))
        self.assertEqual(cp.price_case(0, 0, 1.00, 1.80, 24, "markup", None, 0.10), (24.00, 26.40))
        self.assertEqual(cp.price_case(0, 0, 1.00, 1.80, 24, "pack_discount", 5.0, 0.10), (24.00, 41.04))
        self.assertEqual(cp.price_case(0, 39.99, 1.00, 1.80, 24, "manual", None, 0.10), (24.00, 39.99))
        self.assertEqual(cp.savings(1.80, 24, 41.04), 2.16)

    def test_single_from_case(self):
        self.assertEqual(cp.price_single(24.00, 30.00, 24, "follow", 20.0, 0), (1.00, 1.50))
        self.assertEqual(cp.price_single(25.00, 30.00, 24, "follow", 0.0, 0), (1.0417, 1.25))
        self.assertEqual(cp.price_single(24.00, 30.00, 24, "manual", None, 1.75), (1.00, 1.75))
        self.assertEqual(cp.price_single(0, 0, 24, "follow", 20.0, 1.75), (0.0, 1.75), "nothing to derive from")

    def test_rounding_is_half_up(self):
        self.assertEqual(cp.money(2.675), 2.68)
        self.assertEqual(cp.unit_cost(25 / 24), 1.0417)

    def test_input_checks(self):
        for bad in (0, -1, 10000, "x", None):
            with self.assertRaises(ValueError):
                cp.check_units(bad)
        with self.assertRaises(ValueError):
            cp.check_case_mode("pack_discount", 0)
        with self.assertRaises(ValueError):
            cp.check_case_mode("pack_discount", 100)
        with self.assertRaises(ValueError):
            cp.check_case_mode("bogus", None)
        with self.assertRaises(ValueError):
            cp.check_single_mode("follow", -5)
        self.assertEqual(cp.check_case_mode(None, 9), ("markup", None))
        self.assertEqual(cp.check_single_mode(None, None), ("follow", 0.0))


class Migration(unittest.TestCase):
    def test_columns_are_added_to_an_older_products_table(self):
        con = sqlite3.connect(":memory:")
        con.execute("CREATE TABLE products (id INTEGER PRIMARY KEY, barcode TEXT)")
        P._ensure_packaging_columns(con)
        P._ensure_packaging_columns(con)            # twice is harmless
        have = {r[1] for r in con.execute("PRAGMA table_info(products)")}
        self.assertTrue({c for c, _ in P._PACKAGING_COLUMNS} <= have)

    def test_the_live_table_has_them(self):
        with P._conn() as con:
            have = {r[1] for r in con.execute("PRAGMA table_info(products)")}
        self.assertTrue({"case_price_mode", "pack_discount_pct", "case_master",
                         "single_price_mode", "single_premium_pct"} <= have)


class SingleIsMaster(unittest.TestCase):
    """The way the app has always worked, now honouring each case's price mode."""

    def setUp(self):
        C.set("case_profit_pct", "0.10")
        self.single = product("SINGLE", cost=1.00, price=1.80)

    def case(self, **spec):
        out = P.save_product(self.single, {}, add_case_spec(**spec))
        return out["created_id"]

    def test_default_is_cost_plus_case_profit(self):
        c = row(self.case())
        self.assertEqual((c["cost"], c["selling_price"], c["case_qty"], c["is_case"]), (24.00, 26.40, 24, 1))
        self.assertIsNone(c["case_price_mode"])

    def test_pack_discount_follows_the_singles_price_and_cost(self):
        c = self.case(case_price_mode="pack_discount", pack_discount_pct=5.0)
        self.assertEqual(row(c)["selling_price"], 41.04)
        P.update_product(self.single, cost=1.10, selling_price=2.00)
        self.assertEqual([a["id"] for a in P.cascade_single_cost_to_cases(self.single)], [c])
        self.assertEqual((row(c)["cost"], row(c)["selling_price"]), (26.40, 45.60))

    def test_manual_keeps_its_price_but_takes_the_cost(self):
        c = self.case(case_price_mode="manual", case_price=39.99)
        P.update_product(self.single, cost=1.50)
        P.cascade_single_cost_to_cases(self.single)
        self.assertEqual((row(c)["cost"], row(c)["selling_price"]), (36.00, 39.99))

    def test_recalculate_all_respects_each_cases_mode(self):
        a = self.case()
        b = self.case(case_price_mode="manual", case_price=50.0)
        d = self.case(case_price_mode="pack_discount", pack_discount_pct=10.0)
        P.update_product(self.single, cost=2.00, selling_price=3.00)
        self.assertGreaterEqual(P.recalculate_all_cases(0.20), 3)      # other tests' cases are in the file too
        self.assertEqual(row(a)["selling_price"], 57.60)      # 48.00 + 20 %
        self.assertEqual(row(b)["selling_price"], 50.0)
        self.assertEqual(row(d)["selling_price"], 64.80)      # 24 x 3.00 less 10 %

    def test_saving_a_single_reprices_its_cases_and_reports_them(self):
        c = self.case()
        out = P.save_product(self.single, dict(cost=1.50, selling_price=2.70))
        self.assertEqual([x["id"] for x in out["cases"]], [c])
        self.assertEqual(row(c)["selling_price"], 39.60)

    def test_a_single_with_cost_zero_leaves_its_case_alone(self):
        c = self.case()
        P.update_product(self.single, cost=0)
        P.cascade_single_cost_to_cases(self.single)
        self.assertEqual(row(c)["cost"], 24.00)


class CaseIsMaster(unittest.TestCase):
    def setUp(self):
        C.set("case_profit_pct", "0.10")

    def make(self, **spec):
        out = P.save_product(None, case_fields(), add_single_spec(**spec))
        return out["id"], out["created_id"]

    def test_adding_a_single_creates_both_products_linked(self):
        case, single = self.make()
        c, s = row(case), row(single)
        self.assertEqual((c["is_case"], c["case_qty"], c["case_master"], c["case_product_id"]), (1, 24, "case", single))
        self.assertEqual((s["name"], s["cost"], s["selling_price"], s["is_case"]), ("COLA 330ML", 1.00, 1.50, 0))
        self.assertEqual(P.get_pack_info(case)["role"], "case_master")
        self.assertEqual(P.get_pack_info(single)["role"], "single_follower")
        self.assertEqual(P.get_pack_info(single)["case"]["id"], case)

    def test_a_manual_single_keeps_its_price_while_the_cost_follows(self):
        case, single = self.make(single_price_mode="manual", single_price=1.75)
        self.assertEqual(row(single)["selling_price"], 1.75)
        P.save_product(case, dict(cost=36.00, selling_price=45.00))
        self.assertEqual((row(single)["cost"], row(single)["selling_price"]), (1.50, 1.75))

    def test_a_following_single_moves_with_the_case(self):
        case, single = self.make()
        out = P.save_product(case, dict(cost=30.00, selling_price=36.00))
        self.assertEqual(out["single"]["id"], single)
        self.assertEqual((row(single)["cost"], row(single)["selling_price"]), (1.25, 1.80))
        P.save_product(case, dict(case_qty=12))                       # fewer units per case: dearer singles
        self.assertEqual((row(single)["cost"], row(single)["selling_price"]), (2.50, 3.60))
        P.save_product(case, dict(single_premium_pct=0.0))
        self.assertEqual(row(single)["selling_price"], 3.00)

    def test_the_markup_group_reprices_the_case_and_its_single(self):
        g = P.add_group("DRINKS")
        P.update_group_margin(g, 0.25)
        case, single = self.make()
        P.update_product(case, group_id=g)
        P.recalculate_selling_prices(g)
        self.assertEqual(row(case)["selling_price"], 30.00)           # 24.00 + 25 %
        self.assertEqual(row(single)["selling_price"], 1.50)          # 30.00 / 24 + 20 %
        P.update_group_margin(g, 0.50)
        P.recalculate_selling_prices(g)
        self.assertEqual((row(case)["selling_price"], row(single)["selling_price"]), (36.00, 1.80))

    def test_the_new_single_inherits_group_and_gct(self):
        g = P.add_group("SODA")
        out = P.save_product(None, case_fields(group_id=g, gct_applicable=0), add_single_spec())
        self.assertEqual((row(out["created_id"])["group_id"], row(out["created_id"])["gct_applicable"]), (g, 0))

    def test_stock_is_one_pool_kept_on_the_single(self):
        case, single = self.make()
        P.update_product(single, stock=100)
        P.decrement_stock(case, 2)                                    # two cases sold
        self.assertEqual(row(single)["stock"], 52)
        P.decrement_stock(single, 5)
        self.assertEqual(row(single)["stock"], 47)

    def test_turning_an_existing_product_into_a_case_moves_its_stock_to_the_single(self):
        existing = product("COLA", cost=24.00, price=30.00, stock=5)
        out = P.save_product(existing, dict(cost=24.00, selling_price=30.00), add_single_spec())
        self.assertEqual((out["moved_stock"], row(out["created_id"])["stock"], row(existing)["stock"]), (120, 120, 0))
        with P._conn() as con:
            reasons = [r["reason"] for r in con.execute(
                "SELECT reason FROM stock_adjustments WHERE product_id IN (?, ?) ORDER BY id", (existing, out["created_id"]))]
        self.assertEqual(reasons, ["Converted to a case", "Cut from the case"])

    def test_a_duplicate_single_barcode_saves_nothing(self):
        taken = product("TAKEN")
        before = len(P.get_products(limit=1000))
        with self.assertRaises(ValueError):
            P.save_product(None, case_fields(), add_single_spec(single_barcode=row(taken)["barcode"]))
        self.assertEqual(len(P.get_products(limit=1000)), before, "neither product was saved")
        # same for a duplicate barcode on the case itself
        with self.assertRaises(ValueError):
            P.save_product(None, case_fields(barcode=row(taken)["barcode"]), add_single_spec())
        self.assertEqual(len(P.get_products(limit=1000)), before)

    def test_missing_or_bad_input_is_refused_before_anything_is_saved(self):
        before = len(P.get_products(limit=1000))
        for spec in (add_single_spec(single_name=""), add_single_spec(units=0),
                     add_single_spec(single_price_mode="manual", single_price=0),
                     add_single_spec(single_premium_pct=-1)):
            with self.assertRaises(ValueError):
                P.save_product(None, case_fields(), spec)
        self.assertEqual(len(P.get_products(limit=1000)), before)


class FamilyRules(unittest.TestCase):
    def setUp(self):
        C.set("case_profit_pct", "0.10")

    def test_a_product_that_already_has_cases_cannot_become_a_case(self):
        single = product("S")
        P.save_product(single, {}, add_case_spec())
        with self.assertRaisesRegex(ValueError, "already has a case"):
            P.save_product(single, dict(cost=1.0, selling_price=2.0), add_single_spec())

    def test_a_case_cannot_get_a_case_or_be_linked_twice(self):
        case = P.save_product(None, case_fields(), add_single_spec())["id"]
        with self.assertRaisesRegex(ValueError, "is a case"):
            P.save_product(case, {}, add_case_spec())
        with self.assertRaisesRegex(ValueError, "already a case"):
            P.save_product(case, {}, add_single_spec())

    def test_a_single_that_follows_a_case_cannot_be_master_of_another_case(self):
        case = P.save_product(None, case_fields(), add_single_spec())["id"]
        single = row(case)["case_product_id"]
        with self.assertRaisesRegex(ValueError, "follows the case"):
            P.save_product(single, {}, add_case_spec())
        with P._conn() as con:                         # and the rule holds at the lowest level too
            with self.assertRaises(ValueError):
                P._check_pair(con, None, single, "single")

    def test_a_single_cannot_follow_two_cases_or_follow_after_having_followers(self):
        single = product("S")
        P.save_product(single, {}, add_case_spec())
        with P._conn() as con:
            with self.assertRaisesRegex(ValueError, "already has cases"):
                P._check_pair(con, None, single, "case")
        case = P.save_product(None, case_fields(), add_single_spec())["id"]
        s2 = row(case)["case_product_id"]
        with P._conn() as con:
            with self.assertRaisesRegex(ValueError, "already follows"):
                P._check_pair(con, None, s2, "case")

    def test_a_single_in_an_alias_group_cannot_follow_a_case_but_can_be_master(self):
        ag = P.add_alias_group("SODA 330", 1.00, 1.80) if hasattr(P, "add_alias_group") else None
        if ag is None:
            self.skipTest("no add_alias_group")
        member = product("M", alias_group_id=ag)
        with P._conn() as con:
            with self.assertRaisesRegex(ValueError, "alias or variant group"):
                P._check_pair(con, None, member, "case")
        out = P.save_product(member, {}, add_case_spec())          # master of a case: allowed
        self.assertEqual(row(out["created_id"])["cost"], 24.00)

    def test_two_cases_may_follow_one_master_single(self):
        single = product("S", cost=1.00, price=1.80)
        a = P.save_product(single, {}, add_case_spec(units=6, case_name="PACK 6", case_barcode=_bc()))["created_id"]
        b = P.save_product(single, {}, add_case_spec(units=24, case_name="CASE 24", case_barcode=_bc()))["created_id"]
        self.assertEqual([c["id"] for c in P.get_pack_info(single)["cases"]], [a, b])
        self.assertEqual((row(a)["cost"], row(b)["cost"]), (6.00, 24.00))


class Unlink(unittest.TestCase):
    def test_unlinking_leaves_two_ordinary_products_with_their_prices(self):
        case, single = (lambda o: (o["id"], o["created_id"]))(P.save_product(None, case_fields(), add_single_spec()))
        P.save_product(case, {}, {"kind": "unlink"})
        c = row(case)
        self.assertEqual((c["is_case"], c["case_product_id"], c["case_qty"], c["case_master"], c["single_price_mode"]),
                         (0, None, None, None, None))
        self.assertEqual((c["cost"], c["selling_price"]), (24.00, 30.00))
        self.assertEqual(row(single)["selling_price"], 1.50)
        self.assertIsNone(P.get_pack_info(case)["role"])
        P.save_product(case, dict(cost=99.0, selling_price=120.0))
        self.assertEqual(row(single)["selling_price"], 1.50, "no longer follows")

    def test_only_a_case_can_be_unlinked(self):
        with self.assertRaises(ValueError):
            P.save_product(product("S"), {}, {"kind": "unlink"})


class VariantGroupMembers(unittest.TestCase):
    """A product in a variant group: it can be the master of a case (Add Case) but cannot become a
    case (Add Single), and the group's shared stock and price are what the case uses."""

    def _member(self, stock=100):
        vg = P.add_variant_group(f"FLAVOURS {_bc()}", 1.00, 1.80, stock)
        return vg, product("ORANGE", variant_group_id=vg)

    def test_add_single_on_a_variant_member_is_refused(self):
        _vg, m = self._member()
        with self.assertRaisesRegex(ValueError, "alias or variant group"):
            P.save_product(m, {}, add_single_spec())

    def test_add_case_on_a_variant_member_prices_from_the_group(self):
        vg, m = self._member()
        case = P.save_product(m, {}, add_case_spec())["created_id"]
        self.assertEqual((row(case)["cost"], row(case)["selling_price"]), (24.00, 26.40))
        P.update_variant_group(vg, cost=1.25, selling_price=2.00)
        self.assertEqual((row(case)["cost"], row(case)["selling_price"]), (30.00, 33.00))

    def test_a_group_price_change_alone_reaches_a_pack_discount_case(self):
        vg, m = self._member()
        case = P.save_product(m, {}, add_case_spec(case_price_mode="pack_discount",
                                                   pack_discount_pct=5.0))["created_id"]
        P.update_variant_group(vg, selling_price=2.00)
        self.assertEqual(row(case)["selling_price"], 45.60)          # 2.00 x 24 x 0.95

    def test_selling_and_refunding_a_case_moves_the_groups_stock(self):
        vg, m = self._member(stock=100)
        case = P.save_product(m, {}, add_case_spec())["created_id"]
        P.decrement_stock(case, 2)
        self.assertEqual(P.get_variant_group_by_id(vg)["stock"], 52)
        self.assertEqual(row(m)["stock"], 0, "the member has no stock of its own")
        P.increment_stock(case, 1)
        self.assertEqual(P.get_variant_group_by_id(vg)["stock"], 76)
        with P._conn() as con:
            n = con.execute("SELECT COUNT(*) FROM stock_adjustments WHERE variant_group_id = ?", (vg,)).fetchone()[0]
        self.assertEqual(n, 2)

    def test_a_single_cut_from_a_case_cannot_be_put_in_a_variant_group(self):
        vg, _m = self._member()
        single = row(P.save_product(None, case_fields(), add_single_spec())["created_id"])["id"]
        with self.assertRaisesRegex(ValueError, "follows the case"):
            P.save_product(single, dict(variant_group_id=vg))


class GroupTakesOver(unittest.TestCase):
    """A single cut from a case joins an alias/variant group: the group becomes the master."""

    def _follower(self, stock=0):
        out = P.save_product(None, case_fields(), add_single_spec())
        case, single = out["id"], out["created_id"]
        if stock:
            P.adjust_stock(single, stock, "Restock")
        return case, single

    def _vgroup(self, cost=1.25, price=2.00, stock=10):
        return P.add_variant_group(f"GRP {_bc()}", cost, price, stock)

    def test_preview_shows_what_changes_and_changes_nothing(self):
        case, single = self._follower(stock=48)
        vg = self._vgroup()
        pv = P.preview_join_group(single, dict(variant_group_id=vg))
        self.assertEqual((pv["case"]["old_cost"], pv["case"]["old_price"]), (24.00, 30.00))
        self.assertEqual((pv["case"]["new_cost"], pv["case"]["new_price"]), (30.00, 33.00))
        self.assertEqual((pv["moved_stock"], pv["group_stock_before"], pv["group_stock_after"]), (48, 10, 58))
        self.assertEqual(row(case)["case_master"], "case")
        self.assertIsNone(row(single)["variant_group_id"])

    def test_variant_group_takes_over_price_and_stock(self):
        case, single = self._follower(stock=48)
        vg = self._vgroup()
        out = P.save_product(single, dict(variant_group_id=vg), {"kind": "join_group"})
        self.assertEqual(out["moved_stock"], 48)
        c = row(case)
        self.assertIsNone(c["case_master"])
        self.assertIsNone(c["single_price_mode"])
        self.assertEqual((c["cost"], c["selling_price"]), (30.00, 33.00))
        self.assertEqual(row(single)["variant_group_id"], vg)
        self.assertEqual(P.get_variant_group_by_id(vg)["stock"], 58)
        self.assertEqual(row(single)["stock"], 0)
        # and the group now drives the case
        P.update_variant_group(vg, cost=1.50)
        self.assertEqual(row(case)["cost"], 36.00)
        # selling the case takes the group's stock
        P.decrement_stock(case, 1)
        self.assertEqual(P.get_variant_group_by_id(vg)["stock"], 34)

    def test_the_case_can_take_a_pack_discount_or_a_typed_price_from_the_group(self):
        case, single = self._follower()
        vg = self._vgroup()
        P.save_product(single, dict(variant_group_id=vg),
                       {"kind": "join_group", "case_price_mode": "pack_discount", "pack_discount_pct": 5.0})
        self.assertEqual(row(case)["selling_price"], 45.60)
        case2, single2 = self._follower()
        P.save_product(single2, dict(variant_group_id=vg),
                       {"kind": "join_group", "case_price_mode": "manual", "case_price": 39.99})
        self.assertEqual((row(case2)["cost"], row(case2)["selling_price"]), (30.00, 39.99))

    def test_an_alias_group_takes_over_price_but_stock_stays_on_the_single(self):
        if not hasattr(P, "add_alias_group"):
            self.skipTest("no add_alias_group")
        case, single = self._follower(stock=48)
        ag = P.add_alias_group(f"AL {_bc()}", 1.25, 2.00)
        out = P.save_product(single, dict(alias_group_id=ag), {"kind": "join_group"})
        self.assertEqual(out["moved_stock"], 0)
        self.assertEqual(row(single)["stock"], 48)
        self.assertEqual((row(case)["cost"], row(case)["selling_price"]), (30.00, 33.00))

    def test_refused_joins_change_nothing(self):
        case, single = self._follower(stock=5)
        empty = self._vgroup(cost=0.0, price=0.0)
        with self.assertRaisesRegex(ValueError, "no cost yet"):
            P.save_product(single, dict(variant_group_id=empty), {"kind": "join_group"})
        vg = self._vgroup()
        with self.assertRaisesRegex(ValueError, "Enter the case's price"):
            P.save_product(single, dict(variant_group_id=vg), {"kind": "join_group", "case_price_mode": "manual"})
        with self.assertRaisesRegex(ValueError, "nothing to hand over"):
            P.save_product(product("PLAIN"), dict(variant_group_id=vg), {"kind": "join_group"})
        self.assertEqual(row(case)["case_master"], "case")
        self.assertIsNone(row(single)["variant_group_id"])
        self.assertEqual(row(single)["stock"], 5)


class CaseOfAVariantGroup(unittest.TestCase):
    """Add Case with a variant group as the parent (a mixed case)."""

    def test_a_group_case_is_priced_from_the_group_and_sells_the_groups_stock(self):
        vg = P.add_variant_group(f"MIX {_bc()}", 1.00, 1.80, 100)
        m = product("ORANGE", variant_group_id=vg)
        out = P.save_product(m, {}, {"kind": "add_group_case", "variant_group_id": vg, "units": 12,
                                     "case_barcode": _bc(), "case_name": "MIXED 12",
                                     "case_price_mode": "pack_discount", "pack_discount_pct": 10.0})
        c = row(out["created_id"])
        self.assertEqual((c["case_variant_group_id"], c["case_product_id"], c["case_qty"]), (vg, None, 12))
        self.assertEqual((c["cost"], c["selling_price"]), (12.00, 19.44))        # 1.80 x 12 x 0.90
        P.update_variant_group(vg, cost=2.00, selling_price=3.00)
        self.assertEqual((row(c["id"])["cost"], row(c["id"])["selling_price"]), (24.00, 32.40))
        P.decrement_stock(c["id"], 2)
        self.assertEqual(P.get_variant_group_by_id(vg)["stock"], 76)

    def test_needs_a_real_group_and_a_barcode_and_saves_nothing_otherwise(self):
        vg = P.add_variant_group(f"MIX {_bc()}", 1.00, 1.80, 0)
        m = product("GRAPE", variant_group_id=vg)
        with self.assertRaisesRegex(ValueError, "variant group"):
            P.save_product(m, {}, {"kind": "add_group_case", "units": 6, "case_barcode": _bc(), "case_name": "X"})
        with self.assertRaisesRegex(ValueError, "barcode and name"):
            P.save_product(m, {}, {"kind": "add_group_case", "variant_group_id": vg, "units": 6})
        dup = row(m)["barcode"]
        with self.assertRaises(ValueError):
            P.save_product(m, dict(name="GRAPE 2"), {"kind": "add_group_case", "variant_group_id": vg, "units": 6,
                                                      "case_barcode": dup, "case_name": "X"})
        self.assertEqual(row(m)["name"], "GRAPE")


if __name__ == "__main__":
    unittest.main()
