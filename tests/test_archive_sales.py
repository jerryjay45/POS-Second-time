"""
The sales archive tool (tools/archive_sales.py): what moves, what must stay, and that nothing is lost.

Run from the project folder:   python -m unittest tests.test_archive_sales -v
Uses a throwaway data folder, so it never touches real data.
"""
import datetime as dt
import io
import os
import sqlite3
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout

_TMP = tempfile.mkdtemp(prefix="pos_archive_")
os.environ["MERCHANTPOS_HOME"] = _TMP
os.makedirs(os.path.join(_TMP, "data"), exist_ok=True)
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))

from core import init_all_databases                                  # noqa: E402
init_all_databases()
from core import db_checkout as K, db_users as U                     # noqa: E402
import archive_sales as A                                            # noqa: E402
import config                                                        # noqa: E402

PATHS = A.Paths(config.DATA_DIR)
TODAY = dt.date.today()


def _release_app_connections():
    for m in (K, U):
        c = getattr(m._local, "conn", None)
        if c is not None:
            c.close()
            m._local.conn = None


def _sale(day: str, total: float, pid=1, name="Thing", method="cash", qty=2):
    item = {"product_id": pid, "barcode": "1", "product_name": name, "quantity": qty, "unit_price": total / qty,
            "gct_amount": 0, "line_total": total, "discount_amount": 0}
    r = K.save_receipt(1, 1, [item], total, 0, 0, total, method, total, None, 0)
    with K._conn() as con:
        con.execute("UPDATE receipts SET created_at = ? WHERE id = ?", (f"{day} 10:00:00", r["id"]))
        con.commit()
    return r


