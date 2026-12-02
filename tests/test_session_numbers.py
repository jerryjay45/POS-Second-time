"""
Per-cashier session numbers: each cashier's sessions run 1, 2, 3 and are shown with the cashier's id
(C02-0007), while the program-wide id stays the key everything points at.

Run from the project folder:   python -m unittest tests.test_session_numbers -v
"""
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest

_TMP = tempfile.mkdtemp(prefix="pos_sess_")
os.environ["MERCHANTPOS_HOME"] = _TMP
os.makedirs(os.path.join(_TMP, "data"), exist_ok=True)
_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)

from core import init_all_databases                       # noqa: E402
init_all_databases()
from core import db_users as U                            # noqa: E402

_n = [0]


def _cashier():
    _n[0] += 1
    return U.add_user(f"Cashier {_n[0]}", f"cash{_n[0]}", "pass1234", "cashier")


def _shift(uid):
    sid = U.open_session(uid)
    U.close_session(sid, 0.0)
    return U.get_session_by_id(sid)


class NumberingPerCashier(unittest.TestCase):
    def test_each_cashier_counts_from_one_independently(self):
        a, b = _cashier(), _cashier()
        a1, b1, a2, a3, b2 = _shift(a), _shift(b), _shift(a), _shift(a), _shift(b)
        self.assertEqual([s["cashier_seq"] for s in (a1, a2, a3)], [1, 2, 3])
        self.assertEqual([s["cashier_seq"] for s in (b1, b2)], [1, 2])
        self.assertNotEqual(a1["id"], b1["id"], "the program-wide id is still unique")

    def test_label_is_cashier_id_and_their_own_count(self):
        a = _cashier()
        _shift(a)
        s = _shift(a)
        self.assertEqual(U.session_label(s), f"C{a:02d}-0002")
        self.assertEqual(U.get_session_label(s["id"]), f"C{a:02d}-0002")

    def test_two_cashiers_first_sessions_are_told_apart_by_the_id(self):
        a, b = _cashier(), _cashier()
        self.assertNotEqual(U.session_label(_shift(a)), U.session_label(_shift(b)))

    def test_resuming_an_open_session_does_not_use_up_a_number(self):
        a = _cashier()
        sid = U.open_session(a)
        self.assertEqual(U.get_open_session(a)["id"], sid)
        U.close_session(sid, 0.0)
        self.assertEqual(_shift(a)["cashier_seq"], 2)

    def test_an_old_session_without_a_count_shows_its_old_number(self):
        self.assertEqual(U.session_label({"id": 12, "user_id": 3}), "C03-0012")
        self.assertEqual(U.session_label({"id": 12}), "0012")
        self.assertEqual(U.session_label(None), "")

    def test_the_count_is_unique_per_cashier(self):
        a = _cashier()
        s = _shift(a)
        from config import DB_USERS            # not _TMP: whichever test module ran first set the data folder
        with sqlite3.connect(DB_USERS) as con:
            with self.assertRaises(sqlite3.IntegrityError):
                con.execute("INSERT INTO sessions (user_id, cashier_seq) VALUES (?, ?)", (a, s["cashier_seq"]))


class FindingASession(unittest.TestCase):
    def test_history_search_takes_a_number_a_hash_number_or_a_whole_label(self):
        a = _cashier()
        for _ in range(12):
            _shift(a)
        def ids(q):
            return sorted(s["cashier_seq"] for s in U.get_sessions_page(a, 50, 0, number=q))
        self.assertEqual(ids("7"), [7])
        self.assertEqual(ids("#0007"), [7])
        self.assertEqual(ids(f"C{a:02d}-0007"), [7])
        self.assertEqual(ids("1"), [1, 10, 11, 12])
        self.assertEqual(len(ids("")), 12)


class OnReceiptsAndReports(unittest.TestCase):
    def test_the_session_report_prints_the_label(self):
        from utils.receipt_formatter import format_session_lines
        a = _cashier()
        _shift(a)
        s = _shift(a)
        text = "\n".join(t for t, _k in format_session_lines(
            s, {"transaction_count": 0, "voided_count": 0, "refunded_count": 0, "total_sales": 0,
                "total_gct": 0, "total_discount": 0}, "X", {"business_name": "Shop"}, None, None, "$"))
        self.assertIn(f"C{a:02d}-0002", text)


class UpgradingAnOldDatabase(unittest.TestCase):
    """A database from before this change has no cashier_seq column: it is added and each cashier's
    existing sessions are numbered in the order they were opened."""

    def test_existing_sessions_are_numbered_per_cashier_in_order(self):
        home = tempfile.mkdtemp(prefix="pos_old_")
        os.makedirs(os.path.join(home, "data"))
        con = sqlite3.connect(os.path.join(home, "data", "users.db"))
        con.executescript("""
            CREATE TABLE users (id INTEGER PRIMARY KEY AUTOINCREMENT, full_name TEXT NOT NULL, username TEXT NOT NULL UNIQUE,
                password_hash TEXT NOT NULL, role TEXT NOT NULL, is_active INTEGER NOT NULL DEFAULT 1,
                created_at TEXT DEFAULT (datetime('now','localtime')));
            CREATE TABLE sessions (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL REFERENCES users(id),
                opened_by INTEGER, closed_by INTEGER, opened_at TEXT NOT NULL DEFAULT (datetime('now','localtime')),
                closed_at TEXT, total_sales REAL NOT NULL DEFAULT 0.0, status TEXT NOT NULL DEFAULT 'open');
            INSERT INTO users (full_name, username, password_hash, role) VALUES ('A','A','x','cashier'), ('B','B','x','cashier');
            INSERT INTO sessions (user_id, status) VALUES (1,'closed'), (2,'closed'), (1,'closed'), (1,'open'), (2,'open');
        """)
        con.commit(); con.close()
        code = ("from core import init_all_databases, db_users as U\n"
                "init_all_databases()\n"
                "for sid in (4, 5): U.close_session(sid, 0.0)\n"
                "new = U.get_session_by_id(U.open_session(1))\n"
                "print([(s['id'], s['user_id'], s['cashier_seq'], U.session_label(s)) "
                "for s in sorted(U.get_sessions(), key=lambda s: s['id'])])\n")
        out = subprocess.run([sys.executable, "-c", code], cwd=_ROOT, capture_output=True, text=True,
                             env={**os.environ, "MERCHANTPOS_HOME": home})
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(eval(out.stdout.strip().splitlines()[-1]),
                         [(1, 1, 1, "C01-0001"), (2, 2, 1, "C02-0001"), (3, 1, 2, "C01-0002"),
                          (4, 1, 3, "C01-0003"), (5, 2, 2, "C02-0002"),
                          (6, 1, 4, "C01-0004")])           # the next one carries on from the old count


if __name__ == "__main__":
    unittest.main()
