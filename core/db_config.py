"""
core/db_config.py
Config database — business settings, GCT rate, discount defaults,
quick keys (F1–F8), printer config, and PostgreSQL connection info.

Tables
------
business      — single-row business info
settings      — key/value store for all other config
quick_keys    — F1–F8 -> product_id assignments (soft ref, products.db).
                Stores ONLY the product_id — name/price are resolved live
                from products.db at read time via get_quick_keys(), so a
                quick key always reflects the product's current price
                instead of a stale snapshot from when it was assigned.
"""

import sqlite3
import threading
from contextlib import contextmanager
from config import DB_CONFIG, DB_PRODUCTS

_local = threading.local()


@contextmanager
def _conn():
    if not hasattr(_local, "conn") or _local.conn is None:
        _local.conn = sqlite3.connect(DB_CONFIG, check_same_thread=False)
        _local.conn.row_factory = sqlite3.Row
        _local.conn.execute("PRAGMA journal_mode=WAL")
        # NORMAL is safe in WAL mode (no corruption; at worst the last commit is lost on
        # power cut) and avoids a forced disk sync on every commit — a big win on HDDs.
        _local.conn.execute("PRAGMA synchronous=NORMAL")
    try:
        yield _local.conn
    except Exception:
        _local.conn.rollback()
        raise


# ── Schema ────────────────────────────────────────────────────────────────────

SCHEMA = """
CREATE TABLE IF NOT EXISTS business (
    id              INTEGER PRIMARY KEY CHECK(id = 1),  -- singleton
    name            TEXT    NOT NULL DEFAULT 'My Business',
    address         TEXT    NOT NULL DEFAULT '',
    phone           TEXT    NOT NULL DEFAULT '',
    email           TEXT    NOT NULL DEFAULT '',
    tax_id          TEXT    NOT NULL DEFAULT '',
    receipt_footer  TEXT    NOT NULL DEFAULT 'Thank you for your business!',
    logo_path       TEXT    DEFAULT NULL
);

CREATE TABLE IF NOT EXISTS settings (
    key     TEXT PRIMARY KEY,
    value   TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS quick_keys (
    slot        INTEGER PRIMARY KEY,   -- 1–8  (F1=1 … F8=8)
    product_id  INTEGER DEFAULT NULL   -- soft ref, products.db — resolved live, not snapshotted
);
"""

