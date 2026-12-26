"""
utils/print_manager.py
Central print manager — all printing goes through here.

Public API
----------
print_receipt(receipt, parent)              — auto-prints at checkout
print_void(receipt, refund, user, parent)   — dialog for supervisor
print_refund(receipt, refund, user, parent) — dialog for supervisor
print_session(session, ..., parent)         — dialog for supervisor
reprint_receipt(receipt_number, parent)     — auto-prints to receipt printer

Routing
-------
Auto-print (receipt, reprint):
  Uses ThermalPrinter (raw passthrough or raster, per receipt_printer_mode)
  → configured receipt printer or OS default. No dialog shown.
  In raw mode, if receipt_printer_escpos is enabled, sends real ESC/POS
  commands (bold headers/totals, paper cut if receipt_printer_has_cutter
  is set) via utils.escpos_builder instead of plain ASCII text.
  A cash-drawer kick, when requested, is always sent as its own short
  raw job straight to the printer queue — independent of print mode or
  the ESC/POS text setting, since the pulse doesn't depend on how the
  receipt itself was rendered.

Dialog-print (void, refund, session):
  Raw mode:    sends raw text/ESC-POS straight to the configured receipt
               printer, same as auto-print (no dialog — raw printers
               can't show one). Never kicks the cash drawer.
  Raster mode: uses QPrintPreviewDialog — user sees a preview and can pick
               any printer. Defaults to OS default printer.

All functions:
  - Return True on success, False on failure/cancel
  - Never raise — print errors never roll back transactions
  - Always save a .txt copy to receipts/ folder
"""

from __future__ import annotations
import os
import re
from datetime import datetime
from config import RECEIPT_DIR

# Receipts are filed per cashier, then by type:
#   receipts/<cashier>/transactions/   — sale receipts + reprints
#   receipts/<cashier>/voids/          — void notices
#   receipts/<cashier>/refunds/        — refund receipts
#   receipts/<cashier>/sessions/<report_type>/  — full / products / summary Z-reports
_UNKNOWN_CASHIER = "unknown_user"


# ── Helpers ───────────────────────────────────────────────────────────────────

def _get_biz_and_currency() -> tuple[dict, str]:
    from core.db_config import get_business, get as cfg_get
    return get_business(), cfg_get("currency_symbol", "$")


def _safe_folder_name(name: str) -> str:
    """Sanitize a name for use as a filesystem folder (usernames, report types, etc.)."""
    name = (name or "").strip()
    if not name:
        return _UNKNOWN_CASHIER
    # Replace anything that isn't alphanumeric, dash, underscore, or space
    name = re.sub(r"[^\w\- ]+", "_", name)
    name = name.strip().replace(" ", "_")
    return name or _UNKNOWN_CASHIER


def _cashier_folder_by_user_id(user_id: int | None) -> str:
    """Resolve a user_id to a safe folder name (their username), falling back gracefully."""
    if user_id is None:
        return _UNKNOWN_CASHIER
    try:
        from core.db_users import get_user_by_id
        user = get_user_by_id(user_id)
        if user and user.get("username"):
            return _safe_folder_name(user["username"])
    except Exception as e:
        print(f"[PrintManager] Could not resolve cashier folder: {e}")
    return _UNKNOWN_CASHIER


def _with_cashier_name(receipt: dict) -> dict:
    """A receipt that has no cashier_name (one that came from a list or a join rather than
    get_receipt_by_id) gets it from its user_id, so the printed 'Cashier:' line is never missing."""
    if receipt and not receipt.get("cashier_name") and receipt.get("user_id") is not None:
        from core.db_checkout import cashier_name_for
        receipt = {**receipt, "cashier_name": cashier_name_for(receipt["user_id"])}
    return receipt


def _save_text(subdirs: list[str], filename: str, text: str):
    """Save a .txt copy under receipts/<subdirs...>/filename."""
    folder = os.path.join(RECEIPT_DIR, *subdirs)
    os.makedirs(folder, exist_ok=True)
    try:
        with open(os.path.join(folder, filename), "w", encoding="utf-8") as f:
            f.write(text)
    except Exception as e:
        print(f"[PrintManager] Could not save text copy: {e}")


def _stamp() -> str:
    return datetime.now().strftime("%Y%m%d_%H%M%S")


def _safe_num(receipt_number: str) -> str:
    return receipt_number.replace("#", "").replace("/", "-").strip()


