"""
ui/supervisor/product_dialog.py
Add / edit product — modal dialog.

Replaces the old always-visible right-panel form in the Products tab with a
pop-up, styled to match ui/manager/user_dialog.py: dark header with a title +
close icon, a scrollable white body with labeled fields/sections, and a
footer button row (Delete / Cancel / Save).

Usage:
    dlg = ProductDialog(self.user, self)                        # add
    dlg = ProductDialog(self.user, self, editing_id=pid)         # edit
    if dlg.exec() == QDialog.DialogCode.Accepted:
        self._load_products(self.product_search.text())   # list changed — refresh
"""

import sqlite3

from utils.quantity import clean_qty, qty_unit
from ui.shared.qty_spinbox import QtySpinBox
from PyQt6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QLineEdit, QComboBox, QCheckBox, QFrame, QWidget, QMessageBox,
    QScrollArea, QSpinBox, QDoubleSpinBox, QAbstractSpinBox,
)
from PyQt6.QtCore import Qt, QSize, QTimer, QEvent
from PyQt6.QtGui import QColor, QDoubleValidator, QPainter, QPen, QIcon, QPixmap

from ui.shared.theme import (
    AMBER, AMBER_DARK, AMBER_LIGHTEST,
    DARK, DARK_CARD, WHITE, WARM_WHITE,
    BORDER, MUTED, LABEL_TEXT, GREEN, RED, RED_LIGHT,
)
from utils.currency import format_currency
from core.db_products import (
    get_product_by_id, get_group_members, add_product, update_product, delete_product,
    get_groups, get_variant_groups, get_variant_group_by_id, add_variant_group,
    update_alias_group, update_variant_group, adjust_variant_group_stock,
    get_discount_levels, cascade_single_cost_to_cases, adjust_stock,
    save_product, get_pack_info,
)
from core import case_pricing as cp
from ui.supervisor.barcode_check import BarcodeWarning
from ui.supervisor.packaging_panels import AddSinglePanel, AddCasePanel, CasePriceRule, JoinGroupDialog
from core.db_config import get as cfg_get
from config import DB_PRODUCTS
from ui.shared.checkbox import make_checkbox
from ui.shared.icons import chevron_png

# AMBER_DARK (#BA7517) as text measured ~3.7:1 against white — under the
# 4.5:1 WCAG floor for small text. Scoped locally rather than changing
# the shared constant, which is used correctly elsewhere in this file as
# a background/border/accent color.
AMBER_TEXT_ON_LIGHT = "#8a5510"


