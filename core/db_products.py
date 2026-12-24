"""
core/db_products.py
Products database — redesigned schema.

Tables
------
groups            — margin-based product grouping
discount_levels   — shared, reusable discount tiers (min qty -> percent)
alias_groups      — same-priced products under different barcodes.
                     Shares cost / selling_price / discounts ONLY.
                     Members keep their own name, barcode, and stock.
variant_groups    — true variants of one product (size/flavor/etc).
                     Shares cost / selling_price / discounts / STOCK.
                     Members keep their own name and barcode; stock is
                     tracked on the group, not the member.
products          — main product records. A product is at most ONE of:
                     standalone, alias-group member, variant-group member,
                     or a case product (is_case = 1). Case products link
                     to what they are a case OF via case_product_id
                     (a standalone single) or case_variant_group_id
                     (a variant group) — never both.
stock_adjustments — audit trail for manual stock changes, unified across
                     standalone products and variant groups.

Design notes
------------
- alias_groups and variant_groups are deliberately separate tables
  (not one generic "price_groups" with a type flag) so each one's
  columns match exactly what it needs — variant_groups has `stock`,
  alias_groups does not.
- Cost/price cascades are two hops deep in one case: an alias_group's
  cost change must reach not just its member products but also any
  case product whose case_product_id points at one of those members.
  See cascade_alias_group_to_cases().
"""

import math
import sqlite3
import threading
from contextlib import contextmanager
from config import DB_PRODUCTS
from utils.quantity import fmt_qty, clean_qty

_local = threading.local()


@contextmanager
def _conn():
    if not hasattr(_local, "conn") or _local.conn is None:
        _local.conn = sqlite3.connect(DB_PRODUCTS, check_same_thread=False)
        _local.conn.row_factory = sqlite3.Row
        _local.conn.execute("PRAGMA journal_mode=WAL")
        # NORMAL is safe in WAL mode (no corruption; at worst the last commit is lost on
        # power cut) and avoids a forced disk sync on every commit — a big win on HDDs.
        _local.conn.execute("PRAGMA synchronous=NORMAL")
        _local.conn.execute("PRAGMA foreign_keys=ON")
    try:
        yield _local.conn
    except Exception:
        _local.conn.rollback()
        raise


# ── Schema ────────────────────────────────────────────────────────────────────

SCHEMA = """
CREATE TABLE IF NOT EXISTS groups (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    name          TEXT    NOT NULL UNIQUE,
    profit_margin REAL    NOT NULL DEFAULT 0.0
);

CREATE TABLE IF NOT EXISTS discount_levels (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT    NOT NULL UNIQUE,
    min_qty     INTEGER NOT NULL DEFAULT 1,
    percent     REAL    NOT NULL DEFAULT 0.0
);

CREATE TABLE IF NOT EXISTS alias_groups (
    id                    INTEGER PRIMARY KEY AUTOINCREMENT,
    name                  TEXT    NOT NULL UNIQUE,  -- internal label only, not a product name
    cost                  REAL    NOT NULL DEFAULT 0.0,
    selling_price         REAL    NOT NULL DEFAULT 0.0,
    discount_level1_id    INTEGER REFERENCES discount_levels(id) ON DELETE SET NULL,
    discount_level2_id    INTEGER REFERENCES discount_levels(id) ON DELETE SET NULL,
    inline_discount1_qty  INTEGER DEFAULT NULL,
    inline_discount1_pct  REAL    DEFAULT NULL,
    inline_discount2_qty  INTEGER DEFAULT NULL,
    inline_discount2_pct  REAL    DEFAULT NULL
);

CREATE TABLE IF NOT EXISTS variant_groups (
    id                    INTEGER PRIMARY KEY AUTOINCREMENT,
    name                  TEXT    NOT NULL UNIQUE,
    cost                  REAL    NOT NULL DEFAULT 0.0,
    selling_price         REAL    NOT NULL DEFAULT 0.0,
    stock                 INTEGER NOT NULL DEFAULT 0,
    discount_level1_id    INTEGER REFERENCES discount_levels(id) ON DELETE SET NULL,
    discount_level2_id    INTEGER REFERENCES discount_levels(id) ON DELETE SET NULL,
    inline_discount1_qty  INTEGER DEFAULT NULL,
    inline_discount1_pct  REAL    DEFAULT NULL,
    inline_discount2_qty  INTEGER DEFAULT NULL,
    inline_discount2_pct  REAL    DEFAULT NULL
);

CREATE TABLE IF NOT EXISTS products (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    barcode           TEXT    NOT NULL UNIQUE,
    name              TEXT    NOT NULL,
    group_id          INTEGER REFERENCES groups(id) ON DELETE SET NULL,

    -- Own pricing/stock — authoritative only when standalone
    -- (alias_group_id IS NULL AND variant_group_id IS NULL)
    cost              REAL    NOT NULL DEFAULT 0.0,
    selling_price     REAL    NOT NULL DEFAULT 0.0,
    stock             INTEGER NOT NULL DEFAULT 0,

    -- Membership — mutually exclusive with each other and with is_case
    alias_group_id    INTEGER REFERENCES alias_groups(id)   ON DELETE SET NULL,
    variant_group_id  INTEGER REFERENCES variant_groups(id) ON DELETE SET NULL,

    -- Own discounts — authoritative only when standalone
    discount_level1_id    INTEGER REFERENCES discount_levels(id) ON DELETE SET NULL,
    discount_level2_id    INTEGER REFERENCES discount_levels(id) ON DELETE SET NULL,
    inline_discount1_qty  INTEGER DEFAULT NULL,
    inline_discount1_pct  REAL    DEFAULT NULL,
    inline_discount2_qty  INTEGER DEFAULT NULL,
    inline_discount2_pct  REAL    DEFAULT NULL,

    gct_applicable    INTEGER NOT NULL DEFAULT 1,

    -- Case product flag + link to what it's a case OF
    is_case                INTEGER NOT NULL DEFAULT 0,
    case_qty               INTEGER DEFAULT NULL,
    case_product_id        INTEGER REFERENCES products(id)       ON DELETE SET NULL,
    case_variant_group_id  INTEGER REFERENCES variant_groups(id) ON DELETE SET NULL,

    -- How a case is priced and which side of the pair is the master (see core/case_pricing.py).
    -- These five columns are also created by the Rust app, with the same names and types.
    case_price_mode        TEXT    DEFAULT NULL,  -- NULL/'markup' | 'pack_discount' | 'manual'
    pack_discount_pct      REAL    DEFAULT NULL,  -- for 'pack_discount'
    case_master            TEXT    DEFAULT NULL,  -- NULL/'single': the case follows its single
                                                  -- 'case': the single (case_product_id) follows this case
    single_price_mode      TEXT    DEFAULT NULL,  -- when case_master='case': NULL/'follow' | 'manual'
    single_premium_pct     REAL    DEFAULT NULL,  -- for 'follow': % added to case price / units

    created_at        TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    updated_at        TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),

    -- A product is at most one of: alias-group member, variant-group member, case product
    CHECK (
        (CASE WHEN alias_group_id   IS NOT NULL THEN 1 ELSE 0 END) +
        (CASE WHEN variant_group_id IS NOT NULL THEN 1 ELSE 0 END) +
        (CASE WHEN is_case = 1                  THEN 1 ELSE 0 END) <= 1
    ),
    -- A case product is a case of a single product OR a variant group, never both
    CHECK (case_product_id IS NULL OR case_variant_group_id IS NULL)
);

CREATE TABLE IF NOT EXISTS stock_adjustments (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    product_id        INTEGER REFERENCES products(id) ON DELETE CASCADE,
    variant_group_id  INTEGER REFERENCES variant_groups(id) ON DELETE CASCADE,
    qty_change        INTEGER NOT NULL,
    reason            TEXT    NOT NULL DEFAULT 'Restock',
    adjusted_by       INTEGER DEFAULT NULL,
    adjusted_at       TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    CHECK ((product_id IS NULL) != (variant_group_id IS NULL))
);

CREATE INDEX IF NOT EXISTS idx_products_barcode      ON products(barcode);
CREATE INDEX IF NOT EXISTS idx_products_name         ON products(name COLLATE NOCASE);
CREATE INDEX IF NOT EXISTS idx_products_alias_grp    ON products(alias_group_id);
CREATE INDEX IF NOT EXISTS idx_products_variant_grp  ON products(variant_group_id);
CREATE INDEX IF NOT EXISTS idx_products_case_product ON products(case_product_id);
CREATE INDEX IF NOT EXISTS idx_products_case_vg      ON products(case_variant_group_id);
CREATE INDEX IF NOT EXISTS idx_stock_adj_product     ON stock_adjustments(product_id);
CREATE INDEX IF NOT EXISTS idx_stock_adj_variant     ON stock_adjustments(variant_group_id);
"""


# ── Fast product search (FTS5 trigram) ──────────────────────────────────────
# `LOWER(name) LIKE '%term%'` can't use an index, so every search scanned the
# whole products table (~80 ms at 40k products on a fast PC, much worse on old
# hardware). A trigram FTS5 index answers the same substring question from an
# index instead. It is an *external-content* table (stores no copy of the text)
# kept in sync by triggers, so every code path that writes to `products`
# (UI edits, DBF import, deletes) updates it with no app-code changes.
# Needs SQLite >= 3.34; if unavailable everything silently falls back to LIKE.

_FTS_SQL = """
CREATE VIRTUAL TABLE IF NOT EXISTS products_fts USING fts5(
    barcode, name, content='products', content_rowid='id', tokenize='trigram'
);
CREATE TRIGGER IF NOT EXISTS products_fts_ai AFTER INSERT ON products BEGIN
    INSERT INTO products_fts(rowid, barcode, name) VALUES (new.id, new.barcode, new.name);
END;
CREATE TRIGGER IF NOT EXISTS products_fts_ad AFTER DELETE ON products BEGIN
    INSERT INTO products_fts(products_fts, rowid, barcode, name)
    VALUES ('delete', old.id, old.barcode, old.name);
END;
CREATE TRIGGER IF NOT EXISTS products_fts_au AFTER UPDATE OF barcode, name ON products BEGIN
    INSERT INTO products_fts(products_fts, rowid, barcode, name)
    VALUES ('delete', old.id, old.barcode, old.name);
    INSERT INTO products_fts(rowid, barcode, name) VALUES (new.id, new.barcode, new.name);
END;
"""


def _setup_fts(con) -> bool:
    """Create the FTS index + triggers if possible. Returns True if usable."""
    try:
        existed = con.execute(
            "SELECT 1 FROM sqlite_master WHERE name = 'products_fts'"
        ).fetchone() is not None
        con.executescript(_FTS_SQL)
        if not existed:
            # First time on an existing database: index the rows already there.
            con.execute("INSERT INTO products_fts(products_fts) VALUES ('rebuild')")
        con.commit()
        return True
    except sqlite3.Error:
        return False   # old SQLite without trigram support -> LIKE fallback


def _fts_available(con) -> bool:
    return con.execute(
        "SELECT 1 FROM sqlite_master WHERE name = 'products_fts'"
    ).fetchone() is not None


def _like_literal(text: str) -> str:
    """Escape LIKE wildcards so typed '%' / '_' match literally (the FTS path
    is literal, and the two paths must agree)."""
    return "%" + text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def _search_clause(con, search: str, names_only: bool = False) -> tuple[str, list]:
    """SQL fragment (starting with ' AND ') + params matching `search` against
    barcode, product name, alias-group name and variant-group name as a
    case-insensitive literal substring. names_only drops the barcode."""
    text = search.lower()
    like = _like_literal(text)
    if len(text) >= 3 and _fts_available(con):
        phrase = '"' + text.replace('"', '""') + '"'
        if names_only:
            phrase = "name : " + phrase     # FTS5 column filter
        return ("""
            AND p.id IN (
                SELECT rowid FROM products_fts WHERE products_fts MATCH ?
                UNION
                SELECT id FROM products WHERE alias_group_id IN
                    (SELECT id FROM alias_groups WHERE LOWER(name) LIKE ? ESCAPE '\\')
                UNION
                SELECT id FROM products WHERE variant_group_id IN
                    (SELECT id FROM variant_groups WHERE LOWER(name) LIKE ? ESCAPE '\\')
            )""", [phrase, like, like])
    # Short queries (trigram needs 3+ chars) or no FTS: LIKE scan.
    if names_only:
        return ("""
            AND (LOWER(p.name) LIKE ? ESCAPE '\\' OR LOWER(ag.name) LIKE ? ESCAPE '\\'
                 OR LOWER(vg.name) LIKE ? ESCAPE '\\')""", [like, like, like])
    return ("""
            AND (LOWER(p.barcode) LIKE ? ESCAPE '\\' OR LOWER(p.name) LIKE ? ESCAPE '\\'
                 OR LOWER(ag.name)   LIKE ? ESCAPE '\\' OR LOWER(vg.name) LIKE ? ESCAPE '\\')""",
            [like, like, like, like])


# Columns added after the first release. Same names and types as the Rust app's own migration
# (crates/pos-db/src/products.rs), so either app can open a file the other created.
_PACKAGING_COLUMNS = (
    ("case_price_mode",    "TEXT DEFAULT NULL"),
    ("pack_discount_pct",  "REAL DEFAULT NULL"),
    ("case_master",        "TEXT DEFAULT NULL"),
    ("single_price_mode",  "TEXT DEFAULT NULL"),
    ("single_premium_pct", "REAL DEFAULT NULL"),
)


