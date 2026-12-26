"""
core/db_checkout.py
Checkout database — receipts, line items, void/refund/exchange records.

Tables
------
receipts      — one row per completed transaction
receipt_items — line items per receipt (snapshot of what was sold: name,
                barcode, price — doesn't change even if the product is later
                renamed or deleted in products.db)
refunds       — one row per void / full / partial refund / exchange action
                taken against a receipt
refund_items  — item-level detail for a refund action. Each row is tied to
                the exact receipt_items row it affects via receipt_item_id
                (a real, DB-enforced FK — receipt_items lives in this same
                file, unlike product_id/user_id elsewhere which cross files).

Reconciliation
--------------
Every refund_items row links to a specific receipt_items row and records
how many units of that line are being refunded. Before inserting, the
cumulative quantity already refunded against that line (across all past
refund actions) plus the new request is checked against the line's original
quantity — this is what prevents refunding the same units twice, which was
the core issue with the previous design (refund_items had no link back to
what was actually sold).

Soft (undeclared, cross-file) references — documented, not DB-enforced:
  receipts.user_id, receipts.session_id -> users.db
  receipt_items.product_id              -> products.db (NULL for misc/one-off items)
  refunds.user_id                       -> users.db
  refund_items.exchange_for_product_id  -> products.db
These rely on the UI only ever offering valid IDs (search/dropdown-driven
selection), per the agreed lightweight approach for cross-file references.
"""

import sqlite3
import threading
from contextlib import contextmanager
from config import DB_CHECKOUT
from utils.quantity import clean_qty, fmt_qty

_local = threading.local()


@contextmanager
def _conn():
    if not hasattr(_local, "conn") or _local.conn is None:
        _local.conn = sqlite3.connect(DB_CHECKOUT, check_same_thread=False)
        _local.conn.row_factory = sqlite3.Row
        _local.conn.execute("PRAGMA journal_mode=WAL")
        # Deliberately NOT synchronous=NORMAL here: this file holds the sales record, and
        # NORMAL can lose the last committed sale on a power cut (the receipt would already
        # be printed). The default FULL costs one disk sync per sale, which is acceptable.
        _local.conn.execute("PRAGMA foreign_keys=ON")
    try:
        yield _local.conn
    except Exception:
        _local.conn.rollback()
        raise


# ── Schema ────────────────────────────────────────────────────────────────────

SCHEMA = """
CREATE TABLE IF NOT EXISTS receipts (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    receipt_number  TEXT    NOT NULL UNIQUE,   -- e.g. "T01-0041"
    user_id         INTEGER NOT NULL,          -- cashier — soft ref, users.db
    session_id      INTEGER NOT NULL,          -- soft ref, users.db
    subtotal        REAL    NOT NULL DEFAULT 0.0,
    gct_amount      REAL    NOT NULL DEFAULT 0.0,
    discount_amount REAL    NOT NULL DEFAULT 0.0,
    total           REAL    NOT NULL DEFAULT 0.0,
    payment_method  TEXT    NOT NULL DEFAULT 'cash'
                            CHECK(payment_method IN ('cash','card','split')),
    cash_tendered   REAL    DEFAULT NULL,
    card_amount     REAL    DEFAULT NULL,
    change_given    REAL    DEFAULT NULL,
    gct_rate        REAL    DEFAULT NULL,      -- rate charged, e.g. 0.15 (NULL on older sales)
    status          TEXT    NOT NULL DEFAULT 'completed'
                            CHECK(status IN ('completed','voided','refunded')),
    created_at      TEXT    NOT NULL DEFAULT (datetime('now', 'localtime'))
);

CREATE TABLE IF NOT EXISTS receipt_items (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    receipt_id      INTEGER NOT NULL REFERENCES receipts(id) ON DELETE CASCADE,
    product_id      INTEGER,            -- soft ref, products.db — NULL for
                                         -- misc/one-off items with no product record
    barcode         TEXT    NOT NULL,
    product_name    TEXT    NOT NULL,
    quantity        INTEGER NOT NULL DEFAULT 1,
    unit_price      REAL    NOT NULL,
    discount_amount REAL    NOT NULL DEFAULT 0.0,
    gct_amount      REAL    NOT NULL DEFAULT 0.0,
    line_total      REAL    NOT NULL
);

CREATE TABLE IF NOT EXISTS refunds (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    receipt_id      INTEGER NOT NULL REFERENCES receipts(id) ON DELETE CASCADE,
    user_id         INTEGER NOT NULL,   -- soft ref, users.db — who authorised it
    refund_type     TEXT    NOT NULL CHECK(refund_type IN ('void','partial','full','exchange')),
    reason          TEXT    NOT NULL DEFAULT '',
    amount          REAL    NOT NULL DEFAULT 0.0,  -- computed from refund_items, not caller-supplied
    paid_session_id INTEGER DEFAULT NULL,  -- soft ref, users.db: the shift that paid it (NULL = the sale's shift)
    created_at      TEXT    NOT NULL DEFAULT (datetime('now', 'localtime'))
);

CREATE TABLE IF NOT EXISTS refund_items (
    id                       INTEGER PRIMARY KEY AUTOINCREMENT,
    refund_id                INTEGER NOT NULL REFERENCES refunds(id)       ON DELETE CASCADE,
    receipt_item_id          INTEGER NOT NULL REFERENCES receipt_items(id) ON DELETE CASCADE,
    quantity                 INTEGER NOT NULL CHECK(quantity > 0),
    line_amount              REAL    NOT NULL DEFAULT 0.0,  -- proportional line_total for this quantity
    -- Exchange-only: what it was swapped for (a NEW product, not on the
    -- original receipt, so no receipt_item_id available for this side)
    exchange_for_name        TEXT    DEFAULT NULL,
    exchange_for_product_id  INTEGER DEFAULT NULL  -- soft ref, products.db
);

CREATE INDEX IF NOT EXISTS idx_receipts_number     ON receipts(receipt_number);
CREATE INDEX IF NOT EXISTS idx_receipts_user       ON receipts(user_id);
CREATE INDEX IF NOT EXISTS idx_receipts_session    ON receipts(session_id);
CREATE INDEX IF NOT EXISTS idx_receipts_date       ON receipts(created_at);
CREATE INDEX IF NOT EXISTS idx_items_receipt       ON receipt_items(receipt_id);
CREATE INDEX IF NOT EXISTS idx_refunds_receipt     ON refunds(receipt_id);
CREATE INDEX IF NOT EXISTS idx_refund_items_refund ON refund_items(refund_id);
CREATE INDEX IF NOT EXISTS idx_refund_items_ritem  ON refund_items(receipt_item_id);
"""