class ProductDialog(QDialog):
    """Add or edit a single product, as a pop-up (mirrors UserDialog)."""

    def __init__(self, user: dict, parent=None, editing_id: int | None = None):
        super().__init__(parent)
        self.user = user
        self._editing_product_id = editing_id
        self._kept_price = 0.0
        self.setModal(True)
        self.setMinimumSize(820, 560)
        self.setMaximumSize(980, 720)
        self.resize(900, 720)
        self.setSizeGripEnabled(True)
        self.setStyleSheet(f"background:{WHITE};")
        self._build_ui()
        self._setup_keyboard()
        if editing_id:
            self._prefill(editing_id)
        else:
            self._reset_form()

    # ── Keyboard: Enter (a scanner's last key) moves on to the next field ─────

    def _setup_keyboard(self):
        """No button is the dialog's default, so Enter never presses one (it used to open the Alias
        Group picker), and Enter in a text box moves to the next box like Tab does."""
        for b in self.findChildren(QPushButton):
            b.setAutoDefault(False); b.setDefault(False)
        for e in self.findChildren(QLineEdit):
            e.installEventFilter(self)

    def eventFilter(self, obj, event):
        if (event.type() == QEvent.Type.KeyPress and isinstance(obj, QLineEdit)
                and event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
                and not (event.modifiers() & Qt.KeyboardModifier.ShiftModifier)):
            warnings = (self.barcode_warning, self.single_panel.barcode_warning,
                        self.addcase_panel.barcode_warning)
            if any(obj is w.edit and w.check() for w in warnings):
                obj.selectAll()      # stay here, so the next scan replaces the taken barcode
                return True
            self._focus_next_field()
            return True
        return super().eventFilter(obj, event)

    def _focus_next_field(self):
        """Move focus to the next text box, number box or list, skipping buttons and read-only boxes."""
        start = self.focusWidget()
        for _ in range(40):
            if not self.focusNextChild():
                return
            w = self.focusWidget()
            if w is start:
                return
            if isinstance(w, QLineEdit) and not w.isReadOnly():
                return
            if isinstance(w, (QComboBox, QAbstractSpinBox)) and w is not self.f_sold_by:   # rarely changed
                return

    # ================================================================
    # UI SHELL
    # ================================================================

    def _build_ui(self):
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        # Header
        hdr = QFrame(); hdr.setFixedHeight(52)
        hdr.setStyleSheet(f"background:{DARK};")
        hl = QHBoxLayout(hdr); hl.setContentsMargins(18, 0, 18, 0)
        self.title_lbl = QLabel("➕  Add Product")
        self.title_lbl.setStyleSheet("color:white;font-size:14px;font-weight:700;")
        x = QPushButton(); x.setFixedSize(28, 28)
        x.setIcon(self._draw_x_icon("white")); x.setIconSize(QSize(14, 14))
        x.setCursor(Qt.CursorShape.PointingHandCursor)
        x.setStyleSheet(
            "QPushButton{background:transparent;border:none;}"
            "QPushButton:hover{background:rgba(255,255,255,0.12);border-radius:14px;}"
        )
        x.clicked.connect(self.reject)
        hl.addWidget(self.title_lbl); hl.addStretch(); hl.addWidget(x)
        lay.addWidget(hdr)

        # Scrollable body
        scroll = QScrollArea(); scroll.setWidgetResizable(True)
        scroll.setStyleSheet(f"QScrollArea{{background:{WHITE};border:none;}}")
        fw = QWidget(); fw.setStyleSheet(f"background:{WHITE};")
        flay = QVBoxLayout(fw)
        flay.setContentsMargins(20, 16, 20, 8); flay.setSpacing(8)
        self._build_form(flay)
        scroll.setWidget(fw)
        self._scroll = scroll
        lay.addWidget(scroll, stretch=1)

        # Footer
        footer = QFrame()
        footer.setStyleSheet(f"background:{WHITE};border-top:1px solid {BORDER};")
        fl = QHBoxLayout(footer); fl.setContentsMargins(20, 12, 20, 12); fl.setSpacing(10)

        self.delete_btn = QPushButton("Delete"); self.delete_btn.setFixedHeight(40)
        self.delete_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.delete_btn.setStyleSheet(f"""
            QPushButton{{background:{RED_LIGHT};color:{RED};border:none;
            border-radius:20px;font-size:13px;font-weight:600;padding:0 16px;}}
            QPushButton:hover{{background:{RED};color:white;}}
        """)
        self.delete_btn.clicked.connect(self._delete)
        self.delete_btn.setVisible(False)

        self.cancel_btn = QPushButton("Cancel"); self.cancel_btn.setFixedHeight(40)
        self.cancel_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.cancel_btn.setStyleSheet(f"""
            QPushButton{{background:{DARK_CARD};color:white;border:none;
            border-radius:20px;font-size:13px;font-weight:600;padding:0 20px;}}
            QPushButton:hover{{background:#444;}}
        """)
        self.cancel_btn.clicked.connect(self.reject)

        self.save_btn = QPushButton("💾  Save Product"); self.save_btn.setFixedHeight(40)
        self.save_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.save_btn.setStyleSheet(self._accent_btn())
        self.save_btn.clicked.connect(self._save)

        fl.addWidget(self.delete_btn)
        fl.addStretch()
        fl.addWidget(self.cancel_btn)
        fl.addWidget(self.save_btn)
        lay.addWidget(footer)

    # ================================================================
    # FORM BODY  (ported from SupervisorWindow._build_product_form)
    # ================================================================

    def _build_form(self, lay: QVBoxLayout):
        def _divider():
            d = QFrame(); d.setFrameShape(QFrame.Shape.HLine)
            d.setStyleSheet(f"background:{BORDER};max-height:1px;border:none;")
            return d

        def _section(title):
            l = QLabel(title.upper())
            l.setStyleSheet(f"color:{MUTED};font-size:10px;font-weight:700;letter-spacing:1px;")
            return l

        # ── Type: Regular item | Case (and, for a case, what it is made of) ──
        lay.addWidget(_section("Type"))
        type_row = QHBoxLayout(); type_row.setSpacing(8)
        self.type_regular = self._type_button("Regular item")
        self.type_case = self._type_button("Case")
        self.type_regular.setToolTip("An ordinary product: a single item, or an item that has cases")
        self.type_case.setToolTip("A case (pack) made of singles")
        self.type_regular.clicked.connect(lambda: self._on_type_clicked("regular"))
        self.type_case.clicked.connect(lambda: self._on_type_clicked("case"))
        self.made_of_lbl = self._flabel("Made of")
        self.made_of = QComboBox(); self.made_of.setFixedHeight(34); self.made_of.setStyleSheet(self._combo_style())
        self.made_of.addItem("A new single (this case is the master)", "single_new")
        self.made_of.addItem("An existing single", "single_existing")
        self.made_of.addItem("A variant group (a mixed case)", "group")
        self.made_of.activated.connect(lambda _: self._on_made_of_changed())
        type_row.addWidget(self.type_regular); type_row.addWidget(self.type_case)
        type_row.addSpacing(12); type_row.addWidget(self.made_of_lbl); type_row.addWidget(self.made_of)
        self.made_of.setMinimumWidth(330)
        type_row.addStretch(1)
        lay.addLayout(type_row)
        self.type_regular.setChecked(True)
        self.made_of_lbl.setVisible(False); self.made_of.setVisible(False)
        lay.addSpacing(4)

        # ── Top split: Identity+Pricing (left) | Discounts+Flags (right) ─
        top_row = QHBoxLayout(); top_row.setSpacing(24)
        left_col  = QVBoxLayout(); left_col.setSpacing(8)
        right_col = QVBoxLayout(); right_col.setSpacing(8)

        # ── Section 1: Identity (left column) ─────────────────────────
        left_col.addWidget(_section("Identity"))
        self.f_barcode = self._field("Barcode", "Scan or type barcode")
        self.f_name    = self._field("Name",    "e.g. COCA COLA 330ML")
        for lbl, inp in [self.f_barcode, self.f_name]:
            left_col.addWidget(lbl); left_col.addWidget(inp)
            if inp is self.f_barcode[1]:
                self.barcode_warning = BarcodeWarning(inp, lambda: self._editing_product_id)
                left_col.addWidget(self.barcode_warning)

        # ── Section 2: Pricing (left column) ──────────────────────────
        left_col.addSpacing(4)
        left_col.addWidget(_divider())
        left_col.addSpacing(2)
        left_col.addWidget(_section("Pricing"))

        price_row = QHBoxLayout(); price_row.setSpacing(8)
        unit_col, cost_col, sell_col = QVBoxLayout(), QVBoxLayout(), QVBoxLayout()
        for col in (unit_col, cost_col, sell_col):
            col.setSpacing(4)
            price_row.addLayout(col, stretch=1)
        unit_col.addWidget(self._flabel("Sold by"))
        self.f_sold_by = QComboBox(); self.f_sold_by.setFixedHeight(34)
        self.f_sold_by.setStyleSheet(self._combo_style())
        for text, unit in (("Each", None), ("Weight: lb", "lb"), ("Weight: kg", "kg")):
            self.f_sold_by.addItem(text, unit)
        self.f_sold_by.setToolTip("Weighed products are priced, costed and stocked per lb or kg")
        self.f_sold_by.currentIndexChanged.connect(self._on_sold_by_changed)
        unit_col.addWidget(self.f_sold_by)

        self.f_cost = self._field("Cost", "0.00")
        self.f_cost[1].setFixedHeight(36); self.f_sold_by.setFixedHeight(36)
        self.f_cost[1].setValidator(QDoubleValidator(0, 999999, 2))
        self.f_cost[1].textChanged.connect(self._calc_selling_price)
        cost_col.addWidget(self.f_cost[0]); cost_col.addWidget(self.f_cost[1])

        sell_col.addWidget(self._flabel("Selling Price"))
        self.f_price = QLineEdit(); self.f_price.setReadOnly(True); self.f_price.setFixedHeight(36)
        self.f_price.setMinimumWidth(110)
        self.f_price.setPlaceholderText("Needs cost")
        self.f_price.setStyleSheet(
            f"QLineEdit{{background:#0d1a10;color:{GREEN};border:1px solid #1a3a20;"
            f"border-radius:6px;padding:0 10px;font-size:14px;font-weight:700;}}"
            f"QLineEdit::placeholder{{color:#5c7a68;font-weight:500;}}"
        )
        self.f_price_hint = QLabel(""); self.f_price_hint.setStyleSheet(f"color:{MUTED};font-size:10px;")
        sell_col.addWidget(self.f_price)
        left_col.addLayout(price_row)
        left_col.addWidget(self.f_price_hint)

        left_col.addSpacing(2)
        left_col.addWidget(self._flabel("Product Group"))
        self.f_group = QComboBox(); self.f_group.setStyleSheet(self._combo_style())
        self.f_group.currentIndexChanged.connect(self._calc_selling_price)
        self._populate_groups(); left_col.addWidget(self.f_group)

        self.group_box = QWidget(); self.group_box.setStyleSheet("background:transparent;")
        grp_row = QHBoxLayout(self.group_box); grp_row.setSpacing(8); grp_row.setContentsMargins(0, 0, 0, 0)
        alias_col   = QVBoxLayout(); alias_col.setSpacing(4)
        variant_col = QVBoxLayout(); variant_col.setSpacing(4)
        alias_col.addWidget(self._flabel("Alias Group"))
        from ui.shared.searchable_group_combo import SearchableGroupCombo
        self.f_alias_group = SearchableGroupCombo("alias")
        alias_col.addWidget(self.f_alias_group)
        variant_col.addWidget(self._flabel("Variant Group"))
        self.f_variant_group = SearchableGroupCombo("variant")
        variant_col.addWidget(self.f_variant_group)
        grp_row.addLayout(alias_col); grp_row.addLayout(variant_col)
        left_col.addWidget(self.group_box)
        left_col.addStretch()

        # ── Section 3: Discounts (right column) ───────────────────────
        right_col.addWidget(_section("Discounts"))
        disc_row = QVBoxLayout(); disc_row.setSpacing(8)
        d1_col = QVBoxLayout(); d1_col.setSpacing(4)
        d2_col = QVBoxLayout(); d2_col.setSpacing(4)

        d1_col.addWidget(self._flabel("Discount Level 1"))
        self.f_disc1 = QComboBox(); self.f_disc1.setStyleSheet(self._combo_style())
        self._populate_discount_levels(self.f_disc1); d1_col.addWidget(self.f_disc1)
        self.f_disc1_custom = self._build_custom_disc_inputs("1")
        self.f_disc1_custom.setVisible(False)
        d1_col.addWidget(self.f_disc1_custom)
        self.f_disc1.currentIndexChanged.connect(
            lambda: self.f_disc1_custom.setVisible(
                self.f_disc1.currentData() == "custom"))

        d2_col.addWidget(self._flabel("Discount Level 2"))
        self.f_disc2 = QComboBox(); self.f_disc2.setStyleSheet(self._combo_style())
        self._populate_discount_levels(self.f_disc2); d2_col.addWidget(self.f_disc2)
        self.f_disc2_custom = self._build_custom_disc_inputs("2")
        self.f_disc2_custom.setVisible(False)
        d2_col.addWidget(self.f_disc2_custom)
        self.f_disc2.currentIndexChanged.connect(
            lambda: self.f_disc2_custom.setVisible(
                self.f_disc2.currentData() == "custom"))

        disc_row.addLayout(d1_col); disc_row.addLayout(d2_col)
        right_col.addLayout(disc_row)

        # ── Section 4: Flags (right column) ───────────────────────────
        right_col.addSpacing(4)
        right_col.addWidget(_divider())
        right_col.addSpacing(2)
        right_col.addWidget(_section("Flags"))
        flags_row = QHBoxLayout(); flags_row.setSpacing(16)
        self.t_gct  = self._toggle("GCT Applicable", True)
        flags_row.addWidget(self.t_gct); flags_row.addStretch()
        right_col.addLayout(flags_row)
        # t_case ("made of an existing single / a variant group") and t_add_single ("made of a new
        # single") are the dialog's internal state: the Type bar and "Made of" drive them and they
        # are not shown. t_add_case is the one visible option, for a regular item.
        self.t_case = self._toggle("Case Item")
        self.t_add_single = self._toggle("Add Single")
        self.t_add_case = self._toggle("Also add a case of this item")
        self.t_add_case.setToolTip("Create a case made of this item (or, if it is in a variant group, "
                                   "of the whole group) when you save")
        pack_row = QHBoxLayout(); pack_row.setSpacing(16)
        pack_row.addWidget(self.t_add_case); pack_row.addStretch()
        right_col.addLayout(pack_row)
        self.pack_note = QLabel(""); self.pack_note.setWordWrap(True)
        self.pack_note.setStyleSheet(f"color:{AMBER_TEXT_ON_LIGHT};font-size:11px;font-weight:600;")
        self.pack_note.setVisible(False)
        right_col.addWidget(self.pack_note)
        # Case Item / Add Single / Add Case are three ways of describing a pair: pick at most one.
        self.f_variant_group.selectionChanged.connect(lambda *_: self._refresh_pkg_preview())
        self.t_case.stateChanged.connect(lambda st: self._on_pkg_changed("case", st))
        self.t_add_single.stateChanged.connect(lambda st: self._on_pkg_changed("single", st))
        self.t_add_case.stateChanged.connect(lambda st: self._on_pkg_changed("addcase", st))
        self._follower = False          # editing a single that is cut from a case
        self._pair_role = None
        self._pair_case_product_id = None
        right_col.addStretch()

        top_row.addLayout(left_col, stretch=1)
        top_row.addLayout(right_col, stretch=1)
        lay.addLayout(top_row)

        # ── Case Box — shown when "Case Item" is ticked ─────────────
        self.case_box = QFrame(); self.case_box.setVisible(False)
        self.case_box.setStyleSheet(f"background:{AMBER_LIGHTEST};border:1px solid {AMBER};border-radius:6px;")
        cb_lay = QVBoxLayout(self.case_box); cb_lay.setContentsMargins(10,10,10,10); cb_lay.setSpacing(6)

        self.case_mode_lbl = self._flabel("Case Mode"); self.case_mode_lbl.setVisible(False)
        cb_lay.addWidget(self.case_mode_lbl)
        mode_row = QHBoxLayout(); mode_row.setSpacing(16)
        # Styled as checkboxes (matching the rest of the app's checkbox
        # look — a real checkmark glyph, not just a flat color fill) but
        # behave like a two-way radio group: exactly one is always
        # checked, enforced manually below since QCheckBox has no native
        # mutual-exclusivity the way sibling QRadioButtons did.
        self.case_mode_linked  = make_checkbox("Linked to specific product", checked=True)
        self.case_mode_variant = make_checkbox("Linked to a variant group", checked=False)
        for cb in (self.case_mode_linked, self.case_mode_variant):
            mode_row.addWidget(cb)
            cb.setVisible(False)      # the Type bar's "Made of" picks the mode
        mode_row.addStretch()
        cb_lay.addLayout(mode_row)
        self.case_mode_linked.clicked.connect(lambda: self._select_case_mode(True))
        self.case_mode_variant.clicked.connect(lambda: self._select_case_mode(False))

        # ── Mode 1 panel: linked to a specific single product ─────────
        # Split into a selector column (left) and a restock column (right)
        # so it uses the dialog's extra width instead of stacking tall.
        self.case_mode1_frame = QFrame()
        self.case_mode1_frame.setStyleSheet("background:transparent;border:none;")
        m1_outer = QHBoxLayout(self.case_mode1_frame); m1_outer.setContentsMargins(0,4,0,0); m1_outer.setSpacing(20)
        m1_left = QVBoxLayout(); m1_left.setSpacing(6)
        m1_right = QVBoxLayout(); m1_right.setSpacing(6)

        m1_left.addWidget(self._flabel("Parent Single Product"))
        from ui.shared.searchable_product_combo import SearchableProductCombo
        # a variant-group member may be a case's parent: the case then takes the group's cost and stock
        self.f_case_parent = SearchableProductCombo(exclude_variant_members=False)
        self.f_case_parent.selectionChanged.connect(lambda pid, name: self._on_case_parent_changed())
        m1_left.addWidget(self.f_case_parent)
        self.f_case_cost_hint = QLabel("")
        self.f_case_cost_hint.setStyleSheet(f"color:{MUTED};font-size:10px;")
        m1_left.addWidget(self.f_case_cost_hint)
        m1_left.addWidget(self._flabel("Units per Case"))
        self.f_case_qty = QtySpinBox(maximum=9999)
        self.f_case_qty.setStyleSheet(self._input_style())
        self.f_case_qty.valueChanged.connect(self._on_case_parent_changed)
        m1_left.addWidget(self.f_case_qty)
        m1_left.addWidget(self._flabel("Case Price"))
        self.case_rule = CasePriceRule()
        self.case_rule.changed.connect(self._on_case_parent_changed)
        m1_left.addWidget(self.case_rule)
        m1_left.addStretch()

        m1_right.addWidget(self._flabel("Restock via Case"))
        self.case_stock_lbl = QLabel("Select a parent product to see stock.")
        self.case_stock_lbl.setStyleSheet(f"color:{DARK_CARD};font-size:11px;font-weight:600;")
        self.case_stock_lbl.setWordWrap(True)
        m1_right.addWidget(self.case_stock_lbl)
        m1_restock_row = QHBoxLayout(); m1_restock_row.setSpacing(6)
        self.case_restock_qty = QSpinBox()
        self.case_restock_qty.setMinimum(1); self.case_restock_qty.setMaximum(9999)
        self.case_restock_qty.setStyleSheet(self._input_style())
        m1_restock_row.addWidget(self.case_restock_qty, stretch=1)
        self.case_restock_add_btn = QPushButton("＋  Add Cases")
        self.case_restock_add_btn.setFixedHeight(30); self.case_restock_add_btn.setEnabled(False)
        self.case_restock_add_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.case_restock_add_btn.setStyleSheet(
            f"QPushButton{{background:transparent;color:{GREEN};border:1.5px solid {GREEN};"
            f"border-radius:6px;font-size:11px;font-weight:700;padding:0 8px;}}"
            f"QPushButton:hover{{background:{GREEN};color:white;}}"
            f"QPushButton:disabled{{color:{MUTED};border-color:{BORDER};}}")
        self.case_restock_add_btn.clicked.connect(self._case_restock_add)
        self.case_restock_remove_btn = QPushButton("−  Remove")
        self.case_restock_remove_btn.setFixedHeight(30); self.case_restock_remove_btn.setEnabled(False)
        self.case_restock_remove_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.case_restock_remove_btn.setStyleSheet(
            f"QPushButton{{background:transparent;color:{RED};border:1.5px solid {RED};"
            f"border-radius:6px;font-size:11px;font-weight:700;padding:0 8px;}}"
            f"QPushButton:hover{{background:{RED};color:white;}}"
            f"QPushButton:disabled{{color:{MUTED};border-color:{BORDER};}}")
        self.case_restock_remove_btn.clicked.connect(self._case_restock_remove)
        m1_restock_row.addWidget(self.case_restock_add_btn)
        m1_restock_row.addWidget(self.case_restock_remove_btn)
        m1_right.addLayout(m1_restock_row)
        self.case_restock_feedback = QLabel("")
        self.case_restock_feedback.setStyleSheet(f"font-size:10px;font-weight:600;")
        m1_right.addWidget(self.case_restock_feedback)
        m1_right.addStretch()

        m1_outer.addLayout(m1_left, stretch=1)
        m1_outer.addLayout(m1_right, stretch=1)
        cb_lay.addWidget(self.case_mode1_frame)

        # ── Mode 2 panel: linked to a variant group ─────────────────────
        # Same left/right split as Mode 1: selectors on the left, the
        # restock controls on the right.
        self.case_mode2_frame = QFrame(); self.case_mode2_frame.setVisible(False)
        self.case_mode2_frame.setStyleSheet("background:transparent;border:none;")
        m2_outer = QHBoxLayout(self.case_mode2_frame); m2_outer.setContentsMargins(0,4,0,0); m2_outer.setSpacing(20)
        m2_left = QVBoxLayout(); m2_left.setSpacing(6)
        m2_right = QVBoxLayout(); m2_right.setSpacing(6)

        m2_left.addWidget(self._flabel("Variant Group"))
        m2_grp_row = QHBoxLayout(); m2_grp_row.setSpacing(6)
        # a searchable list (one page at a time), not a drop-down that holds every group
        self.f_case_variant_group_combo = SearchableGroupCombo("variant", allow_manage=False)
        self.f_case_variant_group_combo.selectionChanged.connect(self._on_case_variant_group_changed)
        m2_grp_row.addWidget(self.f_case_variant_group_combo, stretch=1)
        new_grp_btn = QPushButton("＋")
        new_grp_btn.setFixedSize(32, 32)
        new_grp_btn.setToolTip("Create a new variant group")
        new_grp_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        new_grp_btn.setStyleSheet(
            f"QPushButton{{background:{AMBER};color:{DARK};border:none;"
            f"border-radius:6px;font-size:16px;font-weight:700;}}"
            f"QPushButton:hover{{background:{AMBER_DARK};color:{DARK};}}")
        new_grp_btn.clicked.connect(self._create_variant_group_inline)
        m2_grp_row.addWidget(new_grp_btn)
        m2_left.addLayout(m2_grp_row)
        self.case_grp_info_lbl = QLabel("")
        self.case_grp_info_lbl.setStyleSheet(f"color:{MUTED};font-size:10px;")
        self.case_grp_info_lbl.setWordWrap(True)
        m2_left.addWidget(self.case_grp_info_lbl)
        m2_left.addWidget(self._flabel("Units per Case (for this product)"))
        self.f_case_qty2 = QtySpinBox(maximum=9999)
        self.f_case_qty2.setStyleSheet(self._input_style())
        self.f_case_qty2.valueChanged.connect(self._on_case_variant_group_changed)
        m2_left.addWidget(self.f_case_qty2)
        m2_left.addWidget(self._flabel("Case Price"))
        self.case_rule2 = CasePriceRule()
        self.case_rule2.changed.connect(self._on_case_variant_group_changed)
        m2_left.addWidget(self.case_rule2)
        m2_left.addWidget(self._flabel("Discount"))
        self.f_case_disc_src = QComboBox(); self.f_case_disc_src.setMinimumHeight(32)
        self.f_case_disc_src.setStyleSheet(self._combo_style())
        self.f_case_disc_src.addItem("Custom discount (set in Discounts)", "custom")
        self.f_case_disc_src.addItem("Use the group's discount (follows the group)", "group")
        self.f_case_disc_src.currentIndexChanged.connect(self._apply_case_discount_state)
        m2_left.addWidget(self.f_case_disc_src)
        m2_left.addStretch()

        m2_right.addWidget(self._flabel("Restock Variant Group Stock"))
        self.pool_stock_lbl = QLabel("Select a variant group to see its stock.")
        self.pool_stock_lbl.setStyleSheet(f"color:{DARK_CARD};font-size:11px;font-weight:600;")
        self.pool_stock_lbl.setWordWrap(True)
        m2_right.addWidget(self.pool_stock_lbl)
        m2_restock_row = QHBoxLayout(); m2_restock_row.setSpacing(6)
        self.pool_restock_qty = QtySpinBox()
        self.pool_restock_qty.setStyleSheet("QDoubleSpinBox{padding:0 6px;}")
        m2_restock_row.addWidget(self.pool_restock_qty, stretch=1)
        self.pool_restock_add_btn = QPushButton("＋  Add Stock")
        self.pool_restock_add_btn.setFixedHeight(30); self.pool_restock_add_btn.setEnabled(False)
        self.pool_restock_add_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.pool_restock_add_btn.setStyleSheet(
            f"QPushButton{{background:transparent;color:{GREEN};border:1.5px solid {GREEN};"
            f"border-radius:6px;font-size:11px;font-weight:700;padding:0 8px;}}"
            f"QPushButton:hover{{background:{GREEN};color:white;}}"
            f"QPushButton:disabled{{color:{MUTED};border-color:{BORDER};}}")
        self.pool_restock_add_btn.clicked.connect(self._case_variant_group_restock_add)
        self.pool_restock_remove_btn = QPushButton("−  Remove")
        self.pool_restock_remove_btn.setFixedHeight(30); self.pool_restock_remove_btn.setEnabled(False)
        self.pool_restock_remove_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.pool_restock_remove_btn.setStyleSheet(
            f"QPushButton{{background:transparent;color:{RED};border:1.5px solid {RED};"
            f"border-radius:6px;font-size:11px;font-weight:700;padding:0 8px;}}"
            f"QPushButton:hover{{background:{RED};color:white;}}"
            f"QPushButton:disabled{{color:{MUTED};border-color:{BORDER};}}")
        self.pool_restock_remove_btn.clicked.connect(self._case_variant_group_restock_remove)
        m2_restock_row.addWidget(self.pool_restock_add_btn)
        m2_restock_row.addWidget(self.pool_restock_remove_btn)
        m2_right.addLayout(m2_restock_row)
        self.pool_restock_feedback = QLabel("")
        self.pool_restock_feedback.setStyleSheet(f"font-size:10px;font-weight:600;")
        m2_right.addWidget(self.pool_restock_feedback)
        m2_right.addStretch()

        m2_outer.addLayout(m2_left, stretch=1)
        m2_outer.addLayout(m2_right, stretch=1)
        cb_lay.addWidget(self.case_mode2_frame)

        lay.addWidget(self.case_box)

        # ── Add Single / Add Case panels (ui/supervisor/packaging_panels.py) ──
        self.single_panel = AddSinglePanel(); self.single_panel.setVisible(False)
        self.addcase_panel = AddCasePanel();  self.addcase_panel.setVisible(False)
        for panel in (self.single_panel, self.addcase_panel):
            # their new barcode mustn't be the one in this product's own Barcode box either
            panel.barcode_warning.other_box = self.f_barcode[1]
            self.f_barcode[1].textChanged.connect(panel.barcode_warning.check)
        self.single_panel.unlink_btn.clicked.connect(self._unlink)
        lay.addWidget(self.single_panel)
        lay.addWidget(self.addcase_panel)

        # ── Section 5: Stock (edit only) ──────────────────────────────
        lay.addSpacing(4)
        lay.addWidget(_divider())
        self.stock_section = QFrame()
        self.stock_section.setVisible(False)
        self.stock_section.setStyleSheet(f"background:transparent;")
        sl = QVBoxLayout(self.stock_section); sl.setContentsMargins(0,0,0,0); sl.setSpacing(6)
        sl.addWidget(_divider())
        sl.addWidget(_section("Stock Adjustment"))

        self.stock_current_lbl = QLabel("Current stock: —")
        self.stock_current_lbl.setStyleSheet(f"color:{DARK_CARD};font-size:13px;font-weight:600;")
        sl.addWidget(self.stock_current_lbl)

        adj_row = QHBoxLayout(); adj_row.setSpacing(8)
        self.stock_qty = QtySpinBox(maximum=99999); self.stock_qty.setFixedHeight(34)
        self.stock_qty.setStyleSheet(
            f"QDoubleSpinBox{{background:{WHITE};color:{DARK_CARD};border:1px solid {BORDER};"
            f"border-radius:7px;padding:0 8px;}} QDoubleSpinBox:focus{{border-color:{AMBER};}}")
        self.stock_qty.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
        self.stock_reason = QComboBox(); self.stock_reason.setFixedHeight(34)
        self.stock_reason.setStyleSheet(self._combo_style())
        for r in ["Restock", "Damaged", "Correction", "Other"]:
            self.stock_reason.addItem(r)
        adj_row.addWidget(self.stock_qty, stretch=1)
        adj_row.addWidget(self.stock_reason, stretch=2)
        sl.addLayout(adj_row)

        stock_btn_row = QHBoxLayout(); stock_btn_row.setSpacing(8)
        self.stock_add_btn = QPushButton("＋  Add Stock"); self.stock_add_btn.setFixedHeight(32)
        self.stock_add_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.stock_add_btn.setStyleSheet(
            f"QPushButton{{background:transparent;color:{GREEN};border:1.5px solid {GREEN};"
            f"border-radius:7px;font-size:12px;font-weight:700;}}"
            f"QPushButton:hover{{background:{GREEN};color:white;}}"
        )
        self.stock_add_btn.clicked.connect(self._stock_add)
        self.stock_remove_btn = QPushButton("−  Remove"); self.stock_remove_btn.setFixedHeight(32)
        self.stock_remove_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.stock_remove_btn.setStyleSheet(
            f"QPushButton{{background:transparent;color:{RED};border:1.5px solid {RED};"
            f"border-radius:7px;font-size:12px;font-weight:700;}}"
            f"QPushButton:hover{{background:{RED};color:white;}}"
        )
        self.stock_remove_btn.clicked.connect(self._stock_remove)
        stock_btn_row.addWidget(self.stock_add_btn, stretch=1)
        stock_btn_row.addWidget(self.stock_remove_btn, stretch=1)
        sl.addLayout(stock_btn_row)
        right_col.addSpacing(4)
        right_col.addWidget(self.stock_section)
        right_col.addStretch()

        lay.addStretch()

    # ================================================================
    # DATA — reset / prefill / save / delete
    # ================================================================

    def _reset_form(self):
        self._editing_product_id = None
        self._kept_price = 0.0
        self.title_lbl.setText("➕  Add Product")
        self.delete_btn.setVisible(False)
        for _, inp in [self.f_barcode, self.f_name, self.f_cost]:
            inp.clear()
        self.f_group.setCurrentIndex(0)
        self.f_alias_group.clear_value()
        self.f_variant_group.clear_value()
        self.f_disc1.setCurrentIndex(0); self.f_disc2.setCurrentIndex(0)
        self.f_disc1_custom.setVisible(False); self.f_disc2_custom.setVisible(False)
        self.f_disc1_qty.setValue(1); self.f_disc1_pct.setValue(5.0)
        self.f_disc2_qty.setValue(1); self.f_disc2_pct.setValue(10.0)
        self.t_gct.setChecked(True); self.t_case.setChecked(False)
        self.f_price.clear(); self.f_price_hint.clear()
        self.stock_section.setVisible(False)
        self.f_case_parent.clear_value()
        self.f_case_parent.exclude_id(None)
        self.f_case_cost_hint.setText("")
        self.case_restock_qty.setValue(1)
        self.case_restock_feedback.setText("")
        self.case_mode_linked.setChecked(True)
        self.case_mode_variant.setChecked(False)  # no auto-exclusivity now that these are checkboxes, not radios
        self.f_case_qty2.setValue(1)
        self.f_sold_by.setEnabled(True)
        self.f_sold_by.setCurrentIndex(0)
        self.pool_restock_qty.setValue(1)
        self.pool_restock_feedback.setText("")
        self.case_grp_info_lbl.setText("")
        self.f_group.setEnabled(True)
        self.f_group.setToolTip("")
        self._reset_packaging()
        self.f_barcode[1].setFocus()

    def _prefill(self, pid: int):
        p = get_product_by_id(pid)
        if not p:
            return
        self._editing_product_id = pid
        self._kept_price = p["effective_selling_price"] or 0.0
        self.title_lbl.setText("✎  Edit Product")
        self.delete_btn.setVisible(True)
        self.f_barcode[1].setText(p["barcode"])
        self.f_name[1].setText(p["name"])
        self.f_cost[1].setText(str(p["effective_cost"]))
        self.f_price.setText(f"{format_currency(p['effective_selling_price'])}")
        self.t_gct.setChecked(bool(p["gct_applicable"]))
        self.f_sold_by.setCurrentIndex(max(0, self.f_sold_by.findData(p.get("sold_by"))))
        self.t_case.setChecked(bool(p["is_case"]) and p.get("case_master") != "case")
        if p["is_case"] and p.get("case_master") != "case":
            is_variant_mode = bool(p.get("case_variant_group_id"))
            self._select_case_mode(not is_variant_mode)   # also shows the matching panel
            if is_variant_mode:
                self.f_case_qty2.setValue(p.get("case_qty") or 1)
                self.case_rule2.set_values(p.get("case_price_mode"), p.get("pack_discount_pct"), p.get("selling_price"))
                self.f_case_disc_src.blockSignals(True)
                self.f_case_disc_src.setCurrentIndex(1 if p.get("discount_follows_group") else 0)
                self.f_case_disc_src.blockSignals(False)
                self._populate_case_variant_group_combo(select_id=p.get("case_variant_group_id"))
                self.f_group.setEnabled(True)
                self.f_group.setToolTip("")
            else:
                if p.get("case_qty"):
                    self.f_case_qty.setValue(p["case_qty"])
                self.case_rule.set_values(p.get("case_price_mode"), p.get("pack_discount_pct"), p.get("selling_price"))
                self._populate_case_parents(select_id=p.get("case_product_id"))
                if p.get("case_product_id"):
                    self.f_group.setEnabled(False)
                    self.f_group.setToolTip(
                        "Group is inherited from the parent single product.\n"
                        "Change the parent to change the group."
                    )
                else:
                    self.f_group.setEnabled(True)
                    self.f_group.setToolTip("")
        for i in range(self.f_group.count()):
            if self.f_group.itemData(i) == p.get("group_id"):
                self.f_group.setCurrentIndex(i); break
        self.f_alias_group.set_value(p.get("alias_group_id"))
        self.f_variant_group.set_value(p.get("variant_group_id"))

        if p.get("inline_discount1_qty") and p.get("inline_discount1_pct"):
            for i in range(self.f_disc1.count()):
                if self.f_disc1.itemData(i) == "custom":
                    self.f_disc1.setCurrentIndex(i); break
            self.f_disc1_qty.setValue(int(p["inline_discount1_qty"]))
            self.f_disc1_pct.setValue(float(p["inline_discount1_pct"]))
            self.f_disc1_custom.setVisible(True)
        else:
            self.f_disc1_custom.setVisible(False)
            for i in range(self.f_disc1.count()):
                if self.f_disc1.itemData(i) == p.get("discount_level1_id"):
                    self.f_disc1.setCurrentIndex(i); break

        if p.get("inline_discount2_qty") and p.get("inline_discount2_pct"):
            for i in range(self.f_disc2.count()):
                if self.f_disc2.itemData(i) == "custom":
                    self.f_disc2.setCurrentIndex(i); break
            self.f_disc2_qty.setValue(int(p["inline_discount2_qty"]))
            self.f_disc2_pct.setValue(float(p["inline_discount2_pct"]))
            self.f_disc2_custom.setVisible(True)
        else:
            self.f_disc2_custom.setVisible(False)
            for i in range(self.f_disc2.count()):
                if self.f_disc2.itemData(i) == p.get("discount_level2_id"):
                    self.f_disc2.setCurrentIndex(i); break

        stock = p.get("effective_stock", 0)
        if p.get("variant_group_id"):
            self.stock_current_lbl.setText(
                f"Current stock: {stock} {p.get('sold_by') or ('unit' if stock == 1 else 'units')}  "
                f"(shared with {p.get('variant_group_name', 'variant group')})"
            )
        else:
            self.stock_current_lbl.setText(f"Current stock: {stock} {p.get('sold_by') or ('unit' if stock == 1 else 'units')}")
        self.stock_qty.setValue(1)
        self.stock_reason.setCurrentIndex(0)
        self.stock_section.setVisible(not p["is_case"])
        if self._case_is_variant_mode():
            # setting the Product Group above redraws the price from cost x its margin: put the case's own back
            self._on_case_variant_group_changed()
        self._apply_case_discount_state()
        self._apply_pack_role(p)
        self._sync_type_ui()

    def _apply_pack_role(self, p: dict):
        """Show how this product sits in a case/single pair, and lock what must not be edited here."""
        info = get_pack_info(p["id"])
        role = info["role"]
        self._pair_role = role
        self._pair_case_product_id = p.get("case_product_id")
        if role == "case_master":
            self.t_add_single.setChecked(True)
            self.single_panel.load(p, info["single"])
            self.single_panel.update_preview(p["cost"], p["selling_price"])
            self.pack_note.setText("This case is the master: its single follows it.")
            self.pack_note.setVisible(True)
            for cb in (self.t_case, self.t_add_single, self.t_add_case):
                cb.setEnabled(False)
            self.f_alias_group.setEnabled(False); self.f_variant_group.setEnabled(False)
        elif role == "single_master":
            cases = "; ".join(f"{c['name']} ×{c['case_qty']:g}{' ' + p['sold_by'] if p.get('sold_by') else ''}" for c in info["cases"])
            self.pack_note.setText(f"Cases of this single: {cases}. Their prices follow it.")
            self.pack_note.setVisible(True)
            self.addcase_panel.show_existing(info["cases"])
            self.t_add_single.setEnabled(False); self.t_case.setEnabled(False)
            self.t_add_single.setToolTip("This single already has cases, so it can't become a case itself")
        elif role == "single_follower":
            c = info["case"]
            how = ("its own price" if c["single_price_mode"] == "manual" else
                   f"the case price ÷ {c['case_qty']}" + (f" + {c['single_premium_pct']:g}%" if c["single_premium_pct"] else ""))
            self.pack_note.setText(f"Single of {c['name']} (×{c['case_qty']}). Cost follows the case; price is {how}. "
                                   "Change it on the case. Pick an alias or variant group below to hand control "
                                   "to the group instead.")
            self.pack_note.setVisible(True)
            self._follower = True
            self.f_cost[1].setEnabled(False)
            for cb in (self.t_case, self.t_add_single, self.t_add_case):
                cb.setEnabled(False)
        elif role == "case_of_single":
            self.t_add_single.setEnabled(False); self.t_add_case.setEnabled(False)

    def _save(self):
        barcode = self.f_barcode[1].text().strip()
        name    = self.f_name[1].text().strip()
        if not barcode or not name:
            QMessageBox.warning(self, "Missing Fields", "Barcode and Name are required."); return
        try:    cost = float(self.f_cost[1].text() or 0)
        except: QMessageBox.warning(self, "Invalid Cost", "Enter a valid cost."); return
        group_id         = self.f_group.currentData()
        alias_group_id   = self.f_alias_group.selected_id()
        variant_group_id = self.f_variant_group.selected_id()

        # Case Item = this product is a case of a single (or variant group) that already exists.
        is_case             = self.t_case.isChecked()
        is_variant_mode     = is_case and self.case_mode_variant.isChecked()
        case_variant_group_id = self.f_case_variant_group_combo.selected_id() if is_variant_mode else None
        case_product_id     = self.f_case_parent.selected_id() if (is_case and not is_variant_mode) else None
        if is_case:
            case_qty = self.f_case_qty2.value() if is_variant_mode else self.f_case_qty.value()
        else:
            case_qty = None
        case_price_mode = pack_discount_pct = None

        case_profit_pct = self._case_profit()

        if is_case and case_product_id:
            parent = get_product_by_id(case_product_id)
            v = self.case_rule.values()
            try:
                mode, pct = cp.check_case_mode(v["case_price_mode"], v["pack_discount_pct"])
            except ValueError as e:
                QMessageBox.warning(self, "Case Price", str(e)); return
            if mode == "manual" and v["case_price"] <= 0:
                QMessageBox.warning(self, "Case Price", "Enter the case's price."); return
            u_cost  = parent["effective_cost"] if parent else 0.0
            u_price = parent["effective_selling_price"] if parent else 0.0
            if cp.follows_single(u_cost, u_price, mode):
                cost, selling_price = cp.price_case(cost, self._get_selling_price(cost, group_id), u_cost,
                                                    u_price, case_qty or 1, mode, pct, case_profit_pct)
                self.f_cost[1].setText(str(cost))
            else:
                selling_price = self._get_selling_price(cost, group_id)
            if mode == "manual":
                selling_price = v["case_price"]
            case_price_mode = None if mode == "markup" else mode
            pack_discount_pct = pct
        elif is_variant_mode and case_variant_group_id:
            g = get_variant_group_by_id(case_variant_group_id)
            v = self.case_rule2.values()
            try:
                mode, pct = cp.check_case_mode(v["case_price_mode"], v["pack_discount_pct"])
            except ValueError as e:
                QMessageBox.warning(self, "Case Price", str(e)); return
            if mode == "manual" and v["case_price"] <= 0:
                QMessageBox.warning(self, "Case Price", "Enter the case's price."); return
            cost, selling_price = cp.price_case(cost, self._get_selling_price(cost, group_id),
                                                g["cost"] if g else 0.0, g["selling_price"] if g else 0.0,
                                                case_qty or 1, mode, pct, case_profit_pct)
            if mode == "manual":
                selling_price = v["case_price"]
            self.f_cost[1].setText(str(cost))
            case_price_mode = None if mode == "markup" else mode
            pack_discount_pct = pct
        else:
            selling_price = self._get_selling_price(cost, group_id)

        follow_group_discount = self._case_follows_group_discount()
        disc1_id = None if follow_group_discount else self.f_disc1.currentData()
        disc2_id = None if follow_group_discount else self.f_disc2.currentData()
        if disc1_id == "custom": disc1_id = None
        if disc2_id == "custom": disc2_id = None

        kwargs = dict(
            barcode=barcode, name=name,
            sold_by=self.f_sold_by.currentData(),
            cost=cost, selling_price=selling_price,
            group_id=group_id,
            alias_group_id=alias_group_id,
            variant_group_id=variant_group_id,
            gct_applicable=int(self.t_gct.isChecked()),
            is_case=int(is_case),
            case_qty=case_qty,
            case_product_id=case_product_id,
            case_variant_group_id=case_variant_group_id,
            case_price_mode=case_price_mode,
            pack_discount_pct=pack_discount_pct,
            discount_level1_id=disc1_id,
            discount_level2_id=disc2_id,
        )
        if follow_group_discount:
            # the case keeps no discount of its own: the cashier reads the group's, live
            for k in ("inline_discount1_qty", "inline_discount1_pct", "inline_discount2_qty", "inline_discount2_pct"):
                kwargs[k] = None
        elif self.f_disc1.currentData() == "custom":
            kwargs["inline_discount1_qty"] = self.f_disc1_qty.value()
            kwargs["inline_discount1_pct"] = self.f_disc1_pct.value()
        elif self.f_disc1.currentData() is not None:
            kwargs["inline_discount1_qty"] = None
            kwargs["inline_discount1_pct"] = None
        if follow_group_discount:
            pass
        elif self.f_disc2.currentData() == "custom":
            kwargs["inline_discount2_qty"] = self.f_disc2_qty.value()
            kwargs["inline_discount2_pct"] = self.f_disc2_pct.value()
        elif self.f_disc2.currentData() is not None:
            kwargs["inline_discount2_qty"] = None
            kwargs["inline_discount2_pct"] = None

        if self._case_is_variant_mode() and not follow_group_discount:
            none_set = all(kwargs.get(k) is None for k in (
                "discount_level1_id", "discount_level2_id", "inline_discount1_qty", "inline_discount2_qty"))
            if none_set:
                # Custom with no discount: all-empty would mean "follow the group", so keep a 0 rule that
                # says "the shop chose none" (a rule of 0 pieces / 0 % never discounts anything)
                kwargs["inline_discount1_qty"] = 0
                kwargs["inline_discount1_pct"] = 0.0

        # ── packaging: Add Single / Add Case / a pair that already exists ──
        packaging = None
        if self._pair_role == "case_master":
            # a case that already has its single: take the new units / single price rule
            kwargs.update(is_case=1, case_product_id=self._pair_case_product_id, case_master="case",
                          alias_group_id=None, variant_group_id=None, case_variant_group_id=None,
                          case_price_mode=None, pack_discount_pct=None, **self.single_panel.pair_fields())
            packaging = {"kind": "pair_edit", "single_price": self.single_panel.rule.price.value()}
        elif self.t_add_single.isChecked():
            packaging = self.single_panel.packaging()
        elif self.t_add_case.isChecked():
            packaging = self.addcase_panel.packaging()
        if self._follower:
            # a single cut from a case: cost and price come from the case, not from this form
            for k in ("cost", "selling_price"):
                kwargs.pop(k, None)
            if alias_group_id or variant_group_id:
                # picking a group hands control to it: show what changes and ask first
                dlg = JoinGroupDialog(self._editing_product_id,
                                      {"alias_group_id": alias_group_id, "variant_group_id": variant_group_id}, self)
                if dlg.exec() != QDialog.DialogCode.Accepted:
                    return
                packaging = dlg.packaging()
            else:
                for k in ("alias_group_id", "variant_group_id"):
                    kwargs.pop(k, None)

        try:
            old = get_product_by_id(self._editing_product_id) if self._editing_product_id else None
            res = save_product(self._editing_product_id, kwargs, packaging)
            pid = res["id"]
            if old and not self._follower:
                # Compare with what the form showed: a group member's price and cost are its GROUP's.
                # Its own columns can be stale (they are not kept in step), so comparing with them
                # missed an edit that happened to match the stale value (the group stayed at the
                # other price and the edit was silently lost).
                price_changed = round(old["effective_selling_price"], 2) != round(selling_price, 2)
                cost_changed  = round(old["effective_cost"], 4) != round(cost, 4)
                if (price_changed or cost_changed) and (alias_group_id or variant_group_id):
                    self._sync_group_members(cost, selling_price, alias_group_id, variant_group_id)
            extra = ""
            if packaging and packaging["kind"] == "add_single":
                extra = f"\nIts single '{packaging['single_name'].strip().upper()}' was created."
                if res["moved_stock"]:
                    extra += f"\n{res['moved_stock']} units of stock moved to the single."
            elif packaging and packaging["kind"] in ("add_case", "add_group_case"):
                extra = f"\nIts case '{packaging['case_name'].strip().upper()}' was created."
            elif packaging and packaging["kind"] == "join_group":
                extra = "\nThe group took over as master and the case was repriced from it."
                if res["moved_stock"]:
                    extra += f"\n{res['moved_stock']} units of stock moved into the group."
            n = len(res["cases"]) if not (packaging and packaging["kind"] == "join_group") else 0
            if n:
                QMessageBox.information(
                    self, "Case Prices Updated",
                    f"Cost change cascaded to {n} linked case product{'s' if n != 1 else ''}.\n"
                    f"Case selling prices have been recalculated.")
            if old:
                QMessageBox.information(self, "Saved", f"'{name}' updated.{extra}")
            else:
                QMessageBox.information(self, "Added", f"'{name}' added.{extra}")
            self.accept()
        except Exception as e:
            QMessageBox.critical(self, "Error", str(e))

    def _delete(self):
        if not self._editing_product_id:
            return
        p = get_product_by_id(self._editing_product_id)
        name = p["name"] if p else "this product"
        reply = QMessageBox.question(
            self, "Delete", f"Delete '{name}'?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        if reply != QMessageBox.StandardButton.Yes:
            return
        try:
            delete_product(self._editing_product_id)
            self.accept()
        except Exception as e:
            QMessageBox.critical(self, "Delete Failed", str(e))

    def _sync_group_members(self, cost: float, selling_price: float,
                            alias_group_id, variant_group_id):
        """Push an edited cost/price up to the owning group (group is
        authoritative — members defer to it via effective_cost/price)."""
        affected_cases = []
        if alias_group_id:
            affected_cases += update_alias_group(alias_group_id, cost=cost, selling_price=selling_price)
        if variant_group_id:
            affected_cases += update_variant_group(variant_group_id, cost=cost, selling_price=selling_price)

        if affected_cases:
            names = ", ".join(c["name"] for c in affected_cases)
            QMessageBox.information(
                self, "Case Prices Updated",
                f"Cost (${cost:.4f}) and price ({format_currency(selling_price)}) synced to the group.\n"
                f"Linked case product{'s' if len(affected_cases) != 1 else ''} repriced: {names}"
            )

    # ================================================================
    # STOCK ADJUSTMENT (edit only)
    # ================================================================

    def _stock_add(self):
        if not self._editing_product_id: return
        qty    = clean_qty(self.stock_qty.value())
        reason = self.stock_reason.currentText()
        adjust_stock(self._editing_product_id, qty, reason, self.user["id"])
        p = get_product_by_id(self._editing_product_id)
        stock = p["effective_stock"] if p else 0
        self.stock_current_lbl.setText(f"Current stock: {stock} {p.get('sold_by') or ('unit' if stock == 1 else 'units')}")
        self.stock_qty.setValue(1)

    def _stock_remove(self):
        if not self._editing_product_id: return
        qty    = clean_qty(self.stock_qty.value())
        reason = self.stock_reason.currentText()
        adjust_stock(self._editing_product_id, -qty, reason, self.user["id"])
        p = get_product_by_id(self._editing_product_id)
        stock = p["effective_stock"] if p else 0
        self.stock_current_lbl.setText(f"Current stock: {stock} {p.get('sold_by') or ('unit' if stock == 1 else 'units')}")
        self.stock_qty.setValue(1)

    # ================================================================
    # PRICING HELPERS
    # ================================================================

    def _calc_selling_price(self):
        try:    cost = float(self.f_cost[1].text() or 0)
        except: return
        gid = self.f_group.currentData()
        price = self._get_selling_price(cost, gid)
        self.f_price.setText(f"{format_currency(price)}")
        m = self._group_markup(gid)
        self.f_price_hint.setText(f"= {format_currency(cost)} × (1 + {m*100:.0f}%) = {format_currency(price)}" if m and cost else "")
        self._refresh_pkg_preview()

    def _get_selling_price(self, cost, group_id):
        m = self._group_markup(group_id)
        if not cost:
            return self._kept_price
        return round(cost * (1 + m), 2) if m else cost

    def _group_markup(self, group_id) -> float:
        if not group_id: return 0.0
        try:
            con = sqlite3.connect(DB_PRODUCTS)
            row = con.execute("SELECT profit_margin FROM groups WHERE id=?", (group_id,)).fetchone()
            con.close(); return float(row[0]) if row and row[0] else 0.0
        except: return 0.0

    # ================================================================
    # PACKAGING: Case Item / Add Single / Add Case
    # ================================================================

    def _reset_packaging(self):
        for cb in (self.t_add_single, self.t_add_case):
            cb.blockSignals(True); cb.setChecked(False); cb.blockSignals(False)
        for cb in (self.t_case, self.t_add_single, self.t_add_case):
            cb.setEnabled(True); cb.setToolTip(cb.toolTip())
        self.single_panel.clear(); self.single_panel.setVisible(False)
        self.addcase_panel.clear(); self.addcase_panel.setVisible(False)
        self.case_rule.set_values("markup", None, 0.0)
        self.case_rule2.set_values("markup", None, 0.0)
        self.f_case_disc_src.blockSignals(True); self.f_case_disc_src.setCurrentIndex(0)   # Custom
        self.f_case_disc_src.blockSignals(False)
        self.pack_note.setVisible(False)
        self._follower = False
        self._pair_role = None
        self._pair_case_product_id = None
        self.f_cost[1].setEnabled(True)
        self.f_alias_group.setEnabled(True); self.f_variant_group.setEnabled(True)
        self._sync_type_ui()

    def _on_pkg_changed(self, which: str, state):
        """Case Item, Add Single and Add Case are three ways of describing a pair: at most one."""
        if bool(state):
            for key, cb in (("case", self.t_case), ("single", self.t_add_single), ("addcase", self.t_add_case)):
                if key != which and cb.isChecked():
                    cb.blockSignals(True); cb.setChecked(False); cb.blockSignals(False)
        self._on_case_toggled(self.t_case.isChecked())
        single, addcase = self.t_add_single.isChecked(), self.t_add_case.isChecked()
        self.single_panel.setVisible(single)
        self.addcase_panel.setVisible(addcase)
        if single:
            # a case can't be in an alias or variant group
            self.f_alias_group.clear_value(); self.f_variant_group.clear_value()
        self.f_alias_group.setEnabled(not single)
        self.f_variant_group.setEnabled(not single)
        if single or self.t_case.isChecked():
            self.stock_section.setVisible(False)
        else:
            self.stock_section.setVisible(bool(self._editing_product_id))
        self._refresh_pkg_preview()
        self._sync_type_ui()
        if bool(state) and which in ("single", "addcase"):
            # the panel sits below the fold at 720 px: bring it into view
            panel = self.single_panel if which == "single" else self.addcase_panel
            QTimer.singleShot(0, lambda: self._scroll.ensureWidgetVisible(panel, 0, 24))

    # ── Type bar: Regular item | Case, and what a case is made of ─────────────

    def _type_button(self, text: str) -> QPushButton:
        b = QPushButton(text); b.setCheckable(True); b.setFixedHeight(34); b.setMinimumWidth(120)
        b.setCursor(Qt.CursorShape.PointingHandCursor)
        b.setStyleSheet(
            f"QPushButton{{background:{WHITE};color:{DARK_CARD};border:1.5px solid {BORDER};border-radius:17px;"
            f"font-size:12px;font-weight:600;padding:0 16px;}}"
            f"QPushButton:hover{{border-color:{AMBER};}}"
            f"QPushButton:checked{{background:{AMBER};color:{DARK};border-color:{AMBER};font-weight:700;}}"
            f"QPushButton:disabled{{color:{MUTED};background:#f2efe9;}}")
        return b

    def _is_case_type(self) -> bool:
        return self.t_case.isChecked() or self.t_add_single.isChecked()

    def _on_type_clicked(self, which: str):
        if which == "regular":
            if self.t_case.isChecked(): self.t_case.setChecked(False)
            if self.t_add_single.isChecked(): self.t_add_single.setChecked(False)
        else:
            if self.t_add_case.isChecked(): self.t_add_case.setChecked(False)
            if not self._is_case_type():
                self._apply_made_of()
                # a case can't be in an alias or variant group
                self.f_alias_group.clear_value(); self.f_variant_group.clear_value()
        self._sync_type_ui()

    def _on_made_of_changed(self):
        self._apply_made_of()
        self._sync_type_ui()

    def _apply_made_of(self):
        """Turn the 'Made of' choice into the dialog's internal case state."""
        key = self.made_of.currentData()
        if key == "single_new":
            self.t_add_single.setChecked(True)
        else:
            if self.t_add_single.isChecked(): self.t_add_single.setChecked(False)
            self.t_case.setChecked(True)
            self._select_case_mode(key == "single_existing")

    def _sync_type_ui(self):
        """Make the Type bar, 'Made of', and what a case hides agree with the dialog's state."""
        if not hasattr(self, "type_case") or not hasattr(self, "single_panel"):
            return
        is_case = self._is_case_type()
        locked = not self.t_case.isEnabled()            # a linked case / follower can't change type
        for b, on in ((self.type_regular, not is_case), (self.type_case, is_case)):
            b.blockSignals(True); b.setChecked(on); b.blockSignals(False)
            b.setEnabled(not locked)
        self.made_of_lbl.setVisible(is_case); self.made_of.setVisible(is_case)
        if self.t_add_single.isChecked():
            idx = 0
        elif self.t_case.isChecked():
            idx = 1 if self.case_mode_linked.isChecked() else 2
        else:
            idx = self.made_of.currentIndex()
        self.made_of.blockSignals(True); self.made_of.setCurrentIndex(idx); self.made_of.blockSignals(False)
        self.made_of.setEnabled(not locked)
        self.made_of.model().item(0).setEnabled(self.t_add_single.isEnabled())   # a linked case can't be re-made
        self.t_add_case.setVisible(not is_case)
        self.group_box.setVisible(not is_case)
        unit = self.f_sold_by.currentData()
        self.f_cost[0].setText("Cost of the whole case" if is_case else f"Cost per {unit}" if unit else "Cost")

    def _current_cost_price(self) -> tuple[float, float]:
        try:
            cost = float(self.f_cost[1].text() or 0)
        except ValueError:
            return 0.0, 0.0
        return cost, self._get_selling_price(cost, self.f_group.currentData())

    def _refresh_pkg_group(self):
        """Offer 'a mixed case of the whole group' in Add Case when this product is in a variant group."""
        if not hasattr(self, "addcase_panel"):
            return
        gid = self.f_variant_group.selected_id()
        self.addcase_panel.set_group(get_variant_group_by_id(gid) if gid else None)

    def _refresh_pkg_preview(self):
        if not hasattr(self, "single_panel"):
            return
        self._refresh_pkg_group()
        cost, price = self._current_cost_price()
        self.single_panel.update_preview(cost, price)
        if self._editing_product_id and self._pair_role == "single_master":
            p = get_product_by_id(self._editing_product_id)
            if p:
                cost, price = p["effective_cost"], p["effective_selling_price"]
        self.addcase_panel.update_preview(cost, price)

    def _unlink(self):
        pid = self._editing_product_id
        if not pid:
            return
        r = QMessageBox.question(
            self, "Unlink single",
            "Unlink the single from this case?\n\nBoth stay as ordinary products with the prices they have "
            "now. The single will no longer follow the case.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        if r != QMessageBox.StandardButton.Yes:
            return
        try:
            save_product(pid, {}, {"kind": "unlink"})
        except Exception as e:
            QMessageBox.critical(self, "Error", str(e)); return
        QMessageBox.information(self, "Unlinked", "The case and its single are now separate products.")
        self.accept()

    # ================================================================
    # CASE TOGGLE + MODE SWITCH
    # ================================================================

    def _on_case_toggled(self, state):
        self.case_box.setVisible(bool(state))
        if bool(state):
            self.f_case_parent.exclude_id(self._editing_product_id)
            self.stock_section.setVisible(False)
            self._populate_case_variant_group_combo()
            self._on_case_mode_changed()
        else:
            self.f_case_parent.clear_value()
            self.f_case_cost_hint.setText("")
            self.f_group.setEnabled(True)
            self.f_group.setToolTip("")
            self.stock_section.setVisible(bool(self._editing_product_id))
            self._apply_case_discount_state()

    def _select_case_mode(self, linked: bool):
        """Enforce the two case-mode checkboxes as a two-way exclusive
        choice: clicking either one always selects it and deselects the
        other, so the pair can never end up both checked or both
        unchecked — matching what the old QRadioButton pair guaranteed
        automatically, now that they're styled as checkboxes instead."""
        self.case_mode_linked.blockSignals(True)
        self.case_mode_variant.blockSignals(True)
        self.case_mode_linked.setChecked(linked)
        self.case_mode_variant.setChecked(not linked)
        self.case_mode_linked.blockSignals(False)
        self.case_mode_variant.blockSignals(False)
        self._on_case_mode_changed()

    def _on_case_mode_changed(self):
        linked = self.case_mode_linked.isChecked()
        self.case_mode1_frame.setVisible(linked)
        self.case_mode2_frame.setVisible(not linked)
        if linked:
            self._on_case_parent_changed()
        else:
            self._on_case_variant_group_changed()
        self._apply_case_discount_state()

    # ── Mode 1 helpers ────────────────────────────────────────────────────────

    def _on_sold_by_changed(self, *_):
        """Show the unit beside the cost and the size of a case."""
        unit = self.f_sold_by.currentData()
        if not self._is_case_type():
            self.f_cost[0].setText(f"Cost per {unit}" if unit else "Cost")
        else:
            self.f_cost[0].setText("Cost of the whole case")
        for box in (self.f_case_qty, self.f_case_qty2, self.single_panel.units, self.addcase_panel.units):
            box.setSuffix(f" {unit}" if unit else "")

    def _follow_unit(self, unit, locked: bool):
        """A case is measured the way what it's made of is."""
        if locked:
            self.f_sold_by.setCurrentIndex(max(0, self.f_sold_by.findData(unit)))
        self.f_sold_by.setEnabled(not locked)

    def _populate_case_parents(self, select_id: int = None):
        self.f_case_parent.exclude_id(self._editing_product_id)
        self.f_case_parent.set_value(select_id)
        self._on_case_parent_changed()

    def _case_profit(self) -> float:
        try:
            return float(cfg_get("case_profit_pct", "0.10"))
        except (ValueError, TypeError):
            return 0.10

    def _on_case_parent_changed(self):
        parent_id = self.f_case_parent.selected_id()
        qty = self.f_case_qty.value()
        if self.t_case.isChecked() and not self._case_is_variant_mode():
            linked = get_product_by_id(parent_id) if parent_id else None
            self._follow_unit(linked["sold_by"] if linked else None, linked is not None)
        if parent_id is None:
            self.f_case_cost_hint.setText("Cost will be set manually from the Cost field above.")
            self.f_group.setEnabled(True)
            self.f_group.setToolTip("")
        else:
            parent = get_product_by_id(parent_id)
            if parent:
                u_cost, u_price = parent["effective_cost"], parent["effective_selling_price"]
                v = self.case_rule.values()
                try:
                    mode, pct = cp.check_case_mode(v["case_price_mode"], v["pack_discount_pct"])
                    c_cost, c_price = cp.price_case(0.0, v["case_price"], u_cost, u_price, qty, mode, pct,
                                                    self._case_profit())
                    if mode == "manual":
                        c_price = v["case_price"]
                    save = cp.savings(u_price, qty, c_price)
                    tail = f"  ·  saves {format_currency(save)} vs {qty} singles" if save > 0 else ""
                    self.f_case_cost_hint.setText(
                        f"Cost = ${u_cost:.4f} × {qty} = ${c_cost:.4f}  ·  price {format_currency(c_price)}{tail}  "
                        f"(auto-set on save)")
                    if parent.get("variant_group_id"):
                        self.f_case_cost_hint.setText(
                            self.f_case_cost_hint.text()
                            + f"\n{parent['name']} is in the variant group {parent['variant_group_name']}: "
                              "the case takes the group's cost and uses the group's stock.")
                except ValueError as e:
                    self.f_case_cost_hint.setText(str(e))
                parent_group = parent.get("group_id")
                for i in range(self.f_group.count()):
                    if self.f_group.itemData(i) == parent_group:
                        self.f_group.setCurrentIndex(i); break
                self.f_group.setEnabled(False)
                self.f_group.setToolTip(
                    "Group is inherited from the parent single product.\n"
                    "Change the parent to change the group."
                )
            else:
                self.f_case_cost_hint.setText("")
        self._refresh_case_stock_lbl()

    def _refresh_case_stock_lbl(self):
        parent_id = self.f_case_parent.selected_id()
        qty = self.f_case_qty.value() or 1
        if not parent_id:
            self.case_stock_lbl.setText("Select a parent product to see stock.")
            self.case_restock_add_btn.setEnabled(False)
            self.case_restock_remove_btn.setEnabled(False)
            return
        parent = get_product_by_id(parent_id)
        stock = parent["effective_stock"] if parent else 0          # a variant member's stock is its group's
        whose = f"Group stock ({parent['variant_group_name']})" if parent and parent.get("variant_group_id") \
            else "Parent stock"
        cases_avail = int(max(0, stock) // qty)
        remainder   = clean_qty(max(0, stock) % qty)
        txt = (f"{whose}: {stock} {self.f_sold_by.currentData() or ('unit' if stock == 1 else 'units')}  →  "
               f"~{cases_avail} case{'s' if cases_avail != 1 else ''} available")
        if stock < 0:
            txt += f"  (oversold by {-stock})"
        if remainder:
            txt += f"  (+{remainder} loose unit{'s' if remainder != 1 else ''})"
        self.case_stock_lbl.setText(txt)
        self.case_restock_add_btn.setEnabled(True)
        self.case_restock_remove_btn.setEnabled(True)
        self.case_restock_feedback.setText("")

    def _parent_stock_name(self) -> str:
        p = get_product_by_id(self.f_case_parent.selected_id()) if self.f_case_parent.selected_id() else None
        return "the group's stock" if p and p.get("variant_group_id") else "parent stock"

    def _cases_text(self, cases: int) -> str:
        """'3 cases × 24', as the Stock tab records it."""
        size = qty_unit(self.f_case_qty.value() or 1, self.f_sold_by.currentData())
        return f"{cases} case{'' if cases == 1 else 's'} × {size}"

    def _case_restock_add(self):
        parent_id = self.f_case_parent.selected_id()
        if not parent_id: return
        cases = self.case_restock_qty.value()
        units = cases * (self.f_case_qty.value() or 1)
        adjust_stock(parent_id, units, f"Restock: {self._cases_text(cases)}", self.user["id"])
        self._refresh_case_stock_lbl()
        self.case_restock_feedback.setStyleSheet(f"color:{GREEN};font-size:10px;font-weight:600;")
        self.case_restock_feedback.setText(
            f"✓  Added {cases} case{'s' if cases != 1 else ''} ({units} units) to {self._parent_stock_name()}.")

    def _case_restock_remove(self):
        parent_id = self.f_case_parent.selected_id()
        if not parent_id: return
        cases = self.case_restock_qty.value()
        units = cases * (self.f_case_qty.value() or 1)
        adjust_stock(parent_id, -units, f"Correction: {self._cases_text(cases)}", self.user["id"])
        self._refresh_case_stock_lbl()
        self.case_restock_feedback.setStyleSheet(f"color:{AMBER_TEXT_ON_LIGHT};font-size:10px;font-weight:600;")
        self.case_restock_feedback.setText(
            f"✓  Removed {cases} case{'s' if cases != 1 else ''} ({units} units) from "
            f"{self._parent_stock_name()}.")

    # ── Mode 2 helpers (case linked to a variant group) ─────────────────────

    def _populate_case_variant_group_combo(self, select_id: int = None):
        """Show `select_id` as the chosen group (the list itself is searched, not filled here)."""
        self.f_case_variant_group_combo.set_value(select_id)
        self._on_case_variant_group_changed()

    def _on_case_variant_group_changed(self, *_):
        gid = self.f_case_variant_group_combo.selected_id()
        if not gid:
            self.case_grp_info_lbl.setText("")
            self.pool_stock_lbl.setText("Select a variant group to see its stock.")
            self.pool_restock_add_btn.setEnabled(False)
            self.pool_restock_remove_btn.setEnabled(False)
            self._apply_case_discount_state()
            return
        g = get_variant_group_by_id(gid)
        if not g: return
        if self._case_is_variant_mode():
            members = get_group_members("variant", gid)
            self._follow_unit(get_product_by_id(members[0]["id"])["sold_by"] if members else None,
                              bool(members))
        qty = self.f_case_qty2.value() or 1
        v = self.case_rule2.values()
        try:
            mode, pct = cp.check_case_mode(v["case_price_mode"], v["pack_discount_pct"])
            c_cost, c_price = cp.price_case(0.0, v["case_price"], g["cost"], g["selling_price"], qty, mode, pct,
                                            self._case_profit())
            if mode == "manual":
                c_price = v["case_price"]
            save = cp.savings(g["selling_price"], qty, c_price)
            tail = f"  ·  saves {format_currency(save)} vs {qty} singles" if save > 0 else ""
            price_line = (f"Case cost = ${g['cost']:.4f} × {qty} = ${c_cost:.4f}  ·  "
                          f"price {format_currency(c_price)}{tail}  (auto-set on save)")
            # show the figures that will be saved, so the Cost field is not left stale
            if g["cost"] > 0:
                self.f_cost[1].setText(str(c_cost))
                self.f_price.setText(format_currency(c_price))   # after the cost, which also redraws it
        except ValueError as e:
            price_line = str(e)
        self.case_grp_info_lbl.setText(
            f"Group cost/unit: ${g['cost']:.4f}   Group price/unit: {format_currency(g['selling_price'])}\n"
            + price_line)
        stock = g["stock"]
        self.pool_stock_lbl.setText(
            f"Group stock: {stock} {self.f_sold_by.currentData() or ('unit' if stock == 1 else 'units')} available "
            f"(~{int(stock // qty)} case{'s' if int(stock // qty) != 1 else ''})")
        self.pool_restock_add_btn.setEnabled(True)
        self.pool_restock_remove_btn.setEnabled(True)
        self.pool_restock_feedback.setText("")
        self._apply_case_discount_state()

    # ── Discounts of a case of a variant group ──────────────────────────────

    def _case_is_variant_mode(self) -> bool:
        return bool(self.t_case.isChecked() and self.case_mode_variant.isChecked()
                    and self.f_case_variant_group_combo.selected_id())

    def _case_follows_group_discount(self) -> bool:
        """True when this case should carry no discount of its own and follow its variant group's."""
        return self._case_is_variant_mode() and self.f_case_disc_src.currentData() == "group"

    def _set_disc_widgets(self, d: dict | None):
        """Show a set of discount settings (a variant group's row, or nothing) in the Discounts fields."""
        d = d or {}
        for t in ("1", "2"):
            combo = getattr(self, f"f_disc{t}"); custom = getattr(self, f"f_disc{t}_custom")
            qty, pct = d.get(f"inline_discount{t}_qty"), d.get(f"inline_discount{t}_pct")
            want = "custom" if (qty and pct) else d.get(f"discount_level{t}_id")
            for i in range(combo.count()):
                if combo.itemData(i) == want:
                    combo.setCurrentIndex(i); break
            else:
                combo.setCurrentIndex(0)
            if qty and pct:
                getattr(self, f"f_disc{t}_qty").setValue(int(qty))
                getattr(self, f"f_disc{t}_pct").setValue(float(pct))
            custom.setVisible(want == "custom")

    def _apply_case_discount_state(self, *_):
        """'Use the group's discount' shows the group's discounts read-only; 'Custom' leaves the fields editable."""
        if not hasattr(self, "f_case_disc_src"):
            return
        follow = self._case_follows_group_discount()
        if follow:
            g = get_variant_group_by_id(self.f_case_variant_group_combo.selected_id())
            self._set_disc_widgets(g)
        elif getattr(self, "_disc_showing_group", False):
            self._set_disc_widgets(None)        # leaving the group's values: start the custom ones clean
        self._disc_showing_group = follow
        for w in (self.f_disc1, self.f_disc2, self.f_disc1_qty, self.f_disc1_pct, self.f_disc2_qty, self.f_disc2_pct):
            w.setEnabled(not follow)
        self.f_case_disc_src.setToolTip(
            "Custom: this case has its own discount (or none). Group: it follows the group's discount.")

    def _create_variant_group_inline(self):
        dlg = QDialog(self); dlg.setWindowTitle("New Variant Group")
        dlg.setMinimumWidth(320)
        lay = QVBoxLayout(dlg); lay.setSpacing(10); lay.setContentsMargins(16,16,16,16)
        lay.addWidget(QLabel("Group Name"))
        name_edit = QLineEdit(); name_edit.setPlaceholderText("e.g. SPRITE 330ML VARIANTS")
        name_edit.setStyleSheet(self._input_style()); name_edit.setFixedHeight(34)
        lay.addWidget(name_edit)
        lay.addWidget(QLabel("Cost per Unit ($)"))
        cost_edit = QLineEdit("0.00"); cost_edit.setStyleSheet(self._input_style()); cost_edit.setFixedHeight(34)
        lay.addWidget(cost_edit)
        lay.addWidget(QLabel("Selling Price per Unit ($)"))
        price_edit = QLineEdit("0.00"); price_edit.setStyleSheet(self._input_style()); price_edit.setFixedHeight(34)
        lay.addWidget(price_edit)
        lay.addWidget(QLabel("Starting Stock (units)"))
        stock_spin = QtySpinBox(minimum=0, maximum=999999, value=0); stock_spin.setFixedHeight(34)
        stock_spin.setStyleSheet("QDoubleSpinBox{padding:0 6px;}")
        lay.addWidget(stock_spin)
        btn_row = QHBoxLayout()
        cancel_btn = QPushButton("Cancel"); cancel_btn.clicked.connect(dlg.reject)
        save_btn   = QPushButton("Create"); save_btn.clicked.connect(dlg.accept)
        save_btn.setStyleSheet(self._accent_btn())
        btn_row.addWidget(cancel_btn); btn_row.addWidget(save_btn)
        lay.addLayout(btn_row)
        if dlg.exec() != QDialog.DialogCode.Accepted: return
        name = name_edit.text().strip().upper()
        if not name:
            QMessageBox.warning(self, "Required", "Group name is required."); return
        try:
            cost  = float(cost_edit.text() or 0)
            price = float(price_edit.text() or 0)
        except ValueError:
            QMessageBox.warning(self, "Invalid", "Enter valid cost and price values."); return
        try:
            new_id = add_variant_group(
                name, cost=cost, selling_price=price, stock=clean_qty(stock_spin.value())
            )
        except ValueError as e:
            QMessageBox.warning(self, "Name Already Exists", str(e))
            return
        except Exception as e:
            QMessageBox.critical(self, "Error Creating Group", str(e))
            return
        self._populate_case_variant_group_combo(select_id=new_id)

    def _case_variant_group_restock_add(self):
        gid = self.f_case_variant_group_combo.selected_id()
        if not gid: return
        qty = clean_qty(self.pool_restock_qty.value())
        adjust_variant_group_stock(gid, qty, "Restock", self.user["id"])
        self._on_case_variant_group_changed()
        self.pool_restock_feedback.setStyleSheet(f"color:{GREEN};font-size:10px;font-weight:600;")
        self.pool_restock_feedback.setText(f"✓  Added {qty} unit{'s' if qty != 1 else ''} to group stock.")

    def _case_variant_group_restock_remove(self):
        gid = self.f_case_variant_group_combo.selected_id()
        if not gid: return
        qty = clean_qty(self.pool_restock_qty.value())
        adjust_variant_group_stock(gid, -qty, "Correction", self.user["id"])
        self._on_case_variant_group_changed()
        self.pool_restock_feedback.setStyleSheet(f"color:{AMBER_TEXT_ON_LIGHT};font-size:10px;font-weight:600;")
        self.pool_restock_feedback.setText(f"✓  Removed {qty} unit{'s' if qty != 1 else ''} from group stock.")

    # ================================================================
    # GROUPS / DISCOUNT LEVELS
    # ================================================================

    def _populate_groups(self):
        self.f_group.clear(); self.f_group.addItem("— No Group —", None)
        for g in get_groups(): self.f_group.addItem(g["name"], g["id"])

    def _build_custom_disc_inputs(self, tier: str):
        frame = QFrame()
        frame.setStyleSheet(
            f"background:{AMBER_LIGHTEST};border:1px solid {AMBER};"
            f"border-radius:6px;"
        )
        _spinbox_css = (
            f"QSpinBox,QDoubleSpinBox{{background:{WHITE};color:{DARK_CARD};"
            f"border:1px solid {BORDER};border-radius:7px;"
            f"padding:0 8px;font-size:12px;}}"
            f"QSpinBox:focus,QDoubleSpinBox:focus{{border-color:{AMBER};}}"
        )
        fl = QHBoxLayout(frame); fl.setContentsMargins(8, 6, 8, 6); fl.setSpacing(8)
        fl.addWidget(self._flabel("Min Qty:"))
        qty = QSpinBox(); qty.setMinimum(1); qty.setMaximum(9999)
        qty.setFixedHeight(30); qty.setFixedWidth(70)
        qty.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
        qty.setStyleSheet(_spinbox_css)
        fl.addWidget(qty)
        fl.addWidget(self._flabel("Discount %:"))
        pct = QDoubleSpinBox(); pct.setMinimum(0.1); pct.setMaximum(99.9)
        pct.setDecimals(1); pct.setSuffix("%")
        pct.setFixedHeight(30); pct.setFixedWidth(80)
        pct.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
        pct.setStyleSheet(_spinbox_css)
        fl.addWidget(pct); fl.addStretch()
        setattr(self, f"f_disc{tier}_qty", qty)
        setattr(self, f"f_disc{tier}_pct", pct)
        return frame

    def _populate_discount_levels(self, combo):
        combo.clear(); combo.addItem("— None —", None)
        try:
            for lvl in get_discount_levels():
                combo.addItem(
                    f"{lvl['name']}  ({lvl['percent']*100:.0f}% off, min qty {lvl['min_qty']})",
                    lvl["id"]
                )
        except Exception:
            pass
        combo.addItem("Custom…", "custom")

    # ================================================================
    # STYLE HELPERS  (mirrors SupervisorWindow's, kept local so this
    # dialog has no dependency on the tab it's opened from)
    # ================================================================

    def _field(self, label, placeholder, uppercase=True):
        lbl = self._flabel(label)
        if uppercase:
            inp = QLineEdit(); inp.setPlaceholderText(placeholder); inp.setFixedHeight(34)
            inp.textChanged.connect(
                lambda t, w=inp: w.setText(t.upper()) if t != t.upper() else None
            )
        else:
            inp = QLineEdit(); inp.setPlaceholderText(placeholder); inp.setFixedHeight(34)
        inp.setStyleSheet(self._input_style())
        return lbl, inp

    def _flabel(self, text):
        l = QLabel(text)
        l.setStyleSheet(f"color:{LABEL_TEXT};font-size:11px;font-weight:600;")
        return l

    def _toggle(self, label, checked=False):
        return make_checkbox(label, checked=checked, size=16, font_size=12)

    def _input_style(self, accent=False):
        b = AMBER if accent else BORDER
        return (
            f"QLineEdit{{background:{WHITE};color:{DARK_CARD};border:1px solid {b};"
            f"border-radius:7px;padding:0 10px;font-size:12px;font-weight:400;}}"
            f"QLineEdit:focus{{border-color:{AMBER};background:#fffef9;}}"
            f"QLineEdit::placeholder{{color:{MUTED};}}"
            f"QSpinBox{{background:{WHITE};color:{DARK_CARD};border:1px solid {b};"
            f"border-radius:7px;padding:0 8px;font-size:12px;}}"
            f"QSpinBox:focus{{border-color:{AMBER};}}"
        )

    def _combo_style(self):
        return (
            f"QComboBox{{background:{WHITE};color:{DARK_CARD};border:1px solid {BORDER};"
            f"border-radius:7px;padding:0 10px;font-size:12px;font-weight:400;}}"
            f"QComboBox:focus{{border-color:{AMBER};}}"
            f"QComboBox::drop-down{{border:none;width:24px;}}"
            f"QComboBox::down-arrow{{image:url({chevron_png(MUTED)});width:12px;height:12px;}}"
            f"QComboBox QAbstractItemView{{background:{WHITE};color:{DARK_CARD};"
            f"border:1px solid {BORDER};outline:none;"
            f"selection-background-color:{AMBER};selection-color:{DARK};}}"
        )

    def _accent_btn(self):
        return f"QPushButton{{background:{AMBER};color:{DARK};border:none;border-radius:20px;font-size:13px;font-weight:700;padding:0 20px;}}QPushButton:hover{{background:{AMBER_DARK};color:{DARK};}}"

    def _draw_x_icon(self, color: str, size: int = 18) -> QIcon:
        """Hand-painted close icon — no text glyph / font dependency (see
        ui/manager/user_dialog.py for why)."""
        scale = 4
        s = size * scale
        pm = QPixmap(s, s); pm.fill(Qt.GlobalColor.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        pen = QPen(QColor(color))
        pen.setWidthF(s * 0.12)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        m = s * 0.22
        p.drawLine(int(m), int(m), int(s - m), int(s - m))
        p.drawLine(int(s - m), int(m), int(m), int(s - m))
        p.end()
        pm = pm.scaled(size, size, Qt.AspectRatioMode.KeepAspectRatio,
                        Qt.TransformationMode.SmoothTransformation)
        return QIcon(pm)