def _ensure_packaging_columns(con):
    have = {r[1] for r in con.execute("PRAGMA table_info(products)")}
    for name, ddl in _PACKAGING_COLUMNS:
        if name not in have:
            con.execute(f"ALTER TABLE products ADD COLUMN {name} {ddl}")


# "Sold by": NULL = each, 'lb' or 'kg'. A single, its cases and everyone in its alias or variant group
# are measured in the same unit; these triggers keep that true whichever screen makes the change.
_ADOPT_UNIT = """
    UPDATE products SET sold_by = CASE
        WHEN NEW.case_product_id IS NOT NULL THEN
            (SELECT sold_by FROM products WHERE id = NEW.case_product_id)
        WHEN NEW.case_variant_group_id IS NOT NULL THEN
            (SELECT sold_by FROM products WHERE variant_group_id = NEW.case_variant_group_id LIMIT 1)
        WHEN EXISTS (SELECT 1 FROM products WHERE id != NEW.id AND variant_group_id = NEW.variant_group_id) THEN
            (SELECT sold_by FROM products WHERE id != NEW.id AND variant_group_id = NEW.variant_group_id LIMIT 1)
        WHEN EXISTS (SELECT 1 FROM products WHERE id != NEW.id AND alias_group_id = NEW.alias_group_id) THEN
            (SELECT sold_by FROM products WHERE id != NEW.id AND alias_group_id = NEW.alias_group_id LIMIT 1)
        ELSE NEW.sold_by END
    WHERE id = NEW.id;
"""
_LINKS = ("alias_group_id", "variant_group_id", "case_product_id", "case_variant_group_id")
_UNIT_TRIGGERS = f"""
CREATE TRIGGER IF NOT EXISTS unit_on_insert AFTER INSERT ON products
BEGIN {_ADOPT_UNIT} END;

CREATE TRIGGER IF NOT EXISTS unit_on_link AFTER UPDATE OF {", ".join(_LINKS)} ON products
WHEN {" OR ".join(f"OLD.{c} IS NOT NEW.{c}" for c in _LINKS)}
BEGIN {_ADOPT_UNIT} END;

CREATE TRIGGER IF NOT EXISTS unit_on_change AFTER UPDATE OF sold_by ON products
WHEN OLD.sold_by IS NOT NEW.sold_by
BEGIN
    UPDATE products SET sold_by = NEW.sold_by
     WHERE variant_group_id = NEW.variant_group_id OR alias_group_id = NEW.alias_group_id
        OR case_variant_group_id = NEW.variant_group_id
        OR (NEW.is_case = 1 AND NEW.case_master = 'case'
            AND (id = NEW.case_product_id OR case_product_id = NEW.case_product_id));
    UPDATE products SET sold_by = NEW.sold_by
     WHERE case_product_id IN (SELECT id FROM products WHERE id = NEW.id
              OR variant_group_id = NEW.variant_group_id OR alias_group_id = NEW.alias_group_id);
END;
"""


def init_db():
    """Create all tables (idempotent)."""
    with _conn() as con:
        con.executescript(SCHEMA)
        _ensure_packaging_columns(con)
        if "sold_by" not in {r[1] for r in con.execute("PRAGMA table_info(products)")}:
            con.execute("ALTER TABLE products ADD COLUMN sold_by TEXT DEFAULT NULL")
        con.executescript(_UNIT_TRIGGERS)
        con.commit()
        _setup_fts(con)


# ── Groups (margin) ─────────────────────────────────────────────────────────

def get_groups() -> list[dict]:
    with _conn() as con:
        return [dict(r) for r in con.execute("SELECT * FROM groups ORDER BY name")]


def add_group(name: str) -> int:
    with _conn() as con:
        cur = con.execute(
            "INSERT INTO groups (name) VALUES (?)", (name.strip().upper(),)
        )
        con.commit()
        return cur.lastrowid


def update_group_margin(group_id: int, profit_margin: float):
    with _conn() as con:
        con.execute(
            "UPDATE groups SET profit_margin = ? WHERE id = ?",
            (profit_margin, group_id)
        )
        con.commit()


def delete_group(group_id: int):
    with _conn() as con:
        con.execute("DELETE FROM groups WHERE id = ?", (group_id,))
        con.commit()


def recalculate_selling_prices(group_id: int = None) -> int:
    """Recalculate selling_price = cost * (1 + profit_margin) for standalone
    products in the given group (or all groups). Skips alias/variant members
    since their price lives on the group, not the product row, and cases that
    are derived from their single. A case the shop entered itself
    (case_master = 'case') is repriced like any product, and its single follows."""
    with _conn() as con:
        q = """SELECT p.id, p.cost, p.is_case, g.profit_margin
               FROM products p JOIN groups g ON g.id = p.group_id
               WHERE p.alias_group_id IS NULL AND p.variant_group_id IS NULL
                 AND (p.is_case = 0 OR p.case_master = 'case')
                 AND p.cost > 0"""    # no cost (imported stock): keep the price it has
        params = []
        if group_id is not None:
            q += " AND p.group_id = ?"
            params.append(group_id)
        rows = con.execute(q, params).fetchall()
        updated = 0
        for r in rows:
            new_price = round(r["cost"] * (1 + r["profit_margin"]), 2)
            con.execute(
                "UPDATE products SET selling_price = ?, updated_at = datetime('now', 'localtime') WHERE id = ?",
                (new_price, r["id"])
            )
            # the price moved: whatever is derived from it moves too
            if r["is_case"]:
                _cascade_case_to_single(con, r["id"])
            else:
                _cascade_single_in(con, r["id"])
            updated += 1
        con.commit()
        return updated


# ── Discount levels ──────────────────────────────────────────────────────────

def get_discount_levels() -> list[dict]:
    with _conn() as con:
        return [dict(r) for r in con.execute(
            "SELECT * FROM discount_levels ORDER BY min_qty"
        )]


def add_discount_level(name: str, min_qty: int, percent: float) -> int:
    with _conn() as con:
        cur = con.execute(
            "INSERT INTO discount_levels (name, min_qty, percent) VALUES (?, ?, ?)",
            (name.strip(), min_qty, percent)
        )
        con.commit()
        return cur.lastrowid


def update_discount_level(level_id: int, name: str = None,
                          min_qty: int = None, percent: float = None):
    sets, params = [], []
    if name is not None:
        sets.append("name = ?"); params.append(name.strip())
    if min_qty is not None:
        sets.append("min_qty = ?"); params.append(min_qty)
    if percent is not None:
        sets.append("percent = ?"); params.append(percent)
    if not sets:
        return
    params.append(level_id)
    with _conn() as con:
        con.execute(f"UPDATE discount_levels SET {', '.join(sets)} WHERE id = ?", params)
        con.commit()


def delete_discount_level(level_id: int):
    with _conn() as con:
        con.execute("DELETE FROM discount_levels WHERE id = ?", (level_id,))
        con.commit()


# ── Alias groups (shared cost/price/discount — NOT stock or name) ──────────

def get_alias_groups() -> list[dict]:
    with _conn() as con:
        return [dict(r) for r in con.execute("SELECT * FROM alias_groups ORDER BY name")]


def get_alias_group_by_id(group_id: int) -> dict | None:
    with _conn() as con:
        row = con.execute("SELECT * FROM alias_groups WHERE id = ?", (group_id,)).fetchone()
        return dict(row) if row else None


def add_alias_group(name: str, cost: float = 0.0, selling_price: float = 0.0,
                    discount_level1_id: int = None, discount_level2_id: int = None) -> int:
    clean = name.strip().upper()
    with _conn() as con:
        existing = con.execute(
            "SELECT id FROM alias_groups WHERE name = ?", (clean,)
        ).fetchone()
        if existing:
            raise ValueError(f'An alias group named "{clean}" already exists.')
        cur = con.execute(
            """INSERT INTO alias_groups (name, cost, selling_price,
                                          discount_level1_id, discount_level2_id)
               VALUES (?, ?, ?, ?, ?)""",
            (clean, cost, selling_price, discount_level1_id, discount_level2_id)
        )
        con.commit()
        return cur.lastrowid


def update_alias_group(group_id: int, **fields) -> list[dict]:
    """Update an alias group and cascade cost/price to members AND any case
    products linked off those members. Returns list of all affected product dicts.

    Only cost/selling_price changes need to cascade — discounts are read live
    via the FK at sale time, nothing to propagate.
    """
    if not fields:
        return []
    if "name" in fields:
        fields["name"] = fields["name"].strip().upper()
    sets = [f"{k} = ?" for k in fields]
    params = list(fields.values()) + [group_id]
    with _conn() as con:
        con.execute(f"UPDATE alias_groups SET {', '.join(sets)} WHERE id = ?", params)

        affected = []
        if "cost" in fields or "selling_price" in fields:
            affected = cascade_alias_group_to_cases(con, group_id)
        con.commit()
        return affected


def _case_profit_pct() -> float:
    from core.db_config import get as cfg_get
    try:
        return float(cfg_get("case_profit_pct", "0.10"))
    except (ValueError, TypeError):
        return 0.10


def _reprice_case(con, case, unit_cost: float, unit_price: float) -> bool:
    """Re-derive one case's cost and price from its single's cost/price, honouring the case's own
    price mode (markup / pack_discount / manual). `case` needs id, cost, selling_price, case_qty,
    case_price_mode, pack_discount_pct, case_master. Returns True if the case was touched.
    A case whose single follows IT (case_master = 'case') is never derived from the single."""
    from core.case_pricing import price_case, follows_single
    if case["case_master"] == "case":
        return False
    mode = case["case_price_mode"]
    if not follows_single(unit_cost, unit_price, mode):
        return False
    cost, price = price_case(case["cost"], case["selling_price"], unit_cost, unit_price,
                             case["case_qty"] or 1, mode, case["pack_discount_pct"],
                             _case_profit_pct())
    con.execute(
        "UPDATE products SET cost = ?, selling_price = ?, updated_at = datetime('now', 'localtime') WHERE id = ?",
        (cost, price, case["id"]))
    return True


_CASE_COLS = ("id, name, cost, selling_price, case_qty, case_price_mode, pack_discount_pct, case_master")


def cascade_alias_group_to_cases(con, alias_group_id: int) -> list[dict]:
    """After an alias group's cost/price changes, recompute every case whose single is a member.

    Two-hop cascade: alias_group -> member products -> cases of those members.
    Must be called with cost/selling_price already updated on alias_groups.
    """
    group = con.execute("SELECT cost, selling_price FROM alias_groups WHERE id = ?",
                        (alias_group_id,)).fetchone()
    if not group:
        return []
    members = con.execute("SELECT id FROM products WHERE alias_group_id = ?", (alias_group_id,)).fetchall()
    affected = []
    for m in members:
        cases = con.execute(
            f"SELECT {_CASE_COLS} FROM products WHERE is_case = 1 AND case_product_id = ?", (m["id"],)
        ).fetchall()
        for c in cases:
            if _reprice_case(con, c, group["cost"], group["selling_price"]):
                affected.append({"id": c["id"], "name": c["name"]})
    return affected


def _release_members(con, col: str, table: str, group_id: int, product_ids: list[int] | None = None):
    """Before a group goes (or a product leaves it), copy what it gave its members onto them so what
    the till charges doesn't change: its cost and price (a member's own columns can be stale while
    the group is the authority) and its discounts. A discount slot is copied as a whole (level and
    the typed quantity / percent), and only when the group actually has one in that slot.
    `product_ids` limits this to those members; None means every member."""
    only, only_args = "", []
    if product_ids is not None:
        if not product_ids:
            return
        only = f" AND id IN ({', '.join('?' for _ in product_ids)})"
        only_args = list(product_ids)
    g = con.execute(
        f"""SELECT cost, selling_price, discount_level1_id, discount_level2_id,
                   inline_discount1_qty, inline_discount1_pct,
                   inline_discount2_qty, inline_discount2_pct
            FROM {table} WHERE id = ?""", (group_id,)).fetchone()
    if not g:
        return
    con.execute(
        f"""UPDATE products SET cost = CASE WHEN ? > 0 THEN ? ELSE cost END,
                   selling_price = CASE WHEN ? > 0 THEN ? ELSE selling_price END
            WHERE {col} = ? AND is_case = 0{only}""",
        (g["cost"], g["cost"], g["selling_price"], g["selling_price"], group_id, *only_args))
    for n in ("1", "2"):
        lvl, qty, pct = (g[f"discount_level{n}_id"], g[f"inline_discount{n}_qty"], g[f"inline_discount{n}_pct"])
        if lvl is None and qty is None and pct is None:
            continue
        con.execute(
            f"""UPDATE products SET discount_level{n}_id = ?, inline_discount{n}_qty = ?,
                       inline_discount{n}_pct = ?
                WHERE {col} = ? AND is_case = 0{only}""", (lvl, qty, pct, group_id, *only_args))