# ── Default settings seeded on first run ──────────────────────────────────────
_DEFAULTS = {
    # Tax
    "gct_rate":              "0.165",      # 16.5 %
    "gct_enabled":           "1",

    # Discount level thresholds (qty) and prices — set per product, but
    # the *percentage* fallback lives here for global discount config.
    "discount_level1_pct":   "0.05",       # 5 % off at level-1 qty
    "discount_level2_pct":   "0.10",       # 10 % off at level-2 qty

    # Quick-amount buttons in checkout dialog (comma-separated)
    "checkout_quick_amounts": "2,5,10,20,50,100",

    # Printer — single receipt printer, used for all receipt/void/refund/
    # session printing. See utils/printer_capabilities.py for the paper
    # width → column table and utils/thermal_printer.py for print modes.
    "receipt_printer_name":   "",          # blank = OS default printer
    "receipt_printer_mode":   "raw",       # "raw" (dot matrix / thermal passthrough) or "raster" (QPrinter graphics)
    "receipt_paper_width_mm": "76",        # physical paper width in mm — drives column count
    "receipt_copies":         "1",
    "receipt_printer_escpos": "1",         # "1" = send real ESC/POS commands (bold headers/totals, paper cut) instead of plain ASCII — raw mode only, needs an ESC/POS-capable printer
    "receipt_printer_has_cutter": "0",     # "1" = printer has an automatic cutter, safe to send the cut command in ESC/POS mode. "0" for cutter-less printers (e.g. dot matrix TM-U220) — sending cut to a printer that can't cut risks garbled trailing output
    # Receipt layout (see utils/receipt_layout.py). HARDWARE settings are per printer/PC;
    # SHARED settings are the receipt's look and are the same on every terminal.
    # Out-of-box values below are from the shipped receipt-setup export (setup code 185F-E11E).
    "receipt_columns":        "38",         # "" = from paper width; otherwise measured by the calibration wizard
    "receipt_left_margin":    "0",          # blank columns on the left
    "receipt_feed_lines":     "7",          # "" = legacy 2 blank lines; otherwise blank lines fed after each receipt
    "receipt_form_feed":      "0",          # "1" = plain-text raw jobs end with a form feed
    "receipt_font":           "b",          # ESC/POS font: "a" standard, "b" compact (HARDWARE)
    "receipt_raster_font_pt":  "",          # raster mode point size; "" = fit the columns (HARDWARE)
    "receipt_heading_size":   "normal",     # SHARED: business name size — normal | tall | double (ESC/POS only)
    "receipt_total_size":     "normal",     # SHARED: TOTAL line size — normal | tall (ESC/POS only)
    "receipt_show_address":   "1",          # SHARED: header lines shown on the receipt
    "receipt_show_phone":     "1",
    "receipt_show_trn":       "1",
    "receipt_show_cashier":   "1",
    "receipt_header_extra":   "",           # SHARED: extra centred lines under the business details
    "receipt_footer_extra":   "",           # SHARED: extra centred lines under the footer message
    "receipt_divider":        "-",          # SHARED: divider character
    "checkout_print_receipt_default": "1",  # "1" = the Print receipt box at checkout starts ticked; "0" = starts unticked
    "cashier_can_skip_receipt": "1",        # "1" = a cashier may tick/untick it for a sale; "0" = it stays at the shop default for cashiers (supervisors and managers can always change it)
    "cash_drawer_kick_when": "before",     # "before" = open the drawer first, then print the receipt; "after" = open it once the receipt has printed
    "cash_drawer_kick_on_cash_sale": "0",  # "1" = send the cash-drawer-open pulse after a cash/split-tender sale. Sent as its own short raw job regardless of print mode — works with raw or raster receipts, as long as the drawer is wired through the receipt printer

    # PostgreSQL external DB (mirrors config.py but persisted here)
    "pg_enabled":            "0",
    "pg_host":               "",
    "pg_port":               "5432",
    "pg_database":           "",
    "pg_user":               "",
    "pg_password":           "",

    # Case pricing
    "case_profit_pct":       "0.10",       # 10 % markup over cost for case products

    # Business name: optional second line printed under it (a branch or tagline). Kept as a
    # setting rather than a business column so no schema change/migration is needed.
    "business_subtitle":     "",

    # UI
    "currency_symbol":       "$",
    "terminal_id":           "01",

    # Cashier behaviour
    "allow_cart_qty_edit":   "0",          # allow double-click qty edit in cart
    "low_stock_warning":     "0",          # warn cashier when stock is low
    "low_stock_threshold":   "5",          # qty at or below which warning shows
    "session_gate":          "0",          # require supervisor to open session manually
    "stock_tracking":        "0",          # track and decrement stock on sales

    # Cash drawer (Setup -> Cash Drawer). Off = nothing cash-related is recorded or shown.
    # "cash_drawer_count_by" (nobody / cashier / supervisor) is added by _upgrade_cash_drawer()
    "cash_drawer_enabled":   "0",          # old switch, only read once by the upgrade
    "supervisor_office_refunds": "0",      # "1" = supervisors may refund from the office / safe (managers always may)
    "cash_drawer_float":     "0",          # standard float every new session starts with; 0 = no float
    "cash_drawer_count_enabled": "1",      # old switch, only read once by the upgrade
}


def _upgrade_cash_drawer(con):
    """Turn the old on/off switches into "who counts", once. A shop that had tracking off
    starts with no float and nobody counting."""
    if con.execute("SELECT 1 FROM settings WHERE key = 'cash_drawer_count_by'").fetchone():
        return
    old = dict(con.execute("SELECT key, value FROM settings WHERE key IN "
                           "('cash_drawer_enabled', 'cash_drawer_count_enabled')").fetchall())
    tracking = old.get("cash_drawer_enabled") == "1"
    by = "supervisor" if tracking and old.get("cash_drawer_count_enabled", "1") == "1" else "nobody"
    con.execute("INSERT INTO settings (key, value) VALUES ('cash_drawer_count_by', ?)", (by,))
    if not tracking:
        con.execute("UPDATE settings SET value = '0' WHERE key = 'cash_drawer_float'")


