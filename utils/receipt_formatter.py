"""
utils/receipt_formatter.py
Pure text formatting for all receipt types — no printing, no DB access.

All functions take plain dicts (already fetched from the DB) and return
a single formatted string ready to send to the printer or save to disk.

Column width is derived from the configured paper width
(core.db_config "receipt_paper_width_mm") via
utils.printer_capabilities.columns_for_width_mm() — 12 CPI, with a
40-column (76mm) fallback if nothing is configured. Every function
below accepts an optional `width` override; when omitted it reads the
current setting, so a manager changing paper size in Settings is
reflected on the next print without any code change.

Each format_* function (format_sale, format_void, format_refund,
format_session) has a *_lines() counterpart returning the same content
as a list of (text, kind) tuples instead of a joined string. kind is
one of "biz_name", "title", "total", "div", "normal" — used by
utils.escpos_builder to decide what to bold/enlarge when printing with
real ESC/POS commands. format_*() itself is just "\n".join(text for
text, kind in format_*_lines()); the plain-text behaviour is unchanged.
"""

from __future__ import annotations
import re
from utils.quantity import clean_qty, fmt_qty, qty_unit
from datetime import datetime

Line = tuple[str, str]   # (text, kind)


def get_width() -> int:
    """Columns available to the receipt text: the paper's columns (measured by
    the calibration wizard, or worked out from the paper width) minus the left
    margin. See utils/receipt_layout.py."""
    from utils.printer_capabilities import FALLBACK_COLUMNS
    try:
        from utils.receipt_layout import load_layout
        return load_layout().width
    except Exception:
        return FALLBACK_COLUMNS


def _layout():
    """The saved layout (header toggles, extra lines). Defaults reproduce the
    receipts exactly as they were before layout settings existed."""
    from utils.receipt_layout import load_layout
    try:
        return load_layout()
    except Exception:
        from utils.receipt_layout import Layout
        return Layout()


def _lines_to_text(lines: list[Line]) -> str:
    return "\n".join(text for text, _kind in lines)


# ── Layout helpers ────────────────────────────────────────────────────────────

def _div(width: int, char: str = "-") -> str:
    return char * width

def _center(text: str, width: int) -> str:
    return text.center(width)

def _right(label: str, value: str, width: int) -> str:
    """Left-aligned label, right-aligned value on one line."""
    space = width - len(label) - len(value)
    return f"{label}{' ' * max(1, space)}{value}"

def _wrap(text: str, width: int, indent: int = 0) -> list[str]:
    """Word-wrap text to width, with optional indent on continuation lines."""
    words  = text.split()
    lines  = []
    line   = ""
    prefix = " " * indent
    for word in words:
        if len(line) + len(word) + (1 if line else 0) <= width:
            line = f"{line} {word}".lstrip()
        else:
            if line:
                lines.append(line)
            line = prefix + word
    if line:
        lines.append(line)
    return lines or [""]


def _wrap_hard(text: str, width: int) -> list[str]:
    """Word-wrap `text` to `width`, and split any single word that is still too long (so
    nothing can run past the paper)."""
    out: list[str] = []
    for part in _wrap(" ".join(text.split()), width):
        while len(part) > width:
            out.append(part[:width])
            part = part[width:]
        out.append(part)
    return out

def _right_rows(label: str, value: str, width: int, kind: str = "normal") -> list[Line]:
    """A label on the left and a value on the right - for rows where either can be long
    (a person's name, a group name with its item count).

    If both fit on one line the result is exactly _right(). If not, nothing is cut: the label
    goes on its own line(s), and the value goes right-aligned on the line below:

        FROZEN FOODS & MEATS DEPT (80 items)
                                J$3,940,000.00

    A "(...)" part of the label such as "(80 items)" is kept together when wrapping."""
    if len(label) + 1 + len(value) <= width:
        return [(_right(label, value, width), kind)]
    indent = " " * (len(label) - len(label.lstrip()))
    kept   = re.sub(r"\(([^)]*)\)", lambda m: "(" + m.group(1).replace(" ", "\x00") + ")", label.strip())
    rows: list[Line] = [(indent + part.replace("\x00", " "), kind)
                        for part in _wrap_hard(kept, max(8, width - len(indent)))]
    rows += [(part.rjust(width), kind) for part in _wrap_hard(value, width)]
    return rows