def init_db():
    with _conn() as con:
        con.executescript(SCHEMA)
        if "paid_session_id" not in {r[1] for r in con.execute("PRAGMA table_info(refunds)")}:
            con.execute("ALTER TABLE refunds ADD COLUMN paid_session_id INTEGER DEFAULT NULL")
        if "unit" not in {r[1] for r in con.execute("PRAGMA table_info(receipt_items)")}:
            con.execute("ALTER TABLE receipt_items ADD COLUMN unit TEXT DEFAULT NULL")   # 'lb' / 'kg'
        if "gct_rate" not in {r[1] for r in con.execute("PRAGMA table_info(receipts)")}:
            con.execute("ALTER TABLE receipts ADD COLUMN gct_rate REAL DEFAULT NULL")
        con.execute("CREATE INDEX IF NOT EXISTS idx_refunds_paid_session ON refunds(paid_session_id)")
        con.commit()


# ── Receipt number generator ──────────────────────────────────────────────────

def _next_receipt_number(con) -> str:
    """Generate next receipt number using terminal ID prefix e.g. T01-0042."""
    try:
        from core.db_config import get as cfg_get
        tid = cfg_get("terminal_id", "T01").strip().upper() or "T01"
    except Exception:
        tid = "T01"

    prefix = f"{tid}-"
    row = con.execute(
        "SELECT receipt_number FROM receipts WHERE receipt_number LIKE ? "
        "ORDER BY id DESC LIMIT 1",
        (f"{prefix}%",)
    ).fetchone()

    if row:
        try:
            num = int(row["receipt_number"].split("-")[-1]) + 1
        except (ValueError, IndexError):
            num = 1
    else:
        num = 1
    return f"{prefix}{num:04d}"


# ── Receipts ──────────────────────────────────────────────────────────────────

