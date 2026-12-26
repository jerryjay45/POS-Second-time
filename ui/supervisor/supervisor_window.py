"""
ui/supervisor/supervisor_window.py
Supervisor dashboard — Products, Reports, Transactions, Void/Refund, Quick Keys.
Adapted from prototype layout and functions with amber/dark theme.
"""

from ui.shared.qty_spinbox import QtySpinBox
from utils.quantity import clean_qty, fmt_qty, qty_unit
from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QFrame, QTabWidget, QTableWidget, QTableWidgetItem,
    QHeaderView, QLineEdit, QComboBox, QCheckBox, QAbstractItemView,
    QMessageBox, QInputDialog, QSplitter, QSpinBox, QDialog, QRadioButton,
)
from PyQt6.QtWidgets import QButtonGroup
from ui.shared.date_filter import DateFilterButton
from PyQt6.QtCore  import Qt, QTimer, QDateTime, pyqtSignal
from PyQt6.QtGui   import QColor

from ui.base_window  import BaseWindow
from utils.currency  import format_currency
from ui.shared.theme import (
    AMBER, AMBER_DARK, AMBER_LIGHTEST, AMBER_BG,
    DARK, DARK_2, DARK_4, DARK_CARD,
    WARM_WHITE, WHITE, BORDER, BORDER_LIGHT, MUTED, LABEL_TEXT,
    RED, RED_LIGHT, GREEN, GREEN_LIGHT, BLUE,
)
from core.db_products import (
    get_products, get_product_by_id, delete_product,
    count_products, recalculate_all_cases,
)
from core.db_users    import get_users, get_sessions, open_session, close_session, get_user_by_id, has_open_session, get_session_by_id
from core.db_checkout import (
    get_receipts, get_receipt_by_id, void_receipt, refund_receipt, refund_line_amount,
    session_totals, count_receipts, days_with_sales, part_refunded_ids,
)
from core.db_config   import get_quick_keys, save_quick_keys, gct_rate

# AMBER (#EF9F27) used directly as text measured well under the 4.5:1
# WCAG floor against light backgrounds — same failure pattern found and
# fixed throughout the app. Scoped locally rather than changing the
# shared AMBER constant, which is used correctly elsewhere in this file
# as a background/border/accent color.
AMBER_TEXT_ON_LIGHT = "#8a5510"