def _finalize(lines: list) -> list:
    """Apply the receipt layout (character folding, divider, left margin, feed
    lines) — see utils/receipt_layout.py. A layout problem must never stop a
    receipt printing, so any error falls back to the unfinished lines."""
    try:
        from utils.receipt_layout import finalize_lines
        return finalize_lines(lines)
    except Exception as e:
        print(f"[PrintManager] layout not applied: {e}")
        return lines


def _prepare_print(text: str, lines: list | None, copies: int | None = None, logo: bool = False):
    """Main-thread half of a print: read the settings (database access stays
    on this thread). Returns (printer, build) where `build` is a zero-argument
    function that makes the ESC/POS byte stream, or None for plain text.
    Building is deferred to _send_to_printer because the first call loads the
    python-escpos library (~0.35 s on a fast PC) and needs no GUI or database."""
    from core.db_config import get as cfg_get
    from utils.thermal_printer import ThermalPrinter

    mode        = cfg_get("receipt_printer_mode", "raw").strip()
    use_escpos  = (mode == "raw" and lines is not None
                  and cfg_get("receipt_printer_escpos", "0").strip() == "1")
    has_cutter  = cfg_get("receipt_printer_has_cutter", "1").strip() == "1"

    build = None
    if use_escpos:
        from utils.escpos_builder import build_escpos_bytes
        # Sizes come from the saved layout; read here (GUI thread) so the worker
        # thread that builds the bytes never touches the database.
        from utils.receipt_layout import load_layout
        lay = load_layout()
        font, heading, total = lay.font, lay.heading_size, lay.total_size
        build = lambda: build_escpos_bytes(lines, cut=has_cutter, font=font,
                                           heading=heading, total=total)
    printer = ThermalPrinter.from_config(copies)
    if logo:
        from utils import receipt_logo
        printer.logo = receipt_logo.for_print(mode)     # settings are read here, on the GUI thread
    return printer, build


def _drawer_when(enabled: bool):
    """The `cash_drawer` argument for a print: False (no kick), "before" or "after" the receipt.
    Reads the settings, so call it on the GUI thread. "before" is the default: the cashier can take the
    money out while the receipt prints, instead of waiting for the whole receipt first."""
    if not enabled:
        return False
    from core.db_config import get as cfg_get
    return "after" if cfg_get("cash_drawer_kick_when", "before").strip() == "after" else "before"


def _send_to_printer(printer, text: str, build, cash_drawer):
    """The slow half: build the bytes and talk to the printer / OS spooler.
    Raises PrinterError. Touches no GUI and no database, so it is safe to run
    on a worker thread. `cash_drawer` is False, "before", "after" (or True, meaning "after")."""
    data = build() if build else None      # None -> python-escpos missing -> plain text
    with printer as p:
        def kick():
            try:
                p.kick_drawer()
            except Exception as e:
                print(f"[PrintManager] Drawer kick failed (receipt still printed): {e}")

        if cash_drawer == "before":
            kick()                          # first, so the drawer is open while the receipt prints
        if data is not None:
            p.print_bytes(data)
        elif text is not None:              # text None = no receipt, the drawer pulse only
            p.print_text(text)
        if cash_drawer and cash_drawer != "before":
            kick()


def _auto_print(text: str, parent=None, lines: list | None = None,
                cash_drawer: bool = False, copies: int | None = None, logo: bool = False) -> bool:
    """
    Print without a dialog using the configured receipt printer
    (raw passthrough or raster, per receipt_printer_mode). Blocks until the
    printer/spooler has accepted the job — use _auto_print_background() from
    the checkout path so the cashier screen doesn't freeze while it waits.

    lines        — optional (text, kind) list from a *_lines() formatter
                   function. Only used in raw mode when
                   receipt_printer_escpos is enabled — builds a real
                   ESC/POS byte stream instead of plain text. Falls
                   back to plain text if python-escpos isn't installed
                   or lines wasn't provided.
    cash_drawer  — send a cash-drawer-open pulse. Fired as its own tiny
                   raw job, independent of print mode or the ESC/POS
                   text setting — a raster-mode receipt still renders
                   as a normal document, but the drawer still opens via
                   a short separate raw send to the same printer.
                   Best-effort: a failed kick never fails the receipt
                   print. Only ever pass True for a completed sale.
    copies       — number of copies for this job; None uses the saved
                   "copies per sale" setting.
    """
    from utils.thermal_printer import PrinterError
    try:
        printer, build = _prepare_print(text, lines, copies, logo)
        _send_to_printer(printer, text, build, cash_drawer)
        return True
    except PrinterError as e:
        print(f"[PrintManager] Auto-print error: {e}")
        if parent:
            from PyQt6.QtWidgets import QMessageBox
            QMessageBox.warning(
                parent, "Printer Error",
                f"{e}\n\nA text copy has been saved to the receipts folder."
            )
        return False
    except Exception as e:
        print(f"[PrintManager] Unexpected print error: {e}")
        return False