def init_db():
    """Create tables, seed defaults, ensure quick_key slots exist."""
    with _conn() as con:
        con.executescript(SCHEMA)

        # Seed business row
        con.execute(
            "INSERT OR IGNORE INTO business (id) VALUES (1)"
        )

        # Seed settings defaults
        con.executemany(
            "INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)",
            list(_DEFAULTS.items())
        )

        _upgrade_cash_drawer(con)

        # Seed 8 empty quick-key slots
        con.executemany(
            "INSERT OR IGNORE INTO quick_keys (slot) VALUES (?)",
            [(i,) for i in range(1, 9)]
        )

        con.commit()


# ── Business info ─────────────────────────────────────────────────────────────

BUSINESS_TEXT_MAX = 300      # longest name / address / second line (characters)


def clean_lines(text) -> str:
    """Multi-line text as one value: each line trimmed, blank lines dropped, joined with
    newlines. How the business name and address are stored - one typed line = one printed
    line. Single-line text comes back unchanged (apart from trimming)."""
    return "\n".join(l.strip() for l in str(text or "").replace("\r", "\n").split("\n") if l.strip())


def one_line(text) -> str:
    """Multi-line text on one line (for window titles and labels)."""
    return " ".join(str(text or "").split())


def get_business() -> dict:
    with _conn() as con:
        row = con.execute("SELECT * FROM business WHERE id = 1").fetchone()
        biz = dict(row) if row else {}
    biz["subtitle"] = get("business_subtitle", "")      # second line under the name
    return biz


def update_business(**fields) -> bool:
    if not fields:
        return False
    fields = dict(fields)
    # The second line lives in settings (see _DEFAULTS), not in the business table.
    subtitle = fields.pop("subtitle", None)
    if subtitle is not None:
        set("business_subtitle", one_line(subtitle).upper())
    if not fields:
        return True
    # Uppercase all text fields except email, website, and numeric fields. Name and
    # address may span several lines (one typed line = one printed line).
    _skip_upper = {"email", "website", "gct_rate"}
    _multiline  = {"name", "address"}
    fields = {
        k: (clean_lines(v).upper() if k in _multiline else v.strip().upper())
        if isinstance(v, str) and k not in _skip_upper else v
        for k, v in fields.items()
    }
    parts = [f"{k} = ?" for k in fields]
    params = list(fields.values())
    with _conn() as con:
        cur = con.execute(
            f"UPDATE business SET {', '.join(parts)} WHERE id = 1", params
        )
        con.commit()
        return cur.rowcount > 0


# ── Generic settings ──────────────────────────────────────────────────────────

def get(key: str, default: str = "") -> str:
    with _conn() as con:
        row = con.execute(
            "SELECT value FROM settings WHERE key = ?", (key,)
        ).fetchone()
        return row["value"] if row else default


def get_float(key: str, default: float = 0.0) -> float:
    try:
        return float(get(key, str(default)))
    except ValueError:
        return default


def get_int(key: str, default: int = 0) -> int:
    try:
        return int(get(key, str(default)))
    except ValueError:
        return default


def get_bool(key: str, default: bool = False) -> bool:
    return get(key, "1" if default else "0") == "1"


def set(key: str, value: str):
    with _conn() as con:
        con.execute(
            "INSERT INTO settings (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, str(value))
        )
        con.commit()


def set_many(pairs: dict):
    with _conn() as con:
        con.executemany(
            "INSERT INTO settings (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            [(k, str(v)) for k, v in pairs.items()]
        )
        con.commit()


