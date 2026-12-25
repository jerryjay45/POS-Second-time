"""
ui/cashier/cashier_window.py
Cashier dashboard — adapted from prototype layout and functions,
recolored to amber/dark theme.

Layout:
  Topbar | [F1-F8 sidebar] | [Center: qty+search, results list, cart table, bottom btns] | [Right: cart nav, last change, totals]
"""

from ui.shared.qty_spinbox import QtySpinBox
from utils.quantity import clean_qty, fmt_qty, qty_unit
from ui.cashier.weight_dialog import WeightDialog
from html import escape

from PyQt6.QtWidgets import (  # cashier_window

    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QLineEdit,
    QPushButton, QFrame, QTableWidget, QTableWidgetItem,
    QHeaderView, QAbstractItemView, QListWidget, QListWidgetItem,
    QSpinBox, QMessageBox, QDialog,
)
from PyQt6.QtCore import Qt, QTimer, QDateTime, QSize
from PyQt6.QtGui  import QColor, QKeySequence, QShortcut

from ui.base_window   import BaseWindow
from ui.cashier.search_settings_dialog import SearchSettingsDialog
from utils.currency   import format_currency
from ui.shared.icons  import draw_icon
from ui.shared.theme  import (
    AMBER, AMBER_DARK, AMBER_LIGHT, AMBER_LIGHTEST, AMBER_BG,
    DARK, DARK_2, DARK_3, DARK_4, DARK_CARD, symbol_font,
    WARM_WHITE, WHITE, BORDER, BORDER_LIGHT, MUTED, LABEL_TEXT,
    RED, RED_LIGHT, GREEN,
)
from core            import cashier_prefs
from core.db_users    import open_session, add_session_sales, get_open_session
from core.db_config   import get_quick_keys, gct_rate, get_bool
from core.db_products import (get_product_by_barcode, get_product_by_id,
                              cashier_search, SEARCH_MODES,
                              describe_packs, line_name,
                              stock_words)
from core.db_config   import get_quick_keys, gct_rate, get_business
from PyQt6.QtCore import pyqtSignal


# Cart panel colors — change per active cart
CART_COLORS = ["#EF9F27", "#1a9e6c", "#c7622a"]

# AMBER_DARK (#BA7517, the shared theme constant) measured ~3.7:1 as text
# on a white table background — under the 4.5:1 floor for this small,
# normal-weight numeric text. Scoped to this file rather than changing the
# shared constant, which is also used correctly elsewhere (as a background
# for hover/focus/pressed states, a different contrast situation entirely).
AMBER_TABLE_TEXT = "#8a5510"


