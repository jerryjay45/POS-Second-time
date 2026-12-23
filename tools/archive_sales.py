#!/usr/bin/env python3
"""
Archive old sales out of the live sales database, so it stays small and fast.

A standalone program: close the POS on every till, then run it. It works on the same files the Python and
Rust apps use (checkout.db), and never touches products or users.

    python tools/archive_sales.py status                    what is in the live file and in the archives
    python tools/archive_sales.py preview                   what WOULD move (changes nothing)
    python tools/archive_sales.py run                       move it (asks you to confirm)
    python tools/archive_sales.py find T01-0042             look a receipt up, live or archived
    python tools/archive_sales.py restore T01-0042          bring one archived receipt back (a late refund)

Options:  --keep-months N   keep this many months in the live file (default 24, never less than 6)
          --data-dir PATH   the folder with checkout.db (default: where the app keeps its data)

How it is safe
  * Old receipts are COPIED to archive/sales_<year>.db first, checked (row counts and money totals must match),
    and only then removed from the live file. Nothing is deleted without a verified copy.
  * A backup of the live file is made before anything changes (archive/pre_archive_*.db, the last 3 are kept).
  * It refuses to run while a till session is open or while another program has the sales file open.
  * Receipts newer than --keep-months are never touched (refunds are normally allowed for about two months),
    nor any receipt that has a recent refund, nor the newest receipt of each terminal (numbering continues
    from it).
  * Reports keep working: before the old receipts leave, their totals are added to small summary tables
    (sales_daily, sales_monthly_items, sales_daily_refunds) that stay in the live file.
"""
import argparse
import datetime as dt
import glob
import os
import sqlite3
import sys
import time

MIN_KEEP_MONTHS = 6          # refunds are valid for about two months: this leaves a wide margin
DEFAULT_KEEP_MONTHS = 24
KEEP_BACKUPS = 3

CHILD_TABLES = ("receipts", "receipt_items", "refunds", "refund_items")

SUMMARY_SCHEMA = """
CREATE TABLE IF NOT EXISTS sales_daily (
    day TEXT NOT NULL, status TEXT NOT NULL, payment_method TEXT NOT NULL,
    receipts INTEGER NOT NULL DEFAULT 0, subtotal REAL NOT NULL DEFAULT 0, gct_amount REAL NOT NULL DEFAULT 0,
    discount_amount REAL NOT NULL DEFAULT 0, total REAL NOT NULL DEFAULT 0,
    PRIMARY KEY (day, status, payment_method)
);
CREATE TABLE IF NOT EXISTS sales_monthly_items (
    month TEXT NOT NULL, product_id INTEGER NOT NULL DEFAULT 0, product_name TEXT NOT NULL,
    quantity INTEGER NOT NULL DEFAULT 0, amount REAL NOT NULL DEFAULT 0,
    PRIMARY KEY (month, product_id, product_name)
);
CREATE TABLE IF NOT EXISTS sales_daily_refunds (
    day TEXT NOT NULL, refund_type TEXT NOT NULL,
    refunds INTEGER NOT NULL DEFAULT 0, amount REAL NOT NULL DEFAULT 0,
    PRIMARY KEY (day, refund_type)
);
CREATE TABLE IF NOT EXISTS archive_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    kind TEXT NOT NULL,                  -- 'archive' | 'restore'
    archive_file TEXT NOT NULL,
    cutoff TEXT,
    receipts INTEGER NOT NULL, items INTEGER NOT NULL, total REAL NOT NULL
);
"""


class ArchiveError(Exception):
    """Something the person running the tool should read and act on."""


# ── small helpers ───────────────────────────────────────────────────────────

def add_months(d: dt.date, months: int) -> dt.date:
    y, m = divmod(d.year * 12 + (d.month - 1) + months, 12)
    m += 1
    last = [31, 29 if (y % 4 == 0 and (y % 100 != 0 or y % 400 == 0)) else 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31][m - 1]
    return dt.date(y, m, min(d.day, last))


def cutoff_for(keep_months: int, today: dt.date | None = None) -> str:
    if keep_months < MIN_KEEP_MONTHS:
        raise ArchiveError(
            f"--keep-months {keep_months} is too small. Refunds can still be allowed on sales that recent, so the "
            f"live file must keep at least {MIN_KEEP_MONTHS} months.")
    return add_months(today or dt.date.today(), -keep_months).isoformat()