# ── Background printing ──────────────────────────────────────────────
# A slow, offline or unreachable printer can make the spooler call block for
# seconds. Done on the GUI thread that freezes the whole cashier screen, so
# raw-mode receipts are sent from a single worker thread instead (one job at
# a time, so receipts always come out in sale order). Raster mode renders with
# QPainter, which we keep on the GUI thread, so it still prints synchronously.

from PyQt6.QtCore import QObject, QRunnable, QThreadPool, pyqtSignal

_pool   = None
_bridge = None


class _PrintBridge(QObject):
    """Lives on the GUI thread; lets the worker report a failure safely."""
    failed = pyqtSignal(str)

    def __init__(self):
        super().__init__()
        self.failed.connect(self._show_failure)

    def _show_failure(self, message: str):
        from PyQt6.QtWidgets import QApplication, QMessageBox
        QMessageBox.warning(
            QApplication.activeWindow(), "Printer Error",
            f"{message}\n\nA text copy has been saved to the receipts folder."
        )


class _PrintJob(QRunnable):
    def __init__(self, printer, text, build, cash_drawer, bridge, label: str = ""):
        super().__init__()
        self._args   = (printer, text, build, cash_drawer)
        self._bridge = bridge
        self._label  = label          # e.g. "Pickup printer: " — which printer failed

    def run(self):
        from utils.thermal_printer import PrinterError
        try:
            _send_to_printer(*self._args)
        except PrinterError as e:
            print(f"[PrintManager] Auto-print error: {e}")
            self._bridge.failed.emit(f"{self._label}{e}")
        except Exception as e:
            print(f"[PrintManager] Unexpected print error: {e}")
            self._bridge.failed.emit(f"{self._label}Unexpected print error: {e}")


def _queue_job(printer, text: str, build, cash_drawer: bool = False, label: str = "") -> None:
    """Put one prepared job on the single print worker (created on first use)."""
    global _pool, _bridge
    if _pool is None:
        import atexit
        _pool = QThreadPool()
        _pool.setMaxThreadCount(1)                 # one job at a time, in order
        _bridge = _PrintBridge()
        atexit.register(lambda: _pool.waitForDone(10000))  # don't drop a queued receipt on exit
    _pool.start(_PrintJob(printer, text, build, cash_drawer, _bridge, label))


def _drawer_only_background(cash_drawer) -> bool:
    """No receipt, but open the drawer if the sale calls for it: one tiny pulse on the print worker,
    in any print mode. Returns True when there was nothing to do or the pulse was queued."""
    if not cash_drawer:
        return True
    try:
        from utils.thermal_printer import ThermalPrinter
        _queue_job(ThermalPrinter.from_config(1), None, None, cash_drawer)
        return True
    except Exception as e:
        print(f"[PrintManager] Could not queue the drawer pulse: {e}")
        return False


def _auto_print_background(text: str, lines: list | None = None,
                           cash_drawer: bool = False, logo: bool = False) -> bool:
    """Queue a raw-mode print on the worker thread and return immediately.
    Returns True if the job was queued (not whether it printed — a failure
    is reported later with the same "Printer Error" box)."""
    try:
        printer, build = _prepare_print(text, lines, logo=logo)   # config reads stay on the GUI thread
        _queue_job(printer, text, build, cash_drawer)
        return True
    except Exception as e:
        print(f"[PrintManager] Could not queue print job: {e}")
        return False