class CashierWindow(BaseWindow):
    logout_requested = pyqtSignal()

    # Max products listed after a text search. Anything beyond this is cut off
    # and the cashier is told with the warning banner below.
    _SEARCH_LIMIT = 31
    # Fixed colours (not theme colours) so the warning looks the same, and stays
    # clearly different from the normal grey count, whatever theme is active.
    _MATCH_LBL_WARN = ("background:#FFF3CD;color:#7A4B00;border:1px solid #E0A800;"
                       "border-radius:6px;font-size:12px;font-weight:bold;"
                       "padding:5px 8px;margin:2px 0 2px 0;")

    # Search box hint per mode. Enter on an empty box is checkout in every mode.
    _SEARCH_HINTS = {
        "code":   "Scan or type a barcode",
        "name":   "Type a product name",
        "hybrid": "Scan or search products",
    }

    def __init__(self, user: dict, parent=None):
        super().__init__(parent)
        self.user          = user
        self._gct_rate     = gct_rate()
        self._quick_keys   = self._load_quick_keys()
        self._disc_rules   = self._load_discount_rules()
        self._last_txn_id  = None

        # This cashier's own search settings (see core/cashier_prefs.py).
        self._prefs       = cashier_prefs.load(user["id"])
        self._search_mode = cashier_prefs.starting_mode(self._prefs)

        # Manager-controlled feature flags (read once at login)
        from core.db_config import get_bool, get_int
        self._allow_qty_edit      = get_bool("allow_cart_qty_edit", False)
        self._low_stock_warning   = get_bool("low_stock_warning",   False)
        self._low_stock_threshold = get_int("low_stock_threshold",  5)
        self._session_gate        = get_bool("session_gate",        False)

        # Resume existing open session or create a new one
        # (if session_gate is on, login_window already blocked cashiers without a session)
        existing = get_open_session(user["id"])
        if existing:
            self._session_id  = existing["id"]
            self._resuming    = True
        else:
            self._session_id  = open_session(user["id"])
            self._resuming    = False

        self._session_closing = False   # set True when supervisor closes session
        self._in_checkout     = False
        self._count_due       = None    # session closed remotely, waiting for the cashier's count

        # 3 independent carts
        self.carts       = [[] for _ in range(3)]
        self.active_cart = 0

        self.setWindowTitle("POS System — Cashier")
        self.setMinimumSize(1280, 720)
        self._build_ui()
        self._refresh_table()  # show the empty-cart placeholder immediately on launch
        self._start_clock()
        self._show_session_started_popup()
        QTimer.singleShot(0, self._check_float)     # after the till is on screen

        # Listen for supervisor session broadcasts
        from PyQt6.QtWidgets import QApplication
        app = QApplication.instance()
        if hasattr(app, "session_closed"):
            app.session_closed.connect(self._on_session_closed_by_supervisor)
        if hasattr(app, "session_opened"):
            app.session_opened.connect(self._on_session_opened_by_supervisor)

    # ── Property: active cart list ────────────────────────────────────
    @property
    def cart(self):
        return self.carts[self.active_cart]

    # ================================================================
    # UI BUILD
    # ================================================================

    def _build_ui(self):
        root = QWidget()
        root.setStyleSheet(f"background:{WARM_WHITE};")
        self.setCentralWidget(root)
        lay = QVBoxLayout(root)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(self._build_topbar())
        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        body.addWidget(self._build_fkey_panel())
        body.addWidget(self._build_center_panel(), stretch=1)
        body.addWidget(self._build_right_panel())
        lay.addLayout(body, stretch=1)
        lay.addWidget(self._build_totals_bar())

    # ── Topbar ────────────────────────────────────────────────────────
    def _build_topbar(self):
        bar = QFrame()
        bar.setFixedHeight(44)
        bar.setStyleSheet(f"background:{DARK};border-bottom:1px solid {DARK_4};")
        lay = QHBoxLayout(bar)
        lay.setContentsMargins(16, 0, 16, 0)

        left = QLabel(f"POS System  |  Cashier:  {self.user['full_name']}")
        left.setStyleSheet(f"color:white;font-size:13px;font-weight:600;")

        self._clock_lbl = QLabel()
        self._clock_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        # MUTED (#6B6860) on the topbar's near-black background measured
        # ~3.5:1 — below the 4.5:1 floor for this normal-sized text.
        # Scoped override just for this label (not touching the shared
        # MUTED constant, which is used correctly elsewhere on lighter
        # backgrounds where it already passes).
        self._clock_lbl.setStyleSheet("color:#9a9690;font-size:11px;font-family:'DM Mono',monospace;")

        logout = QPushButton("Logout  ↗")
        logout.setFixedHeight(30)
        logout.setCursor(Qt.CursorShape.PointingHandCursor)
        logout.setStyleSheet(f"""
            QPushButton{{background:{AMBER};color:{DARK};border:none;
            border-radius:15px;font-size:11px;font-weight:700;padding:0 16px;}}
            QPushButton:hover{{background:{AMBER_DARK};}}
        """)
        logout.clicked.connect(self._handle_logout)

        # One button showing the search type; each press moves to the next.
        # NoFocus keeps the scanner's keystrokes going to the search box.
        self._mode_btn = QPushButton()
        self._mode_btn.setFixedSize(130, 30)
        self._mode_btn.setToolTip("Search type. Press Insert to change it.")
        self._mode_btn.clicked.connect(self._next_search_mode)

        gear = QPushButton("\u2699")
        gear.setFont(symbol_font())
        gear.setFixedSize(30, 30)
        gear.setToolTip("Cashier settings")
        gear.clicked.connect(self._open_search_settings)

        for btn, size in ((self._mode_btn, 12), (gear, 17)):
            btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            # padding:0 so no inherited padding can clip the text.
            btn.setStyleSheet(f"""
                QPushButton{{background:{DARK};color:white;border:2px solid {AMBER};
                border-radius:15px;padding:0;font-size:{size}px;font-weight:600;}}
                QPushButton:hover{{background:{DARK_4};}}
            """)

        # A shortcut works whichever box or list has the keyboard.
        QShortcut(QKeySequence(Qt.Key.Key_Insert), self).activated.connect(
            self._next_search_mode)

        lay.addWidget(left)
        lay.addSpacing(20)
        lay.addWidget(self._mode_btn)
        lay.addSpacing(6)
        lay.addWidget(gear)
        lay.addStretch()
        lay.addWidget(self._clock_lbl)
        lay.addStretch()
        lay.addWidget(logout)
        return bar

    # ── F-key sidebar ─────────────────────────────────────────────────
    def _build_fkey_panel(self):
        panel = QFrame()
        panel.setFixedWidth(110)
        panel.setStyleSheet(f"background:{DARK_2};border-right:1px solid {DARK_4};")
        lay = QVBoxLayout(panel)
        lay.setContentsMargins(6, 10, 6, 10)
        lay.setSpacing(5)

        self._fkey_btns = []
        for i in range(8):
            btn = QPushButton()
            btn.setMinimumHeight(52)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            qk = self._quick_keys[i] if i < len(self._quick_keys) else None
            if qk and qk.get("product_id"):
                btn.setText(f"F{i+1}\n{qk['product_name'][:12]}\n{format_currency(qk['product_price'])}")
                btn.setStyleSheet(self._fkey_style(True))
                btn.clicked.connect(lambda _, idx=i: self._add_quick_key(idx))
            else:
                btn.setText(f"F{i+1}\n—")
                btn.setEnabled(False)
                btn.setStyleSheet(self._fkey_style(False))
            self._fkey_btns.append(btn)
            lay.addWidget(btn)
        lay.addStretch()
        return panel

    # ── Center panel ──────────────────────────────────────────────────
    def _build_center_panel(self):
        panel = QFrame()
        panel.setStyleSheet(f"background:{WHITE};")
        lay = QVBoxLayout(panel)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        # Input bar
        input_bar = QFrame()
        input_bar.setFixedHeight(50)
        input_bar.setStyleSheet(f"background:{WARM_WHITE};border-bottom:1px solid {BORDER};")
        input_lay = QHBoxLayout(input_bar)
        input_lay.setContentsMargins(10, 8, 10, 8)
        input_lay.setSpacing(8)

        qty_lbl = QLabel("Qty:")
        qty_lbl.setStyleSheet(f"color:{LABEL_TEXT};font-size:12px;")

        # whole numbers or decimals (0.5, 3.5): the quantity of one line
        self.qty_spinbox = QtySpinBox()
        self.qty_spinbox.setFixedWidth(78)
        self.qty_spinbox.setFixedHeight(32)
        self.qty_spinbox.setStyleSheet(f"""
            QDoubleSpinBox{{background:white;color:{DARK_CARD};
            border:2px solid {AMBER};border-radius:6px;
            padding:0 6px;font-size:13px;}}
            QDoubleSpinBox:focus{{border-color:{AMBER_DARK};}}
            QDoubleSpinBox::up-button,QDoubleSpinBox::down-button{{width:16px;background:{DARK_2};border:none;}}
        """)

        # Enter in qty → jump to search
        def _qty_enter(event):
            if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                self.search_input.setFocus()
                self.search_input.selectAll()
            else:
                QtySpinBox.keyPressEvent(self.qty_spinbox, event)
        self.qty_spinbox.keyPressEvent = _qty_enter

        self.search_input = QLineEdit()
        self.search_input.setFixedHeight(34)
        self.search_input.setStyleSheet(f"""
            QLineEdit{{background:white;color:{DARK_CARD};
            border:2px solid #888;border-radius:17px;
            padding:0 16px;font-size:13px;}}
            QLineEdit:focus{{border-color:{AMBER};}}
        """)
        self.search_input.returnPressed.connect(self._handle_search_enter)
        self.search_input.keyPressEvent = self._search_key_press

        checkout_btn = QPushButton("Checkout")
        checkout_btn.setFixedSize(110, 34)
        checkout_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        checkout_btn.setStyleSheet(f"""
            QPushButton{{background:{AMBER};color:{DARK};border:none;
            border-radius:17px;font-size:12px;font-weight:600;}}
            QPushButton:hover{{background:{AMBER_DARK};}}
        """)
        checkout_btn.clicked.connect(self._handle_checkout)

        input_lay.addWidget(qty_lbl)
        input_lay.addWidget(self.qty_spinbox)
        input_lay.addWidget(self.search_input, stretch=1)

        self._apply_search_mode()
        input_lay.addWidget(checkout_btn)
        lay.addWidget(input_bar)

        # Match-count label (styled like the price tag tab's search feedback)
        self.match_lbl = QLabel("")
        self._MATCH_LBL_NORMAL = f"color:{MUTED};font-size:11px;padding:2px 4px 0 4px;"
        self.match_lbl.setStyleSheet(self._MATCH_LBL_NORMAL)
        self.match_lbl.setWordWrap(True)
        self.match_lbl.setVisible(False)
        lay.addWidget(self.match_lbl)

        # Search results list (inline, hidden by default)
        self.results_list = QListWidget()
        self.results_list.setVisible(False)
        self.results_list.setMinimumHeight(100)
        self.results_list.setMaximumHeight(200)
        self.results_list.setStyleSheet(f"""
            QListWidget{{background:{WHITE};color:{DARK_CARD};
            border:1px solid {BORDER};border-radius:8px;font-size:13px;}}
            QListWidget::item{{padding:0px;border-bottom:1px solid {BORDER_LIGHT};}}
            QListWidget::item:selected{{background:{AMBER};color:{DARK};}}
            QListWidget::item:hover{{background:{AMBER_LIGHTEST};}}
        """)
        self.results_list.itemClicked.connect(self._add_from_results)
        self.results_list.keyPressEvent = self._results_key_press
        lay.addWidget(self.results_list)

        # Cart table
        self.cart_table = QTableWidget()
        self.cart_table.setColumnCount(7)
        self.cart_table.setHorizontalHeaderLabels([
            "Product", "Qty", "Price", "Discount",
            f"GCT ({self._gct_rate*100:.2f}%)", "Total", "Remove"
        ])
        hh = self.cart_table.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        # Widened from the original 90px — that fit "$2.50" fine but clips
        # both header text like "GCT (16.5%)" and JMD-scale prices like
        # "$1,258.00" / "-$1,258.00", which are routine here, not edge cases.
        for col, w in enumerate([100, 100, 100, 115, 100, 60], start=1):
            hh.setSectionResizeMode(col, QHeaderView.ResizeMode.Fixed)
            self.cart_table.setColumnWidth(col, w)
        self.cart_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.cart_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.cart_table.verticalHeader().setVisible(False)
        self.cart_table.setShowGrid(False)
        self.cart_table.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.cart_table.cellDoubleClicked.connect(self._on_cart_double_click)
        self.cart_table.setStyleSheet(f"""
            QTableWidget{{background:{WHITE};border:none;font-size:12px;}}
            QTableWidget::item{{padding:6px 8px;border-bottom:1px solid {BORDER_LIGHT};color:{DARK_CARD};}}
            QTableWidget::item:selected{{background:{AMBER_BG};color:{DARK_CARD};}}
            QHeaderView::section{{background:{DARK};color:{AMBER};font-size:11px;
            font-weight:700;padding:7px 8px;border:none;border-right:1px solid {DARK_4};}}
        """)
        lay.addWidget(self.cart_table, stretch=1)

        # Empty-cart placeholder — a plain white void with just the column
        # header looked unfinished and gave no indication of what to do
        # next. Parented to the table's VIEWPORT (not cart_table itself) —
        # the viewport is what actually paints the cell area and sits on
        # top in z-order, so a label parented to cart_table directly would
        # render behind it and never actually show.
        self._empty_cart_lbl = QLabel(
            "🛒\nCart is empty\nScan a barcode or search to add items",
            self.cart_table.viewport()
        )
        self._empty_cart_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._empty_cart_lbl.setStyleSheet(f"""
            color:{MUTED};font-size:13px;font-weight:500;
            background:transparent;line-height:1.6;
        """)
        self._empty_cart_lbl.setVisible(False)

        def _position_empty_label(event=None):
            self._empty_cart_lbl.setGeometry(self.cart_table.viewport().rect())
            if event is not None:
                QTableWidget.resizeEvent(self.cart_table, event)
        self.cart_table.resizeEvent = _position_empty_label
        self._position_empty_cart_lbl = _position_empty_label

        # Bottom buttons removed from here — moved to the right sidebar,
        # replacing the totals blocks that used to live there (see
        # _build_right_panel and _build_totals_bar). Totals now live in a
        # full-width bar at the very bottom of the window instead.
        return panel

    # ── Right panel ───────────────────────────────────────────────────
    def _build_right_panel(self):
        panel = QFrame()
        # Widened from 168px — "⊘  Remove Items" and the other action
        # buttons that now live here need more room than the old narrow
        # totals blocks did.
        panel.setFixedWidth(190)
        panel.setStyleSheet(f"background:{DARK_2};border-left:1px solid {DARK_4};")
        lay = QVBoxLayout(panel)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        # Cart selector
        self._cart_section = QFrame()
        self._cart_section.setStyleSheet(f"background:{CART_COLORS[0]};border:none;")
        cs_lay = QVBoxLayout(self._cart_section)
        cs_lay.setContentsMargins(10, 10, 10, 10)
        cs_lay.setSpacing(6)

        self._cart_lbl = QLabel("Cart 1")
        self._cart_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._cart_lbl.setStyleSheet(f"color:{DARK};font-size:16px;font-weight:700;background:transparent;")

        self._cart_items_lbl = QLabel("")
        self._cart_items_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._cart_items_lbl.setStyleSheet(f"color:{DARK};font-size:11px;font-weight:500;background:transparent;")

        nav_row = QHBoxLayout()
        prev_btn = QPushButton("←"); prev_btn.setFixedSize(34,34)
        prev_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        prev_btn.setStyleSheet(self._nav_btn_style())
        prev_btn.clicked.connect(self._prev_cart)
        next_btn = QPushButton("→"); next_btn.setFixedSize(34,34)
        next_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        next_btn.setStyleSheet(self._nav_btn_style())
        next_btn.clicked.connect(self._next_cart)
        nav_row.addWidget(prev_btn); nav_row.addStretch(); nav_row.addWidget(next_btn)

        cs_lay.addWidget(self._cart_lbl)
        cs_lay.addWidget(self._cart_items_lbl)
        cs_lay.addLayout(nav_row)
        lay.addWidget(self._cart_section)
        # Reprint last receipt button (hidden until first txn)
        self._reprint_btn = QPushButton("🖨  Reprint Last")
        self._reprint_btn.setFixedHeight(30)
        self._reprint_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._reprint_btn.setStyleSheet(f"""
            QPushButton{{background:{DARK_3};color:{MUTED};
            border:1px solid {DARK_4};border-radius:5px;
            font-size:10px;font-weight:600;margin:6px 8px 0 8px;}}
            QPushButton:hover{{background:{DARK_4};color:white;}}
            QPushButton:pressed{{background:{AMBER};color:white;}}
        """)
        self._reprint_btn.setVisible(False)
        self._reprint_btn.clicked.connect(self._reprint_last)
        # Not added to the layout here — see below. Building it here keeps
        # it near the cart-selector code it's conceptually related to, but
        # it displays AFTER the action buttons (see the addWidget order
        # below): reprint/last-change are secondary reference info about
        # the previous sale, while the buttons are primary, always-present
        # controls. Keeping the buttons first means their on-screen
        # position never shifts once reprint/change become visible after
        # the first completed sale — a cashier's muscle memory for where
        # "Clear Cart" etc. sit stays consistent from the very first click.

        # Last change display (hidden until first txn)
        self._change_frame = QFrame()
        self._change_frame.setStyleSheet(f"background:{DARK_2};border:none;")
        cf_lay = QVBoxLayout(self._change_frame)
        cf_lay.setContentsMargins(10, 10, 10, 8)
        cf_lay.setSpacing(3)
        _line = QFrame(); _line.setFrameShape(QFrame.Shape.HLine)
        _line.setStyleSheet("background:rgba(255,255,255,0.08);max-height:1px;border:none;")
        _title = QLabel("LAST CHANGE")
        _title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        _title.setStyleSheet(f"color:{MUTED};font-size:10px;font-weight:700;letter-spacing:1px;background:transparent;")
        self._change_display = QLabel("")
        self._change_display.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._change_display.setStyleSheet(f"color:{GREEN};font-size:22px;font-weight:800;background:transparent;")
        cf_lay.addWidget(_line); cf_lay.addWidget(_title); cf_lay.addWidget(self._change_display)
        self._change_frame.setVisible(False)
        # Also not added to the layout here — see the addWidget order below.

        # Action buttons — moved here from the old bottom bar in the center
        # panel. No addStretch() before them: content packs from the top,
        # so any leftover vertical space pools naturally at the very
        # bottom, right above the new full-width totals bar — reading as
        # one continuous "bottom zone" instead of a dead gap mid-panel.
        btn_wrap = QFrame()
        btn_wrap.setStyleSheet("background:transparent;")
        bw_lay = QVBoxLayout(btn_wrap)
        bw_lay.setContentsMargins(10, 14, 10, 10)
        bw_lay.setSpacing(8)

        clear_btn = QPushButton("🗑  Clear Cart")
        clear_btn.setFixedHeight(36)
        clear_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        clear_btn.setStyleSheet(self._pill_btn_style())
        clear_btn.clicked.connect(self._clear_cart)

        misc_btn = QPushButton("✱  Misc Item")
        misc_btn.setFixedHeight(36)
        misc_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        misc_btn.setStyleSheet(self._pill_btn_style())
        misc_btn.clicked.connect(self._add_misc_item)

        price_btn = QPushButton("▦  Price Check")
        price_btn.setFixedHeight(36)
        price_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        price_btn.setStyleSheet(self._pill_btn_style())
        price_btn.clicked.connect(self._price_check)

        remove_btn = QPushButton("⊘  Remove Items")
        remove_btn.setFixedHeight(36)
        remove_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        # Was dark-red text (#ef4444) on dark grey — measured ~3.6:1,
        # short of the 4.5:1 floor for this size/weight. Solid red
        # background + white text (matching what used to be only the
        # hover state) gives ~10:1 and reads more clearly as a
        # destructive action besides.
        remove_btn.setStyleSheet(f"""
            QPushButton{{background:#7a1e1e;color:white;
            border:1px solid #962525;border-radius:15px;
            font-size:11px;font-weight:600;padding:0 14px;}}
            QPushButton:hover{{background:#962525;}}
        """)
        remove_btn.clicked.connect(self._handle_void)

        drawer_btn = QPushButton("🔓  Open Drawer")
        drawer_btn.setFixedHeight(36)
        drawer_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        drawer_btn.setStyleSheet(self._pill_btn_style())
        drawer_btn.clicked.connect(self._open_drawer_manual)

        bw_lay.addWidget(clear_btn)
        bw_lay.addWidget(misc_btn)
        bw_lay.addWidget(price_btn)
        bw_lay.addWidget(remove_btn)
        bw_lay.addWidget(drawer_btn)
        sup_btn = QPushButton("🛡  Supervisor")
        sup_btn.setFixedHeight(36)
        sup_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        sup_btn.setStyleSheet(self._pill_btn_style())
        sup_btn.clicked.connect(self._open_supervisor_menu)
        bw_lay.addWidget(sup_btn)
        lay.addWidget(btn_wrap)
        # Reprint/last-change now display below the action buttons — see
        # the comments above _reprint_btn/_change_frame's construction for
        # why. Both stay hidden (setVisible(False)) until the first
        # completed sale, same as before — only their position changed.
        lay.addWidget(self._reprint_btn)
        lay.addWidget(self._change_frame)
        lay.addStretch()  # any leftover space collects at the very bottom

        return panel

    def _build_totals_bar(self):
        """Full-width totals strip — spans the entire window under the
        F-key panel, center panel, and right sidebar, since it's added to
        the root layout rather than nested inside any single column.
        Replaces the old vertical totals stack that used to live in the
        right sidebar (see _build_right_panel, which now holds the action
        buttons instead)."""
        bar = QFrame()
        bar.setFixedHeight(70)
        bar.setStyleSheet(f"background:{CART_COLORS[0]};border-top:1px solid {DARK_4};")
        lay = QHBoxLayout(bar)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        def block(title, attr, big=False):
            f = QFrame()
            color = CART_COLORS[self.active_cart]
            f.setStyleSheet(f"background:{color};border:none;")
            bl = QVBoxLayout(f); bl.setContentsMargins(16, 8, 16, 8); bl.setSpacing(2)
            t = QLabel(title); t.setAlignment(Qt.AlignmentFlag.AlignCenter)
            # White-ish text on plain amber measured at ~1.8:1 contrast —
            # nowhere near readable. Dark text at partial opacity gives the
            # same "quieter than the value" hierarchy while actually
            # passing WCAG AA (~5.2:1).
            t.setStyleSheet(f"color:{DARK};font-size:{'14' if big else '12'}px;background:transparent;")
            v = QLabel("$0.00"); v.setAlignment(Qt.AlignmentFlag.AlignCenter)
            # Pure white on amber measured at 2.17:1 — solid dark text
            # gives 8.94:1 on the same background.
            v.setStyleSheet(f"color:{DARK};font-size:{'26' if big else '16'}px;"
                           f"font-weight:{'800' if big else '600'};background:transparent;")
            bl.addWidget(t); bl.addWidget(v)
            setattr(self, attr, v)
            setattr(self, f"{attr}_frame", f)
            return f

        subtotal_f = block("Subtotal", "subtotal_label")
        gct_f      = block(f"GCT ({self._gct_rate*100:.2f}%)", "gct_label")
        discount_f = block("Discount", "discount_label")
        total_f    = block("TOTAL", "total_label", big=True)

        # Vertical divider between cells (skip the first) — horizontal
        # equivalent of the HLine separator the old vertical stack used.
        for f in (gct_f, discount_f, total_f):
            f.setStyleSheet(f.styleSheet() + "border-left:1px solid rgba(255,255,255,0.15);")

        lay.addWidget(subtotal_f, stretch=1)
        lay.addWidget(gct_f,      stretch=1)
        lay.addWidget(discount_f, stretch=1)
        lay.addWidget(total_f,    stretch=2)  # TOTAL gets more horizontal room
        return bar

    # ================================================================
    # CLOCK
    # ================================================================

    def _show_session_started_popup(self):
        """Brief non-blocking popup informing cashier a session has started."""
        from PyQt6.QtWidgets import QFrame, QLabel, QHBoxLayout
        from PyQt6.QtCore    import QTimer, QDateTime

        popup = QFrame(self)
        popup.setObjectName("sessionPopup")
        popup.setStyleSheet(f"""
            QFrame#sessionPopup {{
                background: {DARK_2};
                border: 1px solid {AMBER};
                border-radius: 10px;
            }}
        """)
        popup.setFixedSize(340, 64)

        pl = QHBoxLayout(popup)
        pl.setContentsMargins(16, 0, 16, 0)

        icon = QLabel("▶")
        icon.setStyleSheet(f"color:{AMBER};font-size:18px;background:transparent;")

        now    = QDateTime.currentDateTime().toString("dd MMM yyyy  hh:mm AP")
        action = "resumed" if self._resuming else "started"
        from core.db_users import get_session_label
        msg = QLabel(f"Session {get_session_label(self._session_id)} {action}  ·  {now}")
        msg.setStyleSheet(f"color:white;font-size:12px;font-weight:500;background:transparent;")

        pl.addWidget(icon); pl.addWidget(msg, stretch=1)

        # Position below the topbar AND the search/checkout row (44+50=94,
        # +6px gap) — this used to sit at y=56, clearing only the topbar
        # and landing directly on top of the search bar / Checkout button.
        popup.move(self.width() - popup.width() - 20, 100)
        popup.show(); popup.raise_()

        # Auto-dismiss after 4 seconds with fade
        def _dismiss():
            try: popup.hide(); popup.deleteLater()
            except: pass
        QTimer.singleShot(4000, _dismiss)

    def _start_clock(self):
        t = QTimer(self); t.timeout.connect(self._tick); t.start(1000); self._tick()

    def _tick(self):
        n = QDateTime.currentDateTime()
        self._clock_lbl.setText(
            n.toString("dd MMM yyyy") + "   " + n.toString("hh:mm:ss AP")
        )

    # ================================================================
    # F-KEY GLOBAL HANDLER (overrides keyPressEvent)
    # ================================================================

    def keyPressEvent(self, event):
        fmap = {
            Qt.Key.Key_F1:0, Qt.Key.Key_F2:1, Qt.Key.Key_F3:2, Qt.Key.Key_F4:3,
            Qt.Key.Key_F5:4, Qt.Key.Key_F6:5, Qt.Key.Key_F7:6, Qt.Key.Key_F8:7,
        }
        idx = fmap.get(event.key())
        if idx is not None:
            self._add_quick_key(idx); return
        super().keyPressEvent(event)

    # ================================================================
    # SEARCH
    # ================================================================

    def _search_hint(self) -> str:
        return f"{self._SEARCH_HINTS[self._search_mode]}  ·  ↵ on empty = Checkout"

    def _apply_search_mode(self):
        self._mode_btn.setText(f"Search: {self._search_mode.title()}")
        self.search_input.setPlaceholderText(self._search_hint())

    def _next_search_mode(self):
        i = SEARCH_MODES.index(self._search_mode)
        self._set_search_mode(SEARCH_MODES[(i + 1) % len(SEARCH_MODES)])

    def _set_search_mode(self, mode: str):
        self._search_mode = mode
        cashier_prefs.save(self.user["id"], search_mode=mode)
        self._apply_search_mode()
        # Results from the previous mode no longer apply; typed text stays.
        self.results_list.setVisible(False)
        self.match_lbl.setVisible(False)
        self.search_input.setFocus()

    def _open_search_settings(self):
        dlg = SearchSettingsDialog(self._prefs, self.user["full_name"], parent=self,
                                   receipt_locked=cashier_prefs.receipt_lock(self.user),
                                   shop_prints=get_bool("checkout_print_receipt_default", True))
        if dlg.exec():
            cashier_prefs.save(self.user["id"], **dlg.values())
            self._prefs = cashier_prefs.load(self.user["id"])
            if self._prefs["after_add"] == "return":
                self._set_search_mode(self._prefs["return_mode"])
        self.search_input.setFocus()

    def _dismiss_search(self):
        """Esc: close the results and empty the box. Nothing was added, so the
        quantity and search type stay as they are."""
        self.search_input.clear()
        self.results_list.setVisible(False)
        self.match_lbl.setVisible(False)
        self.match_lbl.clear()
        self.search_input.setFocus()

    def _search_key_press(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self._dismiss_search(); return
        if event.key() == Qt.Key.Key_Up:
            self.qty_spinbox.setFocus(); self.qty_spinbox.selectAll(); return
        elif event.key() == Qt.Key.Key_Down:
            if self.results_list.isVisible() and self.results_list.count() > 0:
                self.results_list.setCurrentRow(0)
                self.results_list.setFocus(); return
        QLineEdit.keyPressEvent(self.search_input, event)

    def _results_key_press(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self._dismiss_search()
        elif event.key() == Qt.Key.Key_Down:
            cur = self.results_list.currentRow()
            if cur < self.results_list.count()-1:
                self.results_list.setCurrentRow(cur+1)
        elif event.key() == Qt.Key.Key_Up:
            cur = self.results_list.currentRow()
            if cur > 0: self.results_list.setCurrentRow(cur-1)
            else: self.search_input.setFocus()
        elif event.key() == Qt.Key.Key_Return:
            item = self.results_list.currentItem()
            if item: self._add_from_results(item)
        else:
            QListWidget.keyPressEvent(self.results_list, event)

    def _clean_barcode(self, text: str) -> str:
        """Strip common scanner prefix/suffix chars and whitespace."""
        # Strip whitespace and common scanner garbage
        text = text.strip().strip('\r\n\x00\x02\x03')
        # Some scanners add a leading/trailing * or $ or Fn
        for ch in ('*', '$', '%', '+', '/', '.'):
            text = text.strip(ch)
        return text.strip()

    def _handle_search_enter(self):
        qty  = self.qty_spinbox.value()
        text = self._clean_barcode(self.search_input.text())
        if not text:
            self._handle_checkout(); return

        # What counts as a match depends on the Code / Name / Hybrid switch.
        # Ask for one more row than we show so we can tell the cashier when
        # there are more matches than fit ("31+").
        p, results = cashier_search(text, self._search_mode,
                                    limit=self._SEARCH_LIMIT + 1)
        if p:
            self._add_to_cart(p, qty)
            self._clear_search(); return

        overflow = len(results) > self._SEARCH_LIMIT
        results  = results[:self._SEARCH_LIMIT]
        if len(results) == 1:
            self._add_to_cart(results[0], qty)
            self._clear_search()
        elif len(results) == 0:
            self._flash_not_found()
            self.search_input.clear()
        else:
            self._show_results(results, overflow)

    def _flash_not_found(self):
        """Flash the search bar red briefly when product not found."""
        original = self.search_input.styleSheet()
        self.search_input.setStyleSheet(f"""
            QLineEdit{{background:#FCEBEB;color:{RED};
            border:2px solid {RED};border-radius:17px;
            font-size:12px;padding:0 12px;}}
        """)
        self.search_input.setPlaceholderText("Product not found — try again")
        from PyQt6.QtCore import QTimer
        def _restore():
            self.search_input.setStyleSheet(original)
            self.search_input.setPlaceholderText(self._search_hint())
        QTimer.singleShot(1200, _restore)

    def _show_results(self, results, overflow: bool = False):
        self.results_list.clear()
        q = self._clean_barcode(self.search_input.text())
        if not results:
            self._flash_not_found()
            item = QListWidgetItem("  No products found")
            item.setForeground(QColor(MUTED))
            item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsSelectable)
            self.results_list.addItem(item)
            self.match_lbl.setStyleSheet(self._MATCH_LBL_NORMAL)
            self.match_lbl.setText(f'0 matches for "{q}"')
        else:
            # Stock figures are only kept up to date when tracking is on.
            from core.db_config import get_bool
            show_stock = get_bool("stock_tracking", False)
            for p in results:
                self._add_result_row(p, show_stock)
            n = len(results)
            if overflow:
                # Deliberately loud (not the muted grey of the normal count) so a
                # cashier can't miss that the list is cut off.
                self.match_lbl.setStyleSheet(self._MATCH_LBL_WARN)
                self.match_lbl.setText(
                    f'{n}+ matches for "{q}"  —  showing the first {n}. '
                    f'Keep typing to narrow it down.')
            else:
                self.match_lbl.setStyleSheet(self._MATCH_LBL_NORMAL)
                self.match_lbl.setText(
                    f'{n} match{"es" if n != 1 else ""} for "{q}"')
        self.match_lbl.setVisible(True)
        self.results_list.setVisible(True)

    def _add_result_row(self, p: dict, show_stock: bool):
        """One search result: name, coloured case/single mark, price, GCT, stock.
        The colours are solid so they stay readable on the amber selected row."""
        text = escape(p["name"])
        if p["pack_label"]:
            colour = "#9a4d00" if p["is_case"] else "#5f5b55"
            text += (f'&nbsp;&nbsp;<span style="background-color:{colour};color:white;'
                     f'font-weight:bold;">&nbsp;{p["pack_label"]}&nbsp;</span>')
        text += f'&nbsp;&nbsp;—&nbsp;&nbsp;{escape(format_currency(p["effective_selling_price"]))}'
        if p.get("sold_by") and not p["is_case"]:
            text += f"/{p['sold_by']}"
        text += "&nbsp;&nbsp;[GCT]" if p["gct_applicable"] else "&nbsp;&nbsp;[No GCT]"
        if show_stock:
            text += f"&nbsp;&nbsp;·&nbsp;&nbsp;Stock: {stock_words(p)}"

        label = QLabel(text)
        label.setTextFormat(Qt.TextFormat.RichText)
        label.setContentsMargins(14, 0, 14, 0)
        label.setStyleSheet(f"background:transparent;color:{DARK_CARD};font-size:13px;")
        # Clicks must reach the list row underneath.
        label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        item = QListWidgetItem()
        item.setData(Qt.ItemDataRole.UserRole, p)
        item.setSizeHint(QSize(0, 36))
        self.results_list.addItem(item)
        self.results_list.setItemWidget(item, label)

    def _add_from_results(self, item):
        p = item.data(Qt.ItemDataRole.UserRole)
        if p:
            self._add_to_cart(p, self.qty_spinbox.value())
            self._clear_search()

    def _clear_search(self):
        """Reset the search area. Only called once an item has been added."""
        if self._prefs["after_add"] == "return":
            self._search_mode = self._prefs["return_mode"]
            self._apply_search_mode()
        self.search_input.clear()
        self.qty_spinbox.setValue(1)
        self.results_list.setVisible(False)
        self.match_lbl.setVisible(False)
        self.match_lbl.clear()
        self.search_input.setFocus()

    # ================================================================
    # CART
    # ================================================================

    def _add_quick_key(self, idx):
        if idx >= len(self._quick_keys): return
        qk = self._quick_keys[idx]
        if not qk.get("product_id"): return
        p = get_product_by_id(qk["product_id"])
        if p:
            self._add_to_cart(p, self.qty_spinbox.value())
            self.qty_spinbox.setValue(1)

    def _ask_weight(self, name, price, unit, gct_applicable, weight=None, confirm="Add"):
        """The weight typed by the cashier, in the product's unit, or None if they cancelled."""
        dlg = WeightDialog(name, price, unit, self._gct_rate if gct_applicable else 0.0,
                           weight, self, confirm)
        return dlg.weight if dlg.exec() else None

    def _reweigh(self, row: int):
        """Correct the total weight on a weighed line."""
        if not (0 <= row < len(self.cart)): return
        item = self.cart[row]
        w = self._ask_weight(item["name"], item["price"], item["sold_by"], item["gct_applicable"],
                             item["qty"], confirm="Update")
        if w is None: return
        item["qty"] = w
        self._apply_discount(item)
        self._refresh_table(); self._update_totals()

    def _add_to_cart(self, product: dict, qty: int | float = 1):
        qty   = clean_qty(qty)
        pid   = product["id"]
        # effective_* resolves group precedence (variant > alias > own) —
        # a variant/alias-group member's own selling_price/cost/discount
        # columns are not authoritative, so this must never read those directly.
        price = product["effective_selling_price"]
        gct   = round(price * self._gct_rate, 2) if product["gct_applicable"] else 0.0
        cost  = product.get("effective_cost", 0.0)

        # Weighed goods: ask for the weight. A case is sold whole, so it isn't asked.
        unit = None if product["is_case"] else product.get("sold_by")
        if unit:
            # a number typed in the Qty box pre-fills the weight (1 is just the box's resting value)
            qty = self._ask_weight(product["name"], price, unit, product["gct_applicable"],
                                   None if qty == 1 else qty)
            if qty is None:
                return

        # Merge if already in cart
        for item in self.cart:
            if item["id"] == pid:
                item["qty"] = clean_qty(item["qty"] + qty)
                self._apply_discount(item)
                self._refresh_table(); self._update_totals(); return

        describe_packs([product])      # also covers scans and quick keys
        item = {
            "pack_label":       product["pack_label"],
            "id":               pid,
            "name":             product["name"],
            "qty":              qty,
            "sold_by":          unit,
            "price":            price,
            "cost":             cost,
            "gct":              gct,
            "gct_rate":         self._gct_rate,   # printed on the receipt
            "gct_applicable":   product["gct_applicable"],
            "disc_level_id":    product.get("effective_discount_level1_id"),
            "disc_level2_id":   product.get("effective_discount_level2_id"),
            "inline_disc1_qty": product.get("effective_inline_discount1_qty"),
            "inline_disc1_pct": product.get("effective_inline_discount1_pct"),
            "inline_disc2_qty": product.get("effective_inline_discount2_qty"),
            "inline_disc2_pct": product.get("effective_inline_discount2_pct"),
            "discount_applied": 0.0,
            "total":            round((price + gct) * qty, 2),
            "barcode":          product["barcode"],
        }
        self._apply_discount(item)
        self.cart.append(item)
        self._refresh_table()
        self._update_totals()

        # Low stock warning
        if self._low_stock_warning:
            # sell_stock (from describe_packs above): for a linked case, the full
            # cases the shared stock makes, not the case row's own stock.
            stock = product["sell_stock"]
            if stock <= self._low_stock_threshold:
                self._show_low_stock_banner(line_name(product), stock_words(product))

    def _show_low_stock_banner(self, name: str, stock: str):
        """Brief warning banner when a product is low on stock."""
        from PyQt6.QtWidgets import QFrame, QLabel, QHBoxLayout
        from PyQt6.QtCore import QTimer
        banner = QFrame(self)
        banner.setObjectName("lowStockBanner")
        banner.setStyleSheet("""
            QFrame#lowStockBanner {
                background: #b45309;
                border-radius: 8px;
            }
        """)
        banner.setFixedSize(320, 48)
        bl = QHBoxLayout(banner)
        bl.setContentsMargins(14, 0, 14, 0)
        lbl = QLabel(f"⚠  Low stock: {name}  ({stock})")
        lbl.setStyleSheet("color:white;font-size:11px;font-weight:600;background:transparent;")
        bl.addWidget(lbl)
        # y=100 clears both the 44px topbar and the 50px search/checkout
        # row below it — this had the same y=56 bug as the other two
        # toasts (fixed earlier) but was missed in that pass since it's a
        # separate function triggered by a different event (low stock on
        # add-to-cart, not session open/resume).
        banner.move(self.width() - banner.width() - 20, 100)
        banner.show(); banner.raise_()
        QTimer.singleShot(3500, banner.deleteLater)

    def _on_cart_double_click(self, row: int, col: int):
        """Allow qty editing on double-click if the feature is enabled."""
        if not self._allow_qty_edit:
            return
        if col != 1:   # column 1 is Qty
            return
        if row >= len(self.cart):
            return
        item = self.cart[row]
        if item.get("sold_by"):
            self._reweigh(row)
            return
        editor = QtySpinBox(self.cart_table, value=item["qty"])
        editor.setStyleSheet(f"""
            QDoubleSpinBox {{
                background: {AMBER_BG};
                border: 2px solid {AMBER};
                border-radius: 4px;
                color: {DARK_CARD};
                font-weight: 600;
                padding: 0;
            }}
        """)
        self.cart_table.setCellWidget(row, col, editor)
        editor.setFocus()
        editor.selectAll()

        def _commit():
            new_qty = clean_qty(editor.value())
            item["qty"] = new_qty
            self._apply_discount(item)
            self.cart_table.removeCellWidget(row, col)
            self._refresh_table()
            self._update_totals()

        editor.editingFinished.connect(_commit)

    def _apply_discount(self, item):
        """Apply level-1 / level-2 discount based on qty thresholds.

        Priority:
          1. Named discount levels (discount_level1/2 FK → discount_levels table)
          2. Inline discount fields (inline_disc1/2_qty/pct) set by DBF import —
             these are stored directly on the product and never appear in the
             edit form, keeping the global levels list clean.
        """
        qty      = item["qty"]
        price    = item["price"]
        gct_unit = item["gct"]
        rules    = self._disc_rules
        disc_pct = 0.0

        # Named discount levels (global, editable in settings)
        lvl1_id = item.get("disc_level_id")
        lvl2_id = item.get("disc_level2_id")
        lvl1 = rules.get(lvl1_id)
        lvl2 = rules.get(lvl2_id)

        if lvl2 and qty >= lvl2["min_qty"]:
            disc_pct = lvl2["pct"]
        elif lvl1 and qty >= lvl1["min_qty"]:
            disc_pct = lvl1["pct"]

        # Inline discount fallback (DBF-imported, not in global levels list)
        if disc_pct == 0.0:
            i2_qty = item.get("inline_disc2_qty")
            i2_pct = item.get("inline_disc2_pct")
            i1_qty = item.get("inline_disc1_qty")
            i1_pct = item.get("inline_disc1_pct")
            if i2_qty and i2_pct and qty >= i2_qty:
                disc_pct = i2_pct
            elif i1_qty and i1_pct and qty >= i1_qty:
                disc_pct = i1_pct

        disc_per_unit            = round(price * disc_pct / 100, 2)
        item["discount_applied"] = disc_per_unit
        item["total"]            = round((price - disc_per_unit + gct_unit) * qty, 2)

    def _handle_remove(self, row: int):
        """Remove a single cart item — respects require_remove_auth setting."""
        if not (0 <= row < len(self.cart)): return
        if get_bool("require_remove_auth", False):
            from ui.cashier.void_dialog import VoidDialog
            dlg = VoidDialog(self.cart, pre_select=[row], mode="remove", parent=self)
            if dlg.exec():
                for it in dlg.voided_items:
                    if it in self.cart: self.cart.remove(it)
                self._refresh_table(); self._update_totals()
        else:
            self.cart.pop(row)
            self._refresh_table(); self._update_totals()

    def _update_qty(self, row: int, new_qty: int | float):
        """Called when inline qty spinbox changes."""
        if not (0 <= row < len(self.cart)): return
        item = self.cart[row]
        new_qty = clean_qty(new_qty)
        item["qty"] = new_qty
        # Reapply discount for new qty
        self._apply_discount(item)
        # Refresh just totals and the current row total cell (avoid full rebuild loop)
        self._update_totals()
        # Update total cell directly
        from PyQt6.QtGui import QColor
        C = Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignHCenter
        disc   = item.get("discount_applied", 0.0)
        disc_t = round(disc * new_qty, 2)
        dc     = AMBER_TABLE_TEXT if disc > 0 else "#767676"  # "#aaa" measured 2.3:1 on white, failed badly
        disc_item = QTableWidgetItem((f"-{format_currency(disc_t)}" if disc > 0 else "—"))
        disc_item.setForeground(QColor(dc)); disc_item.setTextAlignment(C)
        self.cart_table.setItem(row, 3, disc_item)
        gct_item = QTableWidgetItem(format_currency(item['gct'] * new_qty))
        gct_item.setForeground(QColor(AMBER_TABLE_TEXT)); gct_item.setTextAlignment(C)
        self.cart_table.setItem(row, 4, gct_item)
        total_item = QTableWidgetItem(format_currency(item['total']))
        total_item.setForeground(QColor(AMBER_TABLE_TEXT)); total_item.setTextAlignment(C)
        self.cart_table.setItem(row, 5, total_item)

    def _remove_from_cart(self, row: int):
        if 0 <= row < len(self.cart):
            self.cart.pop(row)
            self._refresh_table(); self._update_totals()

    def _clear_cart(self):
        """Clear Cart — always removes the entire cart, never a subset
        (no item picker/checkboxes, since there's nothing to choose here).
        When require_remove_auth is on, still gates behind a supervisor/
        manager password — clearing a cart is a removal action just like
        Remove Items, so it gets the same authorisation requirement, just
        without the pointless per-item selection UI. When the setting is
        off, a plain "are you sure?" confirmation still guards against a
        single misclick wiping an entire in-progress sale with no warning
        at all (there's no password gate in this path, so this is the
        only thing standing between one click and losing the whole cart)."""
        if not self.cart: return
        if get_bool("require_remove_auth", False):
            from ui.cashier.void_dialog import VoidDialog
            dlg = VoidDialog(
                self.cart, pre_select=list(range(len(self.cart))),
                mode="clear", require_auth=True, parent=self,
            )
            if dlg.exec():
                self.carts[self.active_cart] = []
                self._refresh_table(); self._update_totals()
        else:
            count = len(self.cart)
            total = sum(it.get("total", it["price"] * it["qty"]) for it in self.cart)
            reply = QMessageBox.question(
                self, "Clear Cart?",
                f"Remove all {count} item{'s' if count != 1 else ''} from this cart "
                f"({format_currency(total)})?\nThis cannot be undone.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if reply != QMessageBox.StandardButton.Yes:
                return
            self.carts[self.active_cart] = []
            self._refresh_table(); self._update_totals()

    # ── Cart navigation ───────────────────────────────────────────────

    def _prev_cart(self):
        self.active_cart = (self.active_cart - 1) % 3; self._switch_cart()

    def _next_cart(self):
        self.active_cart = (self.active_cart + 1) % 3; self._switch_cart()

    def _update_cart_label(self):
        """Update cart label with item count on a second line."""
        idx         = self.active_cart + 1
        total_items = len(self.cart)
        self._cart_lbl.setText(f"Cart {idx}")
        self._cart_lbl.setStyleSheet(
            f"color:{DARK};font-size:16px;font-weight:700;background:transparent;"
        )
        if total_items:
            self._cart_items_lbl.setText(f"({total_items} item{'s' if total_items != 1 else ''})")
            self._cart_items_lbl.setVisible(True)
        else:
            self._cart_items_lbl.setVisible(False)

    def _switch_cart(self):
        color = CART_COLORS[self.active_cart]
        self._update_cart_label()
        self._cart_section.setStyleSheet(f"background:{color};border:none;")
        # Totals bar cells — gct/discount/total keep their left-divider
        # border (see _build_totals_bar); only subtotal has none.
        for attr, has_divider in [
            ("subtotal_label_frame", False),
            ("gct_label_frame", True),
            ("discount_label_frame", True),
            ("total_label_frame", True),
        ]:
            w = getattr(self, attr, None)
            if w:
                border = "border-left:1px solid rgba(255,255,255,0.15);" if has_divider else "border:none;"
                w.setStyleSheet(f"background:{color};{border}")
        self.results_list.setVisible(False)
        self.search_input.clear()
        self._refresh_table(); self._update_totals()

    # ── Table refresh ─────────────────────────────────────────────────

    def _refresh_table(self):
        if hasattr(self, '_update_cart_label'): self._update_cart_label()
        self.cart_table.setRowCount(len(self.cart))
        self._empty_cart_lbl.setVisible(len(self.cart) == 0)
        self._position_empty_cart_lbl()
        C = Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignHCenter
        L = Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft

        for row, item in enumerate(self.cart):
            def cell(text, color=DARK_CARD, align=L):
                c = QTableWidgetItem(str(text))
                c.setForeground(QColor(color))
                c.setTextAlignment(align)
                return c

            disc   = item.get("discount_applied", 0.0)
            disc_t = round(disc * item["qty"], 2)
            dc     = AMBER_TABLE_TEXT if disc > 0 else "#767676"  # "#aaa" measured 2.3:1 on white, failed badly

            self.cart_table.setItem(row, 0, cell(line_name(item)))

            # A box only if cashiers may edit quantities here; otherwise just the number.
            unit = item.get("sold_by")
            self.cart_table.removeCellWidget(row, 1)     # rows are reused: drop the last one's control
            self.cart_table.setItem(row, 1, None)
            if unit and self._allow_qty_edit:
                weigh = QPushButton(qty_unit(item["qty"], unit))
                weigh.setToolTip("Change the weight")
                weigh.setCursor(Qt.CursorShape.PointingHandCursor)
                weigh.setStyleSheet(f"QPushButton{{background:transparent;color:{DARK_CARD};border:none;"
                                    f"font-size:12px;font-weight:600;padding:0;text-decoration:underline;}}")
                weigh.clicked.connect(lambda _, r=row: self._reweigh(r))
                self.cart_table.setCellWidget(row, 1, weigh)
            elif self._allow_qty_edit:
                qty_spin = QtySpinBox(value=item["qty"])       # whole numbers or decimals
                # Explicit fixed height, comfortably inside the 38px row height
                # set via setRowHeight() below. Left unset, a QSpinBox's natural
                # sizeHint (which includes its up/down buttons) varies by
                # platform/font metrics and can exceed the row height, clipping
                # the widget's bottom edge — reported as values other than the
                # initial "1" appearing cut off once the row is interacted with.
                qty_spin.setFixedHeight(30)
                qty_spin.setStyleSheet(f"""
                    QDoubleSpinBox{{background:transparent;color:{DARK_CARD};
                    border:none;font-size:12px;font-weight:600;padding:0;}}
                    QDoubleSpinBox:focus{{background:white;border:1px solid {AMBER};border-radius:4px;}}
                    QDoubleSpinBox::up-button,QDoubleSpinBox::down-button{{width:14px;height:14px;}}
                """)
                # Qt centers the spinbox widget within its cell fine on its own,
                # but a QSpinBox defaults to left-aligned text — unlike every
                # other numeric column here (Price/Discount/GCT/Total), which
                # explicitly center their QTableWidgetItem text. Left alone, the
                # qty digit sits shifted toward the left edge of an otherwise-
                # centered box, out of step with the centered numbers on either
                # side of it in the row.
                qty_spin.setAlignment(Qt.AlignmentFlag.AlignCenter)
                qty_spin.valueChanged.connect(lambda val, r=row: self._update_qty(r, val))
                self.cart_table.setCellWidget(row, 1, qty_spin)
            else:
                self.cart_table.setItem(row, 1, cell(qty_unit(item["qty"], unit), DARK_CARD, C))

            self.cart_table.setItem(row, 2, cell(
                format_currency(item['price']) + (f"/{unit}" if unit else ""), AMBER_TABLE_TEXT, C))
            self.cart_table.setItem(row, 3, cell(
                (f"-{format_currency(disc_t)}" if disc > 0 else "—"), dc, C
            ))
            self.cart_table.setItem(row, 4, cell(
                format_currency(item['gct'] * item['qty']), AMBER_TABLE_TEXT, C
            ))
            self.cart_table.setItem(row, 5, cell(format_currency(item['total']), AMBER_TABLE_TEXT, C))

            # A bare QPushButton passed to setCellWidget gets stretched by
            # Qt to fill the *entire* cell rect (60×38 here) — there's no
            # automatic centering. That's what made this look "off": a
            # 60×38 rectangle with a border-radius:4px doesn't read as a
            # centered icon button the way it does in every other icon-only
            # button in the app, which are all fixed-size. Wrapping it in a
            # small centering container fixes that regardless of column
            # width. The glyph itself is now hand-drawn (see
            # ui.shared.icons.draw_icon) rather than the "✕" symbol-font
            # character — symbol_font() guarantees the glyph exists on the
            # running system, but font metrics still vary per family, so
            # the character itself can sit slightly off-center within a
            # fixed-size button even once a font that has it is found.
            rm = QPushButton()
            rm.setIcon(draw_icon("clear", "white")); rm.setIconSize(QSize(12, 12))
            rm.setFixedSize(26, 26)
            rm.setStyleSheet(f"""
                QPushButton{{background:{RED};border:none;
                border-radius:5px;outline:none;}}
                QPushButton:hover{{background:#7A1E1E;}}
                QPushButton:pressed{{background:#5E1717;}}
            """)
            rm.setCursor(Qt.CursorShape.PointingHandCursor)
            rm.setToolTip("Remove item")
            rm.clicked.connect(lambda _, r=row: self._handle_remove(r))
            rm_wrap = QWidget()
            rw = QHBoxLayout(rm_wrap)
            rw.setContentsMargins(0, 0, 0, 0)
            rw.setAlignment(Qt.AlignmentFlag.AlignCenter)
            rw.addWidget(rm)
            self.cart_table.setCellWidget(row, 6, rm_wrap)
            self.cart_table.setRowHeight(row, 38)

    def _update_totals(self):
        # Update cart label (name + item count)
        self._update_cart_label()
        subtotal = sum(item["price"] * item["qty"] for item in self.cart)
        gct      = sum(item["gct"]   * item["qty"] for item in self.cart)
        discount = sum(item.get("discount_applied", 0.0) * item["qty"] for item in self.cart)
        total    = subtotal + gct - discount
        self.subtotal_label.setText(format_currency(subtotal))
        self.gct_label.setText(format_currency(gct))
        self.discount_label.setText(format_currency(discount))
        self.total_label.setText(format_currency(total))

    # ================================================================
    # CHECKOUT
    # ================================================================

    def _add_misc_item(self):
        """Open misc item dialog and add result to cart."""
        from ui.cashier.misc_dialog import MiscDialog
        dlg = MiscDialog(parent=self)
        if dlg.exec():
            item = dlg.result_item()
            if item:
                # Merge if same description already in cart
                for existing in self.cart:
                    if existing["name"] == item["name"] and existing["price"] == item["price"]:
                        existing["qty"] = clean_qty(existing["qty"] + item["qty"])
                        existing["total"] = round(
                            (existing["price"] + existing["gct"]) * existing["qty"], 2
                        )
                        self._refresh_table(); self._update_totals(); return
                self.cart.append(item)
                self._refresh_table(); self._update_totals()

    def _handle_void(self):
        """Remove Items button — always shows the item picker so a cashier
        can remove a subset of the cart. Whether a supervisor/manager
        password is required to confirm depends on require_remove_auth;
        the picker itself is no longer gated by that setting (previously,
        with the setting off, this button wiped the ENTIRE cart instead of
        letting anything be selected — same bug as Clear Cart ignoring
        selection, just in the opposite direction)."""
        if not self.cart: return
        from ui.cashier.void_dialog import VoidDialog
        dlg = VoidDialog(
            self.cart, pre_select=list(range(len(self.cart))),
            mode="void", require_auth=get_bool("require_remove_auth", False),
            parent=self,
        )
        if dlg.exec():
            for it in dlg.voided_items:
                if it in self.cart: self.cart.remove(it)
            self._refresh_table(); self._update_totals()

    def _open_supervisor_menu(self):
        """Supervisor button: one supervisor/manager password, then a short menu (paid-out,
        safe drop, change float, X-report, end of shift). See ui/shared/supervisor_tools_dialog.py."""
        from ui.shared.drawer_auth_dialog import DrawerAuthDialog
        from ui.shared.supervisor_tools_dialog import SupervisorToolsDialog
        auth = DrawerAuthDialog(
            parent=self, title="Supervisor",
            message="A supervisor or manager must sign in to use these tools.",
            button_text="Continue")
        if not auth.exec():
            return
        menu = SupervisorToolsDialog(self, self._session_id, auth.authorized_user,
                                     carts_empty=not any(self.carts))
        menu.exec()
        if menu.end_shift_requested:
            self._end_shift(menu.authorised_user)

    def _end_shift(self, supervisor: dict):
        """Close this cashier's session as `supervisor`, offer the cash count, log out."""
        from core.db_users import close_session, get_session_by_id
        from core.db_checkout import session_totals
        sid = self._session_id
        if not sid:
            return
        closed = close_session(sid, session_totals(sid).get("total_sales", 0), closed_by=supervisor["id"])
        if not closed:
            QMessageBox.warning(self, "End of shift", "This session was already closed.")
            return
        self._session_id = None            # set first, so our own session_closed handler ignores it
        from PyQt6.QtWidgets import QApplication
        app = QApplication.instance()
        if hasattr(app, "session_closed"):
            app.session_closed.emit(sid)   # lets open supervisor/manager screens refresh
        fresh = get_session_by_id(sid)
        from core.cash_drawer import count_by
        if fresh and fresh.get("float_amount") is not None and count_by() != "nobody":
            # Count now, or leave it pending for later.
            from ui.shared.cash_drawer_dialogs import CashDrawerDialog, cashier_count
            if count_by() == "cashier":
                cashier_count(self, sid, self.user["id"])
            else:
                CashDrawerDialog(self, sid, supervisor, focus_count=True).exec()
        self.logout_requested.emit()
        self.force_close()

    def _open_drawer_manual(self):
        """Open Drawer button — a no-sale drawer open, always supervisor/
        manager authorised (unlike Remove Items, this isn't gated by a
        setting — it leaves no receipt trail, so it's always gated)."""
        from ui.shared.drawer_auth_dialog import DrawerAuthDialog
        dlg = DrawerAuthDialog(parent=self)
        if dlg.exec():
            from utils.print_manager import open_drawer_manual
            open_drawer_manual(dlg.authorized_user, parent=self,
                               user_id=self.user["id"], session_id=self._session_id)

    def _handle_checkout(self):
        if not self.cart: return
        # Block if no active session
        if not self._session_id:
            QMessageBox.warning(self, "No Active Session",
                "You don't have an active session.\n"
                "Please ask your supervisor to open one.")
            return
        if not self._check_float(): return
        from ui.cashier.checkout_dialog import CheckoutDialog
        dlg = CheckoutDialog(self.cart, self.user, self._session_id, self)
        self._in_checkout = True
        try:
            paid = dlg.exec()
        finally:
            self._in_checkout = False
        if paid:
            self._show_change(dlg.change_given)
            if hasattr(dlg, "last_txn_id") and dlg.last_txn_id:
                self._last_txn_id = dlg.last_txn_id
                self._reprint_btn.setVisible(True)
            self.carts[self.active_cart] = []
            self._refresh_table(); self._update_totals()
            self.search_input.setFocus()
            # Auto-logout if supervisor closed the session during this sale
            if self._session_closing and self._count_due is None:
                self.logout_requested.emit()
                self.force_close()
        if self._count_due is not None:
            self._count_after_remote_close()

    def _check_float(self) -> bool:
        """False while this shift's float is still unconfirmed."""
        from core.db_users import get_session_by_id
        from core.cash_drawer import float_needs_confirming
        session = get_session_by_id(self._session_id) if self._session_id else None
        if not float_needs_confirming(session):
            return True
        from ui.shared.cash_drawer_dialogs import confirm_float
        return confirm_float(self, session, self.user["id"])

    def _count_after_remote_close(self):
        """A supervisor closed this shift from another screen: take the cashier's count,
        then log out."""
        sid, self._count_due = self._count_due, None
        if sid is None:
            return
        from ui.shared.cash_drawer_dialogs import cashier_count
        cashier_count(self, sid, self.user["id"])
        self.logout_requested.emit()
        self.force_close()

    def _on_session_closed_by_supervisor(self, session_id: int):
        """Called when the supervisor closes this cashier's session."""
        if session_id != self._session_id:
            return
        self._session_closing = True
        self._session_id      = None
        self._show_supervisor_closed_banner()
        from core.cash_drawer import count_by
        if count_by() == "cashier":
            self._count_due = session_id
            if not self._in_checkout:        # a sale being paid finishes first
                QTimer.singleShot(0, self._count_after_remote_close)

    def _on_session_opened_by_supervisor(self, user_id: int):
        """Called when the supervisor opens a session for this cashier."""
        if user_id != self.user["id"]:
            return
        # Only activate if we were waiting (session gate was blocking)
        if self._session_id is not None:
            return
        session = get_open_session(self.user["id"])
        if not session:
            return
        self._session_id      = session["id"]
        self._session_closing = False
        self._show_session_activated_banner()
        QTimer.singleShot(0, self._check_float)

    def _show_session_activated_banner(self):
        """Brief green banner shown when supervisor opens a session for this cashier."""
        from PyQt6.QtWidgets import QFrame, QLabel, QHBoxLayout
        from PyQt6.QtCore import QTimer
        banner = QFrame(self)
        banner.setObjectName("activatedBanner")
        banner.setStyleSheet(f"""
            QFrame#activatedBanner {{
                background: {GREEN};
                border-radius: 8px;
            }}
        """)
        banner.setFixedSize(340, 48)
        bl = QHBoxLayout(banner)
        bl.setContentsMargins(14, 0, 14, 0)
        from core.db_users import get_session_label
        lbl = QLabel(f"✓  Session {get_session_label(self._session_id)} opened — you can now process sales")
        lbl.setStyleSheet("color:white;font-size:11px;font-weight:600;background:transparent;")
        bl.addWidget(lbl)
        # y=100 clears BOTH the 44px topbar and the 50px search/checkout
        # row below it (44+50=94, +6px gap) — the old y=56 only cleared
        # the topbar and sat directly on top of the search bar/Checkout
        # button.
        banner.move(self.width() - banner.width() - 20, 100)
        banner.show(); banner.raise_()
        QTimer.singleShot(4000, banner.deleteLater)

    def _show_supervisor_closed_banner(self):
        """Persistent banner shown when supervisor closes the session."""
        from PyQt6.QtWidgets import QFrame, QLabel, QHBoxLayout
        banner = QFrame(self)
        banner.setObjectName("closedBanner")
        banner.setStyleSheet(f"""
            QFrame#closedBanner {{
                background: {RED};
                border: none;
                border-radius: 0px;
            }}
        """)
        banner.setFixedHeight(40)
        # Start after the F-key panel (110px) rather than x=0 — F-key
        # buttons run the full height of the window, not just the top
        # strip, so a full-width banner here would sit on top of F1 and
        # make it unclickable while the banner shows. Starting past the
        # F-key column keeps every quick-key button usable.
        _FKEY_PANEL_WIDTH = 110
        banner.setFixedWidth(self.width() - _FKEY_PANEL_WIDTH)
        bl = QHBoxLayout(banner)
        bl.setContentsMargins(16, 0, 16, 0)
        lbl = QLabel("⚠  Your session has been closed by your supervisor. "
                     "Complete your current sale to be logged out.")
        lbl.setStyleSheet("color:white;font-size:12px;font-weight:600;background:transparent;")
        bl.addWidget(lbl)
        # y=94 clears the topbar (44px) AND the search/checkout row below
        # it (50px) — the old y=48 sat directly on top of the search bar
        # and Checkout button, which is a real problem since this banner
        # is persistent (no auto-dismiss) and its own message tells the
        # cashier to use exactly those controls to complete their sale.
        banner.move(_FKEY_PANEL_WIDTH, 94)
        banner.show()
        banner.raise_()

    def _show_change(self, change: float):
        self._change_display.setText(format_currency(change))
        self._change_frame.setVisible(True)

    def _reprint_last(self):
        if not self._last_txn_id: return
        from utils.print_manager import reprint_receipt
        reprint_receipt(self._last_txn_id, parent=self)

    # ================================================================
    # PRICE CHECK
    # ================================================================

    def _price_check(self):
        """Open the new standalone price check dialog."""
        from ui.cashier.price_check_dialog import PriceCheckDialog
        dlg = PriceCheckDialog(parent=self)
        dlg._gct_rate = self._gct_rate
        if dlg.exec():
            product = dlg.get_selected_product()
            if product:
                self._add_to_cart(product, qty=1)
                self.search_input.setFocus()

    # ================================================================
    # LOGOUT
    # ================================================================

    def _handle_logout(self):
        # The carts only exist in memory, so logging out throws them away.
        n_items = sum(len(c) for c in self.carts)
        if n_items:
            total = sum(it.get("total", it["price"] * it["qty"])
                        for c in self.carts for it in c)
            msg = (f"You still have {n_items} item{'s' if n_items != 1 else ''} "
                   f"({format_currency(total)}) in your carts.\n\n"
                   "Logging out will discard them. Log out anyway?")
            title = "Items in Cart"
        else:
            msg, title = "Are you sure you want to logout?", "Logout"
        reply = QMessageBox.question(
            self, title, msg,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No if n_items else QMessageBox.StandardButton.NoButton,
        )
        if reply == QMessageBox.StandardButton.Yes:
            # Session stays open — only closed manually by supervisor
            self.logout_requested.emit()
            self.force_close()

    # ================================================================
    # DB HELPERS
    # ================================================================

    def _load_quick_keys(self) -> list:
        return get_quick_keys()

    def _load_discount_rules(self) -> dict:
        """Return {level_id: {min_qty, pct}} for named discount levels.

        Routes through db_products.py instead of raw SQL. Named
        discount_levels store percent as a FRACTION (0.05 = 5%) —
        converted to a raw percent number here (5.0) so it matches
        the /100 math in _apply_discount, which inline discount
        fields already use directly (they're stored as raw percent
        from the DBF-import convention — see dbf_import_tab.py).

        Note: the old version also built a self._inline_disc_rules
        dict via a second raw-SQL query, but nothing in this file ever
        read it — inline discount data flows through each cart item's
        own inline_disc1/2_qty/pct keys (set in _add_to_cart from the
        product's effective_inline_discount* fields), not from a
        separate lookup table. Dropped that dead computation.
        """
        try:
            from core.db_products import get_discount_levels
            levels = get_discount_levels()
            return {lvl["id"]: {"min_qty": lvl["min_qty"], "pct": lvl["percent"] * 100}
                    for lvl in levels}
        except Exception:
            return {}

    def _reload_discount_rules(self):
        """Refresh discount rules from DB (call after manager saves changes)."""
        self._disc_rules = self._load_discount_rules()

    # ================================================================
    # STYLE HELPERS
    # ================================================================

    def _fkey_style(self, active: bool) -> str:
        if not active:
            # Empty slot — dashed border, transparent fill, reads clearly
            # as "not configured" rather than a dimmer version of a live key.
            # #5b6472 measured ~2.9:1 against the dark panel — under the
            # 3:1 floor even for this large/muted placeholder text. #8a92a0
            # clears ~5.5:1 while still reading as clearly "unassigned"
            # next to a solid, amber-accented active key.
            return f"""QPushButton{{background:transparent;color:#8a92a0;
                border:1.5px dashed {DARK_4};border-radius:8px;font-size:10px;}}"""
        # Assigned key — solid fill + amber left-accent stripe, so it's
        # immediately visually distinct from an empty slot at a glance,
        # not just readable by squinting at the text color.
        return f"""
            QPushButton{{background:{DARK_4};color:white;
            border:1px solid {DARK_4};border-left:4px solid {AMBER};
            border-radius:8px;font-size:10px;font-weight:600;
            text-align:center;padding-left:2px;}}
            QPushButton:hover{{background:{AMBER};border-color:{AMBER};color:white;}}
            QPushButton:pressed{{background:{AMBER_DARK};}}
        """

    def _nav_btn_style(self) -> str:
        return """QPushButton{
            background:rgba(0,0,0,0.25);color:white;
            border:2px solid rgba(255,255,255,0.5);border-radius:17px;
            font-size:16px;font-weight:800;min-width:34px;min-height:34px;}
            QPushButton:hover{background:rgba(0,0,0,0.5);border-color:white;}
        """

    def _pill_btn_style(self) -> str:
        return f"""
            QPushButton{{background:{DARK_4};color:#ccc;
            border:1px solid #3a3a3a;border-radius:15px;
            font-size:11px;font-weight:500;padding:0 14px;}}
            QPushButton:hover{{border-color:{AMBER};color:{AMBER};}}
        """