def run_tool(*argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = A.main(["--data-dir", PATHS.data_dir, *argv])
    return code, out.getvalue(), err.getvalue()


def live(sql, *p):
    c = sqlite3.connect(PATHS.checkout)
    try:
        return c.execute(sql, p).fetchall()
    finally:
        c.close()


class ArchiveSales(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.uid = U.add_user("Arch Cashier", "archcashier", "pass1234", "cashier")
        U.close_session(U.open_session(cls.uid), 0)                    # closed: no open shift blocks the tool
        old = (TODAY - dt.timedelta(days=900)).isoformat()
        older = (TODAY - dt.timedelta(days=1300)).isoformat()
        recent = (TODAY - dt.timedelta(days=30)).isoformat()
        mid = (TODAY - dt.timedelta(days=150)).isoformat()             # inside the 6-month minimum
        cls.a = _sale(older, 100.00, name="OLD A")
        cls.b = _sale(old, 60.50, name="OLD B")
        cls.c = _sale(old, 40.00, name="OLD B", method="card")
        cls.refunded = _sale(old, 80.00, name="OLD R")
        it = K.get_receipt_by_id(cls.refunded["id"])["items"][0]
        K.refund_receipt(cls.refunded["id"], cls.uid, "returned", [{"receipt_item_id": it["id"], "quantity": 1}], "partial")
        with K._conn() as con:
            con.execute("UPDATE refunds SET created_at = ? WHERE receipt_id = ?", (f"{old} 12:00:00", cls.refunded["id"]))
            con.commit()
        cls.recent = _sale(recent, 25.00, name="NEW")
        cls.mid = _sale(mid, 15.00, name="MID")
        cls.old_with_new_refund = _sale(old, 50.00, name="OLD KEEP")
        it = K.get_receipt_by_id(cls.old_with_new_refund["id"])["items"][0]
        K.refund_receipt(cls.old_with_new_refund["id"], cls.uid, "late return",
                         [{"receipt_item_id": it["id"], "quantity": 1}], "partial")      # refund dated today
        cls.newest = _sale(recent, 5.00, name="NEWEST")
        _release_app_connections()

    def test_01_preview_changes_nothing(self):
        before = live("SELECT COUNT(*), ROUND(SUM(total), 2) FROM receipts")
        code, out, _ = run_tool("preview", "--keep-months", "24")
        self.assertEqual(code, 0)
        self.assertIn("Nothing has been changed", out)
        self.assertEqual(live("SELECT COUNT(*), ROUND(SUM(total), 2) FROM receipts"), before)
        self.assertEqual(PATHS.archives(), [])

    def test_02_it_refuses_a_cutoff_inside_the_refund_margin(self):
        code, _, err = run_tool("run", "--keep-months", "3", "--yes")
        self.assertEqual(code, 2)
        self.assertIn("at least 6 months", err)
        self.assertEqual(live("SELECT COUNT(*) FROM receipts")[0][0], 8)   # untouched

    def test_03_it_refuses_while_a_session_is_open(self):
        sid = U.open_session(self.uid)
        _release_app_connections()
        try:
            code, _, err = run_tool("run", "--keep-months", "24", "--yes")
            self.assertEqual(code, 2)
            self.assertIn("still open", err)
        finally:
            U.close_session(sid, 0)
            _release_app_connections()

    def test_04_it_refuses_while_the_pos_has_the_file_open(self):
        holder = sqlite3.connect(PATHS.checkout)
        holder.execute("BEGIN IMMEDIATE")                              # a till in the middle of a sale
        try:
            code, _, err = run_tool("run", "--keep-months", "24", "--yes")
            self.assertEqual(code, 2)
            self.assertIn("in use", err)
        finally:
            holder.rollback()
            holder.close()

    def test_05_run_moves_old_receipts_keeps_the_rest_and_the_totals_add_up(self):
        all_before = live("SELECT ROUND(SUM(total), 2), COUNT(*) FROM receipts")[0]
        items_before = live("SELECT COUNT(*), ROUND(SUM(line_total), 2) FROM receipt_items")[0]
        code, out, err = run_tool("run", "--keep-months", "24", "--yes")
        self.assertEqual(code, 0, err)
        left = {r[0] for r in live("SELECT receipt_number FROM receipts")}
        gone = {self.a["receipt_number"], self.b["receipt_number"], self.c["receipt_number"], self.refunded["receipt_number"]}
        self.assertTrue(gone.isdisjoint(left), "old receipts left the live file")
        for keep in (self.recent, self.mid, self.newest, self.old_with_new_refund):
            self.assertIn(keep["receipt_number"], left)
        # nothing lost: live + archives = what there was
        moved = 0.0, 0
        items = 0, 0.0
        for f in PATHS.archives():
            c = sqlite3.connect(f)
            moved = (moved[0] + (c.execute("SELECT COALESCE(SUM(total), 0) FROM receipts").fetchone()[0]),
                     moved[1] + c.execute("SELECT COUNT(*) FROM receipts").fetchone()[0])
            r = c.execute("SELECT COUNT(*), COALESCE(SUM(line_total), 0) FROM receipt_items").fetchone()
            items = (items[0] + r[0], items[1] + r[1])
            c.close()
        now = live("SELECT ROUND(SUM(total), 2), COUNT(*) FROM receipts")[0]
        self.assertEqual((round(now[0] + moved[0], 2), now[1] + moved[1]), all_before)
        nowi = live("SELECT COUNT(*), ROUND(SUM(line_total), 2) FROM receipt_items")[0]
        self.assertEqual((nowi[0] + items[0], round(nowi[1] + items[1], 2)), items_before)
        self.assertEqual(sorted(os.path.basename(f) for f in PATHS.archives()),
                         sorted({f"sales_{(TODAY - dt.timedelta(days=d)).year}.db" for d in (1300, 900)}))

    def test_06_summaries_carry_the_moved_sales(self):
        self.assertEqual(live("SELECT ROUND(SUM(total), 2) FROM sales_daily WHERE status != 'voided'")[0][0],
                         round(100 + 60.5 + 40 + 80, 2))
        self.assertEqual(live("SELECT SUM(receipts) FROM sales_daily")[0][0], 4)
        self.assertEqual(live("SELECT quantity FROM sales_monthly_items WHERE product_name = 'OLD B'")[0][0], 4)
        self.assertEqual(live("SELECT ROUND(SUM(amount), 2) FROM sales_daily_refunds")[0][0], 40.0)
        self.assertEqual(live("SELECT COUNT(*) FROM archive_log WHERE kind = 'archive'")[0][0], 2)

    def test_07_a_backup_was_made_and_the_run_can_repeat_safely(self):
        self.assertTrue(any(f.startswith("pre_archive_") for f in os.listdir(PATHS.archive_dir)))
        before = live("SELECT COUNT(*) FROM receipts")[0][0]
        code, out, _ = run_tool("run", "--keep-months", "24", "--yes")
        self.assertEqual((code, live("SELECT COUNT(*) FROM receipts")[0][0]), (0, before))
        self.assertIn("Nothing to archive", out)
        self.assertEqual(live("SELECT SUM(receipts) FROM sales_daily")[0][0], 4, "summaries are not counted twice")

    def test_08_find_looks_in_the_live_file_and_the_archives(self):
        code, out, _ = run_tool("find", self.b["receipt_number"])
        self.assertEqual(code, 0)
        self.assertIn("sales_", out)
        self.assertIn("OLD B", out)
        code, out, _ = run_tool("find", self.recent["receipt_number"])
        self.assertIn("the live file", out)
        self.assertEqual(run_tool("find", "T99-9999")[0], 2)

    def test_09_restore_brings_a_receipt_back_and_takes_it_out_of_the_summaries(self):
        n = self.refunded["receipt_number"]
        code, out, err = run_tool("restore", n, "--yes")
        self.assertEqual(code, 0, err)
        self.assertEqual(live("SELECT total, status FROM receipts WHERE receipt_number = ?", n)[0][0], 80.0)
        self.assertEqual(live("SELECT COUNT(*) FROM refunds WHERE receipt_id = ?", self.refunded["id"])[0][0], 1)
        self.assertEqual(live("SELECT COUNT(*) FROM receipt_items WHERE receipt_id = ?", self.refunded["id"])[0][0], 1)
        self.assertEqual(live("SELECT ROUND(SUM(total), 2) FROM sales_daily")[0][0], round(100 + 60.5 + 40, 2))
        self.assertEqual(live("SELECT COUNT(*) FROM sales_daily_refunds")[0][0], 0)
        self.assertNotIn("OLD R", " ".join(r[0] for r in live("SELECT product_name FROM sales_monthly_items")))
        code, out, _ = run_tool("find", n)
        self.assertIn("the live file", out)
        # and it can be archived again, ending where it was
        code, _, err = run_tool("run", "--keep-months", "24", "--yes")
        self.assertEqual(code, 0, err)
        self.assertEqual(live("SELECT ROUND(SUM(total), 2) FROM sales_daily")[0][0], round(100 + 60.5 + 40 + 80, 2))

    def test_10_numbering_continues_after_archiving(self):
        _release_app_connections()
        r = K.save_receipt(1, 1, [{"product_id": 1, "barcode": "1", "product_name": "X", "quantity": 1,
                                   "unit_price": 1, "gct_amount": 0, "line_total": 1, "discount_amount": 0}],
                           1, 0, 0, 1, "cash", 1, None, 0)
        self.assertEqual(int(r["receipt_number"].split("-")[-1]), int(self.newest["receipt_number"].split("-")[-1]) + 1)


if __name__ == "__main__":
    unittest.main()