def default_data_dir() -> str:
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    try:
        import config
        return config.DATA_DIR
    except Exception as e:                                              # pragma: no cover
        raise ArchiveError(f"Could not find the data folder ({e}). Use --data-dir PATH.")


def mb(path: str) -> float:
    return os.path.getsize(path) / 1_048_576 if os.path.exists(path) else 0.0


def table_columns(con, table: str, schema: str = "main") -> list[str]:
    return [r[1] for r in con.execute(f"PRAGMA {schema}.table_info({table})")]


def schema_sql() -> str:
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from core.db_checkout import SCHEMA
    return SCHEMA


class Paths:
    def __init__(self, data_dir: str):
        self.data_dir = data_dir
        self.checkout = os.path.join(data_dir, "checkout.db")
        self.users = os.path.join(data_dir, "users.db")
        self.archive_dir = os.path.join(data_dir, "archive")

    def archive_file(self, year: str) -> str:
        return os.path.join(self.archive_dir, f"sales_{year}.db")

    def archives(self) -> list[str]:
        return sorted(glob.glob(os.path.join(self.archive_dir, "sales_*.db")))


# ── connections and safety checks ───────────────────────────────────────────

def open_exclusive(paths: Paths) -> sqlite3.Connection:
    """The live sales file, locked for this program alone. Fails if the POS (or anything else) has it open."""
    if not os.path.exists(paths.checkout):
        raise ArchiveError(f"There is no checkout.db in {paths.data_dir}.")
    con = sqlite3.connect(paths.checkout, timeout=3, isolation_level=None)
    con.row_factory = sqlite3.Row
    try:
        con.execute("PRAGMA locking_mode=EXCLUSIVE")
        con.execute("BEGIN EXCLUSIVE")
        con.execute("COMMIT")
    except sqlite3.OperationalError:
        con.close()
        raise ArchiveError("The sales file is in use. Close the POS on every till (and any report or backup "
                           "program) and try again.")
    return con


def refuse_if_session_open(paths: Paths):
    if not os.path.exists(paths.users):
        return
    c = sqlite3.connect(paths.users, timeout=3)
    try:
        n = c.execute("SELECT COUNT(*) FROM sessions WHERE status = 'open'").fetchone()[0]
    except sqlite3.OperationalError:
        n = 0
    finally:
        c.close()
    if n:
        raise ArchiveError(f"{n} till session{'s are' if n != 1 else ' is'} still open. Close every shift "
                           f"(count the drawer) before archiving.")


def quick_check(con: sqlite3.Connection):
    res = con.execute("PRAGMA quick_check").fetchone()[0]
    if res != "ok":
        raise ArchiveError(f"The sales file failed its integrity check ({res}). Restore a backup before archiving.")


def backup_live(con: sqlite3.Connection, paths: Paths) -> str:
    os.makedirs(paths.archive_dir, exist_ok=True)
    dest = os.path.join(paths.archive_dir, f"pre_archive_{time.strftime('%Y%m%d_%H%M%S')}.db")
    out = sqlite3.connect(dest)
    try:
        con.backup(out)
    finally:
        out.close()
    old = sorted(glob.glob(os.path.join(paths.archive_dir, "pre_archive_*.db")))
    for f in old[:-KEEP_BACKUPS]:
        os.remove(f)
    return dest


# ── choosing what moves ─────────────────────────────────────────────────────

def pick_receipts(con: sqlite3.Connection, cutoff: str):
    """Temp table _arch_all: the receipts older than the cutoff that are safe to move."""
    con.execute("DROP TABLE IF EXISTS temp._arch_all")
    con.execute("CREATE TEMP TABLE _arch_all (id INTEGER PRIMARY KEY)")
    con.execute(
        """INSERT INTO _arch_all (id)
           SELECT id FROM receipts
           WHERE created_at < :cutoff
             -- each terminal keeps its newest receipt, so receipt numbering continues
             AND id NOT IN (SELECT MAX(id) FROM receipts GROUP BY substr(receipt_number, 1, instr(receipt_number, '-')))
             -- a recent refund on an old receipt keeps the receipt in the live file
             AND id NOT IN (SELECT receipt_id FROM refunds WHERE created_at >= :cutoff)""",
        {"cutoff": cutoff})