def _dialog_print(text: str, parent=None, lines: list | None = None,
                  copies: int | None = None) -> bool:
    """
    Print via dialog when possible. Raw mode has no preview to show (a raw
    spooler job isn't renderable), so it prints straight to the configured
    receipt printer, same as auto-print (never kicks the cash drawer —
    that's reserved for completed sales). Raster mode shows a
    QPrintPreviewDialog so the user can preview and pick any printer.

    copies — how many copies to print; None keeps the saved "copies per sale"
    (raw mode) / the print dialog's own default (raster mode).
    """
    from core.db_config import get as cfg_get
    if cfg_get("receipt_printer_mode", "raw").strip() != "raster":
        return _auto_print(text, parent, lines=lines, cash_drawer=False, copies=copies)

    try:
        from PyQt6.QtPrintSupport import QPrinter, QPrintPreviewDialog
        from PyQt6.QtGui          import QPainter, QFont

        printer = QPrinter(QPrinter.PrinterMode.HighResolution)
        printer.setColorMode(QPrinter.ColorMode.GrayScale)
        if copies:
            printer.setCopyCount(max(1, int(copies)))

        dlg = QPrintPreviewDialog(printer, parent)
        dlg.setWindowTitle("Print Preview")
        dlg.resize(900, 650)

        def _paint(preview_printer: QPrinter):
            painter = QPainter()
            try:
                if not painter.begin(preview_printer):
                    return
                font = QFont("Courier New", 9)
                font.setStyleHint(QFont.StyleHint.Monospace)
                painter.setFont(font)

                fm        = painter.fontMetrics()
                line_h    = fm.height() + 1
                page_rect = preview_printer.pageRect(QPrinter.Unit.DevicePixel)
                x         = int(page_rect.left()) + 10
                y_start   = int(page_rect.top())  + 10
                y_max     = int(page_rect.bottom()) - 10
                y         = y_start

                for line in text.split("\n"):
                    painter.drawText(x, y + fm.ascent(), line)
                    y += line_h
                    if y + line_h > y_max:
                        preview_printer.newPage()
                        y = y_start

                painter.end()
            except Exception as e:
                print(f"[PrintManager] Paint error: {e}")
                try: painter.end()
                except Exception: pass

        dlg.paintRequested.connect(_paint)
        result = dlg.exec()
        return result == QPrintPreviewDialog.DialogCode.Accepted

    except Exception as e:
        print(f"[PrintManager] Dialog print error: {e}")
        if parent:
            from PyQt6.QtWidgets import QMessageBox
            QMessageBox.warning(parent, "Printer Error", str(e))
        return False


# ── Public API ────────────────────────────────────────────────────────────────

def print_receipt(receipt: dict, parent=None, print_it: bool = True) -> bool:
    """Auto-print sale receipt at checkout — no dialog.

    print_it=False (the cashier unticked "Print receipt"): no paper receipt, but everything else
    still happens. The text copy is saved, the cash drawer still opens on a cash/split sale, and the
    pickup ticket still prints when a pickup printer is set up."""
    try:
        from core.db_config import get as cfg_get
        from utils.receipt_formatter import format_sale, format_sale_lines
        biz, currency = _get_biz_and_currency()
        receipt = _with_cashier_name(receipt)
        lines = _finalize(format_sale_lines(receipt, biz, currency))
        text  = "\n".join(t for t, _k in lines)
        cashier_folder = _cashier_folder_by_user_id(receipt.get("user_id"))
        _save_text([cashier_folder, "transactions"],
                   f"receipt_{_safe_num(receipt['receipt_number'])}_{_stamp()}.txt", text)

        cash_drawer = _drawer_when(
            cfg_get("cash_drawer_kick_on_cash_sale", "0").strip() == "1"
            and receipt["payment_method"] in ("cash", "split")
        )
        if not print_it:
            ok = _drawer_only_background(cash_drawer)
        elif cfg_get("receipt_printer_mode", "raw").strip() == "raw":
            # Checkout path: don't make the cashier wait for the printer.
            ok = _auto_print_background(text, lines=lines, cash_drawer=cash_drawer, logo=True)
        else:
            ok = _auto_print(text, parent, lines=lines, cash_drawer=cash_drawer, logo=True)
        # Second printer at the serving station. Never affects the cashier receipt's result.
        print_pickup(receipt)
        return ok
    except Exception as e:
        print(f"[PrintManager] print_receipt error: {e}")
        return False