def group_usage(kind: str, group_id: int) -> dict:
    """What deleting an alias ('alias') or variant ('variant') group would touch, for a confirmation:
    {'members': products in it, 'stock': a variant group's shared stock, 'cases': cases made of the
    whole group, 'case_names': their names, 'has_discounts': the group has a discount its members
    would take with them}."""
    col = "alias_group_id" if kind == "alias" else "variant_group_id"
    table = "alias_groups" if kind == "alias" else "variant_groups"
    with _conn() as con:
        members = con.execute(f"SELECT COUNT(*) FROM products WHERE {col} = ?", (group_id,)).fetchone()[0]
        g = con.execute(f"SELECT * FROM {table} WHERE id = ?", (group_id,)).fetchone()
        has_disc = bool(g) and any(g[k] is not None for k in (
            "discount_level1_id", "discount_level2_id", "inline_discount1_qty", "inline_discount1_pct",
            "inline_discount2_qty", "inline_discount2_pct"))
        if kind == "alias":
            return {"members": members, "stock": 0, "cases": 0, "case_names": [], "has_discounts": has_disc}
        names = [r[0] for r in con.execute(
            "SELECT name FROM products WHERE case_variant_group_id = ? ORDER BY name", (group_id,))]
        return {"members": members, "stock": ((g["stock"] if g else 0) or 0), "cases": len(names),
                "case_names": names, "has_discounts": has_disc}


def delete_alias_group(group_id: int):
    """Delete an alias group. Its members become ordinary products that keep the group's current
    cost, price and discounts."""
    with _conn() as con:
        _release_members(con, "alias_group_id", "alias_groups", group_id)
        con.execute("DELETE FROM alias_groups WHERE id = ?", (group_id,))
        con.commit()


# ── Variant groups (shared cost/price/discount/STOCK) ───────────────────────

def get_variant_groups() -> list[dict]:
    with _conn() as con:
        return [dict(r) for r in con.execute("SELECT * FROM variant_groups ORDER BY name")]


def get_variant_group_by_id(group_id: int) -> dict | None:
    with _conn() as con:
        row = con.execute("SELECT * FROM variant_groups WHERE id = ?", (group_id,)).fetchone()
        return dict(row) if row else None