def years_in(con) -> list[str]:
    return [r[0] for r in con.execute(
        "SELECT DISTINCT substr(created_at, 1, 4) FROM receipts WHERE id IN (SELECT id FROM temp._arch_all) ORDER BY 1")]


def set_year(con, year: str):
    con.execute("DROP TABLE IF EXISTS temp._arch")
    con.execute("CREATE TEMP TABLE _arch (id INTEGER PRIMARY KEY)")
    con.execute("INSERT INTO _arch (id) SELECT id FROM receipts WHERE id IN (SELECT id FROM temp._arch_all) "
                "AND substr(created_at, 1, 4) = ?", (year,))


def measure(con, schema: str = "main") -> dict:
    """Counts and money for the receipts in temp._arch, read from `schema` (main or the attached archive)."""
    s = schema
    return {
        "receipts": tuple(con.execute(f"SELECT COUNT(*), ROUND(COALESCE(SUM(total), 0), 2) FROM {s}.receipts "
                                      f"WHERE id IN (SELECT id FROM temp._arch)").fetchone()),
        "items": tuple(con.execute(f"SELECT COUNT(*), ROUND(COALESCE(SUM(line_total), 0), 2) FROM {s}.receipt_items "
                                   f"WHERE receipt_id IN (SELECT id FROM temp._arch)").fetchone()),
        "refunds": tuple(con.execute(f"SELECT COUNT(*), ROUND(COALESCE(SUM(amount), 0), 2) FROM {s}.refunds "
                                     f"WHERE receipt_id IN (SELECT id FROM temp._arch)").fetchone()),
        "refund_items": tuple(con.execute(
            f"SELECT COUNT(*), ROUND(COALESCE(SUM(line_amount), 0), 2) FROM {s}.refund_items WHERE refund_id IN "
            f"(SELECT id FROM {s}.refunds WHERE receipt_id IN (SELECT id FROM temp._arch))").fetchone()),
    }


# ── summaries (what keeps reports working once the detail has moved) ────────

def apply_summaries(con, sign: int):
    """Add (+1) or take away (-1) the receipts in temp._arch from the summary tables."""
    s = int(sign)
    con.execute(f"""
        INSERT INTO sales_daily (day, status, payment_method, receipts, subtotal, gct_amount, discount_amount, total)
        SELECT substr(created_at, 1, 10), status, payment_method, COUNT(*) * {s}, ROUND(SUM(subtotal) * {s}, 2),
               ROUND(SUM(gct_amount) * {s}, 2), ROUND(SUM(discount_amount) * {s}, 2), ROUND(SUM(total) * {s}, 2)
        FROM receipts WHERE id IN (SELECT id FROM temp._arch) GROUP BY 1, 2, 3
        ON CONFLICT (day, status, payment_method) DO UPDATE SET
            receipts = receipts + excluded.receipts, subtotal = ROUND(subtotal + excluded.subtotal, 2),
            gct_amount = ROUND(gct_amount + excluded.gct_amount, 2),
            discount_amount = ROUND(discount_amount + excluded.discount_amount, 2),
            total = ROUND(total + excluded.total, 2)""")
    con.execute(f"""
        INSERT INTO sales_monthly_items (month, product_id, product_name, quantity, amount)
        SELECT substr(r.created_at, 1, 7), COALESCE(ri.product_id, 0), ri.product_name,
               SUM(ri.quantity) * {s}, ROUND(SUM(ri.line_total) * {s}, 2)
        FROM receipt_items ri JOIN receipts r ON r.id = ri.receipt_id
        WHERE r.id IN (SELECT id FROM temp._arch) AND r.status != 'voided' GROUP BY 1, 2, 3
        ON CONFLICT (month, product_id, product_name) DO UPDATE SET
            quantity = quantity + excluded.quantity, amount = ROUND(amount + excluded.amount, 2)""")
    con.execute(f"""
        INSERT INTO sales_daily_refunds (day, refund_type, refunds, amount)
        SELECT substr(created_at, 1, 10), refund_type, COUNT(*) * {s}, ROUND(SUM(amount) * {s}, 2)
        FROM refunds WHERE receipt_id IN (SELECT id FROM temp._arch) GROUP BY 1, 2
        ON CONFLICT (day, refund_type) DO UPDATE SET
            refunds = refunds + excluded.refunds, amount = ROUND(amount + excluded.amount, 2)""")
    con.execute("DELETE FROM sales_daily WHERE receipts = 0")
    con.execute("DELETE FROM sales_monthly_items WHERE quantity = 0 AND amount = 0")
    con.execute("DELETE FROM sales_daily_refunds WHERE refunds = 0")