def print_pickup(receipt: dict, test: bool = False) -> bool:
    """Print the pickup ticket on the second printer (Manager → Pickup tab).

    Does nothing (returns False) unless that feature is on and a printer is named,
    unless `test` is True (the Test button prints even while the feature is off, as
    long as a printer is named). Follows the receipt printer's print mode; in raw mode it
    is queued behind the cashier receipt on the same worker, so the two always come out
    in sale order and a slow or offline pickup printer can't freeze the till."""
    try:
        from utils.pickup_ticket import (load_settings, is_active, _int,
                                         format_pickup_lines, order_number)
        s = load_settings()
        receipt = _with_cashier_name(receipt)
        if not (test and s["pickup_printer_name"].strip()) and not is_active(s):
            return False

        from core.db_config import get as cfg_get
        from utils.receipt_layout import load_layout, finalize_lines
        from utils.thermal_printer import ThermalPrinter

        lay    = load_layout()
        cols   = _int(s["pickup_columns"], 16, 80, lay.columns)
        mode   = cfg_get("receipt_printer_mode", "raw").strip()
        feed   = _int(s["pickup_feed_lines"], 0, 20, 5)
        cutter = s["pickup_has_cutter"].strip() == "1"
        copies = _int(s["pickup_copies"], 1, 3, 1)

        # Same layout rules as the receipt (character folding, margin) but its own width/feed.
        lines = finalize_lines(format_pickup_lines(receipt, s, max(16, cols - lay.margin)),
                               lay, feed_override=feed)
        text  = "\n".join(t for t, _k in lines)

        cashier_folder = _cashier_folder_by_user_id(receipt.get("user_id"))
        _save_text([cashier_folder, "pickup"],
                   f"pickup_{_safe_num(order_number(receipt) or 'test')}_{_stamp()}.txt", text)

        build = None
        if mode == "raw" and s["pickup_escpos"].strip() == "1":
            from utils.escpos_builder import build_escpos_bytes
            font = lay.font
            build = lambda: build_escpos_bytes(lines, cut=cutter, font=font,
                                               heading="double", total="normal")
        try:
            mm = float(cfg_get("receipt_paper_width_mm", "76") or 76)
        except ValueError:
            mm = 76.0
        printer = ThermalPrinter(s["pickup_printer_name"].strip(), copies, mode,
                                 lay.form_feed, mm, cols, lay.raster_pt)

        if mode == "raw":
            _queue_job(printer, text, build, False, label="Pickup printer: ")
        else:                                   # raster renders with QPainter: GUI thread
            _send_to_printer(printer, text, None, False)
        return True
    except Exception as e:
        print(f"[PrintManager] Pickup print error: {e}")
        if test:
            raise
        return False


def print_void(receipt: dict, refund: dict,
               voided_by_user: dict = None, parent=None) -> bool:
    """Print void notice via preview dialog."""
    try:
        from utils.receipt_formatter import format_void_lines
        biz, currency = _get_biz_and_currency()
        voided_by = voided_by_user.get("full_name", "") if voided_by_user else ""
        reason    = refund.get("reason", "") if refund else ""
        lines = _finalize(format_void_lines(receipt, biz, voided_by=voided_by,
                                            reason=reason, currency=currency))
        text  = "\n".join(t for t, _k in lines)
        cashier_folder = _cashier_folder_by_user_id(receipt.get("user_id"))
        _save_text([cashier_folder, "voids"],
                   f"void_{_safe_num(receipt['receipt_number'])}_{_stamp()}.txt", text)
        return _dialog_print(text, parent, lines=lines)
    except Exception as e:
        print(f"[PrintManager] print_void error: {e}")
        return False


def print_refund(receipt: dict, refund: dict,
                 refunded_by_user: dict = None, parent=None) -> bool:
    """Print refund receipt via preview dialog."""
    try:
        from utils.receipt_formatter import format_refund_lines
        biz, currency = _get_biz_and_currency()
        refunded_by = refunded_by_user.get("full_name", "") if refunded_by_user else ""
        reason      = refund.get("reason", "") if refund else ""
        amount      = refund.get("amount", receipt.get("total", 0))
        refund_type = refund.get("refund_type", "full") if refund else "full"
        items = []
        if refund and refund.get("id"):
            from core.db_checkout import get_refund_items
            items = get_refund_items(refund["id"])
        lines = _finalize(format_refund_lines(receipt, biz, items=items, refund_amount=amount,
                                              refund_type=refund_type, refunded_by=refunded_by,
                                              reason=reason, currency=currency))
        text  = "\n".join(t for t, _k in lines)
        cashier_folder = _cashier_folder_by_user_id(receipt.get("user_id"))
        _save_text([cashier_folder, "refunds"],
                   f"refund_{_safe_num(receipt['receipt_number'])}_{_stamp()}.txt", text)
        return _dialog_print(text, parent, lines=lines)
    except Exception as e:
        print(f"[PrintManager] print_refund error: {e}")
        return False