def _item_value_cols(width: int) -> tuple[int, int, int, int]:
    """
    Column widths for the qty/price/gct/total row under each item's
    name. Qty gets a fixed narrow column; the rest splits the remaining
    width three ways (any remainder goes to Total).
    """
    qty_w = 4
    remaining = max(3, width - qty_w)    # 1-char-per-column floor for absurdly narrow widths
    price_w = remaining // 3
    gct_w   = remaining // 3
    total_w = remaining - price_w - gct_w
    return qty_w, price_w, gct_w, total_w

def _cur(amount: float, symbol: str = "$") -> str:
    # Thousands separator matters here — JMD prices routinely run into the
    # thousands (e.g. $1,258.00), and a printed receipt with no comma is
    # easy for a customer to misread.
    if amount < 0:
        return f"-{symbol}{-amount:,.2f}"
    return f"{symbol}{amount:,.2f}"

# Product rows in the Z-report (the LINE ITEMS and PRODUCT SUMMARY sections) use the same
# two-line layout as an item on a sale receipt: the full name on its own line(s), then the
# quantity and total on the line below. Names are indented _ROW_INDENT so that, in the nested
# LINE ITEMS section, a product still sits under its receipt heading.
_ROW_INDENT = 4

def _item_rows(name: str, qty, total_str: str, width: int, unit: str | None = None) -> list[str]:
    """The lines for one product: its full name (wrapped, never cut), then a line with the
    quantity on the left and the total on the right.

        POST HONEY BUNCHES OF OATS
        W/CINNAMON 14.5 OZ
            38x            J$76,000.00

    Squeezing the name onto the same line as the numbers is what cut names short on narrow
    paper ("JUICE BOX" for "JUICE BOX 200ML"), so the name always gets the full width."""
    qty_str = f"{fmt_qty(qty)} {unit}" if unit else f"{fmt_qty(qty)}x"
    indent  = " " * _ROW_INDENT
    avail   = max(8, width - _ROW_INDENT)
    out: list[str] = [indent + part for part in _wrap_hard(name, avail)]
    # qty + total line: indented under the name, but never so far that it overflows
    pad = max(0, min(2 * _ROW_INDENT, width - len(qty_str) - 1 - len(total_str) - 1))
    out.append(_right(f"{' ' * pad}{qty_str}", total_str, width))
    return out


def _item_cells(item: dict, currency: str) -> tuple[str, str, str, str]:
    """The four printed values of a sale item: qty, unit price, GCT, line total."""
    return (fmt_qty(item["quantity"]) + (item.get("unit") or ""), _cur(item["unit_price"], currency),
            _cur(item.get("gct_amount", 0), currency), _cur(item["line_total"], currency))


def _table_widths(cells: list, width: int) -> tuple | None:
    """Column widths for the Qty / Price / GCT / Total table, or None if it can't fit the paper.

    The usual fixed columns are kept when every value fits them with a space in front. A longer
    value (a weight such as 4.765lb, a large amount) widens its own column, taking the room
    from the others. Python's width formatting never truncates, so a value without enough
    room would push the row past the paper and glue the columns together."""
    usual = _item_value_cols(width)
    need  = [max([len(head)] + [len(c[col]) for c in cells]) + 1
             for col, head in enumerate(("Qty", "Price", "GCT", "Total"))]
    if all(n <= u for n, u in zip(need, usual)):
        return usual
    spare = width - sum(need)
    if spare < 0:
        return None
    qty_w = max(need[0], min(usual[0], need[0] + spare))
    spare = width - sum(need) - (qty_w - need[0])
    share = spare // 3
    return qty_w, need[1] + share, need[2] + share, need[3] + spare - 2 * share