def apply_setup(settings: dict, business: dict | None = None):
    """Write settings (and optionally business details) in ONE transaction —
    either everything is applied or, on any error, nothing is. Used by the
    receipt-setup import."""
    with _conn() as con:
        con.executemany(
            "INSERT INTO settings (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            [(k, str(v)) for k, v in settings.items()]
        )
        if business:
            allowed = {"name", "address", "phone", "tax_id", "receipt_footer", "subtitle"}
            fields = {k: (clean_lines(v) if k in ("name", "address") else v.strip()).upper()
                      for k, v in business.items() if k in allowed and isinstance(v, str)}
            if "subtitle" in fields:
                con.execute(
                    "INSERT INTO settings (key, value) VALUES ('business_subtitle', ?) "
                    "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (one_line(fields.pop("subtitle")),))
            if fields:
                parts = ", ".join(f"{k} = ?" for k in fields)
                con.execute(f"UPDATE business SET {parts} WHERE id = 1", list(fields.values()))
        con.commit()


def get_all() -> dict:
    with _conn() as con:
        return {r["key"]: r["value"]
                for r in con.execute("SELECT key, value FROM settings")}


# ── GCT / Discount helpers ────────────────────────────────────────────────────

def gct_rate() -> float:
    return get_float("gct_rate", 0.165)


def discount_pct(level: int) -> float:
    """Return discount percentage for level 1 or 2."""
    key = f"discount_level{level}_pct"
    return get_float(key, 0.0)


def checkout_quick_amounts() -> list[float]:
    raw = get("checkout_quick_amounts", "2,5,10,20,50,100")
    try:
        return [float(x.strip()) for x in raw.split(",") if x.strip()]
    except ValueError:
        return [2, 5, 10, 20, 50, 100]


# ── Quick Keys (F1–F8) ────────────────────────────────────────────────────────
#
# Only product_id is stored here. Name/barcode/price are resolved live from
# products.db on every read via ATTACH DATABASE (read-only cross-file join,
# same pattern as db_checkout.session_group_totals — not FK-enforced, just
# a query-time join). This means editing a product's price is immediately
# reflected on its quick key without needing to re-save the key assignment.
#
# Effective price follows the same precedence as everywhere else a product's
# price is resolved: variant-group price > alias-group price > own price,
# since a variant/alias member's own `selling_price` column isn't authoritative.

def get_quick_keys() -> list[dict]:
    """Return all 8 slots ordered by slot number, with live product data.
    A slot with no product assigned, or whose product_id no longer exists
    in products.db, comes back with product fields as None (empty key)."""
    with _conn() as con:
        con.execute("ATTACH DATABASE ? AS pdb", (DB_PRODUCTS,))
        try:
            rows = con.execute(
                """
                SELECT qk.slot, qk.product_id,
                       p.name    AS product_name,
                       p.barcode AS product_barcode,
                       COALESCE(vg.selling_price, ag.selling_price, p.selling_price) AS product_price
                FROM   quick_keys qk
                LEFT JOIN pdb.products       p  ON p.id  = qk.product_id
                LEFT JOIN pdb.variant_groups vg ON vg.id = p.variant_group_id
                LEFT JOIN pdb.alias_groups   ag ON ag.id = p.alias_group_id
                ORDER BY qk.slot
                """
            ).fetchall()
            return [dict(r) for r in rows]
        finally:
            con.execute("DETACH DATABASE pdb")


def set_quick_key(slot: int, product_id: int = None):
    """Assign (or clear, with product_id=None) a quick-key slot."""
    with _conn() as con:
        con.execute(
            "UPDATE quick_keys SET product_id = ? WHERE slot = ?",
            (product_id, slot)
        )
        con.commit()


def save_quick_keys(assignments: list[dict]):
    """Bulk-save all 8 slots.
    assignments: list of dicts with keys slot, product_id"""
    with _conn() as con:
        for a in assignments:
            con.execute(
                "UPDATE quick_keys SET product_id = ? WHERE slot = ?",
                (a.get("product_id"), a["slot"])
            )
        con.commit()


# ── PostgreSQL settings ───────────────────────────────────────────────────────

def get_pg_config() -> dict:
    keys = ["pg_enabled", "pg_host", "pg_port", "pg_database", "pg_user", "pg_password"]
    with _conn() as con:
        rows = con.execute(
            f"SELECT key, value FROM settings WHERE key IN ({','.join('?'*len(keys))})",
            keys
        ).fetchall()
    cfg = {r["key"]: r["value"] for r in rows}
    return {
        "enabled":  cfg.get("pg_enabled", "0") == "1",
        "host":     cfg.get("pg_host", ""),
        "port":     int(cfg.get("pg_port", "5432")),
        "database": cfg.get("pg_database", ""),
        "user":     cfg.get("pg_user", ""),
        "password": cfg.get("pg_password", ""),
    }


def save_pg_config(enabled: bool, host: str, port: int,
                   database: str, user: str, password: str):
    set_many({
        "pg_enabled":  "1" if enabled else "0",
        "pg_host":     host,
        "pg_port":     str(port),
        "pg_database": database,
        "pg_user":     user,
        "pg_password": password,
    })