def print_session(session: dict, report_type: str = "full",
                  copies: int = 1, parent=None) -> bool:
    """Print session Z-report via preview dialog."""
    try:
        from utils.receipt_formatter import format_session_lines
        from core.db_checkout import (
            session_totals, session_group_totals,
            session_voided_receipts, get_session_receipts,
            get_receipt_by_id, session_money, session_refunds,
        )
        from core.db_users import get_user_by_id, get_session_by_id, session_label, get_paid_outs
        from core.cash_drawer import session_cash_summary

        biz, currency = _get_biz_and_currency()
        totals    = session_totals(session["id"])
        cash      = session_cash_summary(get_session_by_id(session["id"]))   # fresh: a count may be new
        grp_totals = session_group_totals(session["id"])
        voided    = session_voided_receipts(session["id"])
        refunds   = session_refunds(session["id"])
        names     = lambda uid: (get_user_by_id(uid) or {}).get("full_name", "") if uid else ""
        for v in voided:
            v["voided_by_name"] = names(v.get("voided_by"))
        for r in refunds:
            r["by_name"] = names(r.get("user_id"))

        all_receipts = None
        if report_type in ("full", "products"):
            receipts     = get_session_receipts(session["id"])
            all_receipts = [get_receipt_by_id(r["id"]) for r in receipts
                            if r.get("status") != "voided"]

        cashier      = get_user_by_id(session["user_id"])
        cashier_name = cashier["full_name"] if cashier else "Unknown"

        opened_by, closed_by = "", ""
        if session.get("opened_by"):
            u = get_user_by_id(session["opened_by"])
            opened_by = u["full_name"] if u else ""
        if session.get("closed_by"):
            u = get_user_by_id(session["closed_by"])
            closed_by = u["full_name"] if u else ""

        lines = _finalize(format_session_lines(
            session, totals, cashier_name, biz,
            opened_by=opened_by, closed_by=closed_by,
            currency=currency, report_type=report_type,
            group_totals=grp_totals, voided_receipts=voided,
            all_receipts=all_receipts, cash=cash,
            money=session_money(session["id"]), refunds=refunds,
            paid_outs=get_paid_outs(session["id"], include_voided=False)[::-1],
        ))
        text = "\n".join(t for t, _k in lines)
        cashier_folder = _cashier_folder_by_user_id(session.get("user_id"))
        report_folder  = _safe_folder_name(report_type)
        _save_text([cashier_folder, "sessions", report_folder],
                   f"session_{session_label(session)}_{report_type}_{_stamp()}.txt", text)
        # The report's own copy count (the Print dialog's spinner) - NOT the "copies per
        # sale" setting, which is for sale receipts.
        return _dialog_print(text, parent, lines=lines, copies=copies)

    except Exception as e:
        print(f"[PrintManager] print_session error: {e}")
        return False


def reprint_receipt(receipt_number: str, parent=None) -> bool:
    """Reprint a past receipt — auto-prints to receipt printer, no dialog.
    Never kicks the cash drawer — that only fires on the original sale."""
    try:
        from core.db_checkout import get_receipt_by_number
        receipt = get_receipt_by_number(receipt_number)
        if not receipt:
            if parent:
                from PyQt6.QtWidgets import QMessageBox
                QMessageBox.warning(parent, "Not Found",
                    f"Receipt {receipt_number} not found.")
            return False
        from utils.receipt_formatter import format_sale_lines
        biz, currency = _get_biz_and_currency()
        lines = _finalize(format_sale_lines(receipt, biz, currency))
        text  = "\n".join(t for t, _k in lines)
        cashier_folder = _cashier_folder_by_user_id(receipt.get("user_id"))
        _save_text([cashier_folder, "transactions"],
                   f"reprint_{_safe_num(receipt['receipt_number'])}_{_stamp()}.txt", text)
        return _auto_print(text, parent, lines=lines, cash_drawer=False, logo=True)
    except Exception as e:
        print(f"[PrintManager] reprint_receipt error: {e}")
        return False