def _items_section(items: list, currency: str, w: int) -> list[Line]:
    """The item block of a sale receipt: a column header, then each item's name and values.

    Normally a table (Qty / Price / GCT / Total), its columns sized to the values. Only if
    the paper is too narrow for that does THIS receipt use a stacked layout instead -
    '<qty> x <price>' with the total on the same line (GCT on its own line when there is any)."""
    cells = [_item_cells(i, currency) for i in items]
    widths = _table_widths(cells, w)
    table = widths is not None
    qty_w, price_w, gct_w, total_w = widths or _item_value_cols(w)

    lines: list[Line] = []
    # a widened Qty column grows to the right, so "Qty" and short quantities stay where they were
    usual_qty_w = _item_value_cols(w)[0]
    def qty_cell(text: str) -> str:
        return text.rjust(usual_qty_w).ljust(qty_w)

    if table:
        lines.append((f"{qty_cell('Qty')}{'Price':>{price_w}}{'GCT':>{gct_w}}{'Total':>{total_w}}", "normal"))
    else:
        lines.append((_right("  Qty x Price", "Total", w), "normal"))
    lines.append((_div(w), "div"))

    for item, (qty, price, gct, total) in zip(items, cells):
        for l in _wrap(item["product_name"], w, indent=2):
            lines.append((l, "normal"))
        if table:
            lines.append((f"{qty_cell(qty)}{price:>{price_w}}{gct:>{gct_w}}{total:>{total_w}}", "normal"))
        else:
            left = f"  {qty} x {price}"
            if len(left) + 1 + len(total) <= w:
                lines.append((_right(left, total, w), "normal"))
            else:                                   # absurdly large amounts: total on its own line
                lines.append((left, "normal"))
                lines.append((_right("  Total:", total, w), "normal"))
            if (item.get("gct_amount") or 0) > 0:
                lines.append((_right("  GCT:", gct, w), "normal"))
        if item.get("discount_amount", 0) > 0:
            lines.append((_right("  Discount:", f"-{_cur(item['discount_amount'], currency)}", w), "normal"))
    return lines


def _ts(dt_str: str) -> str:
    """Format a datetime string to 'DD/MM/YYYY HH:MM'."""
    try:
        dt = datetime.fromisoformat(str(dt_str))
        return dt.strftime("%d/%m/%Y %H:%M")
    except Exception:
        return str(dt_str)[:16]