class SupervisorWindow(BaseWindow):
    logout_requested = pyqtSignal()

    def __init__(self, user: dict, parent=None):
        super().__init__(parent)
        self.user = user
        self._editing_product_id = None
        self.setWindowTitle("POS System — Supervisor")
        self.setMinimumSize(1280, 720)
        self._build_ui()
        self._start_clock()

    # ================================================================
    # UI BUILD
    # ================================================================

    def _build_ui(self):
        root = QWidget(); root.setStyleSheet(f"background:{WARM_WHITE};")
        self.setCentralWidget(root)
        lay = QVBoxLayout(root)
        lay.setContentsMargins(0, 0, 0, 0); lay.setSpacing(0)
        lay.addWidget(self._build_topbar())
        lay.addWidget(self._build_tabs(), stretch=1)

    def _build_topbar(self):
        bar = QFrame(); bar.setFixedHeight(44)
        bar.setStyleSheet(f"background:{DARK};border-bottom:1px solid {DARK_4};")
        lay = QHBoxLayout(bar); lay.setContentsMargins(16, 0, 16, 0)
        left = QLabel(f"POS System  |  Supervisor:  {self.user['full_name']}")
        left.setStyleSheet("color:white;font-size:13px;font-weight:600;")
        self._clock = QLabel()
        self._clock.setAlignment(Qt.AlignmentFlag.AlignCenter)
        # MUTED (#6B6860) on the near-black topbar measured ~3.5:1 —
        # under the 4.5:1 floor for this normal-sized text. Same failure
        # already found and fixed in cashier_window.py's topbar clock.
        self._clock.setStyleSheet("color:#9a9690;font-size:11px;font-family:'DM Mono',monospace;")
        drawer_btn = QPushButton("🔓  Open Drawer"); drawer_btn.setFixedHeight(30)
        drawer_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        drawer_btn.setStyleSheet(f"""
            QPushButton{{background:transparent;color:{AMBER};
            border:1px solid {AMBER};border-radius:15px;font-size:11px;
            font-weight:600;padding:0 14px;}}
            QPushButton:hover{{background:{AMBER};color:{DARK};}}
        """)
        drawer_btn.clicked.connect(self._open_drawer_manual)

        logout = QPushButton("Logout  ↗"); logout.setFixedHeight(30)
        logout.setCursor(Qt.CursorShape.PointingHandCursor)
        # White text on amber measured ~2.2:1 — same failure pattern
        # found throughout the app. Dark text clears ~8.9:1.
        logout.setStyleSheet(f"""
            QPushButton{{background:{AMBER};color:{DARK};border:none;
            border-radius:15px;font-size:11px;font-weight:700;padding:0 16px;}}
            QPushButton:hover{{background:{AMBER_DARK};}}
        """)
        logout.clicked.connect(self._handle_logout)
        lay.addWidget(left); lay.addStretch()
        lay.addWidget(self._clock); lay.addStretch()
        lay.addWidget(drawer_btn); lay.addSpacing(10); lay.addWidget(logout)
        return bar

    def _open_drawer_manual(self):
        """Open Drawer button — a no-sale drawer open, always supervisor/
        manager authorised (independent of print mode — see
        utils.thermal_printer.ThermalPrinter.kick_drawer)."""
        from ui.shared.drawer_auth_dialog import DrawerAuthDialog
        dlg = DrawerAuthDialog(parent=self)
        if dlg.exec():
            from utils.print_manager import open_drawer_manual
            open_drawer_manual(dlg.authorized_user, parent=self)

    def _build_tabs(self):
        # Areas and pages come from ui/shared/tab_registry.py (filtered by role).
        # Pages are built when first opened and refreshed on return; see lazy_tabs.py.
        from ui.shared.tab_registry import build_role_tabs
        return build_role_tabs(self, "supervisor")

    # ── refreshers used when a tab is shown again ───────────────────────
    def _rpt_refresh_on_show(self):
        """Live totals change as sales happen: reload whatever is showing."""
        self._rpt_refresh()

    def _vr_refresh_on_show(self):
        """Reload the receipt list — but not while a receipt is selected for
        voiding/refunding, so a half-finished action is never disturbed."""
        if self._vr_selected_tx_id is not None:
            return
        self._vr_load(self._vr_pg_search, self._vr_pg_status)

    # ================================================================
    # PRODUCTS TAB
    # ================================================================

    def _build_products_tab(self):
        w = QWidget(); w.setStyleSheet(f"background:{WARM_WHITE};")
        lay = QVBoxLayout(w)
        lay.setContentsMargins(10, 10, 10, 10); lay.setSpacing(10)
        lay.addWidget(self._build_product_list(), stretch=1)
        return w

    def _build_product_list(self):
        panel = QFrame()
        panel.setStyleSheet(f"background:{WHITE};border-radius:10px;border:1px solid {BORDER};")
        lay = QVBoxLayout(panel)
        lay.setContentsMargins(10, 10, 10, 10); lay.setSpacing(8)

        tb = QHBoxLayout(); tb.setSpacing(6)
        self.product_search = QLineEdit()
        self.product_search.setPlaceholderText("🔍  Search by name, barcode, alias or group…")
        self.product_search.setFixedHeight(36)
        self.product_search.setStyleSheet(self._input_style())
        self.product_search.returnPressed.connect(self._search_products)

        clr_btn = self._product_icon_btn("clear", "Clear search")
        clr_btn.clicked.connect(lambda: (
            self.product_search.clear(),
            self.product_search.setFocus(),
            setattr(self, '_pg_page', 0),
            self._load_products(""),
        ))

        # Filter the list: products with GCT, cases, in a group, out of stock...
        from core.db_products import PRODUCT_FILTERS
        self.product_filter = QComboBox()
        self.product_filter.setFixedHeight(36)
        self.product_filter.setMinimumWidth(200)
        self.product_filter.setToolTip("Show only some of the products")
        for key, label in PRODUCT_FILTERS:
            self.product_filter.addItem(label, key)
        self.product_filter.currentIndexChanged.connect(self._on_product_filter_changed)
        self._style_product_filter()

        refresh_btn = self._outline_btn("↻  Refresh")
        refresh_btn.setFixedHeight(36)
        refresh_btn.clicked.connect(lambda: (setattr(self, '_pg_page', 0), self._load_products(self.product_search.text())))

        recalc_btn = self._outline_btn("⟳ Recalc Cases")
        recalc_btn.setFixedHeight(36)
        recalc_btn.setToolTip("Recalculate all case product prices from their linked single products")
        recalc_btn.clicked.connect(self._recalculate_cases)

        add_btn = QPushButton("＋  Add Product"); add_btn.setFixedHeight(36)
        add_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        add_btn.setStyleSheet(self._accent_btn())
        add_btn.clicked.connect(self._open_add_product)

        tb.addWidget(self.product_search, stretch=1)
        tb.addWidget(clr_btn)
        tb.addWidget(self.product_filter)
        tb.addSpacing(4)
        tb.addWidget(refresh_btn)
        tb.addWidget(recalc_btn)
        tb.addSpacing(4)
        tb.addWidget(add_btn)
        lay.addLayout(tb)

        self.product_table = QTableWidget()
        self.product_table.setColumnCount(6)
        self.product_table.setHorizontalHeaderLabels(
            ["Name", "Barcode", "Cost", "Price", "Tags", "Actions"])
        hh = self.product_table.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        hh.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        hh.setSectionResizeMode(2, QHeaderView.ResizeMode.Fixed)
        self.product_table.setColumnWidth(2, 100)  # was 80 — clips JMD-scale amounts like $1,258.00
        hh.setSectionResizeMode(3, QHeaderView.ResizeMode.Fixed)
        self.product_table.setColumnWidth(3, 100)  # was 80 — same
        hh.setSectionResizeMode(4, QHeaderView.ResizeMode.Fixed)
        self.product_table.setColumnWidth(4, 112)   # wide enough for 'GCT  ·  CASE'
        hh.setSectionResizeMode(5, QHeaderView.ResizeMode.Fixed)
        self.product_table.setColumnWidth(5, 110)
        self.product_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.product_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.product_table.verticalHeader().setVisible(False)
        self.product_table.setShowGrid(False)
        self.product_table.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.product_table.setStyleSheet(self._table_style())
        self.product_table.doubleClicked.connect(self._on_product_dbl_click)
        lay.addWidget(self.product_table, stretch=1)

        # Pagination controls
        pg_row = QHBoxLayout(); pg_row.setSpacing(8)
        self._pg_prev_btn = self._outline_btn("← Prev")
        self._pg_prev_btn.setFixedWidth(80)
        self._pg_prev_btn.clicked.connect(self._prev_page)
        self._pg_label = QLabel("Page 1 of 1")
        self._pg_label.setStyleSheet(f"color:{MUTED};font-size:11px;")
        self._pg_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._pg_next_btn = self._outline_btn("Next →")
        self._pg_next_btn.setFixedWidth(80)
        self._pg_next_btn.clicked.connect(self._next_page)
        pg_row.addStretch()
        pg_row.addWidget(self._pg_prev_btn)
        pg_row.addWidget(self._pg_label)
        pg_row.addWidget(self._pg_next_btn)
        pg_row.addStretch()
        lay.addLayout(pg_row)

        # Pagination state
        self._pg_page     = 0
        self._pg_per_page = 50
        self._pg_search   = ""
        self._load_products()
        return panel

    # ── Products: data ────────────────────────────────────────────────

    def _load_products(self, search=""):
        from core.db_products import count_products
        self._pg_search = search
        filter_key = self.product_filter.currentData() or "all"
        total   = count_products(search=search, filter_key=filter_key)
        pages   = max(1, (total + self._pg_per_page - 1) // self._pg_per_page)
        self._pg_page = min(self._pg_page, pages - 1)

        products = get_products(
            search=search,
            limit=self._pg_per_page,
            offset=self._pg_page * self._pg_per_page,
            filter_key=filter_key,
        )

        self.product_table.setRowCount(0)
        R = Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight
        C = Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignHCenter
        for row, p in enumerate(products):
            self.product_table.insertRow(row)
            self.product_table.setRowHeight(row, 36)
            def cell(t, color=DARK_CARD, align=None):
                c = QTableWidgetItem(str(t)); c.setForeground(QColor(color))
                if align: c.setTextAlignment(align)
                return c
            # AMBER_DARK (#BA7517) is only 3.72:1 against white — under the
            # 4.5:1 WCAG AA minimum for 12px text. This darker shade holds
            # the same amber hue at ~5.4:1, for small amber text/borders only.
            READABLE_AMBER = "#955E12"
            tags = []
            if p["gct_applicable"]: tags.append("GCT")
            if p["is_case"]:        tags.append("CASE")
            tags_str   = "  ·  ".join(tags) if tags else "—"
            tags_color = READABLE_AMBER if tags else MUTED
            self.product_table.setItem(row, 0, cell(p["name"]))
            self.product_table.setItem(row, 1, cell(p["barcode"], MUTED))
            self.product_table.setItem(row, 2, cell(f"{format_currency(p['effective_cost'])}", READABLE_AMBER, R))
            self.product_table.setItem(row, 3, cell(f"{format_currency(p['effective_selling_price'])}", GREEN, R))
            self.product_table.setItem(row, 4, cell(tags_str, tags_color, C))
            act = QWidget(); al = QHBoxLayout(act)
            al.setContentsMargins(4, 2, 4, 2); al.setSpacing(4)
            edit_btn = QPushButton("Edit"); edit_btn.setFixedHeight(26)
            edit_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            edit_btn.setStyleSheet(
                f"QPushButton{{background:transparent;color:{READABLE_AMBER};border:1px solid {READABLE_AMBER};"
                f"border-radius:5px;font-size:12px;font-weight:600;padding:0 8px;outline:none;}}"
                f"QPushButton:hover{{background:{READABLE_AMBER};color:white;}}"
                f"QPushButton:pressed{{background:#6E440D;color:white;}}"
            )
            edit_btn.clicked.connect(lambda _, pid=p["id"]: self._edit_product(pid))
            al.addWidget(edit_btn)
            del_btn = QPushButton(); del_btn.setFixedSize(28, 26)
            from PyQt6.QtCore import QSize as _QSize
            # Icon is baked to a fixed RED pixmap, so a hover fill of solid
            # RED would make the (also-red) X invisible against its own
            # background. RED_LIGHT keeps the icon legible on hover instead
            # of trying to invert a pre-rendered icon's color via QSS.
            del_btn.setIcon(self._draw_product_icon("clear", RED)); del_btn.setIconSize(_QSize(11, 11))
            del_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            del_btn.setToolTip("Delete product")
            del_btn.setStyleSheet(
                f"QPushButton{{background:transparent;border:1px solid {RED};border-radius:5px;outline:none;}}"
                f"QPushButton:hover{{background:{RED_LIGHT};border-color:{RED};}}"
                f"QPushButton:pressed{{background:#F0C9C9;}}"
            )
            del_btn.clicked.connect(lambda _, pid=p["id"]: self._delete_product(pid))
            al.addWidget(del_btn)
            al.addStretch()
            self.product_table.setCellWidget(row, 5, act)

        # Update pagination controls
        shown = "" if filter_key == "all" else f"  ·  {self.product_filter.currentText()}"
        self._pg_label.setText(f"Page {self._pg_page + 1} of {pages}  ({total} product{'s' if total != 1 else ''}{shown})")
        self._pg_prev_btn.setEnabled(self._pg_page > 0)
        self._pg_next_btn.setEnabled(self._pg_page < pages - 1)

    def _prev_page(self):
        if self._pg_page > 0:
            self._pg_page -= 1
            self._load_products(self._pg_search)

    def _next_page(self):
        self._pg_page += 1
        self._load_products(self._pg_search)

    def _on_product_filter_changed(self, _index=None):
        self._pg_page = 0
        self._style_product_filter()
        self._load_products(self.product_search.text().strip())

    def _style_product_filter(self):
        """Plain when showing everything, amber-edged while a filter is on, so it is not forgotten."""
        active = (self.product_filter.currentData() or "all") != "all"
        base = self._combo_style()
        self.product_filter.setStyleSheet(
            base + (f"QComboBox{{border:1.5px solid {AMBER};background:{AMBER_BG};font-weight:600;}}" if active else ""))

    def _search_products(self):
        self._pg_page = 0   # reset to first page on new search
        self._load_products(self.product_search.text().strip())

    def _on_product_dbl_click(self, index):
        barcode_item = self.product_table.item(index.row(), 1)
        if not barcode_item: return
        from core.db_products import get_product_by_barcode
        p = get_product_by_barcode(barcode_item.text())
        if p: self._edit_product(p["id"])

    def _open_add_product(self):
        from ui.supervisor.product_dialog import ProductDialog
        dlg = ProductDialog(self.user, self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self._load_products(self.product_search.text())

    def _edit_product(self, pid: int):
        from ui.supervisor.product_dialog import ProductDialog
        dlg = ProductDialog(self.user, self, editing_id=pid)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self._load_products(self.product_search.text())

    def _delete_product(self, pid: int):
        p = get_product_by_id(pid)
        if not p: return
        reply = QMessageBox.question(self, "Delete", f"Delete '{p['name']}'?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        if reply == QMessageBox.StandardButton.Yes:
            delete_product(pid); self._load_products(self.product_search.text())

    def _recalculate_cases(self):
        """Recalculate all case product prices from their linked single products."""
        from core.db_config import get as cfg_get
        try:
            pct = float(cfg_get("case_profit_pct", "0.10"))
        except (ValueError, TypeError):
            pct = 0.10
        n = recalculate_all_cases(pct)
        if n:
            QMessageBox.information(
                self, "Cases Recalculated",
                f"{n} case product{'s' if n != 1 else ''} repriced "
                f"at {pct*100:.1f}% markup over cost."
            )
        else:
            QMessageBox.information(
                self, "Cases Recalculated",
                "No case products found with a linked single product and cost > 0."
            )

    # ── Case toggle + mode switch ─────────────────────────────────────────────


    # ================================================================
    # REPORTS TAB
    # ================================================================

    def _build_reports_tab(self):
        """Single-session shift report: cashier list on the left, the selected
        cashier's current (or latest) session on the right. History… opens a
        paged popup to look at an older session."""
        from ui.shared.session_dashboard import SessionDashboard
        w = QWidget(); w.setStyleSheet(f"background:{WARM_WHITE};")
        lay = QHBoxLayout(w); lay.setContentsMargins(8,8,8,8); lay.setSpacing(8)

        # Left: cashier list
        left = QFrame(); left.setFixedWidth(240)
        left.setStyleSheet(f"background:{WHITE};border-radius:10px;border:1px solid {BORDER};")
        ll = QVBoxLayout(left); ll.setContentsMargins(10,10,10,10); ll.setSpacing(6)
        ll.addWidget(self._section_lbl("Users"))
        srow = QHBoxLayout(); srow.setSpacing(6)
        self.rpt_cashier_search = QLineEdit()
        self.rpt_cashier_search.setPlaceholderText("🔍  Search name or role…")
        self.rpt_cashier_search.setFixedHeight(30)
        self.rpt_cashier_search.setStyleSheet(self._input_style())
        self.rpt_cashier_search.textChanged.connect(self._rpt_filter_cashiers)
        srow.addWidget(self.rpt_cashier_search, stretch=1)
        self.rpt_users_refresh_btn = self._outline_btn("↻")
        self.rpt_users_refresh_btn.setFixedSize(30, 30)
        self.rpt_users_refresh_btn.setStyleSheet(self.rpt_users_refresh_btn.styleSheet().replace("padding:0 14px", "padding:0"))
        self.rpt_users_refresh_btn.setToolTip("Reload the list of users")
        self.rpt_users_refresh_btn.clicked.connect(self._rpt_reload_users)
        srow.addWidget(self.rpt_users_refresh_btn)
        ll.addLayout(srow)
        self.rpt_cashier_list = QTableWidget(); self.rpt_cashier_list.setColumnCount(2)
        self.rpt_cashier_list.setHorizontalHeaderLabels(["Name", "Role"])
        self.rpt_cashier_list.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.rpt_cashier_list.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        self.rpt_cashier_list.setColumnWidth(1, 86)
        self.rpt_cashier_list.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.rpt_cashier_list.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.rpt_cashier_list.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.rpt_cashier_list.verticalHeader().setVisible(False)
        self.rpt_cashier_list.setShowGrid(False)
        self.rpt_cashier_list.setStyleSheet(self._table_style())
        self.rpt_cashier_list.selectionModel().selectionChanged.connect(self._rpt_on_cashier_selected)
        ll.addWidget(self.rpt_cashier_list, stretch=1)
        office_btn = self._outline_btn("🏦  Office refunds…")
        office_btn.clicked.connect(self._rpt_office_refunds)
        ll.addWidget(office_btn)

        # Right: header row + dashboard
        right = QFrame()
        right.setStyleSheet(f"background:{WHITE};border-radius:10px;border:1px solid {BORDER};")
        rl = QVBoxLayout(right); rl.setContentsMargins(12,12,12,12); rl.setSpacing(8)

        hb = QHBoxLayout(); hb.setSpacing(8)
        self.rpt_prev_btn = self._outline_btn("‹"); self.rpt_prev_btn.setFixedWidth(34)
        self.rpt_next_btn = self._outline_btn("›"); self.rpt_next_btn.setFixedWidth(34)
        self.rpt_prev_btn.setToolTip("Older session"); self.rpt_next_btn.setToolTip("Newer session")
        self.rpt_prev_btn.clicked.connect(lambda: self._rpt_step(+1))
        self.rpt_next_btn.clicked.connect(lambda: self._rpt_step(-1))
        self.rpt_session_header = QLabel("Select a cashier")
        self.rpt_session_header.setStyleSheet(f"color:{DARK_CARD};font-size:13px;font-weight:700;border:none;")
        self.rpt_back_btn = self._outline_btn("↩  Back to current")
        self.rpt_back_btn.clicked.connect(self._rpt_back_to_current); self.rpt_back_btn.hide()
        self.rpt_history_btn = self._outline_btn("🕘  History…")
        self.rpt_history_btn.clicked.connect(self._rpt_open_history)
        self.rpt_refresh_btn = self._outline_btn("↻  Refresh"); self.rpt_refresh_btn.clicked.connect(self._rpt_refresh)
        self.rpt_close_btn   = self._danger_btn("✕  Close");  self.rpt_close_btn.clicked.connect(self._rpt_close_session)
        self.rpt_open_btn    = self._success_btn("＋  Open"); self.rpt_open_btn.clicked.connect(self._rpt_open_session)
        self.rpt_print_btn   = self._outline_btn("🖨  Print"); self.rpt_print_btn.clicked.connect(self._rpt_print_session)
        # Opening float, count and variance (only shown when cash drawer tracking applies)
        self.rpt_cash_btn    = self._outline_btn("💵  Cash"); self.rpt_cash_btn.clicked.connect(self._rpt_cash_dialog)
        for wdg in (self.rpt_prev_btn, self.rpt_next_btn): hb.addWidget(wdg)
        hb.addWidget(self.rpt_session_header); hb.addWidget(self.rpt_back_btn); hb.addStretch()
        for wdg in (self.rpt_history_btn, self.rpt_refresh_btn, self.rpt_cash_btn, self.rpt_close_btn,
                    self.rpt_open_btn, self.rpt_print_btn):
            hb.addWidget(wdg)
        rl.addLayout(hb)

        self.rpt_dashboard = SessionDashboard()
        rl.addWidget(self.rpt_dashboard, stretch=1)
        lay.addWidget(left); lay.addWidget(right, stretch=1)

        self._rpt_all_cashiers = []
        self._rpt_selected_cashier_id = None
        self._rpt_selected_session_id = None
        self._rpt_viewing_history = False
        self._rpt_token = 0
        self._rpt_loader = None
        self._rpt_update_buttons(None)
        self._rpt_load_cashiers()
        return w

    # -- cashier list --------------------------------------------------------

    def _rpt_load_cashiers(self):
        from core.db_users import get_users
        self._rpt_all_cashiers = get_users()   # all roles
        self._rpt_fill_cashier_list(self._rpt_all_cashiers)

    # what each role is called in the list, and its colour: the list holds every kind of user
    _RPT_ROLE_TAGS = {"cashier": ("CASHIER", GREEN), "supervisor": ("SUPERVISOR", BLUE),
                      "manager": ("MANAGER", AMBER_DARK)}

    def _rpt_fill_cashier_list(self, cashiers):
        self.rpt_cashier_list.setRowCount(0)
        for i, c in enumerate(cashiers):
            self.rpt_cashier_list.insertRow(i); self.rpt_cashier_list.setRowHeight(i, 38)
            item = QTableWidgetItem(c["full_name"]); item.setData(Qt.ItemDataRole.UserRole, c["id"])
            item.setForeground(QColor(DARK_CARD)); self.rpt_cashier_list.setItem(i, 0, item)
            tag, color = self._RPT_ROLE_TAGS.get(c.get("role"), ((c.get("role") or "").upper(), MUTED))
            role = QTableWidgetItem(tag)
            role.setForeground(QColor(color))
            f = role.font(); f.setBold(True); f.setPointSizeF(max(7.0, f.pointSizeF() - 1.5)); role.setFont(f)
            self.rpt_cashier_list.setItem(i, 1, role)

    def _rpt_filter_cashiers(self, text):
        t = (text or "").strip().lower()
        f = [c for c in self._rpt_all_cashiers
             if t in c["full_name"].lower() or t in (c.get("role") or "").lower()
             or t in (c.get("username") or "").lower()] if t else self._rpt_all_cashiers
        self._rpt_fill_cashier_list(f)

    def _rpt_reload_users(self):
        """The refresh button beside the search: re-read the users (one may have been added or renamed)
        and keep the search text and the highlighted user."""
        from core.db_users import get_users
        keep = self._rpt_selected_cashier_id
        self._rpt_all_cashiers = get_users()
        self.rpt_cashier_list.blockSignals(True)
        self.rpt_cashier_list.selectionModel().blockSignals(True)
        try:
            self._rpt_filter_cashiers(self.rpt_cashier_search.text())
            for r in range(self.rpt_cashier_list.rowCount()):
                if self.rpt_cashier_list.item(r, 0).data(Qt.ItemDataRole.UserRole) == keep:
                    self.rpt_cashier_list.selectRow(r)
                    break
        finally:
            self.rpt_cashier_list.selectionModel().blockSignals(False)
            self.rpt_cashier_list.blockSignals(False)

    def _rpt_on_cashier_selected(self):
        row = self.rpt_cashier_list.currentRow()
        if row < 0: return
        item = self.rpt_cashier_list.item(row, 0)
        if not item: return
        self._rpt_selected_cashier_id = item.data(Qt.ItemDataRole.UserRole)
        self._rpt_cashier_name = item.text()
        self._rpt_viewing_history = False
        self._rpt_show_session(self._rpt_current_session_id())

    # -- which session is showing --------------------------------------------

    def _rpt_current_session_id(self):
        """Open session if the cashier has one, otherwise their latest."""
        from core.db_users import get_latest_session
        s = get_latest_session(self._rpt_selected_cashier_id)
        return s["id"] if s else None

    def _rpt_show_session(self, session_id):
        """Point the dashboard at a session and load its numbers off-thread."""
        from core.db_users import get_session_by_id
        from ui.shared.session_dashboard import DashboardLoader
        self._rpt_selected_session_id = session_id
        session = get_session_by_id(session_id) if session_id else None
        self._rpt_update_buttons(session)
        if not session:
            self.rpt_dashboard.clear()
            return
        self._rpt_token += 1
        loader = DashboardLoader(self._rpt_token, session_id, self)
        loader.loaded.connect(self._rpt_on_loaded)
        loader.failed.connect(lambda tok, msg: tok == self._rpt_token and self.rpt_dashboard.show_error(msg))
        loader.finished.connect(loader.deleteLater)
        self._rpt_loader = loader
        loader.start()

    def _rpt_on_loaded(self, token, session_id, data):
        if token != self._rpt_token:      # a newer request replaced this one
            return
        self.rpt_dashboard.show_data(data)

    def _rpt_update_buttons(self, session):
        has_cashier = self._rpt_selected_cashier_id is not None
        is_open = bool(session and session["status"] == "open")
        if session:
            state = "Active" if is_open else "Closed"
            color = GREEN if is_open else MUTED
            from core.cash_drawer import count_enabled
            pending = (not is_open and session.get("float_amount") is not None
                       and session.get("counted_cash") is None and count_enabled())
            from core.db_users import session_label
            self.rpt_session_header.setText(
                f"Session {session_label(session)}  ·  <span style='color:{color}'>{state}</span>"
                f"  ·  opened {str(session['opened_at'])[:16]}"
                + ("  ·  <span style='color:#8a5510'>Count pending</span>" if pending else ""))
        else:
            self.rpt_session_header.setText(
                "No sessions yet for this cashier" if has_cashier else "Select a cashier")
        # Close only for an open session; Open only when the cashier has none.
        self.rpt_close_btn.setVisible(is_open)
        self.rpt_open_btn.setVisible(has_cashier and not is_open and not self._rpt_viewing_history)
        self.rpt_print_btn.setEnabled(session is not None)
        self.rpt_cash_btn.setVisible(bool(session))
        self.rpt_history_btn.setEnabled(has_cashier)
        self.rpt_refresh_btn.setEnabled(has_cashier)
        self.rpt_back_btn.setVisible(self._rpt_viewing_history)
        self.rpt_prev_btn.setEnabled(session is not None)
        self.rpt_next_btn.setEnabled(session is not None)

    def _rpt_step(self, direction):
        """direction +1 = older session, -1 = newer."""
        from core.db_users import get_sessions_page
        cur = self._rpt_selected_session_id
        if not cur or self._rpt_selected_cashier_id is None: return
        ids = [s["id"] for s in get_sessions_page(self._rpt_selected_cashier_id, 500)]
        if cur not in ids: return
        i = ids.index(cur) + direction
        if 0 <= i < len(ids):
            self._rpt_viewing_history = i != 0
            self._rpt_show_session(ids[i])

    def _rpt_office_refunds(self):
        from ui.shared.office_refunds_dialog import OfficeRefundsDialog
        OfficeRefundsDialog(self, self._input_style(), self._table_style()).exec()

    def _rpt_open_history(self):
        from ui.shared.session_dashboard import SessionHistoryDialog
        if self._rpt_selected_cashier_id is None: return
        dlg = SessionHistoryDialog(self._rpt_selected_cashier_id,
                                   getattr(self, "_rpt_cashier_name", ""),
                                   self._input_style(), self._table_style(), self)
        if dlg.exec() and dlg.selected_id:
            self._rpt_viewing_history = dlg.selected_id != self._rpt_current_session_id()
            self._rpt_show_session(dlg.selected_id)

    def _rpt_back_to_current(self):
        self._rpt_viewing_history = False
        self._rpt_show_session(self._rpt_current_session_id())

    def _rpt_refresh(self):
        if self._rpt_selected_cashier_id is None: return
        sid = self._rpt_selected_session_id if self._rpt_viewing_history else self._rpt_current_session_id()
        self._rpt_show_session(sid)

    def _rpt_open_session(self):
        if not self._rpt_selected_cashier_id: return
        # Block if cashier already has an open session
        if has_open_session(self._rpt_selected_cashier_id):
            QMessageBox.warning(self, "Session Already Open",
                "This cashier already has an open session.\n"
                "Close it before opening a new one.")
            return
        float_amount = None                      # None = the standard float (0 = no float)
        from core.cash_drawer import standard_float
        if standard_float() > 0:
            from ui.shared.cash_drawer_dialogs import OpenFloatDialog
            dlg = OpenFloatDialog(self, getattr(self, "_rpt_cashier_name", ""))
            if dlg.exec() != QDialog.DialogCode.Accepted:
                return
            float_amount = dlg.float_amount
        session_id = open_session(self._rpt_selected_cashier_id, opened_by=self.user["id"],
                                  float_amount=float_amount)
        # Broadcast so waiting cashier window can activate
        from PyQt6.QtWidgets import QApplication
        app = QApplication.instance()
        if hasattr(app, "session_opened"):
            app.session_opened.emit(self._rpt_selected_cashier_id)
        self._rpt_refresh()

    def _rpt_close_session(self):
        if not self._rpt_selected_session_id: return
        reply = QMessageBox.question(self, "Close Session",
            "Close this cashier session?\n\n"
            "The cashier will be notified and logged out after their next sale.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        if reply != QMessageBox.StandardButton.Yes:
            return
        st = session_totals(self._rpt_selected_session_id)
        closed = close_session(self._rpt_selected_session_id,
                               st.get("total_sales", 0),
                               closed_by=self.user["id"])
        if closed:
            # Broadcast to any open cashier window via the app instance
            from PyQt6.QtWidgets import QApplication
            app = QApplication.instance()
            if hasattr(app, "session_closed"):
                app.session_closed.emit(self._rpt_selected_session_id)
            self._rpt_refresh()
            # Cash drawer: the drawer is counted when the shift ends, so offer the count now.
            # Closing the dialog leaves it pending; it can be entered later from the Cash button.
            fresh = get_session_by_id(self._rpt_selected_session_id)
            from core.cash_drawer import count_by
            # With cashier counting, the till asks the cashier; nothing is shown here first.
            if fresh and fresh.get("float_amount") is not None and count_by() == "supervisor":
                self._rpt_cash_dialog(focus_count=True)
            return
        self._rpt_refresh()

    def _rpt_cash_dialog(self, _checked=False, focus_count=False):
        """Float, count and variance for the session on screen."""
        if not self._rpt_selected_session_id: return
        from ui.shared.cash_drawer_dialogs import CashDrawerDialog
        dlg = CashDrawerDialog(self, self._rpt_selected_session_id, self.user, focus_count=focus_count)
        dlg.exec()
        if dlg.changed:
            self._rpt_refresh()

    def _rpt_print_session(self):
        if not self._rpt_selected_session_id: return
        from core.db_users import get_session_by_id
        session = get_session_by_id(self._rpt_selected_session_id)
        if not session: return

        # ── Print options dialog ──────────────────────────────────────
        dlg = QDialog(self)
        dlg.setWindowTitle("Print Session Report")
        dlg.setMinimumWidth(520)
        dlg.setStyleSheet(f"background:{WHITE};")
        dl = QVBoxLayout(dlg); dl.setContentsMargins(20, 16, 20, 16); dl.setSpacing(12)

        title = QLabel("Print Options")
        title.setStyleSheet(f"color:{DARK_CARD};font-size:14px;font-weight:700;")
        dl.addWidget(title)

        # Report type
        type_lbl = QLabel("Report Type")
        type_lbl.setStyleSheet(f"color:{MUTED};font-size:10px;font-weight:700;letter-spacing:1px;")
        dl.addWidget(type_lbl)

        from PyQt6.QtWidgets import QButtonGroup
        full_rb    = QRadioButton("Full Z-Report  (all items, product totals, group totals, GCT, discounts, voids)")
        products_rb= QRadioButton("Product Summary  (qty and $ sold per product, no per-receipt detail)")
        summary_rb = QRadioButton("Summary Only  (totals, group totals, GCT, discounts, voids)")
        full_rb.setChecked(True)
        btn_group = QButtonGroup(dlg)
        btn_group.addButton(full_rb)
        btn_group.addButton(products_rb)
        btn_group.addButton(summary_rb)
        rb_style = (
            f"QRadioButton{{color:{DARK_CARD};font-size:12px;spacing:8px;outline:none;}}"
            f"QRadioButton::indicator{{width:16px;height:16px;border-radius:8px;"
            f"border:2px solid {BORDER};background:white;}}"
            f"QRadioButton::indicator:hover{{border:2px solid {AMBER};}}"
            f"QRadioButton::indicator:checked{{border:2px solid {AMBER};"
            f"background:{AMBER};}}"
            f"QRadioButton::indicator:checked:hover{{border:2px solid {AMBER_DARK};"
            f"background:{AMBER_DARK};}}"
            f"QRadioButton::indicator:disabled{{background:{BORDER_LIGHT};border-color:{BORDER_LIGHT};}}"
            f"QRadioButton:disabled{{color:{MUTED};}}"
        )
        for rb in (full_rb, products_rb, summary_rb):
            rb.setStyleSheet(rb_style)
            rb.setCursor(Qt.CursorShape.PointingHandCursor)
            rb.setMinimumWidth(480)
        dl.addWidget(full_rb)
        dl.addWidget(products_rb)
        dl.addWidget(summary_rb)

        # Copies
        copies_row = QHBoxLayout()
        copies_lbl = QLabel("Copies:")
        copies_lbl.setStyleSheet(f"color:{DARK_CARD};font-size:12px;")
        copies_spin = QSpinBox(); copies_spin.setMinimum(1); copies_spin.setMaximum(5)
        copies_spin.setValue(1); copies_spin.setFixedHeight(30); copies_spin.setFixedWidth(60)
        copies_spin.setStyleSheet(self._input_style())
        copies_row.addWidget(copies_lbl); copies_row.addWidget(copies_spin); copies_row.addStretch()
        dl.addLayout(copies_row)

        # Divider
        div = QFrame(); div.setFrameShape(QFrame.Shape.HLine)
        div.setStyleSheet(f"background:{BORDER};max-height:1px;border:none;")
        dl.addWidget(div)

        # Buttons
        btn_row = QHBoxLayout(); btn_row.setSpacing(8)
        cancel_btn = QPushButton("Cancel"); cancel_btn.setFixedHeight(34)
        cancel_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        cancel_btn.setStyleSheet(
            f"QPushButton{{background:{DARK_CARD};color:white;border:none;"
            f"border-radius:7px;font-size:12px;padding:0 14px;outline:none;}}"
            f"QPushButton:hover{{background:#444;}}"
            f"QPushButton:pressed{{background:#222;}}"
        )
        cancel_btn.clicked.connect(dlg.reject)
        print_btn = QPushButton("🖨  Print"); print_btn.setFixedHeight(34)
        print_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        print_btn.setStyleSheet(self._accent_btn())
        print_btn.clicked.connect(dlg.accept)
        btn_row.addWidget(cancel_btn); btn_row.addWidget(print_btn, stretch=1)
        dl.addLayout(btn_row)

        if dlg.exec() != QDialog.DialogCode.Accepted:
            return

        if full_rb.isChecked():
            report_type = "full"
        elif products_rb.isChecked():
            report_type = "products"
        else:
            report_type = "summary"
        copies      = copies_spin.value()

        from utils.print_manager import print_session
        print_session(session, report_type=report_type, copies=copies, parent=self)

    # ================================================================
    # TRANSACTIONS TAB
    # ================================================================

    def _build_transactions_tab(self):
        w = QWidget(); w.setStyleSheet(f"background:{WARM_WHITE};")
        lay = QVBoxLayout(w); lay.setContentsMargins(8,8,8,8); lay.setSpacing(8)
        sr = QHBoxLayout(); sr.setSpacing(8)
        self.tx_search = QLineEdit()
        self.tx_search.setPlaceholderText("🔍  Receipt # or cashier…")
        self.tx_search.setClearButtonEnabled(True)
        # the list follows the typing, a moment after it stops
        self._tx_typing = QTimer(self)
        self._tx_typing.setSingleShot(True); self._tx_typing.setInterval(300)
        self._tx_typing.timeout.connect(self._tx_search_fn)
        self.tx_search.textChanged.connect(lambda _: self._tx_typing.start())
        self.tx_search.setFixedHeight(32); self.tx_search.setStyleSheet(self._input_style())
        self.tx_search.returnPressed.connect(self._tx_search_fn)
        self.tx_status_buttons = QButtonGroup(self)
        filters = QHBoxLayout(); filters.setSpacing(6)
        for i, name in enumerate(["All", "Completed", "Voided", "Refunded"]):
            b = QPushButton(name); b.setCheckable(True); b.setChecked(i == 0)
            b.setFixedHeight(32); b.setMinimumWidth(96)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setStyleSheet(
                "QPushButton{background:white;color:#0D0D0D;border:1px solid #C5C3B8;"
                "border-radius:8px;padding:0 10px;}"
                "QPushButton:checked{background:#FBEEDB;border:1px solid #EF9F27;font-weight:700;}")
            self.tx_status_buttons.addButton(b, i)
            filters.addWidget(b)
        self.tx_status_buttons.idClicked.connect(lambda _: self._tx_search_fn())
        self.tx_dates = DateFilterButton(days_with_sales)
        self.tx_dates.changed.connect(self._tx_search_fn)
        filters.addStretch(); filters.addWidget(self.tx_dates)
        refresh_btn = self._outline_btn("↻  Refresh"); refresh_btn.clicked.connect(self._tx_search_fn)
        self.tx_reprint_btn = self._outline_btn("🖨  Reprint")
        self.tx_reprint_btn.setEnabled(False); self.tx_reprint_btn.clicked.connect(self._tx_reprint)
        sr.addWidget(self.tx_search, stretch=1)
        sr.addWidget(refresh_btn); sr.addWidget(self.tx_reprint_btn)
        lay.addLayout(sr)
        lay.addLayout(filters)
        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setStyleSheet(f"QSplitter::handle{{background:{BORDER};width:1px;}}")
        left = QFrame(); left.setStyleSheet(f"background:{WHITE};border-radius:8px;border:1px solid {BORDER};")
        ll = QVBoxLayout(left); ll.setContentsMargins(0,0,0,0)
        self.tx_table = QTableWidget(); self.tx_table.setColumnCount(6)
        self.tx_table.setHorizontalHeaderLabels(["Receipt #","Cashier","Date","Time","Total","Status"])
        hh = self.tx_table.horizontalHeader()
        for c in range(6):
            hh.setSectionResizeMode(c, QHeaderView.ResizeMode.Stretch)
        self.tx_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.tx_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.tx_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.tx_table.verticalHeader().setVisible(False); self.tx_table.setShowGrid(False)
        self.tx_table.setStyleSheet(self._table_style())
        self.tx_table.itemClicked.connect(self._tx_on_row_selected_by_item)
        ll.addWidget(self.tx_table, stretch=1)

        # Pagination controls
        tx_pg_row = QHBoxLayout(); tx_pg_row.setSpacing(8)
        self._tx_pg_prev = self._outline_btn("← Prev"); self._tx_pg_prev.setFixedWidth(80)
        self._tx_pg_prev.clicked.connect(self._tx_prev_page)
        self._tx_pg_label = QLabel("Page 1 of 1")
        self._tx_pg_label.setStyleSheet(f"color:{MUTED};font-size:11px;border:none;")
        self._tx_pg_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._tx_pg_next = self._outline_btn("Next →"); self._tx_pg_next.setFixedWidth(80)
        self._tx_pg_next.clicked.connect(self._tx_next_page)
        tx_pg_row.addStretch()
        tx_pg_row.addWidget(self._tx_pg_prev)
        tx_pg_row.addWidget(self._tx_pg_label)
        tx_pg_row.addWidget(self._tx_pg_next)
        tx_pg_row.addStretch()
        ll.addLayout(tx_pg_row)

        right = QFrame()
        right.setStyleSheet(f"background:{WHITE};border-radius:8px;border:1px solid {BORDER};")
        rl = QVBoxLayout(right); rl.setContentsMargins(14,14,14,14); rl.setSpacing(6)
        self.tx_detail_title = QLabel("Select a transaction")
        self.tx_detail_title.setStyleSheet(f"color:{DARK_CARD};font-size:14px;font-weight:700;border:none;")
        self.tx_detail_meta = QLabel(""); self.tx_detail_meta.setStyleSheet(f"color:{LABEL_TEXT};font-size:12px;font-weight:500;border:none;"); self.tx_detail_meta.setWordWrap(True)
        sep = QFrame(); sep.setFrameShape(QFrame.Shape.HLine)
        # QFrame::HLine ignores the QSS `color` property (that only affects
        # text) and falls back to the native palette bevel line — setting
        # `background` instead is what actually renders the intended border
        # color, same fix already applied to separators elsewhere.
        sep.setStyleSheet(f"background:{BORDER};max-height:1px;border:none;")
        self.tx_items_table = QTableWidget(); self.tx_items_table.setColumnCount(4)
        self.tx_items_table.setHorizontalHeaderLabels(["Item","Qty","Price","Total"])
        hh2 = self.tx_items_table.horizontalHeader()
        for c in range(4): hh2.setSectionResizeMode(c, QHeaderView.ResizeMode.Stretch)
        self.tx_items_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.tx_items_table.verticalHeader().setVisible(False); self.tx_items_table.setShowGrid(False)
        self.tx_items_table.setStyleSheet(self._table_style())
        self.tx_footer = QLabel(""); self.tx_footer.setStyleSheet(f"color:{DARK_CARD};font-size:12px;font-weight:600;border:none;")
        self.tx_footer.setAlignment(Qt.AlignmentFlag.AlignRight); self.tx_footer.setWordWrap(True)
        rl.addWidget(self.tx_detail_title); rl.addWidget(self.tx_detail_meta)
        rl.addWidget(sep); rl.addWidget(self.tx_items_table, stretch=1); rl.addWidget(self.tx_footer)
        splitter.addWidget(left); splitter.addWidget(right)
        splitter.setStretchFactor(0, 1); splitter.setStretchFactor(1, 1)
        lay.addWidget(splitter, stretch=1)

        # Pagination state
        self._tx_pg_page     = 0
        self._tx_pg_per_page = 50
        self._tx_pg_search   = ""
        self._tx_pg_status   = ""
        self._tx_load(); return w

    def _tx_load(self, search="", status_filter=""):
        self._tx_pg_search = search
        self._tx_pg_status = status_filter
        date_from, date_to = self.tx_dates.range()
        wanted = search.lower()
        matching = [u["id"] for u in get_users()
                    if wanted and wanted in u["full_name"].lower()]
        choose = dict(search=search, status=status_filter or None,
                      date_from=date_from, date_to=date_to,
                      cashier_ids=matching, refunds_apart=True)
        total = count_receipts(**choose)
        pages = max(1, (total + self._tx_pg_per_page - 1) // self._tx_pg_per_page)
        self._tx_pg_page = min(self._tx_pg_page, pages - 1)
        receipts = get_receipts(
            **choose,
            limit=self._tx_pg_per_page,
            offset=self._tx_pg_page * self._tx_pg_per_page
        )
        part = part_refunded_ids([r["id"] for r in receipts if r["status"] == "completed"])
        self.tx_table.setRowCount(0)
        R = Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight
        C = Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignHCenter
        # AMBER_DARK as text measures ~3.7:1, under the 4.5:1 WCAG floor —
        # same failure pattern fixed elsewhere in this file.
        sc_map = {"completed":GREEN,"voided":RED,"refunded":AMBER_TEXT_ON_LIGHT}
        for i, r in enumerate(receipts):
            self.tx_table.insertRow(i); self.tx_table.setRowHeight(i, 38)
            num = QTableWidgetItem(r["receipt_number"]); num.setData(Qt.ItemDataRole.UserRole, r["id"])
            u = get_user_by_id(r["user_id"]); cname = u["full_name"] if u else f"#{r['user_id']}"
            dt = str(r["created_at"])
            self.tx_table.setItem(i, 0, num)
            self.tx_table.setItem(i, 1, QTableWidgetItem(cname))
            self.tx_table.setItem(i, 2, QTableWidgetItem(dt[:10]))
            self.tx_table.setItem(i, 3, QTableWidgetItem(dt[11:19]))
            tot = QTableWidgetItem(f"{format_currency(r['total'])}"); tot.setForeground(QColor(AMBER_TEXT_ON_LIGHT)); tot.setTextAlignment(R)
            self.tx_table.setItem(i, 4, tot)
            shown = "Part refunded" if r["id"] in part else r["status"].capitalize()
            sc = sc_map["refunded"] if r["id"] in part else sc_map.get(r["status"], MUTED)
            stat = QTableWidgetItem(shown); stat.setForeground(QColor(sc)); stat.setTextAlignment(C)
            self.tx_table.setItem(i, 5, stat)
        self._tx_pg_label.setText(f"Page {self._tx_pg_page + 1} of {pages}  ({total} transactions)")
        self._tx_pg_prev.setEnabled(self._tx_pg_page > 0)
        self._tx_pg_next.setEnabled(self._tx_pg_page < pages - 1)

    def _tx_prev_page(self):
        if self._tx_pg_page > 0:
            self._tx_pg_page -= 1
            self._tx_load(self._tx_pg_search, self._tx_pg_status)

    def _tx_next_page(self):
        self._tx_pg_page += 1
        self._tx_load(self._tx_pg_search, self._tx_pg_status)

    def _tx_search_fn(self):
        self._tx_pg_page = 0
        self._tx_typing.stop()
        status = ["", "completed", "voided", "refunded"][max(0, self.tx_status_buttons.checkedId())]
        self._tx_load(search=self.tx_search.text().strip(), status_filter=status)

    def _tx_on_row_selected_by_item(self, clicked_item):
        """Called when user clicks any cell — route to main handler."""
        self._tx_on_row_selected()

    def _tx_on_row_selected(self):
        row = self.tx_table.currentRow(); item = self.tx_table.item(row, 0)
        if not item: return
        receipt = get_receipt_by_id(item.data(Qt.ItemDataRole.UserRole))
        if not receipt: return
        u = get_user_by_id(receipt["user_id"]); cname = u["full_name"] if u else "—"
        self.tx_detail_title.setText(f"Receipt {receipt['receipt_number']}")
        self.tx_detail_meta.setText(f"Cashier: {cname}\nDate: {str(receipt['created_at'])[:16]}\nStatus: {receipt['status'].capitalize()}")
        items = receipt.get("items", [])
        self.tx_items_table.setRowCount(len(items))
        R = Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight
        for r, it in enumerate(items):
            self.tx_items_table.setItem(r, 0, QTableWidgetItem(it["product_name"]))
            qi = QTableWidgetItem(qty_unit(it["quantity"], it.get("unit"))); qi.setTextAlignment(Qt.AlignmentFlag.AlignCenter); self.tx_items_table.setItem(r, 1, qi)
            pi = QTableWidgetItem(f"{format_currency(it['unit_price'])}"); pi.setTextAlignment(R); self.tx_items_table.setItem(r, 2, pi)
            ti = QTableWidgetItem(f"{format_currency(it['line_total'])}"); ti.setForeground(QColor(GREEN)); ti.setTextAlignment(R); self.tx_items_table.setItem(r, 3, ti)
        self.tx_footer.setText(f"Subtotal: {format_currency(receipt['subtotal'])}  |  GCT: {format_currency(receipt['gct_amount'])}  |  <b>Total: {format_currency(receipt['total'])}</b>")
        self.tx_footer.setTextFormat(Qt.TextFormat.RichText)
        self.tx_reprint_btn.setEnabled(True)

    def _tx_reprint(self):
        row = self.tx_table.currentRow()
        item = self.tx_table.item(row, 0)
        if not item:
            return
        receipt_number = item.text()
        from utils.print_manager import reprint_receipt
        reprint_receipt(receipt_number, parent=self)

    # ================================================================
    # VOID / REFUND TAB
    # ================================================================

    def _build_void_tab(self):
        w = QWidget(); w.setStyleSheet(f"background:{WARM_WHITE};")
        lay = QVBoxLayout(w); lay.setContentsMargins(8,8,8,8); lay.setSpacing(8)

        # ── Search bar ─────────────────────────────────────────────────
        sr = QHBoxLayout(); sr.setSpacing(8)
        self.vr_search = QLineEdit()
        self.vr_search.setPlaceholderText("🔍  Receipt #, cashier or date (YYYY-MM-DD)…")
        self.vr_search.setFixedHeight(32); self.vr_search.setStyleSheet(self._input_style())
        self.vr_search.returnPressed.connect(self._vr_search_fn)
        self.vr_status_filter = QComboBox()
        self.vr_status_filter.addItems(["Completed Only", "All Statuses"])
        self.vr_status_filter.setFixedHeight(32); self.vr_status_filter.setFixedWidth(150)
        self.vr_status_filter.setStyleSheet(self._combo_style())
        search_btn = QPushButton("Search"); search_btn.setFixedHeight(32)
        search_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        search_btn.setStyleSheet(self._accent_btn()); search_btn.clicked.connect(self._vr_search_fn)
        refresh_btn = self._outline_btn("↻  Refresh"); refresh_btn.clicked.connect(self._vr_search_fn)
        sr.addWidget(self.vr_search, stretch=1); sr.addWidget(self.vr_status_filter)
        sr.addWidget(search_btn); sr.addWidget(refresh_btn)
        lay.addLayout(sr)

        # ── Splitter: left = receipts list, right = detail + actions ──
        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setStyleSheet(f"QSplitter::handle{{background:{BORDER};width:1px;}}")

        # Left — receipts table
        left = QFrame(); left.setStyleSheet(f"background:{WHITE};border-radius:8px;border:1px solid {BORDER};")
        ll = QVBoxLayout(left); ll.setContentsMargins(0,0,0,0)
        self.vr_table = QTableWidget(); self.vr_table.setColumnCount(6)
        self.vr_table.setHorizontalHeaderLabels(["Receipt #","Cashier","Date","Time","Total","Status"])
        hh = self.vr_table.horizontalHeader()
        for c in range(6): hh.setSectionResizeMode(c, QHeaderView.ResizeMode.Stretch)
        self.vr_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.vr_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.vr_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.vr_table.verticalHeader().setVisible(False); self.vr_table.setShowGrid(False)
        self.vr_table.setStyleSheet(self._table_style())
        self.vr_table.itemClicked.connect(lambda _: self._vr_on_row_selected())
        ll.addWidget(self.vr_table, stretch=1)

        # Pagination
        vr_pg_row = QHBoxLayout(); vr_pg_row.setSpacing(8)
        self._vr_pg_prev = self._outline_btn("← Prev"); self._vr_pg_prev.setFixedWidth(80)
        self._vr_pg_prev.clicked.connect(self._vr_prev_page)
        self._vr_pg_label = QLabel("Page 1 of 1")
        self._vr_pg_label.setStyleSheet(f"color:{MUTED};font-size:11px;border:none;")
        self._vr_pg_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._vr_pg_next = self._outline_btn("Next →"); self._vr_pg_next.setFixedWidth(80)
        self._vr_pg_next.clicked.connect(self._vr_next_page)
        vr_pg_row.addStretch()
        vr_pg_row.addWidget(self._vr_pg_prev); vr_pg_row.addWidget(self._vr_pg_label); vr_pg_row.addWidget(self._vr_pg_next)
        vr_pg_row.addStretch()
        ll.addLayout(vr_pg_row)

        # Right — detail + actions panel
        right = QFrame()
        right.setStyleSheet(f"background:{WHITE};border-radius:8px;border:1px solid {BORDER};")
        rl = QVBoxLayout(right); rl.setContentsMargins(14,14,14,14); rl.setSpacing(8)

        self.vr_receipt_title = QLabel("Select a receipt")
        self.vr_receipt_title.setStyleSheet(f"color:{DARK_CARD};font-size:14px;font-weight:700;border:none;")
        self.vr_receipt_meta  = QLabel("")
        self.vr_receipt_meta.setStyleSheet(f"color:{LABEL_TEXT};font-size:12px;font-weight:500;border:none;")
        self.vr_receipt_meta.setWordWrap(True)
        sep = QFrame(); sep.setFrameShape(QFrame.Shape.HLine)
        sep.setStyleSheet(f"background:{BORDER};max-height:1px;border:none;")

        # Items table with checkboxes for partial refund
        self.vr_items_table = QTableWidget(); self.vr_items_table.setColumnCount(5)
        self.vr_items_table.setHorizontalHeaderLabels(["Item","Sold Qty","Refund Qty","Price","Line Refund"])
        hh2 = self.vr_items_table.horizontalHeader()
        hh2.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        for c in [1,2,3,4]: hh2.setSectionResizeMode(c, QHeaderView.ResizeMode.Stretch)
        self.vr_items_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.vr_items_table.verticalHeader().setVisible(False); self.vr_items_table.setShowGrid(False)
        self.vr_items_table.setStyleSheet(self._table_style())

        self.vr_totals = QLabel("")
        self.vr_totals.setStyleSheet(f"color:{DARK_CARD};font-size:12px;font-weight:600;border:none;")
        self.vr_totals.setAlignment(Qt.AlignmentFlag.AlignRight)

        # Refund mode
        mode_row = QHBoxLayout(); mode_row.setSpacing(8)
        mode_lbl = QLabel("Mode:")
        mode_lbl.setStyleSheet(f"color:{LABEL_TEXT};font-size:12px;border:none;")
        mode_row.addWidget(mode_lbl)
        self.vr_refund_mode = QComboBox()
        self.vr_refund_mode.addItems(["Choose items", "Full refund"])
        self.vr_refund_mode.setFixedHeight(30); self.vr_refund_mode.setStyleSheet(self._combo_style())
        self.vr_refund_mode.currentIndexChanged.connect(self._vr_on_mode_changed)
        mode_row.addWidget(self.vr_refund_mode, stretch=1)

        # Reason input
        self.vr_reason = QLineEdit()
        self.vr_reason.setPlaceholderText("Reason (required)…")
        self.vr_reason.setFixedHeight(30); self.vr_reason.setStyleSheet(self._input_style())
        self.vr_reason.textChanged.connect(self._vr_update_buttons)

        # Selected amount label (for partial)
        self.vr_amount_lbl = QLabel("")
        self.vr_amount_lbl.setStyleSheet(f"color:{AMBER_TEXT_ON_LIGHT};font-size:12px;font-weight:600;border:none;")
        self.vr_amount_lbl.setAlignment(Qt.AlignmentFlag.AlignRight)

        # Status banner
        self.vr_status_banner = QLabel("")
        self.vr_status_banner.setVisible(False)
        self.vr_status_banner.setWordWrap(True)

        # Action buttons
        btn_row = QHBoxLayout(); btn_row.setSpacing(8)
        self.vr_void_btn = QPushButton("↩  Void Transaction"); self.vr_void_btn.setFixedHeight(34)
        self.vr_void_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.vr_void_btn.setStyleSheet(
            f"QPushButton{{background:{RED};color:white;border:none;border-radius:7px;"
            f"font-size:12px;font-weight:700;outline:none;}}"
            f"QPushButton:hover{{background:#7A1E1E;}}"
            f"QPushButton:pressed{{background:#5E1717;}}"
            f"QPushButton:disabled{{background:{MUTED};color:white;}}"
        )
        self.vr_void_btn.setEnabled(False); self.vr_void_btn.clicked.connect(self._vr_do_void)
        self.vr_refund_btn = QPushButton("↩  Issue Refund"); self.vr_refund_btn.setFixedHeight(34)
        self.vr_refund_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        # White text on AMBER measured ~2.2:1 — same failure pattern found
        # and fixed throughout the app. Dark text clears ~9.6:1.
        self.vr_refund_btn.setStyleSheet(
            f"QPushButton{{background:{AMBER};color:{DARK};border:none;border-radius:7px;"
            f"font-size:12px;font-weight:700;outline:none;}}"
            f"QPushButton:hover{{background:{AMBER_DARK};color:{DARK};}}"
            f"QPushButton:pressed{{background:{AMBER_DARK};color:{DARK};}}"
            f"QPushButton:disabled{{background:{MUTED};color:white;}}"
        )
        self.vr_refund_btn.setEnabled(False); self.vr_refund_btn.clicked.connect(self._vr_do_refund)
        btn_row.addWidget(self.vr_void_btn, stretch=1); btn_row.addWidget(self.vr_refund_btn, stretch=1)

        rl.addWidget(self.vr_receipt_title)
        rl.addWidget(self.vr_receipt_meta)
        rl.addWidget(sep)
        rl.addWidget(self.vr_items_table, stretch=1)
        rl.addWidget(self.vr_totals)
        rl.addLayout(mode_row)
        rl.addWidget(self.vr_reason)
        rl.addWidget(self.vr_amount_lbl)
        rl.addWidget(self.vr_status_banner)
        rl.addLayout(btn_row)

        splitter.addWidget(left); splitter.addWidget(right)
        splitter.setStretchFactor(0, 1); splitter.setStretchFactor(1, 1)
        lay.addWidget(splitter, stretch=1)

        self._vr_selected_tx_id     = None
        self._vr_selected_tx_status = None
        self._vr_items_data         = []
        self._vr_pg_page            = 0
        self._vr_pg_per_page        = 50
        self._vr_pg_search          = ""
        self._vr_pg_status          = "completed"
        self._vr_load()
        return w

    def _vr_load(self, search="", status_filter="completed"):
        self._vr_pg_search = search
        self._vr_pg_status = status_filter
        sf = None if status_filter == "" else status_filter
        total = count_receipts(search=search, status=sf)
        pages = max(1, (total + self._vr_pg_per_page - 1) // self._vr_pg_per_page)
        self._vr_pg_page = min(self._vr_pg_page, pages - 1)
        receipts = get_receipts(
            search=search, status=sf,
            limit=self._vr_pg_per_page,
            offset=self._vr_pg_page * self._vr_pg_per_page
        )
        self.vr_table.setRowCount(0)
        R = Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight
        C = Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignHCenter
        # AMBER_DARK as text measures ~3.7:1, under the 4.5:1 WCAG floor —
        # same failure pattern fixed elsewhere in this file.
        sc_map = {"completed":GREEN,"voided":RED,"refunded":AMBER_TEXT_ON_LIGHT}
        for i, r in enumerate(receipts):
            self.vr_table.insertRow(i); self.vr_table.setRowHeight(i, 38)
            num = QTableWidgetItem(r["receipt_number"]); num.setData(Qt.ItemDataRole.UserRole, r["id"])
            u = get_user_by_id(r["user_id"]); cname = u["full_name"] if u else "—"
            dt = str(r["created_at"])
            self.vr_table.setItem(i, 0, num); self.vr_table.setItem(i, 1, QTableWidgetItem(cname))
            self.vr_table.setItem(i, 2, QTableWidgetItem(dt[:10])); self.vr_table.setItem(i, 3, QTableWidgetItem(dt[11:19]))
            tot = QTableWidgetItem(f"{format_currency(r['total'])}"); tot.setForeground(QColor(AMBER_TEXT_ON_LIGHT)); tot.setTextAlignment(R); self.vr_table.setItem(i, 4, tot)
            sc = sc_map.get(r["status"], MUTED); stat = QTableWidgetItem(r["status"].capitalize()); stat.setForeground(QColor(sc)); stat.setTextAlignment(C); self.vr_table.setItem(i, 5, stat)
        self._vr_pg_label.setText(f"Page {self._vr_pg_page + 1} of {pages}  ({total} receipts)")
        self._vr_pg_prev.setEnabled(self._vr_pg_page > 0)
        self._vr_pg_next.setEnabled(self._vr_pg_page < pages - 1)

    def _vr_prev_page(self):
        if self._vr_pg_page > 0:
            self._vr_pg_page -= 1
            self._vr_load(self._vr_pg_search, self._vr_pg_status)

    def _vr_next_page(self):
        self._vr_pg_page += 1
        self._vr_load(self._vr_pg_search, self._vr_pg_status)

    def _vr_search_fn(self):
        self._vr_pg_page = 0
        sf = "completed" if self.vr_status_filter.currentIndex()==0 else ""
        self._vr_load(search=self.vr_search.text().strip(), status_filter=sf)

    def _vr_on_row_selected(self):
        row = self.vr_table.currentRow(); item = self.vr_table.item(row, 0)
        if not item: return
        receipt = get_receipt_by_id(item.data(Qt.ItemDataRole.UserRole))
        if not receipt: return
        self._vr_selected_tx_id=receipt["id"]; self._vr_selected_tx_status=receipt["status"]; self._vr_items_data=receipt.get("items",[])
        u = get_user_by_id(receipt["user_id"]); cname = u["full_name"] if u else "—"
        self.vr_receipt_title.setText(f"Receipt {receipt['receipt_number']}")
        self.vr_receipt_meta.setText(f"Cashier: {cname}\nDate: {str(receipt['created_at'])[:16]}\nStatus: {receipt['status'].capitalize()}")
        self.vr_refund_mode.blockSignals(True)
        self.vr_refund_mode.setCurrentIndex(0)
        self.vr_refund_mode.blockSignals(False)
        is_partial = True
        self.vr_items_table.setRowCount(len(self._vr_items_data))
        R = Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight
        from core.db_checkout import get_remaining_refundable_qty
        for r, it in enumerate(self._vr_items_data):
            remaining = get_remaining_refundable_qty(it["id"])
            self.vr_items_table.setRowHeight(r, 38)
            self.vr_items_table.setItem(r, 0, QTableWidgetItem(it["product_name"]))
            sold = QTableWidgetItem(qty_unit(it["quantity"], it.get("unit"))); sold.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self.vr_items_table.setItem(r, 1, sold)

            # a sold quantity can be a decimal (3.5 kg), so a refund quantity can be too
            qty_spin = QtySpinBox(minimum=0, maximum=remaining, value=0)   # nothing picked until asked for
            qty_spin.setEnabled(is_partial and remaining > 0)
            # Explicit fixed height, comfortably inside the 38px row height
            # set above. Left unset, a QSpinBox's natural sizeHint (which
            # includes its up/down buttons) varies by platform/font metrics
            # and can exceed the row height, clipping the widget's bottom
            # edge — same issue and same fix as the cart's per-row qty
            # spinbox in cashier_window.py.
            qty_spin.setFixedHeight(30)
            qty_spin.setStyleSheet(self._input_style())
            if remaining == 0:
                qty_spin.setToolTip("Already fully refunded/voided — nothing left on this line.")
            qty_spin.valueChanged.connect(self._vr_update_selected_amount)
            self.vr_items_table.setCellWidget(r, 2, qty_spin)

            pi = QTableWidgetItem(f"{format_currency(it['unit_price'])}"); pi.setTextAlignment(R); self.vr_items_table.setItem(r, 3, pi)
            ti = QTableWidgetItem(f"{format_currency(it['line_total'])}"); ti.setForeground(QColor(GREEN)); ti.setTextAlignment(R)
            self.vr_items_table.setItem(r, 4, ti)  # updated live in _vr_update_selected_amount
        self.vr_totals.setText(f"Subtotal: {format_currency(receipt['subtotal'])}  |  GCT: {format_currency(receipt['gct_amount'])}  |  <b>Total: {format_currency(receipt['total'])}</b>")
        self.vr_totals.setTextFormat(Qt.TextFormat.RichText)
        self.vr_status_banner.setVisible(False); self.vr_reason.clear(); self._vr_update_buttons()
        self._vr_update_selected_amount()

    def _vr_on_mode_changed(self):
        is_partial = self.vr_refund_mode.currentIndex()==0
        from core.db_checkout import get_remaining_refundable_qty
        for r, it in enumerate(self._vr_items_data):
            spin = self.vr_items_table.cellWidget(r, 2)
            if not spin: continue
            remaining = get_remaining_refundable_qty(it["id"])
            spin.setEnabled(is_partial and remaining > 0)
            # Full refund asks for everything left; going back to choosing starts from nothing
            spin.setValue(0 if is_partial else remaining)
        self._vr_update_selected_amount()

    def _vr_update_selected_amount(self):
        if not self._vr_items_data:
            self.vr_amount_lbl.setText(""); return
        R = Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight
        total = 0.0
        for r, it in enumerate(self._vr_items_data):
            spin = self.vr_items_table.cellWidget(r, 2)
            qty = clean_qty(spin.value()) if spin else 0
            line_amount = refund_line_amount(it["id"], qty) if qty else 0.0
            total += line_amount
            cell = self.vr_items_table.item(r, 4)
            if cell:
                cell.setText(f"{format_currency(line_amount)}")
        self.vr_amount_lbl.setText(f"Refund total: {format_currency(total)}")

    def _vr_update_buttons(self):
        ok = self._vr_selected_tx_id is not None and self._vr_selected_tx_status=="completed" and bool(self.vr_reason.text().strip())
        self.vr_void_btn.setEnabled(ok); self.vr_refund_btn.setEnabled(ok)

    def _vr_do_void(self):
        reason = self.vr_reason.text().strip()
        if not reason: QMessageBox.warning(self, "Reason Required", "Please enter a reason."); return
        reply = QMessageBox.question(self, "Confirm Void", f"Void receipt #{self._vr_selected_tx_id}?\nReason: {reason}\n\nThis cannot be undone.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        if reply != QMessageBox.StandardButton.Yes: return
        try:
            voided = void_receipt(self._vr_selected_tx_id, self.user["id"], reason)
        except ValueError as e:
            QMessageBox.warning(self, "Cannot Void", str(e))
            self._vr_on_row_selected()
            return
        if voided:
            # The void is recorded. Nothing below may crash the window or make it
            # look like the void didn't happen — report problems instead.
            # Put stock back for all items in the voided receipt (one transaction).
            stock_msg = self._vr_restore_stock(
                [(it.get("product_id"), it["quantity"], it.get("product_name", ""))
                 for it in (self._vr_items_data or [])], "void")
            # Print void notice
            try:
                receipt = get_receipt_by_id(self._vr_selected_tx_id)
                if receipt:
                    from core.db_checkout import get_refunds_for_receipt
                    refunds = get_refunds_for_receipt(receipt["id"])
                    refund  = refunds[0] if refunds else {"reason": reason}
                    from utils.print_manager import print_void
                    print_void(receipt, refund, voided_by_user=self.user, parent=self)
            except Exception as e:
                print(f"[Void] Notice not printed for receipt #{self._vr_selected_tx_id}: {e}")
            self._vr_selected_tx_status="voided"; self.vr_void_btn.setEnabled(False); self.vr_refund_btn.setEnabled(False)
            self.vr_status_banner.setText(f"✓  Receipt #{self._vr_selected_tx_id} voided."); self.vr_status_banner.setStyleSheet(f"color:{RED};font-size:12px;font-weight:600;border:none;"); self.vr_status_banner.setVisible(True)
            self._vr_search_fn()
            if stock_msg:
                QMessageBox.warning(self, "Stock Not Updated", stock_msg)
        else: QMessageBox.critical(self, "Failed", "Could not void this receipt.")

    def _vr_do_refund(self):
        reason = self.vr_reason.text().strip()
        if not reason: QMessageBox.warning(self, "Reason Required", "Please enter a reason."); return
        is_partial = self.vr_refund_mode.currentIndex()==0
        items = []
        amount = 0.0
        for r, it in enumerate(self._vr_items_data):
            spin = self.vr_items_table.cellWidget(r, 2)
            qty = clean_qty(spin.value()) if spin else 0
            if qty > 0:
                items.append({"receipt_item_id": it["id"], "quantity": qty})
                amount += refund_line_amount(it["id"], qty)
        if not items: QMessageBox.warning(self, "No Items", "Select at least one item with a refund quantity."); return
        mode = "Partial" if is_partial else "Full"
        reply = QMessageBox.question(self, f"Confirm {mode} Refund", f"{mode} refund — {format_currency(amount)}\nReason: {reason}\n\nThis cannot be undone.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        if reply != QMessageBox.StandardButton.Yes: return
        rtype = "partial" if is_partial else "full"
        shift = self._vr_pick_shift()
        if shift is None: return
        try:
            ok = refund_receipt(self._vr_selected_tx_id, self.user["id"], reason, items, refund_type=rtype,
                                paid_session_id=shift)
        except (ValueError, PermissionError) as e:
            # Reconciliation check caught an over-refund — e.g. two supervisors
            # working the same receipt at once. Surface it plainly and refresh
            # so the quantities shown reflect what's actually still refundable.
            QMessageBox.warning(self, "Cannot Process Refund", str(e))
            self._vr_on_row_selected()
            return
        if ok:
            # The refund is recorded. Nothing below may crash the window or make it
            # look like the refund didn't happen — report problems instead.
            # Put stock back for refunded items (using the quantities actually
            # submitted), in one transaction.
            by_id = {it["id"]: it for it in self._vr_items_data}
            stock_lines = []
            for entry in items:
                src = by_id.get(entry["receipt_item_id"])
                if src and src.get("product_id"):
                    stock_lines.append((src["product_id"], entry["quantity"], src.get("product_name", "")))
            stock_msg = self._vr_restore_stock(stock_lines, "refund")
            # Print refund receipt
            try:
                receipt = get_receipt_by_id(self._vr_selected_tx_id)
                if receipt:
                    from core.db_checkout import get_refunds_for_receipt
                    refunds = get_refunds_for_receipt(receipt["id"])
                    refund_rec = refunds[0] if refunds else {"reason": reason, "amount": amount, "refund_type": rtype}
                    from utils.print_manager import print_refund
                    print_refund(receipt, refund_rec, refunded_by_user=self.user, parent=self)
            except Exception as e:
                print(f"[Refund] Receipt not printed for #{self._vr_selected_tx_id}: {e}")
            self.vr_void_btn.setEnabled(False); self.vr_refund_btn.setEnabled(False)
            self.vr_status_banner.setText(f"✓  {mode} refund of {format_currency(amount)} issued."); self.vr_status_banner.setStyleSheet(f"color:{AMBER_TEXT_ON_LIGHT};font-size:12px;font-weight:600;border:none;"); self.vr_status_banner.setVisible(True)
            self._vr_search_fn()
            if stock_msg:
                QMessageBox.warning(self, "Stock Not Updated", stock_msg)
        else: QMessageBox.critical(self, "Failed", "Could not process refund.")

    def _vr_pick_shift(self):
        """Who pays this refund: an open shift's id, or OFFICE_PAID. None = stop."""
        from core.db_checkout import OFFICE_PAID, may_refund_from_office
        from core.db_users import session_label
        shifts = get_sessions(status="open")
        ids    = [s["id"] for s in shifts]
        labels = [f"{s['full_name']}  ·  {session_label(s)}" for s in shifts]
        if may_refund_from_office(self.user["id"]):
            ids.append(OFFICE_PAID); labels.append("Office / safe (no drawer)")
        if not ids:
            QMessageBox.warning(self, "No Open Shift",
                "A refund is paid by an open shift, and none is open.\nOpen a shift first, or ask "
                "a manager to refund from the office.")
            return None
        choice, ok = QInputDialog.getItem(
            self, "Refund Paid From", "Where is the refund money coming from?", labels, 0, False)
        return ids[labels.index(choice)] if ok else None

    def _vr_restore_stock(self, lines: list, what: str):
        """Put stock back after a void/refund that is ALREADY recorded.

        lines — [(product_id, qty, product_name), ...]. All lines are restored in
        one transaction (all or none). Returns None on success / when stock
        tracking is off, or a message telling the supervisor exactly what to add
        back by hand if it failed. Never raises: the void/refund has already
        happened, so a stock error must not crash the screen or look like it
        didn't go through."""
        from core.db_config import get_bool
        lines = [(pid, q, n) for pid, q, n in lines if pid]
        try:
            if not lines or not get_bool("stock_tracking", False):
                return None
            from core.db_products import increment_stock_batch
            increment_stock_batch([(pid, q) for pid, q, _n in lines])
            return None
        except Exception as e:
            print(f"[{what.title()}] Stock not restored: {e}")
            shown = "\n".join(f"  •  {n or 'Product #' + str(pid)}  ×  {q}"
                              for pid, q, n in lines[:8])
            more  = f"\n  …and {len(lines) - 8} more" if len(lines) > 8 else ""
            return (f"The {what} WAS recorded, but stock levels could not be updated "
                    f"({e}).\n\nPlease add these back in the Stock tab:\n{shown}{more}")

    # ================================================================
    # QUICK KEYS TAB
    # ================================================================

    def _build_stock_tab(self):
        from ui.supervisor.stock_tab import StockTab
        return StockTab(self.user, parent=self)

    def _build_item_groups_tab(self):
        from ui.supervisor.item_groups_tab import ItemGroupsTab
        return ItemGroupsTab(self.user, parent=self)

    def _build_price_tag_tab(self):
        from ui.supervisor.price_tag_tab import PriceTagTab
        return PriceTagTab(self.user, parent=self)

    def _build_quickkeys_tab(self):
        from ui.shared.searchable_product_combo import SearchableProductCombo
        w = QWidget(); w.setStyleSheet(f"background:{WARM_WHITE};")
        lay = QVBoxLayout(w); lay.setContentsMargins(20,20,20,20); lay.setSpacing(10)
        hint = QLabel("Assign a product to each F-key (F1–F8). Type a product name or barcode to search — select from the results.")
        hint.setStyleSheet(f"color:{LABEL_TEXT};font-size:12px;"); lay.addWidget(hint)
        self._qk_widgets = []
        for k in get_quick_keys():
            row = QHBoxLayout(); row.setSpacing(10)
            badge = QLabel(f"F{k['slot']}"); badge.setFixedSize(40,32); badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
            badge.setStyleSheet(f"background:{DARK_CARD};color:{AMBER};border-radius:6px;font-size:11px;font-weight:700;")
            # Same picker used for case-linking elsewhere in the app — searches
            # barcode AND name (and group names) server-side, matching every
            # other search bar. Unlike the case-linking use, Quick Keys can
            # assign ANY sellable product (cases, variant-group members
            # included) and should show the customer-facing selling price,
            # not wholesale cost.
            sw = SearchableProductCombo(
                none_label="— No product assigned —", show_price=True,
                price_field="effective_selling_price",
                exclude_cases=False, exclude_variant_members=False,
            )
            if k.get("product_id"):
                sw.set_value(k["product_id"])
            sw.setProperty("slot", k["slot"])
            row.addWidget(badge); row.addWidget(sw, stretch=1)
            lay.addLayout(row); self._qk_widgets.append(sw)
        lay.addStretch()
        save_btn = QPushButton("💾  Save Quick Keys"); save_btn.setFixedHeight(42)
        save_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        save_btn.setStyleSheet(self._accent_btn()); save_btn.clicked.connect(self._qk_save); lay.addWidget(save_btn)
        self._qk_clean = self._qk_state()
        return w

    def _qk_state(self) -> list:
        return [sw.selected_id() for sw in self._qk_widgets]

    def _unsaved_sections(self) -> list[str]:
        """Names of tabs holding edits that were never saved (checked on logout)."""
        out = []
        if hasattr(self, "_qk_clean") and self._qk_state() != self._qk_clean:
            out.append("Quick Keys")
        if self._lazy.is_built("printersetup") and self._lazy.page("printersetup").is_dirty():
            out.append("Printer Setup")
        return out

    def _qk_save(self):
        assignments = [
            {"slot": sw.property("slot"), "product_id": sw.selected_id()}
            for sw in self._qk_widgets
        ]
        save_quick_keys(assignments)
        self._qk_clean = self._qk_state()
        QMessageBox.information(self, "Saved", "Quick keys saved successfully.")

    # ================================================================
    # CLOCK + LOGOUT
    # ================================================================

    def _start_clock(self):
        t = QTimer(self); t.timeout.connect(self._tick); t.start(1000); self._tick()

    def _tick(self):
        n = QDateTime.currentDateTime()
        self._clock.setText(n.toString("dd MMM yyyy") + "   " + n.toString("hh:mm:ss AP"))

    def _handle_logout(self):
        unsaved = self._unsaved_sections()
        if unsaved:
            title = "Unsaved Changes"
            msg = (f"You have unsaved changes in: {', '.join(unsaved)}.\n\n"
                   "Logging out will discard them. Log out anyway?")
            default = QMessageBox.StandardButton.No
        else:
            title, msg = "Logout", "Are you sure you want to logout?"
            default = QMessageBox.StandardButton.NoButton
        reply = QMessageBox.question(self, title, msg,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, default)
        if reply == QMessageBox.StandardButton.Yes:
            self._on_logout_confirmed()
            self.logout_requested.emit(); self.force_close()

    def _on_logout_confirmed(self):
        """Runs once the user has confirmed logging out (manager and supervisor):
        start a background backup if switched on."""
        try:
            from core import backup as bk
            if bk.load_settings()["on_manager_logout"]:
                bk.run_async("logout")
        except Exception:
            pass                       # a backup problem must never block logging out

    def _build_printer_setup_tab(self):
        from ui.shared.printer_setup_tab import PrinterSetupTab
        return PrinterSetupTab(self)

    def _build_backup_tab(self):
        # Supervisors get the limited view (status, history, Back up now, Test);
        # managers get everything. See BackupTab(limited=...).
        from ui.manager.backup_tab import BackupTab
        return BackupTab(self.user, limited=self.user.get("role") != "manager")

    # ================================================================
    # STYLE HELPERS
    # ================================================================

    def _table_style(self):
        return f"""
            QTableWidget{{background:{WHITE};border:none;font-size:12px;color:{DARK_CARD};}}
            QTableWidget::item{{padding:6px 8px;border-bottom:1px solid {BORDER_LIGHT};}}
            QTableWidget::item:hover{{background:{AMBER_LIGHTEST};}}
            QTableWidget::item:selected{{background:{AMBER_BG};color:{DARK_CARD};}}
            QHeaderView::section{{background:{DARK};color:{AMBER};font-size:11px;
            font-weight:700;padding:6px 8px;border:none;border-right:1px solid {DARK_4};}}
            QScrollBar:vertical{{background:{WARM_WHITE};width:6px;border-radius:3px;}}
            QScrollBar::handle:vertical{{background:{BORDER};border-radius:3px;}}
        """

    def _input_style(self, accent=False):
        b = AMBER if accent else BORDER
        return (
            f"QLineEdit{{background:{WHITE};color:{DARK_CARD};border:1px solid {b};"
            f"border-radius:7px;padding:0 10px;font-size:12px;font-weight:400;outline:none;}}"
            f"QLineEdit:hover{{border-color:{AMBER_LIGHTEST if not accent else AMBER};}}"
            f"QLineEdit:focus{{border-color:{AMBER};background:#fffef9;}}"
            f"QLineEdit::placeholder{{color:{MUTED};}}"
            f"QLineEdit:disabled{{background:{BORDER_LIGHT};color:{MUTED};}}"
            f"QSpinBox, QDoubleSpinBox{{background:{WHITE};color:{DARK_CARD};border:1px solid {b};"
            f"border-radius:7px;padding:0 8px;font-size:12px;outline:none;}}"
            f"QSpinBox:hover, QDoubleSpinBox:hover{{border-color:{AMBER_LIGHTEST};}}"
            f"QSpinBox:focus, QDoubleSpinBox:focus{{border-color:{AMBER};}}"
        )

    def _combo_style(self):
        return (
            f"QComboBox{{background:{WHITE};color:{DARK_CARD};border:1px solid {BORDER};"
            f"border-radius:7px;padding:0 10px;font-size:12px;font-weight:400;outline:none;}}"
            f"QComboBox:hover{{border-color:{AMBER_LIGHTEST};}}"
            f"QComboBox:focus{{border-color:{AMBER};}}"
            f"QComboBox::drop-down{{border:none;width:20px;}}"
            f"QComboBox::down-arrow{{width:10px;height:10px;}}"
            f"QComboBox QAbstractItemView{{background:{WHITE};color:{DARK_CARD};"
            f"border:1px solid {BORDER};outline:none;"
            f"selection-background-color:{AMBER};selection-color:{DARK};}}"
        )

    def _accent_btn(self):
        return (
            f"QPushButton{{background:{AMBER};color:{DARK};border:none;"
            f"border-radius:17px;font-size:12px;font-weight:700;padding:0 16px;outline:none;}}"
            f"QPushButton:hover{{background:{AMBER_DARK};color:{DARK};}}"
            f"QPushButton:pressed{{background:{AMBER_DARK};color:{DARK};}}"
            f"QPushButton:disabled{{background:{BORDER_LIGHT};color:{MUTED};}}"
        )

    def _outline_btn(self, text):
        b = QPushButton(text); b.setFixedHeight(32); b.setCursor(Qt.CursorShape.PointingHandCursor)
        b.setStyleSheet(
            f"QPushButton{{background:transparent;color:{LABEL_TEXT};border:1.5px solid {BORDER};"
            f"border-radius:16px;font-size:11px;font-weight:600;padding:0 14px;outline:none;}}"
            f"QPushButton:hover{{background:{WARM_WHITE};color:{DARK_CARD};border-color:{AMBER};}}"
            f"QPushButton:pressed{{background:{BORDER_LIGHT};}}"
            f"QPushButton:disabled{{color:{MUTED};border-color:{BORDER_LIGHT};}}"
        )
        return b

    def _danger_btn(self, text):
        b = QPushButton(text); b.setFixedHeight(32); b.setCursor(Qt.CursorShape.PointingHandCursor)
        b.setStyleSheet(
            f"QPushButton{{background:{RED_LIGHT};color:{RED};border:none;"
            f"border-radius:16px;font-size:11px;font-weight:600;padding:0 14px;outline:none;}}"
            f"QPushButton:hover{{background:{RED};color:white;}}"
            f"QPushButton:pressed{{background:#7A1F1F;color:white;}}"
            f"QPushButton:disabled{{background:{WARM_WHITE};color:{MUTED};}}"
        )
        return b

    def _success_btn(self, text):
        b = QPushButton(text); b.setFixedHeight(32); b.setCursor(Qt.CursorShape.PointingHandCursor)
        b.setStyleSheet(
            f"QPushButton{{background:{GREEN_LIGHT};color:{GREEN};border:none;"
            f"border-radius:16px;font-size:11px;font-weight:600;padding:0 14px;outline:none;}}"
            f"QPushButton:hover{{background:{GREEN};color:white;}}"
            f"QPushButton:pressed{{background:#134D28;color:white;}}"
            f"QPushButton:disabled{{background:{WARM_WHITE};color:{MUTED};}}"
        )
        return b

    def _icon_btn(self, icon, tooltip=""):
        b = QPushButton(icon); b.setFixedSize(34,34); b.setToolTip(tooltip); b.setCursor(Qt.CursorShape.PointingHandCursor)
        # AMBER as text on WARM_WHITE measured ~2.2:1 on hover — same
        # failure pattern found and fixed throughout the app. Currently
        # unused anywhere in the codebase, but fixed regardless in case
        # it gets wired up later.
        b.setStyleSheet(
            f"QPushButton{{background:{WARM_WHITE};color:{DARK_CARD};border:1.5px solid {BORDER};"
            f"border-radius:7px;font-size:14px;font-weight:700;outline:none;}}"
            f"QPushButton:hover{{border-color:{AMBER};color:{AMBER_TEXT_ON_LIGHT};}}"
            f"QPushButton:pressed{{background:{AMBER_LIGHTEST};}}"
        )
        return b

    def _draw_product_icon(self, kind: str, color: str, size: int = 19):
        """Hand-painted icon (currently just 'clear') — same approach as
        ui/supervisor/price_tag_tab.py: a drawn glyph instead of a Unicode
        dingbat, since font-fallback for those isn't reliable everywhere."""
        from PyQt6.QtCore import QSize as _QSize
        from PyQt6.QtGui import QPainter, QPen, QIcon, QPixmap
        scale = 4
        s = size * scale
        pm = QPixmap(s, s); pm.fill(Qt.GlobalColor.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        pen = QPen(QColor(color)); pen.setWidthF(s * 0.12)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        m = s * 0.22
        if kind == "clear":
            p.drawLine(int(m), int(m), int(s - m), int(s - m))
            p.drawLine(int(s - m), int(m), int(m), int(s - m))
        p.end()
        pm = pm.scaled(size, size, Qt.AspectRatioMode.KeepAspectRatio,
                        Qt.TransformationMode.SmoothTransformation)
        return QIcon(pm)

    def _product_icon_btn(self, kind: str, tooltip: str = ""):
        from PyQt6.QtCore import QSize as _QSize
        b = QPushButton(); b.setFixedSize(36, 36)
        b.setToolTip(tooltip); b.setCursor(Qt.CursorShape.PointingHandCursor)
        b.setIcon(self._draw_product_icon(kind, DARK_CARD)); b.setIconSize(_QSize(16, 16))
        b.setStyleSheet(
            f"QPushButton{{background:{WARM_WHITE};border:1.5px solid {BORDER};border-radius:7px;outline:none;}}"
            f"QPushButton:hover{{border-color:{AMBER};background:{AMBER_LIGHTEST};}}"
            f"QPushButton:pressed{{background:{BORDER_LIGHT};}}"
        )
        return b

    def _field(self, label, placeholder, uppercase=True):
        lbl = self._flabel(label)
        if uppercase:
            inp = self.make_upper_input(placeholder)
        else:
            inp = QLineEdit(); inp.setPlaceholderText(placeholder); inp.setFixedHeight(34)
        inp.setStyleSheet(self._input_style()); return lbl, inp

    def _flabel(self, text):
        l = QLabel(text); l.setStyleSheet(f"color:{LABEL_TEXT};font-size:11px;font-weight:600;"); return l

    def _section_lbl(self, text):
        l = QLabel(text.upper()); l.setStyleSheet(f"color:{MUTED};font-size:10px;font-weight:700;letter-spacing:1px;border:none;"); return l

    def _toggle(self, label, checked=False):
        cb = QCheckBox(label); cb.setChecked(checked)
        cb.setStyleSheet(f"QCheckBox{{color:{DARK_CARD};font-size:12px;font-weight:500;}}QCheckBox::indicator{{width:16px;height:16px;border:1px solid {BORDER};border-radius:3px;background:{WHITE};}}QCheckBox::indicator:checked{{background:{AMBER};border-color:{AMBER};}}")
        return cb