# ── copying between the live file and an archive file ───────────────────────

def _rows_where(table: str) -> str:
    return {
        "receipts": "id IN (SELECT id FROM temp._arch)",
        "receipt_items": "receipt_id IN (SELECT id FROM temp._arch)",
        "refunds": "receipt_id IN (SELECT id FROM temp._arch)",
        "refund_items": "refund_id IN (SELECT id FROM {src}.refunds WHERE receipt_id IN (SELECT id FROM temp._arch))",
    }[table]


def copy_rows(con, src: str, dst: str):
    """INSERT OR IGNORE the receipts in temp._arch (and their lines and refunds) from schema src into schema dst."""
    for table in CHILD_TABLES:
        cols = [c for c in table_columns(con, table, src) if c in table_columns(con, table, dst)]
        col_list = ", ".join(cols)
        where = _rows_where(table).format(src=src)
        con.execute(f"INSERT OR IGNORE INTO {dst}.{table} ({col_list}) SELECT {col_list} FROM {src}.{table} WHERE {where}")


def delete_rows(con, schema: str):
    s = schema
    con.execute(f"DELETE FROM {s}.refund_items WHERE refund_id IN "
                f"(SELECT id FROM {s}.refunds WHERE receipt_id IN (SELECT id FROM temp._arch))")
    con.execute(f"DELETE FROM {s}.refunds WHERE receipt_id IN (SELECT id FROM temp._arch)")
    con.execute(f"DELETE FROM {s}.receipt_items WHERE receipt_id IN (SELECT id FROM temp._arch)")
    con.execute(f"DELETE FROM {s}.receipts WHERE id IN (SELECT id FROM temp._arch)")


def ensure_archive_file(path: str):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    new = not os.path.exists(path)
    c = sqlite3.connect(path)
    try:
        c.execute("PRAGMA journal_mode=DELETE")          # one self-contained file
        if new:
            c.executescript(schema_sql())
        elif "paid_session_id" not in table_columns(c, "refunds"):    # archive from an older version
            c.execute("ALTER TABLE refunds ADD COLUMN paid_session_id INTEGER DEFAULT NULL")
            c.commit()
    finally:
        c.close()


# ── commands ────────────────────────────────────────────────────────────────

def plan(con, cutoff: str) -> list[dict]:
    pick_receipts(con, cutoff)
    out = []
    for year in years_in(con):
        set_year(con, year)
        m = measure(con)
        rng = con.execute("SELECT MIN(created_at), MAX(created_at) FROM receipts WHERE id IN (SELECT id FROM temp._arch)").fetchone()
        out.append({"year": year, "receipts": m["receipts"][0], "money": m["receipts"][1], "items": m["items"][0],
                    "from": rng[0], "to": rng[1], "refunds": m["refunds"][0]})
    return out


def cmd_status(paths: Paths, args):
    con = sqlite3.connect(f"file:{paths.checkout}?mode=ro", uri=True) if os.path.exists(paths.checkout) else None
    if con is None:
        raise ArchiveError(f"There is no checkout.db in {paths.data_dir}.")
    r = con.execute("SELECT COUNT(*), MIN(created_at), MAX(created_at) FROM receipts").fetchone()
    n_items = con.execute("SELECT COUNT(*) FROM receipt_items").fetchone()[0]
    print(f"Live sales file: {paths.checkout}  ({mb(paths.checkout):.0f} MB)")
    print(f"  {r[0]:,} receipts, {n_items:,} lines, from {r[1] or '-'} to {r[2] or '-'}")
    has_log = con.execute("SELECT 1 FROM sqlite_master WHERE name = 'archive_log'").fetchone()
    if has_log:
        for row in con.execute("SELECT run_at, kind, archive_file, receipts, total FROM archive_log ORDER BY id DESC LIMIT 5"):
            print(f"  last runs: {row[0]}  {row[1]:<8} {os.path.basename(row[2])}  {row[3]:,} receipts  ${row[4]:,.2f}")
    con.close()
    files = paths.archives()
    print(f"\nArchives in {paths.archive_dir}:" if files else "\nNo archives yet.")
    for f in files:
        c = sqlite3.connect(f"file:{f}?mode=ro", uri=True)
        a = c.execute("SELECT COUNT(*), MIN(created_at), MAX(created_at) FROM receipts").fetchone()
        c.close()
        print(f"  {os.path.basename(f):<18} {mb(f):7.0f} MB   {a[0]:,} receipts, {a[1]} to {a[2]}")