def _name_lines(name, width: int, double: bool) -> list[str]:
    """The business name as centred lines. Each line the user typed is its own printed line,
    and a line that is too long wraps instead of running past the paper. In double-width
    size every character takes two columns, so a line only has HALF the width."""
    avail = max(8, width // 2) if double else width
    out: list[str] = []
    for raw in str(name if name is not None else "").splitlines():
        raw = raw.strip()
        if not raw:
            continue
        # a name that fits is centred exactly as typed; only a long one is re-flowed
        parts = _wrap_hard(raw, avail) if (double or len(raw) > avail) else [raw]
        out += [_center(l, avail) for l in parts]
    return out or [_center("", avail)]

def _header(biz: dict, width: int) -> list[Line]:
    lay = _layout()
    lines: list[Line] = []
    double = bool(lay.escpos and lay.heading_size == "double")
    # (double-WIDTH names only have half the line: centring one across the full width made
    # anything longer than ~20 characters wrap mid-word into huge, broken lines.)
    for l in _name_lines(biz.get("name", "POS System"), width, double):
        lines.append((l, "biz_name"))
    # optional second line under the name (a branch or tagline): regular type, so it reads
    # as smaller than the bold / larger name above it
    subtitle = " ".join(str(biz.get("subtitle") or "").split())
    if subtitle:
        for l in _wrap_hard(subtitle, width):
            lines.append((_center(l, width), "normal"))
    if lay.show_address and biz.get("address"):
        # one typed line = one printed line (a long one wraps); blank lines are ignored
        for raw in str(biz["address"]).splitlines():
            if raw.strip():
                for l in _wrap_hard(raw, width):
                    lines.append((_center(l, width), "normal"))
    if lay.show_phone and biz.get("phone"):
        lines.append((_center(f"Tel: {biz['phone']}", width), "normal"))
    if lay.show_trn and biz.get("tax_id"):
        lines.append((_center(f"TRN: {biz['tax_id']}", width), "normal"))
    for extra in lay.header_extra:                       # layout: extra header lines
        for l in _wrap(extra, width):
            lines.append((_center(l, width), "normal"))
    lines.append((_div(width), "div"))
    return lines

def _footer(biz: dict, width: int) -> list[Line]:
    lay = _layout()
    lines: list[Line] = [(_div(width), "div")]
    msg = biz.get("receipt_footer", "Thank you for your business!")
    for chunk in str(msg).split("\n"):                    # a footer may span several lines
        for l in _wrap(chunk, width):
            lines.append((_center(l, width), "normal"))
    for extra in lay.footer_extra:                       # layout: extra footer lines
        for l in _wrap(extra, width):
            lines.append((_center(l, width), "normal"))
    # Two blank lines of paper feed. Replaced by the "feed lines" setting when
    # one has been saved (utils.receipt_layout.finalize_lines).
    lines.append(("", "normal"))
    lines.append(("", "normal"))
    return lines


# ── Sale receipt ──────────────────────────────────────────────────────────────

def format_sale_lines(receipt: dict, biz: dict, currency: str = "$",
                      width: int | None = None) -> list[Line]:
    w = width if width is not None else get_width()
    lines = _header(biz, w)

    lines.append((_right("Receipt:", receipt["receipt_number"], w), "normal"))
    lines.append((_right("Date:",    _ts(receipt["created_at"]), w), "normal"))
    lines.append((_right("Method:",  receipt["payment_method"].capitalize(), w), "normal"))
    if receipt.get("cashier_name") and _layout().show_cashier:
        lines += _right_rows("Cashier:", receipt["cashier_name"], w)
    lines.append((_div(w), "div"))

    # Items — product name on its own line, values (qty/price/GCT/total)
    # on the line below. Squeezing the name onto the same line as the
    # numeric columns is what made the old layout illegible — long names
    # got truncated and the numbers ran together. This gives the name the
    # full paper width and wraps rather than truncates.
    lines += _items_section(receipt.get("items", []), currency, w)

    lines.append((_div(w), "div"))
    lines.append((_right("Subtotal:", _cur(receipt["subtotal"], currency), w), "normal"))
    rate = receipt.get("gct_rate")           # not recorded on older sales: print no percentage
    label = "GCT:" if rate is None else f"GCT ({round(rate * 100, 2):g}%):"
    lines.append((_right(label, _cur(receipt["gct_amount"], currency), w), "normal"))
    if receipt.get("discount_amount", 0) > 0:
        lines.append((_right("Discount:", f"-{_cur(receipt['discount_amount'], currency)}", w), "normal"))
    lines.append((_right("TOTAL:", _cur(receipt["total"], currency), w), "total"))
    lines.append((_div(w, "-"), "div"))

    # Payment breakdown
    method = receipt["payment_method"]
    if method == "cash":
        lines.append((_right("Cash Tendered:", _cur(receipt.get("cash_tendered", 0), currency), w), "normal"))
        if receipt.get("change_given", 0) > 0:
            lines.append((_right("Change:", _cur(receipt["change_given"], currency), w), "normal"))
    elif method == "card":
        lines.append((_right("Card:", _cur(receipt["total"], currency), w), "normal"))
    elif method == "split":
        if receipt.get("cash_tendered"):
            lines.append((_right("Cash:", _cur(receipt["cash_tendered"], currency), w), "normal"))
        if receipt.get("card_amount"):
            lines.append((_right("Card:", _cur(receipt["card_amount"], currency), w), "normal"))
        if receipt.get("change_given", 0) > 0:
            lines.append((_right("Change:", _cur(receipt["change_given"], currency), w), "normal"))

    lines += _footer(biz, w)
    return lines


def format_sale(receipt: dict, biz: dict, currency: str = "$",
                width: int | None = None) -> str:
    """
    Format a completed sale receipt.

    receipt — dict from get_receipt_by_id() including 'items' list.
    biz     — dict from get_business().
    """
    return _lines_to_text(format_sale_lines(receipt, biz, currency, width))


# ── Void receipt ──────────────────────────────────────────────────────────────

def format_void_lines(receipt: dict, biz: dict,
                      voided_by: str = "", reason: str = "",
                      currency: str = "$", width: int | None = None) -> list[Line]:
    w = width if width is not None else get_width()
    lines = _header(biz, w)

    lines.append((_center("*** VOID ***", w), "title"))
    lines.append((_div(w), "div"))
    lines.append((_right("Original Receipt:", receipt["receipt_number"], w), "normal"))
    lines.append((_right("Sale Date:",        _ts(receipt["created_at"]), w), "normal"))
    lines.append((_right("Voided:",           _ts(datetime.now().isoformat()), w), "normal"))
    if voided_by:
        lines += _right_rows("Voided By:", voided_by, w)
    lines.append((_div(w), "div"))

    if reason:
        lines.append(("Reason:", "normal"))
        for l in _wrap(reason, w, indent=2):
            lines.append((l, "normal"))
        lines.append(("", "normal"))

    # Original items — name on its own line, wrapped rather than
    # truncated, same as the sale receipt.
    lines.append((_right("Item", "Total", w), "normal"))
    lines.append((_div(w), "div"))
    for item in receipt.get("items", []):
        for l in _wrap(item["product_name"], w):
            lines.append((l, "normal"))
        total = _cur(item["line_total"], currency)
        sold = qty_unit(item["quantity"], item.get("unit"))
        lines.append((_right(f"  {sold}" if item.get("unit") else f"  x{sold}", total, w), "normal"))

    lines.append((_div(w), "div"))
    lines.append((_right("Original Total:", _cur(receipt["total"], currency), w), "normal"))
    lines.append((_right("Amount Voided:", _cur(receipt["total"], currency), w), "total"))
    lines.append((_div(w), "div"))
    lines.append((_center("THIS SALE HAS BEEN VOIDED", w), "title"))

    lines += _footer(biz, w)
    return lines


def format_void(receipt: dict, biz: dict,
                voided_by: str = "", reason: str = "",
                currency: str = "$", width: int | None = None) -> str:
    """
    Format a void notice to print alongside or instead of the original.

    receipt   — the original receipt dict (with items).
    voided_by — name of the supervisor/manager who voided.
    reason    — void reason string.
    """
    return _lines_to_text(format_void_lines(receipt, biz, voided_by, reason, currency, width))


# ── Refund receipt ────────────────────────────────────────────────────────────

def format_refund_lines(receipt: dict, biz: dict,
                        refund_amount: float,
                        refund_type: str = "full",
                        refunded_by: str = "",
                        reason: str = "",
                        currency: str = "$",
                        width: int | None = None,
                        items: list[dict] | None = None) -> list[Line]:
    w = width if width is not None else get_width()
    lines = _header(biz, w)

    label = "*** FULL REFUND ***" if refund_type == "full" else "*** PARTIAL REFUND ***"
    lines.append((_center(label, w), "title"))
    lines.append((_div(w), "div"))
    lines.append((_right("Original Receipt:", receipt["receipt_number"], w), "normal"))
    lines.append((_right("Sale Date:",        _ts(receipt["created_at"]), w), "normal"))
    lines.append((_right("Refunded:",         _ts(datetime.now().isoformat()), w), "normal"))
    if refunded_by:
        lines += _right_rows("Refunded By:", refunded_by, w)
    lines.append((_div(w), "div"))

    if reason:
        lines.append(("Reason:", "normal"))
        for l in _wrap(reason, w, indent=2):
            lines.append((l, "normal"))
        lines.append(("", "normal"))

    # what came back: the amounts add up to the refund amount below
    if items:
        lines.append(("Refunded Items:", "normal"))
        for it in items:
            for l in _wrap(it["product_name"], w):
                lines.append((l, "normal"))
            qty = f"  Qty {fmt_qty(it['quantity'])}{' ' + it['unit'] if it.get('unit') else ''}"
            amount = _cur(it["line_amount"], currency)
            lines.append((qty + " " * max(1, w - len(qty) - len(amount)) + amount, "normal"))
        lines.append((_div(w, "-"), "div"))

    lines.append((_right("Original Total:", _cur(receipt["total"], currency), w), "normal"))
    lines.append((_div(w, "-"), "div"))
    lines.append((_right("REFUND AMOUNT:", _cur(refund_amount, currency), w), "total"))
    lines.append((_div(w), "div"))
    lines.append((_center("Please retain this receipt", w), "normal"))

    lines += _footer(biz, w)
    return lines


def format_refund(receipt: dict, biz: dict,
                  refund_amount: float,
                  refund_type: str = "full",
                  refunded_by: str = "",
                  reason: str = "",
                  currency: str = "$",
                  width: int | None = None) -> str:
    """
    Format a refund receipt.

    receipt      — the original receipt dict.
    refund_amount — actual amount being refunded.
    refund_type  — 'full' or 'partial'.
    """
    return _lines_to_text(format_refund_lines(
        receipt, biz, refund_amount, refund_type, refunded_by, reason, currency, width))


def _compute_product_totals(all_receipts: list) -> dict[str, dict]:
    """
    Aggregate quantity and $ total per unique product across every
    completed receipt in `all_receipts`. Shared by the embedded
    PRODUCT SUMMARY section (in the Full Z-Report) and the standalone
    "products" report type, so the two can never drift out of sync.
    """
    product_totals: dict[str, dict] = {}
    for receipt in all_receipts or []:
        if receipt.get("status") == "voided":
            continue
        for item in receipt.get("items", []):
            name = item["product_name"]
            agg = product_totals.setdefault(name, {"qty": 0, "total": 0.0, "unit": item.get("unit")})
            agg["qty"] = clean_qty(agg["qty"] + item["quantity"])
            agg["total"] += item["line_total"]
    return product_totals


def _product_summary_section(product_totals: dict, currency: str, w: int) -> list[Line]:
    """
    Render PRODUCT SUMMARY as a (title, div, rows..., div) block, sorted
    by total $ descending (best sellers first). Returns [] if there's
    nothing to show.
    """
    if not product_totals:
        return []
    lines: list[Line] = [
        ("PRODUCT SUMMARY", "title"),
    ]
    for name in sorted(product_totals,
                        key=lambda n: product_totals[n]["total"],
                        reverse=True):
        agg   = product_totals[name]
        total = _cur(agg["total"], currency)
        lines += [(row, "normal") for row in _item_rows(name, agg["qty"], total, w, agg["unit"])]
    lines.append((_div(w), "div"))
    return lines


# ── Session summary ───────────────────────────────────────────────────────────

def _signed(v: float, currency: str) -> str:
    return f"-{_cur(abs(v), currency)}" if v < 0 else _cur(v, currency)


def _heading(text: str) -> list[Line]:
    return [(text, "title")]


def _money(label: str, amount: float, currency: str, w: int, kind: str = "normal") -> Line:
    return (_right(label, _signed(amount, currency), w), kind)


def _cash_drawer_section(c: dict, currency: str, w: int) -> list[Line]:
    """Float + cash sales - cash refunds - money removed = expected; then what was counted."""
    lines = _heading("CASH DRAWER")
    lines.append(_money("Opening float:", c["float"], currency, w))
    lines.append(_money("Cash sales:", c["cash_sales"], currency, w))
    if c["cash_refunds"]:
        lines.append(_money("Cash refunds:", -c["cash_refunds"], currency, w))
    if c.get("paid_outs"):
        lines.append(_money("Paid out:", -c["paid_outs"], currency, w))
    if c.get("safe_drops"):
        lines.append(_money("Safe drops:", -c["safe_drops"], currency, w))
    lines.append(_money("Expected cash:" if not c["is_open"] else "Expected so far:",
                        c["expected"], currency, w, "total"))
    if c.get("cashier_count") is not None:
        lines.append(_money("Cashier's count:", c["cashier_count"], currency, w))
    if c["counted"] is None:
        if c.get("count_on", True):
            lines.append((_right("Counted cash:", "PENDING" if c["pending"] else "-", w), "normal"))
    else:
        v = c["variance"]
        lines.append(_money("Counted cash:", c["counted"], currency, w))
        verdict = "BALANCED:" if v == 0 else ("OVER:" if v > 0 else "SHORT:")
        lines.append(_money(verdict, v, currency, w, "total"))
        if c.get("counted_by"):
            lines += _right_rows("Counted by:", c["counted_by"], w)
    lines.append((_div(w), "div"))
    return lines


def _payments_section(m: dict, currency: str, w: int) -> list[Line]:
    """Money taken by how it was paid, less the refunds this shift paid = the sales total."""
    lines = _heading("PAYMENTS")
    lines.append(_money("Cash:", m["cash"], currency, w))
    lines.append(_money("Card:", m["card"], currency, w))
    if m["refunds"]:
        lines.append(_money("Refunds paid:", -m["refunds"], currency, w))
    lines.append(_money("Total:", m["cash"] + m["card"] - m["refunds"], currency, w, "total"))
    lines.append((_div(w), "div"))
    return lines


def _sales_section(totals: dict, money: dict | None, currency: str, w: int) -> list[Line]:
    """Gross (before GCT) - discounts - returns = net; net + GCT = TOTAL. Worked backwards
    from the total, in cents, so the printed lines always add up."""
    total_sales = totals.get("total_sales", 0) or 0
    total_gct   = totals.get("total_gct", 0) or 0
    discounts   = round(totals.get("total_discount", 0) or 0, 2)
    refunds     = money["refunds"] if money else 0.0
    gct         = round(money["gct_net"] if money else total_gct, 2)
    total       = round(total_sales - refunds, 2)
    net         = round(total - gct, 2)
    returns     = round(refunds - (total_gct - gct), 2)         # refunds without their GCT
    gross       = round(net + discounts + returns, 2)
    rate        = (money or {}).get("gct_rate")

    lines = _heading("SALES")
    lines += _right_rows("Gross sales (before GCT):", _cur(gross, currency), w)
    if discounts:
        lines.append(_money("Discounts:", -discounts, currency, w))
    if returns:
        lines += _right_rows("Returns (before GCT):", _signed(-returns, currency), w)
    lines.append(_money("Net sales:", net, currency, w))
    lines.append(_money(f"GCT ({rate * 100:g}%):" if rate else "GCT:", gct, currency, w))
    lines.append(_money("TOTAL:", total, currency, w, "total"))
    lines.append((_div(w), "div"))
    return lines


def _shift_rows(session: dict, w: int) -> list[Line]:
    """One 'Shift:' line when it opened and closed on the same day, else Opened / Closed."""
    opened, closed = session["opened_at"], session.get("closed_at")
    try:
        a, z = datetime.fromisoformat(str(opened)), datetime.fromisoformat(str(closed))
        if a.date() == z.date():
            return _right_rows("Shift:", f"{a:%d/%m %I:%M %p}-{z:%I:%M %p}", w)
    except (TypeError, ValueError):
        pass
    rows = _right_rows("Opened:", _ts(opened), w)
    if closed:
        rows += _right_rows("Closed:", _ts(closed), w)
    return rows


def format_session_lines(session: dict, totals: dict, cashier_name: str,
                         biz: dict, opened_by: str = "",
                         closed_by: str = "", currency: str = "$",
                         report_type: str = "full",
                         group_totals: list = None,
                         voided_receipts: list = None,
                         all_receipts: list = None,
                         width: int | None = None,
                         cash: dict | None = None,
                         money: dict | None = None,
                         refunds: list = None,
                         paid_outs: list = None) -> list[Line]:
    """
    cash        — core.cash_drawer.session_cash_summary(); adds a CASH DRAWER section
                  (None = the session recorded no float).
    money       — core.db_checkout.session_money().
    report_type — 'summary' (header, payments, drawer, counts, sales),
                  'full' (the same, with refunds, cash removed, voids, line items, groups and
                  products before the sales),
                  'products' (header, products, sales), or
                  'x' (the summary for a session that is still open).
    Every report ends on the same SALES block, so their totals can't disagree.
    """
    w = width if width is not None else get_width()
    lines = _header(biz, w)
    blind = bool(cash and cash.get("blind"))      # the cashier has not counted yet
    full, products_only = report_type == "full", report_type == "products"

    titles = {"full": "FULL Z-REPORT", "products": "PRODUCT SUMMARY REPORT",
              "x": "X-REPORT (SESSION STILL OPEN)"}
    lines.append((_center(titles.get(report_type, "SHIFT SUMMARY"), w), "title"))
    lines.append((_div(w), "div"))
    from core.db_users import session_label
    lines.append((_right("Session #:", session_label(session), w), "normal"))
    lines += _right_rows("Cashier:", cashier_name, w)
    if opened_by:
        lines += _right_rows("Opened by:", opened_by, w)
    if closed_by:
        lines += _right_rows("Closed by:", closed_by, w)
    lines += _shift_rows(session, w)
    first, last = (money or {}).get("first_receipt"), (money or {}).get("last_receipt")
    if first:
        lines += _right_rows("Receipts:", first if first == last else f"{first} to {last}", w)
    lines.append((_div(w), "div"))

    if not products_only:
        if money and not blind:
            lines += _payments_section(money, currency, w)
        if cash:
            if blind:
                lines += _heading("CASH DRAWER")
                lines += [(p, "normal") for p in _wrap("Cash figures are shown after the cashier counts.", w)]
                lines.append((_div(w), "div"))
            else:
                lines += _cash_drawer_section(cash, currency, w)

        lines.append((_right("Transactions:", str(totals.get("transaction_count", 0)), w), "normal"))
        lines.append((_right("Voids:", str(totals.get("voided_count", 0)), w), "normal"))
        if (money or {}).get("exchanges"):
            lines.append((_right("Exchanges:", str(money["exchanges"]), w), "normal"))
        opens = (money or {}).get("no_sale_opens") or (cash or {}).get("no_sale_opens")
        if opens:
            lines.append((_right("No-sale opens:", str(opens), w), "normal"))
        lines.append((_div(w), "div"))

    # ── Detail: refunds and money removed, then voids ──────────────────
    if full and money and refunds:
        lines += _heading("REFUNDS PAID")
        for r in refunds:
            lines += _right_rows(f"  {r['receipt_number']}", _cur(r["amount"], currency), w)
            detail = [f"Reason: {r['reason'][:30]}"] if r.get("reason") else []
            if r.get("by_name"):
                detail.append(f"By: {r['by_name']}")
            for d in detail:
                lines += [(f"    {p.lstrip()}", "normal") for p in _wrap(d, max(10, w - 4))]
        lines.append((_div(w), "div"))
    # without a float there is no drawer block to show the totals, so every report lists them
    if paid_outs and not products_only and (full or not cash):
        lines += _heading("CASH REMOVED")
        for p in paid_outs:
            what = "Safe drop" if p["kind"] == "safe_drop" else "Paid out"
            lines += _right_rows(f"  {what}", _cur(p["amount"], currency), w)
            who = f" ({p['recorded_by_name']})" if p.get("recorded_by_name") else ""
            lines += [(f"    {x.lstrip()}", "normal") for x in _wrap(f"{p['reason']}{who}", max(10, w - 4))]
        lines.append((_div(w), "div"))
    if full and voided_receipts:
        lines += _heading("VOIDED TRANSACTIONS")
        for v in voided_receipts:
            label = f"  {v['receipt_number']}  {_ts(v['created_at'])}"
            amount = _cur(v["total"], currency)
            if len(label) + len(amount) + 1 <= w:
                lines.append((_right(label, amount, w), "normal"))
            else:                       # narrow paper (e.g. 57 mm): the date goes on its own line
                lines.append((_right(f"  {v['receipt_number']}", amount, w), "normal"))
                lines.append((f"    {_ts(v['created_at'])}", "normal"))
            if v.get("voided_at"):
                who = f" by {v['voided_by_name']}" if v.get("voided_by_name") else ""
                lines += [(f"    {p.lstrip()}", "normal")
                          for p in _wrap(f"Voided {_ts(v['voided_at'])}{who}", max(10, w - 4))]
            if v.get("reason"):         # wrapped, so a long reason can't run off the paper
                for part in _wrap(f"Reason: {v['reason'][:30]}", max(10, w - 4)):
                    lines.append((f"    {part.lstrip()}", "normal"))
        lines.append((_right("Total voided:", _cur(sum(v["total"] for v in voided_receipts), currency), w),
                      "normal"))
        lines.append((_div(w), "div"))

    # ── Detail: what was sold ──────────────────────────────────────────
    if full and all_receipts:
        lines += _heading("LINE ITEMS")
        for receipt in all_receipts:
            if receipt.get("status") == "voided":
                continue
            lines.append((f"  {receipt['receipt_number']}  {_ts(receipt['created_at'])}"[:w], "normal"))
            for item in receipt.get("items", []):
                total = _cur(item["line_total"], currency)
                lines += [(row, "normal") for row in _item_rows(item["product_name"], item["quantity"], total, w, item.get("unit"))]
            lines.append((_right("  Receipt Total:", _cur(receipt["total"], currency), w), "normal"))
            lines.append(("", "normal"))
        lines.append((_div(w), "div"))
    if full and group_totals:
        lines += _heading("SALES BY GROUP")
        for g in group_totals:
            label = f"{g['group_name']} ({g['item_count']} items)"
            lines += _right_rows(label, _cur(g["total_sales"], currency), w)
        lines.append((_div(w), "div"))
    if (full or products_only) and all_receipts:
        lines += _product_summary_section(_compute_product_totals(all_receipts), currency, w)

    lines += _sales_section(totals, money, currency, w)

    if money and not products_only:
        for role in ("Cashier", "Supervisor"):
            lines.append(("", "normal"))
            lines.append((f"{role}: ".ljust(w, "_")[:w], "normal"))
        lines.append(("", "normal"))

    lines.append((_center(f"Printed: {_ts(datetime.now().isoformat())}", w), "normal"))
    lines += _footer(biz, w)
    return lines


def format_session(session: dict, totals: dict, cashier_name: str,
                   biz: dict, opened_by: str = "",
                   closed_by: str = "", currency: str = "$",
                   report_type: str = "full",
                   group_totals: list = None,
                   voided_receipts: list = None,
                   all_receipts: list = None,
                   width: int | None = None) -> str:
    """
    Format a session summary / Z-report.

    report_type — 'full' (all line items + product totals + group totals),
                  'products' (product totals only, no line items/groups),
                  or 'summary' (totals only, no product-level detail).
    group_totals    — list of {group_name, total_sales, item_count}
    voided_receipts — list of voided receipt dicts
    all_receipts    — list of all receipts (used for 'full' line items
                       and for 'full'/'products' product totals)
    """
    return _lines_to_text(format_session_lines(
        session, totals, cashier_name, biz, opened_by, closed_by, currency,
        report_type, group_totals, voided_receipts, all_receipts, width))