def print_lines(lines: list, parent=None, *, finish: bool = True,
                feed_override=None, margin_override=None, cash_drawer: bool = False,
                wait: bool = False, logo: bool = False) -> bool:
    """Print an arbitrary list of (text, kind) lines — used by the test receipt and
    the calibration wizard.

    finish=True runs the normal layout pass. For calibration sheets pass
    finish=False with feed_override/margin_override=0 so the SAVED margin and feed
    can't distort what is being measured (characters are still folded for the
    current mode). wait=True blocks until the printer has accepted the job (so
    the wizard knows when it is safe to ask the next question); otherwise raw
    mode sends it from the background worker.
    Returns True if the job was handed to the printer (or queued)."""
    try:
        from core.db_config import get as cfg_get
        from utils.receipt_layout import finalize_lines, load_layout
        if finish:
            lines = finalize_lines(lines)
        else:
            lines = finalize_lines(lines, load_layout(),
                                   feed_override=feed_override if feed_override is not None else 0,
                                   margin_override=margin_override if margin_override is not None else 0)
        text = "\n".join(t for t, _k in lines)
        raw = cfg_get("receipt_printer_mode", "raw").strip() == "raw"
        if raw and not wait:
            return _auto_print_background(text, lines=lines, cash_drawer=cash_drawer, logo=logo)
        return _auto_print(text, parent, lines=lines, cash_drawer=cash_drawer, logo=logo)
    except Exception as e:
        print(f"[PrintManager] print_lines error: {e}")
        return False


def print_test_receipt(parent=None, kind: str = "sale") -> bool:
    """Print a sample (sale, void, refund or one of the session reports) through the
    real print path with the saved layout.

    Only the sale sample fires the cash drawer (when that option is on), exactly like a
    real sale - this is how the drawer is tested from the settings screen."""
    from core.db_config import get as cfg_get
    from utils.receipt_samples import preview_lines
    try:
        biz, currency = _get_biz_and_currency()
        kick = _drawer_when(kind == "sale" and cfg_get("cash_drawer_kick_on_cash_sale", "0").strip() == "1")
        return print_lines(preview_lines(kind, biz, currency), parent, cash_drawer=kick,
                           logo=kind == "sale")
    except Exception as e:
        print(f"[PrintManager] print_test_receipt error: {e}")
        return False


def open_drawer_manual(authorized_by: dict, parent=None, user_id: int | None = None,
                       session_id: int | None = None) -> bool:
    """
    Open the cash drawer with no sale attached — used by the "Open
    Drawer" button on the cashier/supervisor/manager dashboards. The
    caller is responsible for authorising this first (see
    ui.shared.drawer_auth_dialog.DrawerAuthDialog); this function only
    fires the pulse and records who authorised it (text log and, for the Cash Drawer
    report, the drawer_opens table; user_id / session_id say whose till it was, when known).

    Appends one line to receipts/_drawer_log.txt — a lightweight,
    append-only record (who, when) for accountability, since a no-sale
    drawer open leaves no receipt trail otherwise. Never raises.
    """
    from utils.thermal_printer import ThermalPrinter, PrinterError

    try:
        with ThermalPrinter.from_config() as p:
            p.kick_drawer()
        _log_drawer_open(authorized_by)
        from core.db_users import log_drawer_open
        log_drawer_open((authorized_by or {}).get("id"), user_id, session_id)
        return True
    except PrinterError as e:
        print(f"[PrintManager] Manual drawer open failed: {e}")
        if parent:
            from PyQt6.QtWidgets import QMessageBox
            QMessageBox.warning(parent, "Drawer Error", str(e))
        return False
    except Exception as e:
        print(f"[PrintManager] Unexpected drawer error: {e}")
        return False


def _log_drawer_open(authorized_by: dict):
    """Append a timestamped line to the manual-drawer-open audit log."""
    try:
        line = (
            f"{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}  "
            f"Manual drawer open — authorised by "
            f"{authorized_by.get('full_name', 'Unknown')} "
            f"({authorized_by.get('role', 'unknown role')})\n"
        )
        os.makedirs(RECEIPT_DIR, exist_ok=True)
        with open(os.path.join(RECEIPT_DIR, "_drawer_log.txt"), "a", encoding="utf-8") as f:
            f.write(line)
    except Exception as e:
        print(f"[PrintManager] Could not write drawer log: {e}")