def cmd_preview(paths: Paths, args):
    cutoff = cutoff_for(args.keep_months)
    if not os.path.exists(paths.checkout):
        raise ArchiveError(f"There is no checkout.db in {paths.data_dir}.")
    con = sqlite3.connect(f"file:{paths.checkout}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    try:
        rows = plan(con, cutoff)
        live_n = con.execute("SELECT COUNT(*) FROM receipts").fetchone()[0]
    finally:
        con.close()
    print(f"Keeping the last {args.keep_months} months in the live file (receipts before {cutoff} can move).")
    if not rows:
        print("Nothing to archive.")
        return
    tot_r = sum(r["receipts"] for r in rows)
    tot_i = sum(r["items"] for r in rows)
    for r in rows:
        print(f"  {r['year']}: {r['receipts']:>9,} receipts  {r['items']:>10,} lines  ${r['money']:>14,.2f}  ({r['from'][:10]} to {r['to'][:10]})")
    share = tot_r / max(live_n, 1)
    print(f"  total: {tot_r:,} receipts, {tot_i:,} lines - about {mb(paths.checkout) * share:.0f} MB of the {mb(paths.checkout):.0f} MB file")
    print("\nNothing has been changed. To go ahead, close the POS everywhere and run:  archive_sales.py run")


def cmd_run(paths: Paths, args):
    cutoff = cutoff_for(args.keep_months)
    refuse_if_session_open(paths)
    con = open_exclusive(paths)
    try:
        quick_check(con)
        steps = plan(con, cutoff)
        if not steps:
            print("Nothing to archive.")
            return
        for r in steps:
            print(f"  {r['year']}: {r['receipts']:,} receipts, {r['items']:,} lines, ${r['money']:,.2f}")
        if not args.yes:
            if input("\nType ARCHIVE to move these receipts out of the live file: ").strip() != "ARCHIVE":
                print("Cancelled. Nothing was changed.")
                return
        con.executescript(SUMMARY_SCHEMA)
        print(f"\nBackup: {backup_live(con, paths)}")
        for r in steps:
            year = r["year"]
            set_year(con, year)
            before = measure(con)
            target = paths.archive_file(year)
            ensure_archive_file(target)
            con.execute("ATTACH DATABASE ? AS arc", (target,))
            try:
                con.execute("BEGIN IMMEDIATE")
                copy_rows(con, "main", "arc")
                con.execute("COMMIT")
                after = measure(con, "arc")
                if after != before:
                    raise ArchiveError(f"The copy for {year} does not match the original ({before} vs {after}). "
                                       f"Nothing was removed from the live file.")
                # summaries, removal and the log entry go together or not at all
                con.execute("BEGIN IMMEDIATE")
                apply_summaries(con, +1)
                delete_rows(con, "main")
                con.execute("INSERT INTO archive_log (kind, archive_file, cutoff, receipts, items, total) VALUES "
                            "('archive', ?, ?, ?, ?, ?)",
                            (target, cutoff, before["receipts"][0], before["items"][0], before["receipts"][1]))
                con.execute("COMMIT")
            except BaseException:
                if con.in_transaction:
                    con.execute("ROLLBACK")
                raise
            finally:
                con.execute("DETACH DATABASE arc")
            print(f"  {year}: moved {before['receipts'][0]:,} receipts to {os.path.basename(target)}")
        print("\nDone. The live file keeps its size until it is compacted, but it stops growing.")
        print("To shrink the file on disk, run VACUUM on checkout.db after hours (needs free disk space).")
    finally:
        con.close()


def _find_in(path: str, number: str):
    c = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    c.row_factory = sqlite3.Row
    r = c.execute("SELECT * FROM receipts WHERE receipt_number = ?", (number,)).fetchone()
    return c, r


def cmd_find(paths: Paths, args):
    number = args.number.strip().upper()
    for path in [paths.checkout] + paths.archives():
        if not os.path.exists(path):
            continue
        c, r = _find_in(path, number)
        if r is None:
            c.close()
            continue
        where = "the live file" if path == paths.checkout else os.path.basename(path)
        print(f"{number} is in {where}")
        print(f"  {r['created_at']}  status {r['status']}  {r['payment_method']}  total ${r['total']:,.2f}  "
              f"(subtotal {r['subtotal']:,.2f}, GCT {r['gct_amount']:,.2f}, discount {r['discount_amount']:,.2f})")
        for it in c.execute("SELECT * FROM receipt_items WHERE receipt_id = ?", (r["id"],)):
            print(f"    {it['quantity']:>4} x {it['product_name']:<40} ${it['line_total']:>10,.2f}")
        for rf in c.execute("SELECT * FROM refunds WHERE receipt_id = ?", (r["id"],)):
            print(f"    refund ({rf['refund_type']}) {rf['created_at']}  ${rf['amount']:,.2f}  {rf['reason']}")
        c.close()
        return
    raise ArchiveError(f"No receipt {number} in the live file or the archives.")


def cmd_restore(paths: Paths, args):
    number = args.number.strip().upper()
    refuse_if_session_open(paths)
    con = open_exclusive(paths)
    try:
        con.executescript(SUMMARY_SCHEMA)
        for path in paths.archives():
            row = sqlite3.connect(f"file:{path}?mode=ro", uri=True).execute(
                "SELECT id FROM receipts WHERE receipt_number = ?", (number,)).fetchone()
            if row is None:
                continue
            if con.execute("SELECT 1 FROM receipts WHERE receipt_number = ?", (number,)).fetchone():
                raise ArchiveError(f"{number} is already in the live file.")
            if not args.yes and input(f"Bring {number} back from {os.path.basename(path)}? Type RESTORE: ").strip() != "RESTORE":
                print("Cancelled.")
                return
            backup_live(con, paths)
            con.execute("ATTACH DATABASE ? AS arc", (path,))
            try:
                con.execute("DROP TABLE IF EXISTS temp._arch")
                con.execute("CREATE TEMP TABLE _arch (id INTEGER PRIMARY KEY)")
                con.execute("INSERT INTO _arch (id) SELECT id FROM arc.receipts WHERE receipt_number = ?", (number,))
                before = measure(con, "arc")
                con.execute("BEGIN IMMEDIATE")
                copy_rows(con, "arc", "main")
                if measure(con, "main") != before:
                    raise ArchiveError("The restored copy does not match the archive; nothing was changed.")
                apply_summaries(con, -1)              # the detail is back in the live file, so it leaves the summaries
                con.execute("INSERT INTO archive_log (kind, archive_file, receipts, items, total) VALUES ('restore', ?, ?, ?, ?)",
                            (path, before["receipts"][0], before["items"][0], before["receipts"][1]))
                con.execute("COMMIT")
                con.execute("BEGIN IMMEDIATE")
                delete_rows(con, "arc")
                con.execute("COMMIT")
            except BaseException:
                if con.in_transaction:
                    con.execute("ROLLBACK")
                raise
            finally:
                con.execute("DETACH DATABASE arc")
            print(f"{number} is back in the live file.")
            return
        raise ArchiveError(f"No receipt {number} in the archives.")
    finally:
        con.close()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Archive old sales out of the live sales database.")
    ap.add_argument("command", choices=["status", "preview", "run", "find", "restore"])
    ap.add_argument("number", nargs="?", help="receipt number, for find / restore")
    ap.add_argument("--keep-months", type=int, default=DEFAULT_KEEP_MONTHS)
    ap.add_argument("--data-dir")
    ap.add_argument("--yes", action="store_true", help="do not ask for confirmation")
    args = ap.parse_args(argv)
    try:
        paths = Paths(args.data_dir or default_data_dir())
        if args.command in ("find", "restore") and not args.number:
            raise ArchiveError(f"{args.command} needs a receipt number, like T01-0042.")
        {"status": cmd_status, "preview": cmd_preview, "run": cmd_run, "find": cmd_find, "restore": cmd_restore}[args.command](paths, args)
        return 0
    except ArchiveError as e:
        print(f"\n{e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