def save_receipt(
    user_id: int,
    session_id: int,
    items: list[dict],
    subtotal: float,
    gct_amount: float,
    discount_amount: float,
    total: float,
    payment_method: str = "cash",
    cash_tendered: float = None,
    card_amount: float = None,
    change_given: float = None,
    gct_rate: float = None,
) -> dict:
    """Persist a completed transaction. Returns the saved receipt dict
    including the auto-generated receipt_number.

    items dicts must contain:
        product_id, barcode, product_name, quantity,
        unit_price, discount_amount, gct_amount, line_total
    """
    with _conn() as con:
        receipt_number = _next_receipt_number(con)
        cur = con.execute(
            """INSERT INTO receipts
               (receipt_number, user_id, session_id, subtotal, gct_amount,
                discount_amount, total, payment_method,
                cash_tendered, card_amount, change_given, gct_rate)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
            (receipt_number, user_id, session_id, subtotal, gct_amount,
             discount_amount, total, payment_method,
             cash_tendered, card_amount, change_given, gct_rate)
        )
        receipt_id = cur.lastrowid
        con.executemany(
            """INSERT INTO receipt_items
               (receipt_id, product_id, barcode, product_name,
                quantity, unit_price, discount_amount, gct_amount, line_total, unit)
               VALUES (?,?,?,?,?,?,?,?,?,?)""",
            [(receipt_id,
              it["product_id"], it["barcode"], it["product_name"],
              it["quantity"], it["unit_price"], it["discount_amount"],
              it["gct_amount"], it["line_total"], it.get("unit"))
             for it in items]
        )
        con.commit()
        return get_receipt_by_id(receipt_id)


def get_receipt_by_id(receipt_id: int) -> dict | None:
    with _conn() as con:
        row = con.execute(
            "SELECT * FROM receipts WHERE id = ?", (receipt_id,)
        ).fetchone()
        if not row:
            return None
        receipt = dict(row)
        receipt["items"] = [
            dict(r) for r in con.execute(
                "SELECT * FROM receipt_items WHERE receipt_id = ?", (receipt_id,)
            )
        ]
    receipt["cashier_name"] = cashier_name_for(receipt.get("user_id"))
    return receipt


def cashier_name_for(user_id) -> str:
    """The cashier's full name for a receipt (users live in their own database, so this can't be a
    join). The receipt formatters and the pickup ticket print it as 'Cashier:'; empty when unknown."""
    if user_id is None:
        return ""
    try:
        from core.db_users import get_user_by_id
        user = get_user_by_id(user_id)
        return (user or {}).get("full_name") or ""
    except Exception:
        return ""


def get_receipt_by_number(receipt_number: str) -> dict | None:
    with _conn() as con:
        row = con.execute(
            "SELECT id FROM receipts WHERE receipt_number = ?", (receipt_number,)
        ).fetchone()
        return get_receipt_by_id(row["id"]) if row else None


_GIVEN_BACK = ("EXISTS (SELECT 1 FROM refunds rf WHERE rf.receipt_id = receipts.id "
               "AND rf.refund_type IN ('partial','full'))")


def _receipt_filter(user_id=None, session_id=None, status=None, search="",
                    date_from="", date_to="", cashier_ids=(), refunds_apart=False):
    """The WHERE clause shared by the list and its count.

    refunds_apart: a part-refunded sale (still 'completed' in the table) counts as
    "refunded" and not as "completed". `cashier_ids` also match the search.
    """
    q, params = " WHERE 1=1", []
    if user_id    is not None: q += " AND user_id = ?";    params.append(user_id)
    if session_id is not None: q += " AND session_id = ?"; params.append(session_id)
    if refunds_apart and status == "refunded":
        q += f" AND (status = 'refunded' OR (status = 'completed' AND {_GIVEN_BACK}))"
    elif refunds_apart and status == "completed":
        q += f" AND status = 'completed' AND NOT {_GIVEN_BACK}"
    elif status:
        q += " AND status = ?"; params.append(status)
    if search:
        ids = [int(i) for i in cashier_ids]
        by_cashier = f" OR user_id IN ({','.join('?' * len(ids))})" if ids else ""
        q += f" AND (receipt_number LIKE ?{by_cashier})"
        params += [f"%{search}%", *ids]
    # Plain range comparisons on created_at (not date(created_at)) so the
    # idx_receipts_date index can be used instead of scanning every receipt.
    if date_from: q += " AND created_at >= ?";               params.append(date_from)
    if date_to:   q += " AND created_at < date(?, '+1 day')"; params.append(date_to)
    return q, params


def count_receipts(
    user_id: int = None, session_id: int = None,
    status: str = None, search: str = "",
    date_from: str = "", date_to: str = "",
    cashier_ids=(), refunds_apart: bool = False,
) -> int:
    where, params = _receipt_filter(user_id, session_id, status, search, date_from,
                                    date_to, cashier_ids, refunds_apart)
    with _conn() as con:
        return con.execute("SELECT COUNT(*) FROM receipts" + where, params).fetchone()[0]


def get_receipts(
    user_id: int = None, session_id: int = None, status: str = None,
    search: str = "", date_from: str = "", date_to: str = "",
    limit: int = 200, offset: int = 0,
    cashier_ids=(), refunds_apart: bool = False,
) -> list[dict]:
    where, params = _receipt_filter(user_id, session_id, status, search, date_from,
                                    date_to, cashier_ids, refunds_apart)
    q = "SELECT * FROM receipts" + where + " ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?"
    with _conn() as con:
        return [dict(r) for r in con.execute(q, [*params, limit, offset])]


def part_refunded_ids(receipt_ids: list[int]) -> set[int]:
    """Which of these sales have had something given back."""
    if not receipt_ids:
        return set()
    marks = ",".join("?" * len(receipt_ids))
    with _conn() as con:
        return {r[0] for r in con.execute(
            f"SELECT receipt_id FROM refunds WHERE refund_type IN ('partial','full') "
            f"AND receipt_id IN ({marks})", receipt_ids)}


def days_with_sales(month: str) -> set[str]:
    """The dates ('YYYY-MM-DD') in the month 'YYYY-MM' that have a receipt."""
    with _conn() as con:
        return {r[0] for r in con.execute(
            "SELECT DISTINCT substr(created_at, 1, 10) FROM receipts "
            "WHERE created_at >= ? AND created_at < date(?, '+1 month')",
            (month + "-01", month + "-01"))}


def get_session_receipts(session_id: int) -> list[dict]:
    with _conn() as con:
        return [dict(r) for r in con.execute(
            "SELECT * FROM receipts WHERE session_id = ? ORDER BY created_at DESC",
            (session_id,)
        )]


# ── Refund reconciliation core ──────────────────────────────────────────────

def get_remaining_refundable_qty(receipt_item_id: int) -> int | float:
    """Public helper for the UI: how many units of this receipt line are
    still eligible to be refunded (original quantity minus everything
    already refunded/voided/exchanged against it, across all past actions)."""
    with _conn() as con:
        ri = con.execute(
            "SELECT quantity FROM receipt_items WHERE id = ?", (receipt_item_id,)
        ).fetchone()
        if not ri:
            return 0
        return clean_qty(max(0, ri["quantity"] - get_refunded_quantity(con, receipt_item_id)))

def get_refunded_quantity(con, receipt_item_id: int) -> int | float:
    """Total quantity already refunded against a specific receipt_items row,
    across all past void/refund/exchange actions."""
    row = con.execute(
        "SELECT COALESCE(SUM(quantity), 0) AS q FROM refund_items WHERE receipt_item_id = ?",
        (receipt_item_id,)
    ).fetchone()
    return clean_qty(row["q"])


def _line_amount(con, ri, qty) -> float:
    """What refunding `qty` of a receipt line pays back. The last of a line pays
    whatever is left, so rounded parts add up to exactly what was paid
    ($100 for 3 is 33.33 + 33.33 + 33.34)."""
    paid = con.execute(
        "SELECT COALESCE(SUM(line_amount), 0) AS a FROM refund_items WHERE receipt_item_id = ?",
        (ri["id"],)
    ).fetchone()["a"]
    unpaid = round(max(0, ri["line_total"] - paid), 2)
    remaining = clean_qty(ri["quantity"] - get_refunded_quantity(con, ri["id"]))
    if clean_qty(qty) >= remaining:
        return unpaid
    return min(round((ri["line_total"] / ri["quantity"]) * qty, 2), unpaid)


def refund_line_amount(receipt_item_id: int, qty) -> float:
    """The same figure for the screen, before anything is recorded."""
    with _conn() as con:
        ri = con.execute("SELECT * FROM receipt_items WHERE id = ?", (receipt_item_id,)).fetchone()
        return _line_amount(con, ri, clean_qty(qty)) if ri and clean_qty(qty) > 0 else 0.0


def _validate_and_price_items(con, requested: list[dict]) -> list[dict]:
    """Validate each {receipt_item_id, quantity, ...} request against what's
    actually left to refund on that line, and attach a computed line_amount
    (proportional share of the original line_total).

    Raises ValueError on any invalid request — over-refund, unknown
    receipt_item_id, or non-positive quantity — so the caller can surface
    a clear message instead of silently corrupting the totals.
    """
    priced = []
    for req in requested:
        ri = con.execute(
            "SELECT * FROM receipt_items WHERE id = ?", (req["receipt_item_id"],)
        ).fetchone()
        if not ri:
            raise ValueError(f"Receipt item {req['receipt_item_id']} not found.")

        qty = clean_qty(req["quantity"])          # a sold quantity may be a decimal (0.5, 3.5)
        if qty <= 0:
            raise ValueError(f"Refund quantity for {ri['product_name']} must be positive.")

        already = get_refunded_quantity(con, ri["id"])
        remaining = clean_qty(ri["quantity"] - already)
        if qty > remaining:
            raise ValueError(
                f"Cannot refund {fmt_qty(qty)} of \"{ri['product_name']}\" — only "
                f"{fmt_qty(remaining)} of {fmt_qty(ri['quantity'])} remain unrefunded."
            )

        line_amount = _line_amount(con, ri, qty)
        priced.append({
            "receipt_item_id": ri["id"],
            "quantity": qty,
            "line_amount": line_amount,
            "exchange_for_name": req.get("exchange_for_name"),
            "exchange_for_product_id": req.get("exchange_for_product_id"),
        })
    return priced


def _insert_refund(con, receipt_id: int, user_id: int, refund_type: str,
                   reason: str, priced_items: list[dict], paid_session_id: int = None) -> int:
    total = round(sum(it["line_amount"] for it in priced_items), 2)
    cur = con.execute(
        """INSERT INTO refunds (receipt_id, user_id, refund_type, reason, amount, paid_session_id)
           VALUES (?,?,?,?,?,?)""",
        (receipt_id, user_id, refund_type, reason, total, paid_session_id)
    )
    refund_id = cur.lastrowid
    con.executemany(
        """INSERT INTO refund_items
           (refund_id, receipt_item_id, quantity, line_amount,
            exchange_for_name, exchange_for_product_id)
           VALUES (?,?,?,?,?,?)""",
        [(refund_id, it["receipt_item_id"], it["quantity"], it["line_amount"],
          it["exchange_for_name"], it["exchange_for_product_id"])
         for it in priced_items]
    )
    return refund_id


# ── Void / Refund / Exchange ────────────────────────────────────────────────

OFFICE_PAID = 0   # paid_session_id of a refund paid from the office / safe: no shift's drawer


def may_refund_from_office(user_id: int) -> bool:
    """Managers always; supervisors when Setup -> Cashier Permissions allows it."""
    from core.db_config import get_bool
    from core.db_users import get_user_by_id
    role = (get_user_by_id(user_id) or {}).get("role")
    return role == "manager" or (role == "supervisor" and get_bool("supervisor_office_refunds", False))


def _check_payer(session_id: int | None, user_id: int) -> None:
    """A refund is paid by a shift that is still open, or by the office."""
    if session_id is None:
        return
    if session_id == OFFICE_PAID:
        if not may_refund_from_office(user_id):
            raise PermissionError("Only a manager can refund from the office / safe.")
        return
    from core.db_users import get_session_by_id
    s = get_session_by_id(session_id)
    if not s or s["status"] != "open":
        raise ValueError("That shift is not open. Choose an open shift to pay the refund.")


def void_receipt(receipt_id: int, user_id: int, reason: str) -> bool:
    """Void a completed receipt: the whole sale is cancelled, with a refund_items row for
    every line.

    Only while the sale's shift is still open, and only if nothing on the receipt has been
    refunded or exchanged. Otherwise a void would change figures that were already counted;
    the caller gets a ValueError saying to use a refund.
    """
    from core.db_users import get_session_by_id
    with _conn() as con:
        row = con.execute("SELECT session_id, status FROM receipts WHERE id = ?", (receipt_id,)).fetchone()
        if not row or row["status"] != "completed":
            return False
        s = get_session_by_id(row["session_id"])
        if s and s["status"] != "open":
            raise ValueError("The shift this sale was made in is closed. Use a refund instead.")
        if con.execute("SELECT 1 FROM refunds WHERE receipt_id = ? LIMIT 1", (receipt_id,)).fetchone():
            raise ValueError("Part of this receipt was already refunded or exchanged. Refund the rest instead.")

        cur = con.execute("UPDATE receipts SET status='voided' WHERE id=? AND status='completed'",
                          (receipt_id,))
        if cur.rowcount == 0:
            return False
        requested = [{"receipt_item_id": r["id"], "quantity": r["quantity"]} for r in con.execute(
            "SELECT id, quantity FROM receipt_items WHERE receipt_id = ?", (receipt_id,)).fetchall()]
        _insert_refund(con, receipt_id, user_id, "void", reason, _validate_and_price_items(con, requested))
        con.commit()
        return True


def refund_receipt(receipt_id: int, user_id: int, reason: str,
                   items: list[dict], refund_type: str = "partial",
                   paid_session_id: int = None) -> bool:
    """Refund some or all lines of a completed receipt.

    items — list of {receipt_item_id, quantity}. For a full refund, pass
    every line at its full quantity (or call with refund_type='full' and
    the same shape). The refund amount is computed from the items, not
    supplied by the caller.

    Raises ValueError (caught by caller / shown to user) if any requested
    quantity exceeds what's left unrefunded on that line.
    """
    if not items:
        return False
    _check_payer(paid_session_id, user_id)
    with _conn() as con:
        row = con.execute(
            "SELECT id, status FROM receipts WHERE id = ?", (receipt_id,)
        ).fetchone()
        if not row or row["status"] not in ("completed", "refunded"):
            return False

        priced = _validate_and_price_items(con, items)
        _insert_refund(con, receipt_id, user_id, refund_type, reason, priced, paid_session_id)

        # Mark fully refunded only when every line has nothing left
        remaining_total = con.execute(
            """SELECT COALESCE(SUM(ri.quantity), 0) AS total_qty
               FROM receipt_items ri WHERE ri.receipt_id = ?""",
            (receipt_id,)
        ).fetchone()["total_qty"]
        refunded_total = con.execute(
            """SELECT COALESCE(SUM(rfi.quantity), 0) AS refunded_qty
               FROM refund_items rfi
               JOIN receipt_items ri ON ri.id = rfi.receipt_item_id
               WHERE ri.receipt_id = ?""",
            (receipt_id,)
        ).fetchone()["refunded_qty"]
        if clean_qty(refunded_total) >= clean_qty(remaining_total):
            con.execute("UPDATE receipts SET status='refunded' WHERE id=?", (receipt_id,))

        con.commit()
        return True


def exchange_receipt(receipt_id: int, user_id: int, reason: str,
                     items: list[dict], paid_session_id: int = None) -> bool:
    """Record an exchange against a completed receipt.

    items — list of {receipt_item_id, quantity, exchange_for_name,
                      exchange_for_product_id}
    """
    if not items:
        return False
    _check_payer(paid_session_id, user_id)
    with _conn() as con:
        row = con.execute(
            "SELECT id FROM receipts WHERE id=? AND status='completed'", (receipt_id,)
        ).fetchone()
        if not row:
            return False
        priced = _validate_and_price_items(con, items)
        _insert_refund(con, receipt_id, user_id, "exchange", reason, priced, paid_session_id)
        con.commit()
        return True


def get_refund_items(refund_id: int) -> list[dict]:
    """Item-level detail for a refund, joined back to the original receipt line."""
    with _conn() as con:
        return [dict(r) for r in con.execute(
            """SELECT rfi.*, ri.product_name, ri.barcode, ri.unit_price AS original_unit_price,
                      ri.quantity AS original_quantity, ri.unit
               FROM refund_items rfi
               JOIN receipt_items ri ON ri.id = rfi.receipt_item_id
               WHERE rfi.refund_id = ? ORDER BY rfi.id""",
            (refund_id,)
        )]


def get_refunds_for_receipt(receipt_id: int) -> list[dict]:
    with _conn() as con:
        return [dict(r) for r in con.execute(
            "SELECT * FROM refunds WHERE receipt_id = ? ORDER BY id DESC",
            (receipt_id,)
        )]


def get_receipts_with_refund_summary(
    status: str = None, search: str = "",
    date_from: str = "", date_to: str = "",
    limit: int = 200, offset: int = 0,
) -> list[dict]:
    """Like get_receipts but enriches each row with refund summary data:
      - has_partial:    bool — has at least one partial refund
      - has_exchange:   bool — has at least one exchange record
      - refunded_total: float — sum of all partial refund amounts
    """
    receipts = get_receipts(
        status=status, search=search,
        date_from=date_from, date_to=date_to,
        limit=limit, offset=offset,
    )
    if not receipts:
        return receipts
    ids = [r["id"] for r in receipts]
    placeholders = ",".join("?" * len(ids))
    with _conn() as con:
        rows = con.execute(
            f"""SELECT receipt_id,
                       SUM(CASE WHEN refund_type='partial' THEN amount ELSE 0 END) AS refunded_total,
                       MAX(CASE WHEN refund_type='partial' THEN 1 ELSE 0 END)      AS has_partial,
                       MAX(CASE WHEN refund_type='exchange' THEN 1 ELSE 0 END)     AS has_exchange
                FROM refunds
                WHERE receipt_id IN ({placeholders})
                GROUP BY receipt_id""",
            ids
        ).fetchall()
    summary = {r["receipt_id"]: dict(r) for r in rows}
    for rec in receipts:
        s = summary.get(rec["id"], {})
        rec["has_partial"]    = bool(s.get("has_partial", 0))
        rec["has_exchange"]   = bool(s.get("has_exchange", 0))
        rec["refunded_total"] = s.get("refunded_total", 0.0) or 0.0
    return receipts


def session_voided_receipts(session_id: int) -> list[dict]:
    with _conn() as con:
        rows = con.execute(
            """SELECT r.receipt_number, r.total, r.created_at,
                      rf.reason, rf.created_at AS voided_at, rf.user_id AS voided_by
               FROM receipts r
               LEFT JOIN refunds rf ON rf.receipt_id = r.id AND rf.refund_type = 'void'
               WHERE r.session_id = ? AND r.status = 'voided'
               ORDER BY r.created_at""",
            (session_id,)
        ).fetchall()
        return [dict(r) for r in rows]


# ── Reporting helpers ─────────────────────────────────────────────────────────

def session_totals(session_id: int) -> dict:
    with _conn() as con:
        row = con.execute(
            """SELECT
                COUNT(*)                                        AS transaction_count,
                COALESCE(SUM(CASE WHEN status<>'voided'
                              THEN total ELSE 0 END), 0)       AS total_sales,
                COALESCE(SUM(CASE WHEN status<>'voided'
                              THEN gct_amount ELSE 0 END), 0)  AS total_gct,
                COALESCE(SUM(CASE WHEN status<>'voided'
                              THEN discount_amount ELSE 0 END),0) AS total_discount,
                COUNT(CASE WHEN status='voided'   THEN 1 END)  AS voided_count,
                COUNT(CASE WHEN status='refunded' THEN 1 END)  AS refunded_count
               FROM receipts WHERE session_id = ?""",
            (session_id,)
        ).fetchone()
        return dict(row)


def session_group_totals(session_id: int) -> list[dict]:
    """Sales broken down by product group for a session. Cross-file read via
    ATTACH — fine for querying, just not for FK enforcement."""
    from config import DB_PRODUCTS
    with _conn() as con:
        con.execute("ATTACH DATABASE ? AS pdb", (DB_PRODUCTS,))
        try:
            rows = con.execute(
                """SELECT
                       COALESCE(g.name, 'Ungrouped')  AS group_name,
                       SUM(ri.line_total)              AS total_sales,
                       SUM(ri.quantity)                AS item_count
                   FROM receipt_items ri
                   JOIN receipts r ON r.id = ri.receipt_id
                   LEFT JOIN pdb.products p ON p.id = ri.product_id
                   LEFT JOIN pdb.groups g ON g.id = p.group_id
                   WHERE r.session_id = ?
                     AND r.status <> 'voided'
                   GROUP BY g.id, g.name
                   ORDER BY total_sales DESC""",
                (session_id,)
            ).fetchall()
            return [dict(r) for r in rows]
        finally:
            con.execute("DETACH DATABASE pdb")


# ── Session dashboard queries (Reports tab) ─────────────────────────────────
# Read-only helpers; none of the functions above are changed.

def session_refunds(session_id: int) -> list[dict]:
    """Full and partial refunds PAID BY this shift, oldest first, each with the cash and GCT
    part of it. A refund with no paying shift recorded (made before that was kept) belongs to
    the shift the sale was rung in. Exchanges move no recorded money and are not included."""
    with _conn() as con:
        rows = con.execute(
            """SELECT rf.id, r.receipt_number, rf.refund_type, rf.amount, rf.reason, rf.created_at,
                      rf.user_id, r.payment_method, r.total, r.card_amount,
                      COALESCE((SELECT SUM(ri.gct_amount * rfi.quantity / ri.quantity)
                                  FROM refund_items rfi JOIN receipt_items ri ON ri.id = rfi.receipt_item_id
                                 WHERE rfi.refund_id = rf.id), 0) AS gct
               FROM refunds rf JOIN receipts r ON r.id = rf.receipt_id
               WHERE r.status <> 'voided' AND rf.refund_type IN ('partial', 'full')
                 AND (rf.paid_session_id = ? OR (rf.paid_session_id IS NULL AND r.session_id = ?))
               ORDER BY rf.id""",
            (session_id, session_id)
        ).fetchall()
    return [dict(r, cash=_cash_part(r)) for r in map(dict, rows)]


def _cash_part(row: dict) -> float:
    """Cash sale: all cash. Split sale: in the proportion it was paid. Card sale: none."""
    if row["payment_method"] == "cash":
        return row["amount"]
    if row["payment_method"] == "split" and row["total"] > 0:
        return row["amount"] * (row["total"] - (row["card_amount"] or 0)) / row["total"]
    return 0.0


def office_refunds(day: str = None) -> list[dict]:
    """Refunds paid from the office / safe, oldest first; `day` is YYYY-MM-DD (None = all)."""
    with _conn() as con:
        rows = con.execute(
            """SELECT rf.id, r.receipt_number, rf.amount, rf.reason, rf.created_at, rf.user_id,
                      r.payment_method, r.total, r.card_amount
               FROM refunds rf JOIN receipts r ON r.id = rf.receipt_id
               WHERE rf.paid_session_id = ? AND rf.refund_type IN ('partial', 'full')
                 AND (? IS NULL OR date(rf.created_at) = ?)
               ORDER BY rf.id""",
            (OFFICE_PAID, day, day)).fetchall()
    return [dict(r, cash=_cash_part(r)) for r in map(dict, rows)]


def session_exchange_count(session_id: int) -> int:
    with _conn() as con:
        return con.execute(
            """SELECT COUNT(*) FROM refunds rf JOIN receipts r ON r.id = rf.receipt_id
               WHERE rf.refund_type = 'exchange'
                 AND (rf.paid_session_id = ? OR (rf.paid_session_id IS NULL AND r.session_id = ?))""",
            (session_id, session_id)).fetchone()[0]


def session_tender_summary(session_id: int) -> dict:
    """Cash / card split of this shift's sales (voids left out; a split sale puts card_amount
    on card and the rest on cash), the refunds this shift paid, and what is left."""
    with _conn() as con:
        r = con.execute(
            """SELECT
                 COALESCE(SUM(total), 0) AS collected,
                 COALESCE(SUM(CASE payment_method
                     WHEN 'cash'  THEN total
                     WHEN 'split' THEN total - COALESCE(card_amount, 0)
                     ELSE 0 END), 0) AS cash,
                 COALESCE(SUM(CASE payment_method
                     WHEN 'card'  THEN total
                     WHEN 'split' THEN COALESCE(card_amount, 0)
                     ELSE 0 END), 0) AS card
               FROM receipts WHERE session_id = ? AND status <> 'voided'""",
            (session_id,)
        ).fetchone()
    out = dict(r)
    out["refunds"] = round(sum(x["amount"] for x in session_refunds(session_id)), 2)
    out["net"] = round(out["collected"] - out["refunds"], 2)
    return out


def session_money(session_id: int) -> dict:
    """The figures the slip and the Reports screen share."""
    totals = session_totals(session_id)
    tender = session_tender_summary(session_id)
    refunds = session_refunds(session_id)
    from core.db_users import count_drawer_opens
    with _conn() as con:
        span = con.execute(
            """SELECT (SELECT receipt_number FROM receipts WHERE session_id = :s ORDER BY id LIMIT 1),
                      (SELECT receipt_number FROM receipts WHERE session_id = :s ORDER BY id DESC LIMIT 1)""",
            {"s": session_id}).fetchone()
        rates = [r[0] for r in con.execute(
            "SELECT DISTINCT gct_rate FROM receipts WHERE session_id = ? AND status <> 'voided'",
            (session_id,))]
    return {
        "first_receipt": span[0],
        "last_receipt":  span[1],
        # only when every sale was charged the same known rate
        "gct_rate":      rates[0] if len(rates) == 1 else None,
        "no_sale_opens": count_drawer_opens(session_id),
        "gross":     round(totals["total_sales"], 2),
        "refunds":   tender["refunds"],
        "net":       tender["net"],
        "gct_net":   round(totals["total_gct"] - sum(x["gct"] for x in refunds), 2),
        "discounts": round(totals["total_discount"], 2),
        "cash":      round(tender["cash"], 2),
        "card":      round(tender["card"], 2),
        "exchanges": session_exchange_count(session_id),
    }


def session_hourly_sales(session_id: int) -> list[dict]:
    """Completed sales per hour of day (0-23) for a session."""
    with _conn() as con:
        rows = con.execute(
            """SELECT CAST(strftime('%H', created_at) AS INTEGER) AS hour,
                      COALESCE(SUM(total), 0) AS sales, COUNT(*) AS txns
               FROM receipts WHERE session_id = ? AND status <> 'voided'
               GROUP BY hour ORDER BY hour""",
            (session_id,)
        ).fetchall()
        return [dict(r) for r in rows]


def session_top_items(session_id: int, limit: int = 5) -> list[dict]:
    """Best sellers for a session by quantity (amount shown alongside)."""
    with _conn() as con:
        rows = con.execute(
            """SELECT ri.product_name AS name,
                      SUM(ri.quantity)   AS qty,
                      SUM(ri.line_total) AS amount
               FROM receipt_items ri JOIN receipts r ON r.id = ri.receipt_id
               WHERE r.session_id = ? AND r.status <> 'voided'
               GROUP BY ri.product_name
               ORDER BY qty DESC, amount DESC LIMIT ?""",
            (session_id, limit)
        ).fetchall()
        return [dict(r) for r in rows]


def session_voids_refunds(session_id: int, limit: int = 6) -> dict:
    """Voids of this shift's sales and refunds it paid: counts, amounts and the latest few."""
    with _conn() as con:
        voids = [dict(r) for r in con.execute(
            """SELECT r.receipt_number, rf.refund_type, rf.amount, rf.reason, rf.created_at, r.total AS value
               FROM refunds rf JOIN receipts r ON r.id = rf.receipt_id
               WHERE r.session_id = ? AND rf.refund_type = 'void'""", (session_id,)).fetchall()]
    refunds = [dict(x, value=x["amount"]) for x in session_refunds(session_id)]
    return {
        "void_count":   len(voids),
        "void_amount":  sum(r["value"] for r in voids),
        "refund_count": len(refunds),
        "refund_amount": sum(r["value"] for r in refunds),
        "recent": sorted(voids + refunds, key=lambda r: r["created_at"], reverse=True)[:limit],
    }


def session_cash_refunds(session_id: int) -> float:
    """Cash this shift handed back to customers."""
    return round(sum(x["cash"] for x in session_refunds(session_id)), 2)


def _cash_summary_for(session_id: int):
    from core.db_users import get_session_by_id
    from core.cash_drawer import session_cash_summary      # imported late: it imports this module
    session = get_session_by_id(session_id)
    return session_cash_summary(session) if session else None


def session_dashboard_data(session_id: int) -> dict:
    """Everything the Reports dashboard shows for one session."""
    return {
        "totals": session_totals(session_id),
        "tender": session_tender_summary(session_id),
        "money":  session_money(session_id),
        "groups": session_group_totals(session_id),
        "hourly": session_hourly_sales(session_id),
        "top":    session_top_items(session_id),
        "vr":     session_voids_refunds(session_id),
        "cash":   _cash_summary_for(session_id),      # None unless the session tracks a float
    }