def add_variant_group(name: str, cost: float = 0.0, selling_price: float = 0.0,
                      stock: float = 0,
                      discount_level1_id: int = None, discount_level2_id: int = None) -> int:
    clean = name.strip().upper()
    with _conn() as con:
        existing = con.execute(
            "SELECT id FROM variant_groups WHERE name = ?", (clean,)
        ).fetchone()
        if existing:
            raise ValueError(f'A variant group named "{clean}" already exists.')
        cur = con.execute(
            """INSERT INTO variant_groups (name, cost, selling_price, stock,
                                            discount_level1_id, discount_level2_id)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (clean, cost, selling_price, stock, discount_level1_id, discount_level2_id)
        )
        con.commit()
        return cur.lastrowid


def update_variant_group(group_id: int, **fields) -> list[dict]:
    """Update a variant group and cascade cost/price to any case products
    linked via case_variant_group_id. Returns affected case product dicts.
    Stock lives only on the group — nothing to cascade for stock changes."""
    if not fields:
        return []
    if "name" in fields:
        fields["name"] = fields["name"].strip().upper()
    sets = [f"{k} = ?" for k in fields]
    params = list(fields.values()) + [group_id]
    with _conn() as con:
        con.execute(f"UPDATE variant_groups SET {', '.join(sets)} WHERE id = ?", params)

        affected = []
        if "cost" in fields or "selling_price" in fields:
            affected = cascade_variant_group_to_cases(con, group_id)
        con.commit()
        return affected


def cascade_variant_group_to_cases(con, variant_group_id: int) -> list[dict]:
    group = con.execute("SELECT cost, selling_price FROM variant_groups WHERE id = ?",
                        (variant_group_id,)).fetchone()
    if not group:
        return []
    cases = con.execute(
        f"SELECT {_CASE_COLS} FROM products WHERE is_case = 1 AND case_variant_group_id = ?",
        (variant_group_id,)).fetchall()
    # a case of ONE member of the group (case_product_id) is priced from the group's values too
    cases += con.execute(
        f"""SELECT {_CASE_COLS} FROM products WHERE is_case = 1 AND case_product_id IN
                (SELECT id FROM products WHERE variant_group_id = ?)""",
        (variant_group_id,)).fetchall()
    affected = []
    for c in cases:
        if _reprice_case(con, c, group["cost"], group["selling_price"]):
            affected.append({"id": c["id"], "name": c["name"]})
    return affected


def list_item_groups(kind: str, search: str = "", limit: int | None = None, offset: int = 0) -> list[dict]:
    """The alias ('alias') or variant ('variant') groups for the Item Groups tab, by name, each with
    `members` (products in it), cost, selling_price and, for variant groups, the shared `stock`
    (None for alias groups). `search` matches part of the name, ignoring case; characters such as
    _ and % are ordinary letters. `limit` / `offset` return one page (all of them when limit is None);
    count_item_groups() gives the total to page through."""
    col = "alias_group_id" if kind == "alias" else "variant_group_id"
    table = "alias_groups" if kind == "alias" else "variant_groups"
    stock = "NULL" if kind == "alias" else "g.stock"
    page = "" if limit is None else " LIMIT ? OFFSET ?"
    with _conn() as con:
        rows = con.execute(
            f"""SELECT g.id, g.name, g.cost, g.selling_price, {stock} AS stock,
                       (SELECT COUNT(*) FROM products p WHERE p.{col} = g.id) AS members
                FROM {table} g
                WHERE ? = '' OR instr(upper(g.name), upper(?)) > 0
                ORDER BY g.name, g.id{page}""",
            (search.strip(), search.strip()) + (() if limit is None else (limit, max(0, offset)))).fetchall()
        return [dict(r) for r in rows]


def count_item_groups(kind: str, search: str = "") -> int:
    """How many groups list_item_groups(kind, search) would return in all."""
    table = "alias_groups" if kind == "alias" else "variant_groups"
    with _conn() as con:
        return con.execute(
            f"SELECT COUNT(*) FROM {table} g WHERE ? = '' OR instr(upper(g.name), upper(?)) > 0",
            (search.strip(), search.strip())).fetchone()[0]


def delete_block_reason(kind: str, group_id: int) -> str | None:
    """Why this group cannot be deleted right now, or None if it can. Only a variant group that a
    case is made of is blocked: the case would be left with no stock to sell from."""
    if kind != "variant":
        return None
    cases = group_usage("variant", group_id)["case_names"]
    if not cases:
        return None
    one = len(cases) == 1
    return (f"This group is the variant group of the case{'' if one else 's'} {', '.join(cases)}. "
            f"Open {'the case' if one else 'each case'} in Products and choose a different variant group "
            "(or delete it), then delete this group.")


def delete_variant_group(group_id: int):
    """Delete a variant group. Members become ordinary products that keep the group's current
    cost, price and discounts. Refused (ValueError) while a case is made of the whole group.
    NOTE: members' stock resets to 0 since stock lived only on the group; the caller should warn
    the user to count it again afterwards."""
    why = delete_block_reason("variant", group_id)
    if why:
        raise ValueError(why)
    with _conn() as con:
        _release_members(con, "variant_group_id", "variant_groups", group_id)
        con.execute("DELETE FROM variant_groups WHERE id = ?", (group_id,))
        con.commit()


# ── Item Groups form: browse members, pick products, create / edit a group in one go ─────────

_GROUP_KINDS = {"alias": ("alias_group_id", "alias_groups"), "variant": ("variant_group_id", "variant_groups")}
_NOT_A_FOLLOWER = ("NOT EXISTS (SELECT 1 FROM products c WHERE c.is_case = 1 AND c.case_product_id = p.id "
                   "AND c.case_master = 'case')")


def _kind_cols(kind: str) -> tuple[str, str]:
    if kind not in _GROUP_KINDS:
        raise ValueError("The group must be an alias group or a variant group.")
    return _GROUP_KINDS[kind]


def markup_price(cost: float, markup_group_id: int | None) -> float:
    """The selling price the app works out: cost x (1 + the markup group's profit margin), to the cent.
    With no markup group (or a margin of 0) the price is the cost itself. Same rule as the product dialog."""
    cost = float(cost or 0.0)
    m = 0.0
    if markup_group_id:
        with _conn() as con:
            r = con.execute("SELECT profit_margin FROM groups WHERE id = ?", (markup_group_id,)).fetchone()
        m = float(r[0]) if r and r[0] else 0.0
    return round(cost * (1 + m), 2) if m and cost else round(cost, 2)


def get_group_members(kind: str, group_id: int) -> list[dict]:
    """The products in an alias ('alias') or variant ('variant') group, by name:
    id, barcode, name, stock (the product's own column; a variant member's real stock is the group's),
    group_id (its markup group)."""
    col, _ = _kind_cols(kind)
    with _conn() as con:
        return [dict(r) for r in con.execute(
            f"SELECT id, barcode, name, stock, group_id FROM products WHERE {col} = ? ORDER BY name COLLATE NOCASE",
            (group_id,))]


def list_groupable_products(kind: str, group_id: int | None = None, search: str = "",
                            limit: int = 300) -> list[dict]:
    """Products that can be ticked into a group of `kind` (`group_id` None while the group is new),
    members of this group first, then by name. Cases, and singles that follow a case, are left out:
    a case is priced from its single or its variant group, and a single that follows a case already
    has its master. `search` matches part of the name or barcode, ignoring case.
    Each row: id, barcode, name, stock, price (what it sells for now, its group's price if it is in
    one), in_group (already a member of THIS group), and where it sits now if it is in some other
    group: other_kind ('alias'|'variant'), other_id, other_name."""
    col, _ = _kind_cols(kind)
    q = search.strip()
    with _conn() as con:
        rows = con.execute(
            f"""SELECT p.id, p.barcode, p.name, p.stock, p.group_id,
                       COALESCE(vg.selling_price, ag.selling_price, p.selling_price) AS price,
                       (p.{col} IS NOT NULL AND p.{col} = ?) AS in_group,
                       p.alias_group_id, p.variant_group_id,
                       ag.name AS alias_name, vg.name AS variant_name
                FROM products p
                LEFT JOIN alias_groups ag ON ag.id = p.alias_group_id
                LEFT JOIN variant_groups vg ON vg.id = p.variant_group_id
                WHERE p.is_case = 0 AND {_NOT_A_FOLLOWER}
                  AND (? = '' OR instr(upper(p.name), upper(?)) > 0 OR instr(upper(p.barcode), upper(?)) > 0)
                ORDER BY in_group DESC, p.name COLLATE NOCASE
                LIMIT ?""", (group_id if group_id is not None else -1, q, q, q, limit)).fetchall()
    out = []
    for r in rows:
        d = {"id": r["id"], "barcode": r["barcode"], "name": r["name"], "stock": r["stock"] or 0,
             "price": r["price"] or 0.0, "markup_group_id": r["group_id"],
             "in_group": bool(r["in_group"]), "other_kind": None, "other_id": None, "other_name": None}
        if r["alias_group_id"] and not (kind == "alias" and r["alias_group_id"] == group_id):
            d.update(other_kind="alias", other_id=r["alias_group_id"], other_name=r["alias_name"])
        elif r["variant_group_id"] and not (kind == "variant" and r["variant_group_id"] == group_id):
            d.update(other_kind="variant", other_id=r["variant_group_id"], other_name=r["variant_name"])
        out.append(d)
    return out


def _check_slot(con, n: int, slot: dict | None) -> dict:
    """A discount slot as the group columns hold it: a saved level, or a typed 'qty for pct %', or empty."""
    slot = slot or {}
    lvl, qty, pct = slot.get("level_id"), slot.get("qty"), slot.get("pct")
    if lvl is not None and (qty is not None or pct is not None):
        raise ValueError(f"Discount {n}: pick a saved level or type your own, not both.")
    if lvl is not None:
        if not con.execute("SELECT 1 FROM discount_levels WHERE id = ?", (lvl,)).fetchone():
            raise ValueError(f"Discount {n}: that level no longer exists.")
    elif qty is not None or pct is not None:
        if qty is None or pct is None or int(qty) < 1 or not (0 < float(pct) < 100):
            raise ValueError(f"Discount {n}: type a quantity of 1 or more and a percent between 0 and 100.")
        qty, pct = int(qty), float(pct)
    return {f"discount_level{n}_id": lvl, f"inline_discount{n}_qty": qty, f"inline_discount{n}_pct": pct}


def item_group_change_notes(kind: str, group_id: int | None, add_ids=(), move_ids=(), remove_ids=()) -> dict:
    """What saving the Item Groups form would do to the products, for the confirmation:
    {'moved': [(product, name of the group it leaves)], 'stock_in': units of a product's own stock that
     move into a variant group, 'removed': products leaving, 'removed_lose_stock': products leaving a
     variant group (their own stock starts at 0; the group keeps its stock)}."""
    col, _ = _kind_cols(kind)
    out = {"moved": [], "stock_in": 0, "removed": 0, "removed_lose_stock": 0}
    with _conn() as con:
        for pid in add_ids:
            r = con.execute(
                """SELECT p.name, p.stock, p.alias_group_id, p.variant_group_id, ag.name AS an, vg.name AS vn
                   FROM products p LEFT JOIN alias_groups ag ON ag.id = p.alias_group_id
                   LEFT JOIN variant_groups vg ON vg.id = p.variant_group_id WHERE p.id = ?""", (pid,)).fetchone()
            if not r or (group_id is not None and r[col] == group_id):
                continue
            if pid in move_ids and (r["alias_group_id"] or r["variant_group_id"]):
                out["moved"].append((r["name"], r["an"] or r["vn"]))
            if kind == "variant":
                out["stock_in"] += r["stock"] or 0
        for pid in remove_ids:
            out["removed"] += 1
            if kind == "variant":
                out["removed_lose_stock"] += 1
    return out


def save_item_group(kind: str, group_id: int | None, name: str, cost: float, selling_price: float,
                    discounts: dict | None = None, add_ids=(), move_ids=(), remove_ids=(),
                    adjusted_by: int | None = None, markup_group_id: int | None = None) -> dict:
    """Create (group_id None) or edit an alias ('alias') or variant ('variant') group, and put products
    in and take products out, all in ONE transaction: either everything is saved or nothing is.

    discounts: {1: slot, 2: slot} where a slot is {'level_id'} or {'qty', 'pct'} or {} (empty). A slot
        left out of the dict is not touched. A group with an empty slot lets each member keep its own.
    add_ids: products to put in. A product already in a DIFFERENT group is only moved if it is also in
        move_ids (it keeps that group's cost, price and discounts, like taking it out). A product's own
        stock goes into a variant group's shared stock (logged).
    remove_ids: members to take out. They become ordinary products that keep the group's cost, price
        and discounts. Leaving a variant group, a product's own stock starts at 0.
    markup_group_id: when given, every product in the group after the save is put in that markup group
        (the app's "product groups": the profit margin the price is worked out from), so a later edit of
        a member in the product dialog works the price out the same way. The caller works the price out
        (see markup_price); None leaves the products' markup groups alone.
    Cases and singles that follow a case can't be added (ValueError).
    Returns {'id', 'created', 'added', 'moved', 'removed', 'stock_moved_in', 'cases': [repriced cases]}."""
    col, table = _kind_cols(kind)
    add_ids, move_ids, remove_ids = list(dict.fromkeys(add_ids)), set(move_ids), list(dict.fromkeys(remove_ids))
    clean = (name or "").strip().upper()
    if not clean:
        raise ValueError("Type a name for the group.")
    cost, selling_price = float(cost or 0.0), float(selling_price or 0.0)
    if cost < 0 or selling_price < 0:
        raise ValueError("Cost and price can't be negative.")
    if set(add_ids) & set(remove_ids):
        raise ValueError("A product can't be added and taken out in the same save.")
    out = {"id": group_id, "created": group_id is None, "added": 0, "moved": 0, "removed": 0,
           "stock_moved_in": 0, "cases": []}
    label = "alias" if kind == "alias" else "variant"

    with _conn() as con:
        dupe = con.execute(f"SELECT id FROM {table} WHERE name = ? AND id IS NOT ?", (clean, group_id)).fetchone()
        if dupe:
            raise ValueError(f'A{"n" if kind == "alias" else ""} {label} group named "{clean}" already exists.')
        slots = {}
        for n in (1, 2):
            if discounts and n in discounts:
                slots.update(_check_slot(con, n, discounts[n]))

        if group_id is None:
            cols = {"name": clean, "cost": cost, "selling_price": selling_price, **slots}
            cur = con.execute(f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({', '.join('?' for _ in cols)})",
                              list(cols.values()))
            group_id = out["id"] = cur.lastrowid
        else:
            if not con.execute(f"SELECT 1 FROM {table} WHERE id = ?", (group_id,)).fetchone():
                raise ValueError("That group no longer exists.")
            cols = {"name": clean, "cost": cost, "selling_price": selling_price, **slots}
            con.execute(f"UPDATE {table} SET {', '.join(f'{k} = ?' for k in cols)} WHERE id = ?",
                        [*cols.values(), group_id])

        # ── take products out first, so a product never sits in two groups half-way ──
        if remove_ids:
            inside = {r[0] for r in con.execute(f"SELECT id FROM products WHERE {col} = ?", (group_id,))}
            for pid in remove_ids:
                if pid not in inside:
                    raise ValueError("A product you chose to take out is not in this group.")
            _release_members(con, col, table, group_id, remove_ids)
            marks = ", ".join("?" for _ in remove_ids)
            con.execute(f"UPDATE products SET {col} = NULL, updated_at = datetime('now', 'localtime') "
                        f"WHERE id IN ({marks})", remove_ids)
            out["removed"] = len(remove_ids)

        units = {r[0] for r in con.execute(f"SELECT sold_by FROM products WHERE {col} = ?", (group_id,))}
        for pid in add_ids:
            units |= {r[0] for r in con.execute("SELECT sold_by FROM products WHERE id = ?", (pid,))}
        if len(units) > 1:
            names = ", ".join(sorted(u or "each" for u in units))
            raise ValueError(f"A group's products must all be sold the same way. These are sold by: {names}.")

        # ── put products in ──
        for pid in add_ids:
            p = con.execute("SELECT * FROM products WHERE id = ?", (pid,)).fetchone()
            if not p:
                raise ValueError("A product you chose no longer exists.")
            if p["is_case"]:
                raise ValueError(f"{p['name']} is a case, so it can't be in an alias or variant group.")
            follows = con.execute(
                "SELECT name FROM products WHERE is_case = 1 AND case_product_id = ? AND case_master = 'case'",
                (pid,)).fetchone()
            if follows:
                raise ValueError(f"{p['name']} follows the case {follows['name']}, so it can't be put in "
                                 "an alias or variant group.")
            if p[col] == group_id:
                continue
            for ocol, otable in _GROUP_KINDS.values():
                ogid = p[ocol]
                if not ogid:
                    continue
                gname = con.execute(f"SELECT name FROM {otable} WHERE id = ?", (ogid,)).fetchone()[0]
                if pid not in move_ids:
                    raise ValueError(f"{p['name']} is already in the group {gname}. Tick \"move here\" "
                                     "to take it out of that group and put it in this one.")
                _release_members(con, ocol, otable, ogid, [pid])
                con.execute(f"UPDATE products SET {ocol} = NULL WHERE id = ?", (pid,))
                out["moved"] += 1
            other = "variant_group_id" if kind == "alias" else "alias_group_id"
            con.execute(f"UPDATE products SET {col} = ?, {other} = NULL, "
                        "updated_at = datetime('now', 'localtime') WHERE id = ?", (group_id, pid))
            if kind == "variant":
                own = con.execute("SELECT stock FROM products WHERE id = ?", (pid,)).fetchone()["stock"] or 0
                if own != 0:
                    con.execute("UPDATE variant_groups SET stock = ROUND(stock + ?, 3) WHERE id = ?", (own, group_id))
                    con.execute("UPDATE products SET stock = 0 WHERE id = ?", (pid,))
                    con.execute("INSERT INTO stock_adjustments (product_id, qty_change, reason, adjusted_by) "
                                "VALUES (?, ?, ?, ?)", (pid, -own, "Joined a variant group", adjusted_by))
                    con.execute("INSERT INTO stock_adjustments (variant_group_id, qty_change, reason, adjusted_by) "
                                "VALUES (?, ?, ?, ?)", (group_id, own, f"{p['name']} joined the group", adjusted_by))
                    out["stock_moved_in"] += own
            out["added"] += 1

        # a group that sells products needs a real cost and price, or they would sell at $0.00
        members = con.execute(f"SELECT COUNT(*) FROM products WHERE {col} = ?", (group_id,)).fetchone()[0]
        if members and (cost <= 0 or selling_price <= 0):
            raise ValueError("Enter the group's cost and price: its products sell at the group's price.")

        if markup_group_id is not None:
            if not con.execute("SELECT 1 FROM groups WHERE id = ?", (markup_group_id,)).fetchone():
                raise ValueError("That markup group no longer exists.")
            con.execute(f"UPDATE products SET group_id = ? WHERE {col} = ?", (markup_group_id, group_id))
        out["cases"] = (cascade_alias_group_to_cases if kind == "alias"
                        else cascade_variant_group_to_cases)(con, group_id)
        con.commit()
    return out


def adjust_variant_group_stock(group_id: int, delta: int,
                               reason: str = "Restock", adjusted_by: int = None):
    """Adjust shared stock on a variant group. Stock may go negative (oversold).
    Logged in stock_adjustments via variant_group_id."""
    with _conn() as con:
        con.execute(
            "UPDATE variant_groups SET stock = ROUND(stock + ?, 3) WHERE id = ?",
            (delta, group_id)
        )
        con.execute(
            """INSERT INTO stock_adjustments (variant_group_id, qty_change, reason, adjusted_by)
               VALUES (?, ?, ?, ?)""",
            (group_id, delta, reason, adjusted_by)
        )
        con.commit()


def get_low_stock_variant_groups(threshold: int = 5) -> list[dict]:
    with _conn() as con:
        return [dict(r) for r in con.execute(
            "SELECT * FROM variant_groups WHERE stock <= ? ORDER BY stock ASC, name",
            (threshold,)
        )]


# ── Products ─────────────────────────────────────────────────────────────────

_FOLLOW_GROUP_SQL = (
    "(p.is_case = 1 AND p.case_variant_group_id IS NOT NULL"
    " AND p.discount_level1_id IS NULL AND p.discount_level2_id IS NULL"
    " AND p.inline_discount1_qty IS NULL AND p.inline_discount1_pct IS NULL"
    " AND p.inline_discount2_qty IS NULL AND p.inline_discount2_pct IS NULL)")

_PRODUCT_SELECT = """
    SELECT p.*,
           g.name  AS group_name,
           ag.name AS alias_group_name,
           vg.name AS variant_group_name,
           vg.stock AS variant_group_stock,
           -- Effective cost/price/stock — resolves group precedence
           -- (variant > alias > own) so callers never need to re-derive this.
           -- A grouped member's own cost/selling_price/stock columns are
           -- NOT authoritative; always read the effective_* fields instead.
           COALESCE(vg.cost, ag.cost, p.cost)                   AS effective_cost,
           COALESCE(vg.selling_price, ag.selling_price, p.selling_price) AS effective_selling_price,
           COALESCE(vg.stock, p.stock)                          AS effective_stock,
           -- A case of a variant group with NO discount of its own follows the group's
           -- discount (discount_follows_group = 1); a case with its own discount keeps it.
           CASE WHEN {FOLLOW} THEN cvg.discount_level1_id    ELSE COALESCE(vg.discount_level1_id, ag.discount_level1_id, p.discount_level1_id) END AS effective_discount_level1_id,
           CASE WHEN {FOLLOW} THEN cvg.discount_level2_id    ELSE COALESCE(vg.discount_level2_id, ag.discount_level2_id, p.discount_level2_id) END AS effective_discount_level2_id,
           CASE WHEN {FOLLOW} THEN cvg.inline_discount1_qty  ELSE COALESCE(vg.inline_discount1_qty, ag.inline_discount1_qty, p.inline_discount1_qty) END AS effective_inline_discount1_qty,
           CASE WHEN {FOLLOW} THEN cvg.inline_discount1_pct  ELSE COALESCE(vg.inline_discount1_pct, ag.inline_discount1_pct, p.inline_discount1_pct) END AS effective_inline_discount1_pct,
           CASE WHEN {FOLLOW} THEN cvg.inline_discount2_qty  ELSE COALESCE(vg.inline_discount2_qty, ag.inline_discount2_qty, p.inline_discount2_qty) END AS effective_inline_discount2_qty,
           CASE WHEN {FOLLOW} THEN cvg.inline_discount2_pct  ELSE COALESCE(vg.inline_discount2_pct, ag.inline_discount2_pct, p.inline_discount2_pct) END AS effective_inline_discount2_pct,
           CASE WHEN {FOLLOW} THEN 1 ELSE 0 END AS discount_follows_group
    FROM   products p
    LEFT   JOIN groups         g  ON g.id  = p.group_id
    LEFT   JOIN alias_groups   ag ON ag.id = p.alias_group_id
    LEFT   JOIN variant_groups vg ON vg.id = p.variant_group_id
    LEFT   JOIN variant_groups cvg ON cvg.id = p.case_variant_group_id
""".replace("{FOLLOW}", _FOLLOW_GROUP_SQL)


# ── Product list filters (the Products tab) ─────────────────────────────────
# (key, label) in the order the filter box shows them. Each clause works on the aliases the product
# queries share: p = products, ag = alias group, vg = variant group.
PRODUCT_FILTERS = (
    ("all",          "All products"),
    ("gct",          "With GCT"),
    ("no_gct",       "Without GCT"),
    ("cases",        "Cases"),
    ("not_cases",    "Regular items (not cases)"),
    ("has_case",     "Items that have a case"),
    ("alias",        "In an alias group"),
    ("variant",      "In a variant group"),
    ("no_group",     "Not in an item group"),
    ("out_of_stock", "Out of stock (0 or less)"),
    ("no_cost",      "No cost set"),
    ("no_price",     "No price set"),
)

_FILTER_SQL = {
    "all":          "",
    "gct":          " AND p.gct_applicable = 1",
    "no_gct":       " AND p.gct_applicable = 0",
    "cases":        " AND p.is_case = 1",
    "not_cases":    " AND p.is_case = 0",
    "has_case":     (" AND p.is_case = 0 AND EXISTS (SELECT 1 FROM products c"
                     " WHERE c.is_case = 1 AND c.case_product_id = p.id)"),
    "alias":        " AND p.alias_group_id IS NOT NULL",
    "variant":      " AND p.variant_group_id IS NOT NULL",
    "no_group":     " AND p.is_case = 0 AND p.alias_group_id IS NULL AND p.variant_group_id IS NULL",
    "out_of_stock": " AND p.is_case = 0 AND COALESCE(vg.stock, p.stock) <= 0",
    "no_cost":      " AND COALESCE(vg.cost, ag.cost, p.cost) <= 0",
    "no_price":     " AND COALESCE(vg.selling_price, ag.selling_price, p.selling_price) <= 0",
}


def _filter_clause(filter_key: str) -> str:
    try:
        return _FILTER_SQL[filter_key or "all"]
    except KeyError:
        raise ValueError(f"Unknown product filter: {filter_key!r}")


def get_products(search: str = "", group_id: int = None,
                 limit: int = 100, offset: int = 0,
                 exclude_cases: bool = False,
                 relevance: bool = False,
                 names_only: bool = False,
                 any_order: bool = False,
                 exclude_variant_members: bool = False,
                 exclude_id: int | None = None,
                 filter_key: str = "all") -> list[dict]:
    """filter_key is one of PRODUCT_FILTERS (the Products tab's filter box; 'all' = no filter).

    exclude_variant_members / exclude_id leave those products out IN THE QUERY, so a page of
    `limit` results is always `limit` usable products (filtering afterwards could leave a short or
    empty list while valid matches sat further down).

    relevance=True (only meaningful with `search`): products whose NAME
    STARTS WITH the search text come first, then the rest; each group is
    alphabetical. Default False keeps plain alphabetical order, so only
    callers that opt in (the cashier search) see different ordering.

    names_only=True leaves barcodes out of the match (the cashier's Name mode).
    any_order=True matches each typed word separately, so "cola 2l" finds
    "COLA DIET 2L"; every word must still match."""
    q = _PRODUCT_SELECT + " WHERE 1=1"
    params: list = []
    if exclude_cases:
        q += " AND p.is_case = 0"
    if exclude_variant_members:
        q += " AND p.variant_group_id IS NULL"
    if exclude_id is not None:
        q += " AND p.id != ?"
        params.append(exclude_id)
    q += _filter_clause(filter_key)
    with _conn() as con:
        if search:
            for term in (search.split() if any_order else [search]):
                frag, sp = _search_clause(con, term, names_only)
                q += frag
                params += sp
        if group_id is not None:
            q += " AND p.group_id = ?"
            params.append(group_id)
        if search and relevance:
            q += (" ORDER BY CASE WHEN LOWER(p.name) LIKE ? ESCAPE '\\' THEN 0 ELSE 1 END,"
                  " p.name COLLATE NOCASE LIMIT ? OFFSET ?")
            params.append(_like_literal(search.lower())[1:])   # 'text%' = starts-with
        else:
            q += " ORDER BY p.name COLLATE NOCASE LIMIT ? OFFSET ?"
        params += [limit, offset]
        return [dict(r) for r in con.execute(q, params)]


def get_product_by_id(product_id: int) -> dict | None:
    with _conn() as con:
        row = con.execute(_PRODUCT_SELECT + " WHERE p.id = ?", (product_id,)).fetchone()
        return dict(row) if row else None


# ── Cashier search modes ─────────────────────────────────────────────────────
SEARCH_MODES = ("code", "name", "hybrid")


def cashier_search(text: str, mode: str = "hybrid",
                   limit: int = 31) -> tuple[dict | None, list[dict]]:
    """(exact, matches) for what the cashier typed or scanned.

    code   — exact barcode only; never falls back to a name search.
    name   — product and group names only; the text is never read as a barcode.
    hybrid — exact barcode wins, otherwise search barcodes and names.
    """
    if mode != "name":
        exact = get_product_by_barcode(text)
        if exact or mode == "code":
            return exact, []
    found = get_products(search=text, limit=limit, relevance=True,
                         names_only=(mode == "name"), any_order=True)
    describe_packs(found)
    return None, _group_families(found)


def describe_packs(products: list[dict]):
    """Add to each product:
    pack_label  'CASE x24' for a case, 'SINGLE' for a product that a case is made of
                (itself, or its whole variant group), '' for a regular item.
                A plain 'x' so thermal printers can print it.
    sell_stock  how many of THIS item can be sold. A linked case shares the single's
                (or group's) stock, so it is that stock divided by the case size.
    family      key shared by a single and its cases, or None."""
    with _conn() as con:
        for p in products:
            p["sell_stock"] = p["effective_stock"]
            p["family"] = None
            if p["is_case"]:
                qty = p["case_qty"]
                size = f"{fmt_qty(qty)} {p['sold_by']}" if qty and p.get("sold_by") else f"x{fmt_qty(qty)}"
                p["pack_label"] = f"CASE {size}" if qty else "CASE"
                pool = None
                if p["case_variant_group_id"]:
                    p["family"] = ("group", p["case_variant_group_id"])
                    pool = con.execute("SELECT stock FROM variant_groups WHERE id = ?",
                                       (p["case_variant_group_id"],)).fetchone()
                elif p["case_product_id"]:
                    p["family"] = ("single", p["case_product_id"])
                    pool = con.execute(
                        "SELECT COALESCE(vg.stock, s.stock) AS stock FROM products s "
                        "LEFT JOIN variant_groups vg ON vg.id = s.variant_group_id "
                        "WHERE s.id = ?", (p["case_product_id"],)).fetchone()
                if pool:
                    # rounded first, so float dust can't lose a whole case; < 0: oversold
                    p["sell_stock"] = math.floor(round(pool["stock"] / (qty or 1), 6))
                continue
            p["pack_label"] = ""
            if con.execute("SELECT 1 FROM products WHERE is_case = 1 AND case_product_id = ? LIMIT 1",
                           (p["id"],)).fetchone():
                p["family"] = ("single", p["id"])
            elif p["variant_group_id"] and con.execute(
                    "SELECT 1 FROM products WHERE is_case = 1 AND case_variant_group_id = ? LIMIT 1",
                    (p["variant_group_id"],)).fetchone():
                p["family"] = ("group", p["variant_group_id"])
            if p["family"]:
                p["pack_label"] = "SINGLE"


# ── Stock by case ──────────────────────────────────────────────────────────

def case_sizes(product_id: int = None, variant_group_id: int = None) -> list:
    """The case sizes (smallest first) that draw on one stock: a single's, or a variant group's
    (cases of the group itself and cases of any of its members)."""
    with _conn() as con:
        if variant_group_id is None:
            row = con.execute("SELECT variant_group_id FROM products WHERE id = ?",
                              (product_id,)).fetchone()
            variant_group_id = row["variant_group_id"] if row else None
        if variant_group_id is None:
            where, params = "case_product_id = ?", (product_id,)
        else:
            where = ("case_variant_group_id = ? OR case_product_id IN "
                     "(SELECT id FROM products WHERE variant_group_id = ?)")
            params = (variant_group_id, variant_group_id)
        return [clean_qty(r[0]) for r in con.execute(
            f"SELECT DISTINCT case_qty FROM products WHERE is_case = 1 AND case_qty > 0 AND ({where}) "
            "ORDER BY case_qty", params)]


def case_breakdown(stock, size, unit: str = None, show_size: bool = False) -> str:
    """'3 cases + 10' for 82 in cases of 24 ('3 cases of 24 + 10' with show_size);
    '' when there is nothing to break down."""
    if stock <= 0 or not size:
        return ""
    cases = math.floor(round(stock / size, 6))
    if not cases:
        return ""
    rest = clean_qty(stock - cases * size)
    text = f"{cases} case{'' if cases == 1 else 's'}"
    if show_size:
        text += f" of {fmt_qty(size)}"
    if rest:
        text += f" + {fmt_qty(rest)}" + (f" {unit}" if unit else "")
    return text


def line_name(item: dict) -> str:
    """A cart line's name as shown and printed, with its case/single mark."""
    label = item.get("pack_label")
    return f"{item['name']} [{label}]" if label else item["name"]


def stock_words(p: dict) -> str:
    """Stock as the cashier reads it. Needs describe_packs() first. An oversold case
    just says so: a negative number of whole cases would mislead."""
    n = p["sell_stock"]
    if p.get("sold_by") and not p["is_case"]:
        unit = f"{fmt_qty(n)} {p['sold_by']}"
        return f"{unit} (oversold)" if n < 0 else unit
    if p["is_case"]:
        return "oversold" if n < 0 else f"{n} case{'' if n == 1 else 's'}"
    return f"{n} (oversold)" if n < 0 else str(n)


def _group_families(products: list[dict]) -> list[dict]:
    """Put each single next to its cases (singles first), where the first of them
    appeared. Only reorders what the search found."""
    families: dict = {}
    for p in products:
        families.setdefault(p["family"] or ("own", p["id"]), []).append(p)
    return [p for members in families.values()
            for p in sorted(members, key=lambda m: bool(m["is_case"]))]


def get_product_by_barcode(barcode: str) -> dict | None:
    with _conn() as con:
        row = con.execute(
            _PRODUCT_SELECT + " WHERE p.barcode = ?", (barcode.strip().upper(),)
        ).fetchone()
        return dict(row) if row else None


def add_product(barcode: str, name: str, cost: float, selling_price: float,
                group_id: int = None,
                alias_group_id: int = None, variant_group_id: int = None,
                gct_applicable: bool = True, is_case: bool = False,
                case_qty: int = None, case_product_id: int = None,
                case_variant_group_id: int = None,
                discount_level1_id: int = None, discount_level2_id: int = None,
                inline_discount1_qty: int = None, inline_discount1_pct: float = None,
                inline_discount2_qty: int = None, inline_discount2_pct: float = None,
                stock: int = 0,
                case_price_mode: str = None, pack_discount_pct: float = None,
                case_master: str = None, single_price_mode: str = None,
                single_premium_pct: float = None, sold_by: str = None) -> int:
    with _conn() as con:
        cur = con.execute(
            """INSERT INTO products
               (barcode, name, cost, selling_price, group_id,
                alias_group_id, variant_group_id,
                gct_applicable, is_case, case_qty, case_product_id, case_variant_group_id,
                discount_level1_id, discount_level2_id,
                inline_discount1_qty, inline_discount1_pct,
                inline_discount2_qty, inline_discount2_pct,
                stock, case_price_mode, pack_discount_pct, case_master,
                single_price_mode, single_premium_pct, sold_by)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (barcode.strip().upper(), name.strip().upper(),
             cost, selling_price, group_id,
             alias_group_id, variant_group_id,
             int(gct_applicable), int(is_case), case_qty, case_product_id, case_variant_group_id,
             discount_level1_id, discount_level2_id,
             inline_discount1_qty, inline_discount1_pct,
             inline_discount2_qty, inline_discount2_pct,
             stock, case_price_mode, pack_discount_pct, case_master,
             single_price_mode, single_premium_pct, sold_by)
        )
        con.commit()
        return cur.lastrowid


def update_product(product_id: int, **fields) -> bool:
    if not fields:
        return False
    for key in ("name", "barcode"):
        if key in fields and isinstance(fields[key], str):
            fields[key] = fields[key].strip().upper()
    set_parts = [f"{k} = ?" for k in fields]
    params = list(fields.values())
    set_parts.append("updated_at = datetime('now', 'localtime')")
    params.append(product_id)
    sql = f"UPDATE products SET {', '.join(set_parts)} WHERE id = ?"
    with _conn() as con:
        cur = con.execute(sql, params)
        con.commit()
        return cur.rowcount > 0


def delete_product(product_id: int) -> bool:
    with _conn() as con:
        cur = con.execute("DELETE FROM products WHERE id = ?", (product_id,))
        con.commit()
        return cur.rowcount > 0


def count_products(search: str = "", group_id: int = None,
                   exclude_cases: bool = False, filter_key: str = "all") -> int:
    q = """SELECT COUNT(*) FROM products p
           LEFT JOIN alias_groups   ag ON ag.id = p.alias_group_id
           LEFT JOIN variant_groups vg ON vg.id = p.variant_group_id
           WHERE 1=1"""
    params: list = []
    if exclude_cases:
        q += " AND p.is_case = 0"
    q += _filter_clause(filter_key)
    with _conn() as con:
        if search:
            frag, sp = _search_clause(con, search)
            q += frag
            params += sp
        if group_id is not None:
            q += " AND p.group_id = ?"
            params.append(group_id)
        return con.execute(q, params).fetchone()[0]


# ── Packaging: a case and its single ───────────────────────────────────────
#
# A case and a single are two ordinary products joined by one link, stored on the CASE row:
#   is_case = 1, case_qty = units, case_product_id = the single
# plus `case_master` saying which side sets the price (see core/case_pricing.py):
#   NULL / 'single'  the single is the master: the case is priced from it (markup, pack discount
#                    or a typed price, by case_price_mode)
#   'case'           the case is the master: the single's cost is the case cost / units and its
#                    price follows the case + a premium %, or is typed (single_price_mode)
# Stock is one pool, kept on the single: selling a case takes `case_qty` off the single's stock
# (see _decrement_stock_on), whichever side is the master.

def _cascade_case_to_single(con, case_id: int) -> dict | None:
    """Reprice the single that follows a shop-entered case (case_master = 'case'). No commit."""
    from core.case_pricing import price_single
    c = con.execute(
        """SELECT cost, selling_price, case_qty, case_master, case_product_id,
                  single_price_mode, single_premium_pct FROM products WHERE id = ? AND is_case = 1""",
        (case_id,)).fetchone()
    if not c or c["case_master"] != "case" or not c["case_product_id"] or not c["cost"] or c["cost"] <= 0:
        return None
    s = con.execute("SELECT id, name, selling_price FROM products WHERE id = ?", (c["case_product_id"],)).fetchone()
    if not s:
        return None
    cost, price = price_single(c["cost"], c["selling_price"], c["case_qty"] or 1,
                               c["single_price_mode"], c["single_premium_pct"], s["selling_price"])
    con.execute("UPDATE products SET cost = ?, selling_price = ?, updated_at = datetime('now', 'localtime') WHERE id = ?",
                (cost, price, s["id"]))
    return {"id": s["id"], "name": s["name"]}


def cascade_case_to_single(case_id: int) -> dict | None:
    with _conn() as con:
        r = _cascade_case_to_single(con, case_id)
        con.commit()
        return r


def get_pack_info(product_id: int) -> dict:
    """How a product sits in a case/single pair:
       role  None                    not part of a pair
             'case_of_single'        a case that follows its single      (info['single'])
             'case_master'           a case its single follows           (info['single'])
             'case_of_variant_group' a case of a variant group
             'single_master'         a single whose cases follow it      (info['cases'])
             'single_follower'       a single cut from a case            (info['case'])"""
    info = {"role": None, "single": None, "case": None, "cases": []}
    with _conn() as con:
        p = con.execute("SELECT * FROM products WHERE id = ?", (product_id,)).fetchone()
        if not p:
            return info
        if p["is_case"]:
            if p["case_variant_group_id"]:
                info["role"] = "case_of_variant_group"
            elif p["case_product_id"]:
                s = con.execute("SELECT id, name, barcode, cost, selling_price, stock FROM products WHERE id = ?",
                                (p["case_product_id"],)).fetchone()
                info["single"] = dict(s) if s else None
                info["role"] = "case_master" if p["case_master"] == "case" else "case_of_single"
            return info
        cases = con.execute(
            """SELECT id, name, barcode, cost, selling_price, case_qty, case_master, case_price_mode,
                      pack_discount_pct, single_price_mode, single_premium_pct
               FROM products WHERE is_case = 1 AND case_product_id = ? ORDER BY case_qty, name""",
            (product_id,)).fetchall()
        cases = [dict(c) for c in cases]
        follow = [c for c in cases if c["case_master"] == "case"]
        if follow:
            info["role"], info["case"] = "single_follower", follow[0]
        elif cases:
            info["role"], info["cases"] = "single_master", cases
        return info


def _check_pair(con, case_id, single_id, master: str):
    """Refuse a link that would give a family two masters or a loop. `case_id` is None when the
    case does not exist yet."""
    s = con.execute("SELECT id, name, is_case, alias_group_id, variant_group_id FROM products WHERE id = ?",
                    (single_id,)).fetchone()
    if not s:
        raise ValueError("The single product no longer exists.")
    if case_id is not None and case_id == single_id:
        raise ValueError("A product can't be a case of itself.")
    if s["is_case"]:
        raise ValueError(f"{s['name']} is a case itself, so it can't be the single of another case.")
    others = con.execute(
        "SELECT id, name, case_master FROM products WHERE is_case = 1 AND case_product_id = ? "
        "AND (? IS NULL OR id != ?)", (single_id, case_id, case_id)).fetchall()
    following = [o for o in others if o["case_master"] == "case"]
    if master == "case":
        if s["alias_group_id"] or s["variant_group_id"]:
            raise ValueError(f"{s['name']} is in an alias or variant group. A single that follows a case "
                             "can't also be in a group.")
        if following:
            raise ValueError(f"{s['name']} already follows the case {following[0]['name']}.")
        if others:
            raise ValueError(f"{s['name']} already has cases that are priced from it, so it can't also "
                             "follow a case.")
    elif following:
        raise ValueError(f"{s['name']} follows the case {following[0]['name']}, so it can't be the "
                         "master of another case.")


def _friendly(e: Exception, *barcodes) -> Exception:
    if isinstance(e, sqlite3.IntegrityError) and "barcode" in str(e):
        return ValueError("That barcode is already used by another product.")
    return e


def _check_same_unit(con, product_id, before, fields: dict) -> None:
    """A product joining a group has to be measured the way the group already is."""
    unit = fields.get("sold_by", before["sold_by"] if before else None)
    for col, table in _GROUP_KINDS.values():
        gid = fields.get(col)
        if not gid or (before and before[col] == gid):
            continue
        other = con.execute(f"SELECT sold_by FROM products WHERE {col} = ? AND id IS NOT ? LIMIT 1",
                            (gid, product_id)).fetchone()
        if other and other["sold_by"] != unit:
            raise ValueError(f"That group is sold by {other['sold_by'] or 'each'}. "
                             "Set \"Sold by\" to match before adding this product.")


def _insert_row(con, cols: dict) -> int:
    names = ", ".join(cols)
    marks = ", ".join("?" for _ in cols)
    try:
        cur = con.execute(f"INSERT INTO products ({names}) VALUES ({marks})", list(cols.values()))
    except sqlite3.IntegrityError as e:
        raise _friendly(e)
    return cur.lastrowid


def _update_row(con, product_id: int, cols: dict):
    sets = ", ".join([*(f"{k} = ?" for k in cols), "updated_at = datetime('now', 'localtime')"])
    try:
        con.execute(f"UPDATE products SET {sets} WHERE id = ?", [*cols.values(), product_id])
    except sqlite3.IntegrityError as e:
        raise _friendly(e)


def _effective_unit(con, product_id: int) -> tuple[float, float]:
    """(cost, selling price) of a product as it is sold: its group's if it is in one."""
    r = con.execute(
        """SELECT COALESCE(vg.cost, ag.cost, p.cost) AS cost,
                  COALESCE(vg.selling_price, ag.selling_price, p.selling_price) AS price
           FROM products p
           LEFT JOIN alias_groups ag ON ag.id = p.alias_group_id
           LEFT JOIN variant_groups vg ON vg.id = p.variant_group_id
           WHERE p.id = ?""", (product_id,)).fetchone()
    return (r["cost"], r["price"]) if r else (0.0, 0.0)


def _seed_group_from_member(con, member) -> None:
    """A product put in an alias or variant group whose cost or price is still unset (a group
    that was just created, so it has no values of its own) gives the group its first values.
    Without this the member defers to the group and sits at a $0.00 cost and price. A group that
    already has a cost or price is never changed here: after that the group is the authority."""
    for col, table in (("alias_group_id", "alias_groups"), ("variant_group_id", "variant_groups")):
        gid = member[col]
        if not gid:
            continue
        g = con.execute(f"SELECT cost, selling_price FROM {table} WHERE id = ?", (gid,)).fetchone()
        if not g:
            continue
        sets, vals = [], []
        if (g["cost"] or 0) <= 0 and (member["cost"] or 0) > 0:
            sets.append("cost = ?"); vals.append(member["cost"])
        if (g["selling_price"] or 0) <= 0 and (member["selling_price"] or 0) > 0:
            sets.append("selling_price = ?"); vals.append(member["selling_price"])
        if sets:
            con.execute(f"UPDATE {table} SET {', '.join(sets)} WHERE id = ?", vals + [gid])
            (cascade_alias_group_to_cases if col == "alias_group_id"
             else cascade_variant_group_to_cases)(con, gid)


def _group_row(con, fields: dict):
    """(kind, id, row) of the alias or variant group `fields` puts a product in."""
    vid, aid = fields.get("variant_group_id"), fields.get("alias_group_id")
    if bool(vid) == bool(aid):
        raise ValueError("Pick one alias group or one variant group.")
    if vid:
        g = con.execute("SELECT id, name, cost, selling_price, stock FROM variant_groups WHERE id = ?",
                        (vid,)).fetchone()
        kind = "variant"
    else:
        g = con.execute("SELECT id, name, cost, selling_price, 0 AS stock FROM alias_groups WHERE id = ?",
                        (aid,)).fetchone()
        kind = "alias"
    if not g:
        raise ValueError("That group no longer exists.")
    return kind, g["id"], g


def _check_join_group(con, before, fields: dict, packaging: dict) -> dict:
    """Validate 'a single cut from a case joins a group' and return what the takeover needs."""
    from core import case_pricing as cp
    if not before:
        raise ValueError("Only an existing single can join a group this way.")
    if before["is_case"]:
        raise ValueError("A case can't be in an alias or variant group.")
    case = con.execute(
        "SELECT * FROM products WHERE is_case = 1 AND case_product_id = ? AND case_master = 'case'",
        (before["id"],)).fetchone()
    if not case:
        raise ValueError(f"{before['name']} doesn't follow a case, so there is nothing to hand over.")
    gkind, gid, grp = _group_row(con, fields)
    mode, pct = cp.check_case_mode(packaging.get("case_price_mode") or "markup", packaging.get("pack_discount_pct"))
    typed = float(packaging.get("case_price") or 0.0)
    if mode == "manual" and typed <= 0:
        raise ValueError("Enter the case's price.")
    if not (grp["cost"] and grp["cost"] > 0):
        raise ValueError(f"The group {grp['name']} has no cost yet, so it can't price the case. "
                         "Set the group's cost first.")
    return {"case": case, "gkind": gkind, "gid": gid, "group": grp, "mode": mode, "pct": pct, "typed": typed}


def _apply_join_group(con, now, join: dict, out: dict) -> list[dict]:
    """The single `now` has just been put in its group: hand the case over to the group, move a
    variant group's stock, and re-price the case from the group."""
    from core import case_pricing as cp
    case, mode, pct, typed = join["case"], join["mode"], join["pct"], join["typed"]
    con.execute(
        """UPDATE products SET case_master = NULL, case_price_mode = ?, pack_discount_pct = ?,
                  single_price_mode = NULL, single_premium_pct = NULL,
                  selling_price = CASE WHEN ? = 'manual' THEN ? ELSE selling_price END,
                  updated_at = datetime('now', 'localtime') WHERE id = ?""",
        (None if mode == "markup" else mode, pct, mode, cp.money(typed), case["id"]))
    own = con.execute("SELECT stock FROM products WHERE id = ?", (now["id"],)).fetchone()["stock"] or 0
    if join["gkind"] == "variant" and own != 0:
        con.execute("UPDATE variant_groups SET stock = ROUND(stock + ?, 3) WHERE id = ?", (own, join["gid"]))
        con.execute("UPDATE products SET stock = 0 WHERE id = ?", (now["id"],))
        con.execute("INSERT INTO stock_adjustments (product_id, qty_change, reason) VALUES (?, ?, ?)",
                    (now["id"], -own, "Joined a variant group"))
        con.execute("INSERT INTO stock_adjustments (variant_group_id, qty_change, reason) VALUES (?, ?, ?)",
                    (join["gid"], own, f"{now['name']} joined the group"))
        out["moved_stock"] = own
    ucost, uprice = _effective_unit(con, now["id"])
    fresh = con.execute(f"SELECT {_CASE_COLS} FROM products WHERE id = ?", (case["id"],)).fetchone()
    return [{"id": fresh["id"], "name": fresh["name"]}] if _reprice_case(con, fresh, ucost, uprice) else []


def preview_join_group(single_id: int, fields: dict, packaging: dict | None = None) -> dict:
    """What 'the group takes over' would change, without changing anything — for the confirmation.
    `fields` carries the chosen alias_group_id or variant_group_id. Returns
    {'single', 'group', 'group_kind', 'case': {name, qty, old_cost, old_price, new_cost, new_price},
     'moved_stock', 'group_stock_before', 'group_stock_after'}; raises ValueError for a refused join."""
    from core import case_pricing as cp
    packaging = packaging or {}
    with _conn() as con:
        before = con.execute("SELECT * FROM products WHERE id = ?", (single_id,)).fetchone()
        j = _check_join_group(con, before, fields, packaging)
        case, grp = j["case"], j["group"]
        cost, price = cp.price_case(case["cost"], j["typed"], grp["cost"], grp["selling_price"],
                                    case["case_qty"] or 1, j["mode"], j["pct"], _case_profit_pct())
        if j["mode"] == "manual":
            price = cp.money(j["typed"])
        moved = (before["stock"] or 0) if j["gkind"] == "variant" else 0
        return {"single": before["name"], "group": grp["name"], "group_kind": j["gkind"],
                "case": {"name": case["name"], "qty": case["case_qty"], "old_cost": case["cost"],
                         "old_price": case["selling_price"], "new_cost": cost, "new_price": price},
                "moved_stock": moved, "group_stock_before": grp["stock"] or 0,
                "group_stock_after": (grp["stock"] or 0) + moved}


def save_product(product_id: int | None, fields: dict, packaging: dict | None = None) -> dict:
    """Add (product_id None) or edit a product, and apply `packaging`, in ONE transaction: either
    everything is saved or nothing is. `fields` are product columns (barcode, name, cost,
    selling_price, group_id, ...).

    packaging (optional):
      {'kind': 'add_single', 'units', 'single_barcode', 'single_name',
                             'single_price_mode' ('follow'|'manual'), 'single_premium_pct', 'single_price'}
          this product is, or becomes, a case the shop enters itself; a new single is cut from it.
          An existing product's stock moves into the single (cases x units).
      {'kind': 'add_case', 'units', 'case_barcode', 'case_name',
                           'case_price_mode' ('markup'|'pack_discount'|'manual'), 'pack_discount_pct',
                           'case_price'}
          this product is a single; a new case of it is created.
      {'kind': 'add_group_case', 'variant_group_id', 'units', 'case_barcode', 'case_name',
                                 'case_price_mode', 'pack_discount_pct', 'case_price'}
          a case of a whole variant group (a mixed case): its cost and price come from the group and
          selling it takes units off the group's shared stock. This product is saved as it is.
      {'kind': 'join_group', 'case_price_mode', 'pack_discount_pct', 'case_price'}
          this product is a single cut from a case and `fields` puts it in an alias or variant group:
          the GROUP takes over as master. The case stops following the single's case-side price and is
          priced from the group by the given case mode; a variant group also takes over the single's
          own stock. (See preview_join_group for what changes.)
      {'kind': 'unlink'}   this product, a case, stops being linked; both stay as ordinary products.
      {'kind': 'pair_edit', 'single_price'}   editing a case that already has its single: when the
          single's price is 'manual', `single_price` is its new typed price (the cost follows the case).
    Editing a case that is already linked just takes the new units / price mode in `fields`.

    Returns {'id', 'created_id', 'cases': [...], 'single': {...}|None, 'moved_stock': int} — the
    products whose price was recalculated, for the confirmation message."""
    from core import case_pricing as cp
    packaging = packaging or {}
    kind = packaging.get("kind")
    out = {"id": product_id, "created_id": None, "cases": [], "single": None, "moved_stock": 0}
    fields = dict(fields)
    for key in ("name", "barcode"):
        if isinstance(fields.get(key), str):
            fields[key] = fields[key].strip().upper()

    with _conn() as con:
        before = None
        if product_id is not None:
            before = con.execute("SELECT * FROM products WHERE id = ?", (product_id,)).fetchone()
            if not before:
                raise ValueError("That product no longer exists.")

        if kind == "unlink":
            if not before or not before["is_case"]:
                raise ValueError("Only a case can be unlinked.")
            fields.update(is_case=0, case_qty=None, case_product_id=None, case_variant_group_id=None,
                          case_master=None, case_price_mode=None, pack_discount_pct=None,
                          single_price_mode=None, single_premium_pct=None)

        elif kind == "add_single":
            units = cp.check_units(packaging.get("units"))
            mode, premium = cp.check_single_mode(packaging.get("single_price_mode"),
                                                 packaging.get("single_premium_pct"))
            sbar = (packaging.get("single_barcode") or "").strip().upper()
            sname = (packaging.get("single_name") or "").strip().upper()
            if not sbar or not sname:
                raise ValueError("Enter the single's barcode and name.")
            if mode == "manual" and not (packaging.get("single_price") or 0) > 0:
                raise ValueError("Enter the single's price.")
            if before:
                if before["is_case"]:
                    raise ValueError("This product is already a case. Unlink it first to change how it is linked.")
                has_cases = con.execute("SELECT name FROM products WHERE is_case = 1 AND case_product_id = ?",
                                        (product_id,)).fetchone()
                if has_cases:
                    raise ValueError(f"{before['name']} already has a case ({has_cases['name']}), so it can't "
                                     "become a case itself.")
                if before["alias_group_id"] or before["variant_group_id"] or fields.get("alias_group_id") \
                        or fields.get("variant_group_id"):
                    raise ValueError("A case can't be in an alias or variant group. Take it out of the group first.")
            fields.update(is_case=1, case_qty=units, case_master="case", case_price_mode=None,
                          pack_discount_pct=None, single_price_mode=mode, single_premium_pct=premium,
                          alias_group_id=None, variant_group_id=None, case_variant_group_id=None)

        elif kind == "add_case":
            units = cp.check_units(packaging.get("units"))
            cmode, pdisc = cp.check_case_mode(packaging.get("case_price_mode"), packaging.get("pack_discount_pct"))
            cbar = (packaging.get("case_barcode") or "").strip().upper()
            cname = (packaging.get("case_name") or "").strip().upper()
            if not cbar or not cname:
                raise ValueError("Enter the case's barcode and name.")
            if cmode == "manual" and not (packaging.get("case_price") or 0) > 0:
                raise ValueError("Enter the case's price.")
            if before and before["is_case"]:
                raise ValueError("This product is a case, so a case can't be added to it.")
            if fields.get("is_case"):
                raise ValueError("A case can't have a case of its own.")

        join = None
        if kind == "join_group":
            join = _check_join_group(con, before, fields, packaging)

        elif kind == "add_group_case":
            units = cp.check_units(packaging.get("units"))
            cmode, pdisc = cp.check_case_mode(packaging.get("case_price_mode"), packaging.get("pack_discount_pct"))
            cbar = (packaging.get("case_barcode") or "").strip().upper()
            cname = (packaging.get("case_name") or "").strip().upper()
            gid = packaging.get("variant_group_id")
            grp = con.execute("SELECT cost, selling_price FROM variant_groups WHERE id = ?", (gid,)).fetchone() \
                if gid else None
            if not grp:
                raise ValueError("Pick the variant group the case is made of.")
            if not cbar or not cname:
                raise ValueError("Enter the case's barcode and name.")
            if cmode == "manual" and not (packaging.get("case_price") or 0) > 0:
                raise ValueError("Enter the case's price.")
            if before and before["is_case"]:
                raise ValueError("This product is a case, so a case can't be added to it.")
            if fields.get("is_case"):
                raise ValueError("A case can't have a case of its own.")

        # a single that follows a case can't be put in an alias or variant group (one master only)
        if kind != "join_group" and before and not before["is_case"] \
                and (fields.get("alias_group_id") or fields.get("variant_group_id")):
            follows = con.execute(
                "SELECT name FROM products WHERE is_case = 1 AND case_product_id = ? AND case_master = 'case'",
                (product_id,)).fetchone()
            if follows:
                raise ValueError(f"{before['name']} follows the case {follows['name']}, so it can't be put in "
                                 "an alias or variant group.")

        _check_same_unit(con, product_id, before, fields)

        # ── the product itself ──
        if product_id is None:
            product_id = _insert_row(con, fields)
            out["id"] = product_id
        else:
            _update_row(con, product_id, fields)
        now = con.execute("SELECT * FROM products WHERE id = ?", (product_id,)).fetchone()
        if kind != "join_group" and not now["is_case"]:
            _seed_group_from_member(con, now)

        # ── Add single: the case is `now`; cut a single from it ──
        if kind == "add_single":
            single_cost, single_price = cp.price_single(now["cost"], now["selling_price"], units, mode,
                                                        premium, packaging.get("single_price") or 0.0)
            if mode == "manual":
                single_price = float(packaging["single_price"])
            moved = (before["stock"] or 0) * units if before else 0
            single_id = _insert_row(con, {
                "barcode": sbar, "name": sname, "cost": single_cost, "selling_price": single_price,
                "group_id": now["group_id"], "gct_applicable": now["gct_applicable"], "stock": moved,
                "sold_by": now["sold_by"],
            })
            con.execute("UPDATE products SET case_product_id = ?, stock = 0 WHERE id = ?", (single_id, product_id))
            if before and (before["stock"] or 0) != 0:
                out["moved_stock"] = moved
                con.execute("INSERT INTO stock_adjustments (product_id, qty_change, reason) VALUES (?, ?, ?)",
                            (product_id, -(before["stock"]), "Converted to a case"))
                con.execute("INSERT INTO stock_adjustments (product_id, qty_change, reason) VALUES (?, ?, ?)",
                            (single_id, moved, "Cut from the case"))
            out["created_id"] = single_id

        # ── Add case: the single is `now`; create its case ──
        elif kind == "add_case":
            _check_pair(con, None, product_id, "single")
            unit_cost_, unit_price_ = _effective_unit(con, product_id)
            typed = float(packaging.get("case_price") or 0.0)
            cost, price = cp.price_case(0.0, typed, unit_cost_, unit_price_, units, cmode, pdisc, _case_profit_pct())
            if cmode == "manual":
                price = typed
            out["created_id"] = _insert_row(con, {
                "barcode": cbar, "name": cname, "cost": cost, "selling_price": price,
                "group_id": now["group_id"], "gct_applicable": now["gct_applicable"],
                "is_case": 1, "case_qty": units, "case_product_id": product_id,
                "case_price_mode": None if cmode == "markup" else cmode, "pack_discount_pct": pdisc,
            })

        # ── Add group case: a case of a whole variant group ──
        elif kind == "add_group_case":
            typed = float(packaging.get("case_price") or 0.0)
            cost, price = cp.price_case(0.0, typed, grp["cost"], grp["selling_price"], units, cmode, pdisc,
                                        _case_profit_pct())
            if cmode == "manual":
                price = typed
            out["created_id"] = _insert_row(con, {
                "barcode": cbar, "name": cname, "cost": cost, "selling_price": price,
                "group_id": now["group_id"], "gct_applicable": now["gct_applicable"],
                "is_case": 1, "case_qty": units, "case_variant_group_id": gid,
                "case_price_mode": None if cmode == "markup" else cmode, "pack_discount_pct": pdisc,
            })

        # ── Join group: the group takes over as master of a single that followed a case ──
        elif kind == "join_group":
            out["cases"] = _apply_join_group(con, now, join, out)

        # ── keep everything that follows this product in step ──
        elif now["is_case"] and now["case_product_id"] and kind != "unlink":
            _check_pair(con, product_id, now["case_product_id"], "case" if now["case_master"] == "case" else "single")
            if now["case_master"] == "case":
                if kind == "pair_edit" and now["single_price_mode"] == "manual":
                    typed = float(packaging.get("single_price") or 0.0)
                    if typed <= 0:
                        raise ValueError("Enter the single's price.")
                    con.execute("UPDATE products SET selling_price = ?, updated_at = datetime('now', 'localtime') "
                                "WHERE id = ?", (cp.money(typed), now["case_product_id"]))
                s = _cascade_case_to_single(con, product_id)
                out["single"] = s
            else:
                unit_cost_, unit_price_ = _effective_unit(con, now["case_product_id"])
                _reprice_case(con, now, unit_cost_, unit_price_)
        if (not now["is_case"]) and kind != "add_single":
            changed = before is None or round(before["cost"], 4) != round(now["cost"], 4) \
                or round(before["selling_price"], 2) != round(now["selling_price"], 2)
            if before is not None and changed and not now["alias_group_id"] and not now["variant_group_id"]:
                out["cases"] = _cascade_single_in(con, product_id)

        # pieces come in whole cases; only weighed goods can have 18.5 to a case
        for cid in (product_id, out.get("created_id")):
            if cid and con.execute("SELECT 1 FROM products WHERE id = ? AND is_case = 1 AND sold_by IS NULL "
                                  "AND case_qty != CAST(case_qty AS INTEGER)", (cid,)).fetchone():
                raise ValueError("Units per case must be a whole number unless the item is sold by lb or kg.")
        con.commit()
    return out


def generate_barcode() -> str:
    """An in-store barcode no product uses yet: '2' + 11 digits + EAN-13 check digit (the 2xxxxxx
    range is reserved for in-store use, so it can't clash with a manufacturer's code)."""
    import random
    with _conn() as con:
        while True:
            body = "2" + "".join(random.choice("0123456789") for _ in range(11))
            check = (10 - sum(int(d) * (3 if i % 2 else 1) for i, d in enumerate(body)) % 10) % 10
            code = body + str(check)
            if not con.execute("SELECT 1 FROM products WHERE barcode = ?", (code,)).fetchone():
                return code


# ── Cost cascades (single product -> its cases) ─────────────────────────────

def _cascade_single_in(con, single_id: int) -> list[dict]:
    """Reprice the cases of a standalone single, on an open connection (no commit)."""
    single = con.execute("SELECT cost, selling_price FROM products WHERE id = ?", (single_id,)).fetchone()
    if not single:
        return []
    cases = con.execute(
        f"SELECT {_CASE_COLS} FROM products WHERE is_case = 1 AND case_product_id = ?", (single_id,)
    ).fetchall()
    affected = []
    for c in cases:
        if _reprice_case(con, c, single["cost"], single["selling_price"]):
            affected.append({"id": c["id"], "name": c["name"]})
    return affected


def cascade_single_cost_to_cases(single_product_id: int) -> list[dict]:
    """When a standalone single product's cost or price changes, update the case products linked
    to it via case_product_id, each by its own price mode. (Products in an alias/variant group use
    cascade_alias_group_to_cases / cascade_variant_group_to_cases instead — a group member's own
    `cost` column isn't authoritative.)"""
    with _conn() as con:
        affected = _cascade_single_in(con, single_product_id)
        con.commit()
        return affected


def recalculate_all_cases(case_profit_pct: float = None) -> int:
    """Recalculate cost/selling_price for every case product from its linked
    source (single product via case_product_id, or variant group via
    case_variant_group_id), each by its own price mode. Returns count of case
    products updated.

    Skips case products with no link or a zero-cost source — same rule
    the per-link cascade functions use — and cases the shop entered itself
    (case_master = 'case'): those are the master, their single follows them.
    A single in an alias/variant group is read at its group's cost and price.
    """
    with _conn() as con:
        cases = con.execute(
            f"""SELECT {_CASE_COLS}, case_product_id, case_variant_group_id
                FROM products WHERE is_case = 1""").fetchall()
        updated = 0
        for c in cases:
            if c["case_master"] == "case":
                continue
            src = None
            if c["case_product_id"]:
                src = con.execute(
                    """SELECT COALESCE(vg.cost, ag.cost, p.cost) AS cost,
                              COALESCE(vg.selling_price, ag.selling_price, p.selling_price) AS price
                       FROM products p
                       LEFT JOIN alias_groups ag ON ag.id = p.alias_group_id
                       LEFT JOIN variant_groups vg ON vg.id = p.variant_group_id
                       WHERE p.id = ?""", (c["case_product_id"],)).fetchone()
            elif c["case_variant_group_id"]:
                src = con.execute("SELECT cost, selling_price AS price FROM variant_groups WHERE id = ?",
                                  (c["case_variant_group_id"],)).fetchone()
            if not src:
                continue
            from core.case_pricing import price_case, follows_single
            if not follows_single(src["cost"], src["price"], c["case_price_mode"]):
                continue
            cost, price = price_case(c["cost"], c["selling_price"], src["cost"], src["price"],
                                     c["case_qty"] or 1, c["case_price_mode"], c["pack_discount_pct"],
                                     case_profit_pct if case_profit_pct is not None else _case_profit_pct())
            con.execute(
                "UPDATE products SET cost = ?, selling_price = ?, updated_at = datetime('now', 'localtime') WHERE id = ?",
                (cost, price, c["id"]))
            updated += 1
        con.commit()
        return updated


# ── Stock ─────────────────────────────────────────────────────────────────────
#
# Resolution rule for a product row:
#   - variant_group_id set  -> stock lives on variant_groups.stock
#   - alias_group_id set    -> stock lives on products.stock (own)
#   - standalone             -> stock lives on products.stock (own)
#   - is_case, case_product_id set        -> selling decrements the SINGLE's stock
#   - is_case, case_variant_group_id set  -> selling decrements the GROUP's stock

def _move_single_stock(con, single_id: int, delta: int, reason: str):
    """Add `delta` (negative = take off) to the stock of the single a case is made of. If that
    single is a variant-group member its stock is the GROUP's shared stock, so the group moves
    (and is logged against the group); otherwise it is the single's own stock."""
    g = con.execute("SELECT variant_group_id FROM products WHERE id = ?", (single_id,)).fetchone()
    if g and g["variant_group_id"]:
        con.execute("UPDATE variant_groups SET stock = ROUND(stock + ?, 3) WHERE id = ?", (delta, g["variant_group_id"]))
        con.execute("INSERT INTO stock_adjustments (variant_group_id, qty_change, reason) VALUES (?, ?, ?)",
                    (g["variant_group_id"], delta, reason))
    else:
        con.execute("UPDATE products SET stock = ROUND(stock + ?, 3) WHERE id = ?", (delta, single_id))


def _decrement_stock_on(con, product_id: int, qty: int):
    """Apply one sale line's stock change on an open connection. Does NOT
    commit — the caller decides the transaction boundary."""
    qty = clean_qty(qty)               # a quantity may be a whole number or a decimal (0.5, 3.5)
    p = con.execute(
        """SELECT is_case, case_qty, case_product_id, case_variant_group_id,
                  alias_group_id, variant_group_id
           FROM products WHERE id = ?""",
        (product_id,)
    ).fetchone()
    if not p:
        return

    if p["is_case"] and p["case_variant_group_id"]:
        units = clean_qty((p["case_qty"] or 1) * qty)
        con.execute(
            "UPDATE variant_groups SET stock = ROUND(stock - ?, 3) WHERE id = ?",
            (units, p["case_variant_group_id"])
        )
        con.execute(
            """INSERT INTO stock_adjustments (variant_group_id, qty_change, reason)
               VALUES (?, ?, 'Sale')""",
            (p["case_variant_group_id"], -units)
        )
    elif p["is_case"] and p["case_product_id"]:
        units = clean_qty((p["case_qty"] or 1) * qty)
        _move_single_stock(con, p["case_product_id"], -units, "Sale")
    elif p["variant_group_id"]:
        con.execute(
            "UPDATE variant_groups SET stock = ROUND(stock - ?, 3) WHERE id = ?",
            (qty, p["variant_group_id"])
        )
        con.execute(
            """INSERT INTO stock_adjustments (variant_group_id, qty_change, reason)
               VALUES (?, ?, 'Sale')""",
            (p["variant_group_id"], -qty)
        )
    else:
        # Standalone or alias-group member — own stock
        con.execute(
            "UPDATE products SET stock = ROUND(stock - ?, 3) WHERE id = ?",
            (qty, product_id)
        )


def decrement_stock(product_id: int, qty: int):
    """Decrement stock for a sale. May go negative: that records an oversale, and
    keeps a later refund or delivery balanced."""
    with _conn() as con:
        _decrement_stock_on(con, product_id, qty)
        con.commit()


def decrement_stock_batch(items):
    """Decrement stock for a whole sale — `items` is an iterable of
    (product_id, qty), applied in order.

    One transaction, one commit: either every line is applied or (if anything
    fails part-way) none are, so a sale can never leave stock half-updated.
    Also ~N times fewer commits than calling decrement_stock per cart line."""
    items = [(pid, q) for pid, q in items if pid]
    if not items:
        return
    with _conn() as con:                 # rolls back automatically on any exception
        for pid, q in items:
            _decrement_stock_on(con, pid, q)
        con.commit()


def _increment_stock_on(con, product_id: int, qty: int):
    """Apply one void/refund line's stock change on an open connection. Does NOT
    commit — the caller decides the transaction boundary."""
    qty = clean_qty(qty)               # a quantity may be a whole number or a decimal (0.5, 3.5)
    p = con.execute(
        """SELECT is_case, case_qty, case_product_id, case_variant_group_id,
                  alias_group_id, variant_group_id
           FROM products WHERE id = ?""",
        (product_id,)
    ).fetchone()
    if not p:
        return

    if p["is_case"] and p["case_variant_group_id"]:
        units = clean_qty((p["case_qty"] or 1) * qty)
        con.execute(
            "UPDATE variant_groups SET stock = ROUND(stock + ?, 3) WHERE id = ?",
            (units, p["case_variant_group_id"])
        )
        con.execute(
            """INSERT INTO stock_adjustments (variant_group_id, qty_change, reason)
               VALUES (?, ?, 'Void/Refund')""",
            (p["case_variant_group_id"], units)
        )
    elif p["is_case"] and p["case_product_id"]:
        units = clean_qty((p["case_qty"] or 1) * qty)
        _move_single_stock(con, p["case_product_id"], units, "Void/Refund")
    elif p["variant_group_id"]:
        con.execute(
            "UPDATE variant_groups SET stock = ROUND(stock + ?, 3) WHERE id = ?",
            (qty, p["variant_group_id"])
        )
        con.execute(
            """INSERT INTO stock_adjustments (variant_group_id, qty_change, reason)
               VALUES (?, ?, 'Void/Refund')""",
            (p["variant_group_id"], qty)
        )
    else:
        con.execute(
            "UPDATE products SET stock = ROUND(stock + ?, 3) WHERE id = ?",
            (qty, product_id)
        )


def increment_stock(product_id: int, qty: int):
    """Increment stock for a void/refund."""
    with _conn() as con:
        _increment_stock_on(con, product_id, qty)
        con.commit()


def increment_stock_batch(items):
    """Put stock back for a whole void/refund — `items` is an iterable of
    (product_id, qty), applied in order.

    One transaction, one commit: every line is restored or (if anything fails
    part-way) none are, so a void/refund can never leave stock half-restored —
    the mirror of decrement_stock_batch()."""
    items = [(pid, q) for pid, q in items if pid]
    if not items:
        return
    with _conn() as con:                 # rolls back automatically on any exception
        for pid, q in items:
            _increment_stock_on(con, pid, q)
        con.commit()


def adjust_stock(product_id: int, qty_change: int,
                 reason: str = "Restock", adjusted_by: int = None):
    """Manually adjust stock for a product. If the product is a variant-group
    member, this adjusts the GROUP's shared stock instead (and logs against
    variant_group_id) since the member has no independent stock of its own."""
    with _conn() as con:
        p = con.execute(
            "SELECT variant_group_id FROM products WHERE id = ?", (product_id,)
        ).fetchone()
        if not p:
            return

        if p["variant_group_id"]:
            adjust_variant_group_stock(p["variant_group_id"], qty_change, reason, adjusted_by)
            return

        con.execute(
            "UPDATE products SET stock = ROUND(stock + ?, 3) WHERE id = ?",
            (qty_change, product_id)
        )
        con.execute(
            """INSERT INTO stock_adjustments (product_id, qty_change, reason, adjusted_by)
               VALUES (?, ?, ?, ?)""",
            (product_id, qty_change, reason, adjusted_by)
        )
        con.commit()


def get_stock_adjustments(product_id: int = None, variant_group_id: int = None,
                          limit: int = 20) -> list[dict]:
    with _conn() as con:
        if variant_group_id is not None:
            return [dict(r) for r in con.execute(
                """SELECT sa.*, vg.name AS source_name
                   FROM stock_adjustments sa
                   JOIN variant_groups vg ON vg.id = sa.variant_group_id
                   WHERE sa.variant_group_id = ?
                   ORDER BY sa.adjusted_at DESC LIMIT ?""",
                (variant_group_id, limit)
            )]
        return [dict(r) for r in con.execute(
            """SELECT sa.*, p.name AS source_name
               FROM stock_adjustments sa
               JOIN products p ON p.id = sa.product_id
               WHERE sa.product_id = ?
               ORDER BY sa.adjusted_at DESC LIMIT ?""",
            (product_id, limit)
        )]


def get_all_stock_adjustments(search: str = "", limit: int = 100) -> list[dict]:
    """Recent stock adjustments across products AND variant groups, merged."""
    q = """
        SELECT sa.id, sa.qty_change, sa.reason, sa.adjusted_by, sa.adjusted_at,
               COALESCE(p.name, vg.name) AS source_name,
               CASE WHEN sa.variant_group_id IS NOT NULL THEN 'variant_group' ELSE 'product' END AS source_type
        FROM   stock_adjustments sa
        LEFT   JOIN products       p  ON p.id  = sa.product_id
        LEFT   JOIN variant_groups vg ON vg.id = sa.variant_group_id
        WHERE  1=1
    """
    params: list = []
    if search:
        q += " AND LOWER(COALESCE(p.name, vg.name)) LIKE ?"
        params.append(f"%{search.lower()}%")
    q += " ORDER BY sa.adjusted_at DESC LIMIT ?"
    params.append(limit)
    with _conn() as con:
        return [dict(r) for r in con.execute(q, params)]


def _low_stock_where(threshold: int, search: str, out_only: bool) -> tuple[str, list]:
    where  = "p.is_case = 0 AND p.variant_group_id IS NULL AND "
    params: list = []
    if out_only:
        where += "p.stock <= 0"
    else:
        where += "p.stock <= ?"; params.append(threshold)
    if search:
        where += " AND LOWER(p.name) LIKE ? ESCAPE '\\'"
        params.append(_like_literal(search.lower()))
    return where, params


def get_low_stock_products(threshold: int = 5, search: str = "",
                           limit: int | None = None, offset: int = 0,
                           out_only: bool = False) -> list[dict]:
    """Standalone/alias-member products at or below threshold. Excludes case
    products and variant-group members (use get_low_stock_variant_groups for those).

    search     — optional product-name substring (case-insensitive, literal).
    limit/offset — page the result in SQL. Leave limit=None only when you really
                   need every row: a catalog where stock isn't tracked yet has
                   EVERY product at 0, i.e. tens of thousands of rows.
    out_only   — only products at 0 or oversold (threshold is ignored)."""
    where, params = _low_stock_where(threshold, search, out_only)
    q = ("SELECT p.*, g.name AS group_name FROM products p "
         "LEFT JOIN groups g ON g.id = p.group_id "
         f"WHERE {where} ORDER BY p.stock ASC, p.name")
    if limit is not None:
        q += " LIMIT ? OFFSET ?"; params += [limit, offset]
    with _conn() as con:
        return [dict(r) for r in con.execute(q, params)]


def count_low_stock_products(threshold: int = 5, search: str = "",
                             out_only: bool = False) -> int:
    where, params = _low_stock_where(threshold, search, out_only)
    with _conn() as con:
        return con.execute(f"SELECT COUNT(*) FROM products p WHERE {where}", params).fetchone()[0]


def low_stock_summary(threshold: int = 5, name_limit: int = 4) -> dict:
    """What the Stock tab's alert banner needs, without loading every row:
    total low (incl. out), how many are out (stock <= 0), how many are merely
    low (0 < stock <= threshold), and the first few names (lowest stock first)."""
    where, params = _low_stock_where(threshold, "", False)
    with _conn() as con:
        total, out, warn = con.execute(
            f"SELECT COUNT(*), COALESCE(SUM(p.stock <= 0), 0), "
            f"COALESCE(SUM(p.stock > 0), 0) FROM products p WHERE {where}", params
        ).fetchone()
        names = [r[0] for r in con.execute(
            f"SELECT p.name FROM products p WHERE {where} "
            f"ORDER BY p.stock ASC, p.name LIMIT ?", params + [name_limit])]
    return {"total": total, "out": out, "warn": warn, "names": names}
