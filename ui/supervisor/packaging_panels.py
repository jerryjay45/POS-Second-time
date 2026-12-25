"""
ui/supervisor/packaging_panels.py — the two packaging panels of the Add / Edit Product dialog.

  AddSinglePanel   "Add Single": THIS product is a case; cut a single from it.
                   Asks for units in the case, the single's name and barcode, and how the single
                   is priced (follows the case + a premium %, or a price you type).
  AddCasePanel     "Add Case": THIS product is a single; create a case of it.
                   Asks for units per case, the case's name and barcode, and how the case is
                   priced (markup, pack discount, or a price you type).
  CasePriceRule    the case price-mode picker, shared by AddCasePanel and the dialog's existing
                   "Case Item" panel.
  JoinGroupDialog  the confirmation when a single cut from a case is put in an alias / variant
                   group: the group takes over as master, and this shows what changes first.

The panels only collect input and show a live preview. The rules and the database work are in
core/case_pricing.py and core/db_products.save_product, which check everything again on save.
"""
from PyQt6.QtCore import Qt, pyqtSignal
from ui.shared.qty_spinbox import QtySpinBox
from PyQt6.QtWidgets import (
    QWidget, QFrame, QVBoxLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton,
    QComboBox, QSpinBox, QDoubleSpinBox, QDialog,
)

from core import case_pricing as cp
from core.db_products import generate_barcode, preview_join_group
from ui.supervisor.barcode_check import BarcodeWarning
from ui.shared.theme import (
    AMBER, AMBER_DARK, AMBER_LIGHTEST, DARK, DARK_CARD, WHITE, BORDER, MUTED, LABEL_TEXT, GREEN, RED,
)
from utils.currency import format_currency
from ui.shared.icons import chevron_png

_INPUT = (
    f"QLineEdit,QSpinBox,QDoubleSpinBox{{background:{WHITE};color:{DARK_CARD};border:1px solid {BORDER};"
    f"border-radius:7px;padding:0 8px;font-size:12px;}}"
    f"QLineEdit:focus,QSpinBox:focus,QDoubleSpinBox:focus{{border-color:{AMBER};background:#fffef9;}}"
    f"QLineEdit:disabled,QSpinBox:disabled,QDoubleSpinBox:disabled{{background:#f2efe9;color:{MUTED};}}"
)
_COMBO = (
    f"QComboBox{{background:{WHITE};color:{DARK_CARD};border:1px solid {BORDER};border-radius:7px;"
    f"padding:0 10px;font-size:12px;}}QComboBox:focus{{border-color:{AMBER};}}"
    f"QComboBox::drop-down{{border:none;width:24px;}}"
    f"QComboBox::down-arrow{{image:url({chevron_png(MUTED)});width:12px;height:12px;}}"
    f"QComboBox QAbstractItemView{{background:{WHITE};color:{DARK_CARD};border:1px solid {BORDER};"
    f"selection-background-color:{AMBER};selection-color:{DARK};}}"
)


def _label(text: str, muted: bool = False) -> QLabel:
    l = QLabel(text)
    l.setStyleSheet(f"color:{MUTED if muted else LABEL_TEXT};font-size:{10 if muted else 11}px;"
                    f"font-weight:{400 if muted else 600};border:none;background:transparent;")
    l.setWordWrap(True)
    return l


def _upper(edit: QLineEdit):
    edit.textChanged.connect(lambda t, w=edit: w.setText(t.upper()) if t != t.upper() else None)


def _money_spin() -> QDoubleSpinBox:
    s = QDoubleSpinBox()
    s.setDecimals(2); s.setRange(0.0, 999999.99); s.setPrefix("$ ")
    s.setFixedHeight(32); s.setStyleSheet(_INPUT)
    s.setButtonSymbols(QDoubleSpinBox.ButtonSymbols.NoButtons)
    return s


def _pct_spin(lo: float, hi: float, value: float) -> QDoubleSpinBox:
    s = QDoubleSpinBox()
    s.setDecimals(1); s.setRange(lo, hi); s.setSingleStep(0.5); s.setSuffix(" %"); s.setValue(value)
    s.setFixedHeight(32); s.setStyleSheet(_INPUT)
    return s


def _barcode_row(edit: QLineEdit) -> QHBoxLayout:
    row = QHBoxLayout(); row.setSpacing(6)
    gen = QPushButton("Generate"); gen.setFixedHeight(32); gen.setCursor(Qt.CursorShape.PointingHandCursor)
    gen.setToolTip("Make an in-store barcode no other product uses")
    gen.setStyleSheet(
        f"QPushButton{{background:{AMBER};color:{DARK};border:none;border-radius:7px;font-size:11px;"
        f"font-weight:700;padding:0 12px;}}QPushButton:hover{{background:{AMBER_DARK};}}"
        f"QPushButton:disabled{{background:#e8e2d6;color:{MUTED};}}")
    gen.clicked.connect(lambda: edit.setText(generate_barcode()))
    row.addWidget(edit, stretch=1); row.addWidget(gen)
    gen.setObjectName("generate_btn")
    return row


def _panel_frame(title: str, blurb: str) -> tuple[QFrame, QVBoxLayout]:
    f = QFrame()
    f.setStyleSheet(f"QFrame#pk{{background:{AMBER_LIGHTEST};border:1px solid {AMBER};border-radius:6px;}}")
    f.setObjectName("pk")
    lay = QVBoxLayout(f); lay.setContentsMargins(12, 10, 12, 10); lay.setSpacing(6)
    t = QLabel(title); t.setStyleSheet(f"color:{DARK_CARD};font-size:12px;font-weight:700;border:none;background:transparent;")
    lay.addWidget(t)
    lay.addWidget(_label(blurb, muted=True))
    return f, lay


# ── price rules ──────────────────────────────────────────────────────────

class CasePriceRule(QWidget):
    """How a case that follows its single is priced: markup / pack discount / typed price."""
    changed = pyqtSignal()

    MODES = (("markup", "Markup on cost (shop's case profit %)"),
             ("pack_discount", "Pack discount off the singles"),
             ("manual", "My own price"))

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setStyleSheet("background:transparent;")
        lay = QHBoxLayout(self); lay.setContentsMargins(0, 0, 0, 0); lay.setSpacing(8)
        self.combo = QComboBox(); self.combo.setFixedHeight(32); self.combo.setStyleSheet(_COMBO)
        for key, text in self.MODES:
            self.combo.addItem(text, key)
        self.pct = _pct_spin(cp.MIN_PACK_DISCOUNT, cp.MAX_PACK_DISCOUNT, 5.0)
        self.price = _money_spin()
        self.pct.setFixedWidth(100); self.price.setFixedWidth(120)
        lay.addWidget(self.combo, stretch=1); lay.addWidget(self.pct); lay.addWidget(self.price)
        self.combo.currentIndexChanged.connect(self._sync)
        self.pct.valueChanged.connect(lambda _: self.changed.emit())
        self.price.valueChanged.connect(lambda _: self.changed.emit())
        self._sync()

    def _sync(self):
        m = self.mode()
        self.pct.setVisible(m == "pack_discount")
        self.price.setVisible(m == "manual")
        self.changed.emit()

    def mode(self) -> str:
        return self.combo.currentData()

    def values(self) -> dict:
        m = self.mode()
        return {"case_price_mode": m, "pack_discount_pct": self.pct.value() if m == "pack_discount" else None,
                "case_price": self.price.value() if m == "manual" else 0.0}

    def set_values(self, mode, pct, price):
        i = self.combo.findData(mode or "markup")
        self.combo.setCurrentIndex(max(0, i))
        if pct:
            self.pct.setValue(float(pct))
        self.price.setValue(float(price or 0.0))
        self._sync()


class SinglePriceRule(QWidget):
    """How a single cut from a case is priced: follows the case (+ premium %) or a typed price."""
    changed = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setStyleSheet("background:transparent;")
        lay = QHBoxLayout(self); lay.setContentsMargins(0, 0, 0, 0); lay.setSpacing(8)
        self.combo = QComboBox(); self.combo.setFixedHeight(32); self.combo.setStyleSheet(_COMBO)
        self.combo.addItem("Follow the case price, plus a premium", "follow")
        self.combo.addItem("My own price", "manual")
        self.premium = _pct_spin(0.0, cp.MAX_PREMIUM, 0.0)
        self.premium.setToolTip("Added to the case price ÷ units: singles usually sell for more per unit than the case")
        self.price = _money_spin()
        self.premium.setFixedWidth(100); self.price.setFixedWidth(120)
        lay.addWidget(self.combo, stretch=1); lay.addWidget(self.premium); lay.addWidget(self.price)
        self.combo.currentIndexChanged.connect(self._sync)
        self.premium.valueChanged.connect(lambda _: self.changed.emit())
        self.price.valueChanged.connect(lambda _: self.changed.emit())
        self._sync()

    def _sync(self):
        m = self.mode()
        self.premium.setVisible(m == "follow")
        self.price.setVisible(m == "manual")
        self.changed.emit()

    def mode(self) -> str:
        return self.combo.currentData()

    def values(self) -> dict:
        m = self.mode()
        return {"single_price_mode": m, "single_premium_pct": self.premium.value() if m == "follow" else None,
                "single_price": self.price.value() if m == "manual" else 0.0}

    def set_values(self, mode, premium, price):
        i = self.combo.findData(mode or "follow")
        self.combo.setCurrentIndex(max(0, i))
        self.premium.setValue(float(premium or 0.0))
        self.price.setValue(float(price or 0.0))
        self._sync()


# ── Add Single (this product is a case) ───────────────────────────────────

class AddSinglePanel(QFrame):
    changed = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        frame, lay = _panel_frame(
            "Single of this case",
            "This product is the case: its cost and price are the master. The single below is cut "
            "from it, and follows it when the case changes.")
        self.setLayout(frame.layout())
        self.setObjectName("pk"); self.setStyleSheet(frame.styleSheet())
        lay = self.layout()

        row = QHBoxLayout(); row.setSpacing(12)
        col = QVBoxLayout(); col.setSpacing(3)
        col.addWidget(_label("Units in this case"))
        self.units = QtySpinBox(maximum=cp.MAX_UNITS, value=24)
        self.units.setFixedHeight(32); self.units.setStyleSheet(_INPUT)
        col.addWidget(self.units)
        row.addLayout(col, stretch=1)
        col = QVBoxLayout(); col.setSpacing(3)
        col.addWidget(_label("Single's name"))
        self.name = QLineEdit(); self.name.setFixedHeight(32); self.name.setStyleSheet(_INPUT)
        self.name.setPlaceholderText("e.g. COLA 330ML"); _upper(self.name)
        col.addWidget(self.name)
        row.addLayout(col, stretch=3)
        lay.addLayout(row)

        lay.addWidget(_label("Single's barcode"))
        self.barcode = QLineEdit(); self.barcode.setFixedHeight(32); self.barcode.setStyleSheet(_INPUT)
        self.barcode.setPlaceholderText("Scan the single's barcode, or Generate one"); _upper(self.barcode)
        lay.addLayout(_barcode_row(self.barcode))
        self.barcode_warning = BarcodeWarning(self.barcode)
        lay.addWidget(self.barcode_warning)

        lay.addWidget(_label("Single's price"))
        self.rule = SinglePriceRule()
        lay.addWidget(self.rule)

        self.linked_lbl = QLabel("")
        self.linked_lbl.setStyleSheet(f"color:{DARK_CARD};font-size:11px;font-weight:600;border:none;background:transparent;")
        self.linked_lbl.setWordWrap(True); self.linked_lbl.setVisible(False)
        lay.addWidget(self.linked_lbl)
        self.preview = QLabel("")
        self.preview.setStyleSheet(f"color:{GREEN};font-size:11px;font-weight:600;border:none;background:transparent;")
        self.preview.setWordWrap(True)
        lay.addWidget(self.preview)
        self.unlink_btn = QPushButton("Unlink the single")
        self.unlink_btn.setFixedHeight(28); self.unlink_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.unlink_btn.setStyleSheet(
            f"QPushButton{{background:transparent;color:{RED};border:1.5px solid {RED};border-radius:6px;"
            f"font-size:11px;font-weight:700;padding:0 10px;}}QPushButton:hover{{background:{RED};color:white;}}")
        self.unlink_btn.setVisible(False)
        lay.addWidget(self.unlink_btn, alignment=Qt.AlignmentFlag.AlignLeft)

        self._case_cost = 0.0
        self._case_price = 0.0
        self.units.valueChanged.connect(lambda _: self._refresh())
        self.rule.changed.connect(self._refresh)

    def _refresh(self):
        cost, price = cp.price_single(self._case_cost, self._case_price, self.units.value(),
                                      self.rule.mode(), self.rule.premium.value(), self.rule.price.value())
        if self._case_cost > 0:
            how = ("your own price" if self.rule.mode() == "manual" else
                   f"{format_currency(self._case_price)} ÷ {self.units.value()}"
                   + (f" + {self.rule.premium.value():g}%" if self.rule.premium.value() else ""))
            self.preview.setText(f"Each single: cost {format_currency(cost)}  ·  price {format_currency(price)}  ({how})")
        else:
            self.preview.setText("Enter the case's cost above to see the single's cost and price.")
        self.changed.emit()

    def update_preview(self, case_cost: float, case_price: float):
        self._case_cost, self._case_price = case_cost, case_price
        self._refresh()

    def show_linked(self, single: dict | None):
        """Editing a case that already has its single: the name and barcode are the single's own."""
        linked = single is not None
        self.name.setEnabled(not linked); self.barcode.setEnabled(not linked)
        self.findChild(QPushButton, "generate_btn").setEnabled(not linked)
        self.linked_lbl.setVisible(linked)
        self.unlink_btn.setVisible(linked)
        if linked:
            self.name.setText(single["name"]); self.barcode.setText(single["barcode"])
            self.linked_lbl.setText(f"Linked single: {single['name']}  ({single['barcode']}). Edit the single "
                                    "itself from the Products list; its price rule is set here.")

    def load(self, case_row: dict, single: dict | None):
        self.units.setValue(case_row.get("case_qty") or 1)
        self.rule.set_values(case_row.get("single_price_mode"), case_row.get("single_premium_pct"),
                             (single or {}).get("selling_price"))
        self.show_linked(single)

    def clear(self):
        self.units.setValue(24); self.name.clear(); self.barcode.clear()
        self.rule.set_values("follow", 0.0, 0.0)
        self.show_linked(None)

    def packaging(self) -> dict:
        return {"kind": "add_single", "units": self.units.value(), "single_name": self.name.text(),
                "single_barcode": self.barcode.text(), **self.rule.values()}

    def pair_fields(self) -> dict:
        """Columns for an already-linked case whose units / single price rule were edited."""
        v = self.rule.values()
        return {"case_qty": self.units.value(), "single_price_mode": v["single_price_mode"],
                "single_premium_pct": v["single_premium_pct"]}


# ── Add Case (this product is a single) ───────────────────────────────────

class AddCasePanel(QFrame):
    changed = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        frame, lay = _panel_frame(
            "Case of this single",
            "This product is the single: its cost and price are the master. The case below is "
            "created from it, and follows it when the single changes.")
        self.setLayout(frame.layout())
        self.setObjectName("pk"); self.setStyleSheet(frame.styleSheet())
        lay = self.layout()

        row = QHBoxLayout(); row.setSpacing(12)
        col = QVBoxLayout(); col.setSpacing(3)
        col.addWidget(_label("Units per case"))
        self.units = QtySpinBox(maximum=cp.MAX_UNITS, value=24)
        self.units.setFixedHeight(32); self.units.setStyleSheet(_INPUT)
        col.addWidget(self.units)
        row.addLayout(col, stretch=1)
        col = QVBoxLayout(); col.setSpacing(3)
        col.addWidget(_label("Case's name"))
        self.name = QLineEdit(); self.name.setFixedHeight(32); self.name.setStyleSheet(_INPUT)
        self.name.setPlaceholderText("e.g. COLA 330ML CASE OF 24"); _upper(self.name)
        col.addWidget(self.name)
        row.addLayout(col, stretch=3)
        lay.addLayout(row)

        # shown only when this product is in a variant group: a case of THIS product, or a mixed
        # case of the whole group (priced from the group, selling it takes the group's shared stock)
        self.of_lbl = _label("Case of")
        self.of_combo = QComboBox(); self.of_combo.setFixedHeight(32); self.of_combo.setStyleSheet(_COMBO)
        self.of_combo.addItem("This product only", "product")
        self.of_lbl.setVisible(False); self.of_combo.setVisible(False)
        lay.addWidget(self.of_lbl); lay.addWidget(self.of_combo)
        self._group = None

        lay.addWidget(_label("Case's barcode"))
        self.barcode = QLineEdit(); self.barcode.setFixedHeight(32); self.barcode.setStyleSheet(_INPUT)
        self.barcode.setPlaceholderText("Scan the case's barcode, or Generate one"); _upper(self.barcode)
        lay.addLayout(_barcode_row(self.barcode))
        self.barcode_warning = BarcodeWarning(self.barcode)
        lay.addWidget(self.barcode_warning)

        lay.addWidget(_label("Case's price"))
        self.rule = CasePriceRule()
        lay.addWidget(self.rule)

        self.existing_lbl = QLabel("")
        self.existing_lbl.setStyleSheet(f"color:{DARK_CARD};font-size:11px;font-weight:600;border:none;background:transparent;")
        self.existing_lbl.setWordWrap(True); self.existing_lbl.setVisible(False)
        lay.addWidget(self.existing_lbl)
        self.preview = QLabel("")
        self.preview.setStyleSheet(f"color:{GREEN};font-size:11px;font-weight:600;border:none;background:transparent;")
        self.preview.setWordWrap(True)
        lay.addWidget(self.preview)

        self._cost = 0.0
        self._price = 0.0
        self.units.valueChanged.connect(lambda _: self._refresh())
        self.rule.changed.connect(self._refresh)
        self.of_combo.currentIndexChanged.connect(lambda _: self._refresh())

    def of_group(self) -> bool:
        return self.of_combo.currentData() == "group"

    def set_group(self, group: dict | None):
        """The variant group this product is in (None = not in one): offers the mixed-case choice."""
        gid = group["id"] if group else None
        if gid == (self._group or {}).get("id"):
            self._group = group
            return
        self._group = group
        self.of_combo.blockSignals(True)
        while self.of_combo.count() > 1:
            self.of_combo.removeItem(1)
        if group:
            self.of_combo.addItem(f"All of {group['name']} (a mixed case, uses the group's shared stock)", "group")
        self.of_combo.setCurrentIndex(0)
        self.of_combo.blockSignals(False)
        self.of_lbl.setVisible(bool(group)); self.of_combo.setVisible(bool(group))
        self._refresh()

    def _unit(self) -> tuple[float, float]:
        if self.of_group() and self._group:
            return float(self._group["cost"] or 0.0), float(self._group["selling_price"] or 0.0)
        return self._cost, self._price

    def _refresh(self):
        v = self.rule.values()
        ucost, uprice = self._unit()
        try:
            mode, pct = cp.check_case_mode(v["case_price_mode"], v["pack_discount_pct"])
        except ValueError:
            mode, pct = "markup", None
        try:
            from core.db_config import get as cfg_get
            profit = float(cfg_get("case_profit_pct", "0.10"))
        except (ValueError, TypeError):
            profit = 0.10
        n = self.units.value()
        cost, price = cp.price_case(0.0, v["case_price"], ucost, uprice, n, mode, pct, profit)
        if mode == "manual":
            price = v["case_price"]
        if ucost > 0:
            save = cp.savings(uprice, n, price)
            tail = (f"  ·  saves {format_currency(save)} against {n} singles" if save > 0 else
                    f"  ·  {format_currency(-save)} MORE than {n} singles" if save < 0 else "")
            self.preview.setText(f"The case: cost {format_currency(cost)}  ·  price {format_currency(price)}{tail}")
        else:
            self.preview.setText("Set the group's cost to see the case's cost and price." if self.of_group() else
                                 "Enter the single's cost above to see the case's cost and price.")
        self.changed.emit()

    def update_preview(self, single_cost: float, single_price: float):
        self._cost, self._price = single_cost, single_price
        self._refresh()

    def show_existing(self, cases: list[dict]):
        self.existing_lbl.setVisible(bool(cases))
        if cases:
            self.existing_lbl.setText("Cases already linked: " + "; ".join(
                f"{c['name']} ×{c['case_qty']} ({format_currency(c['selling_price'])})" for c in cases))

    def clear(self):
        self.units.setValue(24); self.name.clear(); self.barcode.clear()
        self.rule.set_values("markup", None, 0.0)
        self.set_group(None)
        self.show_existing([])

    def packaging(self) -> dict:
        spec = {"kind": "add_case", "units": self.units.value(), "case_name": self.name.text(),
                "case_barcode": self.barcode.text(), **self.rule.values()}
        if self.of_group() and self._group:
            spec.update(kind="add_group_case", variant_group_id=self._group["id"])
        return spec


# ── a single cut from a case joins a group: the group takes over ──────────

class JoinGroupDialog(QDialog):
    """Confirmation for 'the group takes over as master'. Shows, before anything is saved, how the
    case will be priced from the group and what happens to the single's stock."""

    def __init__(self, single_id: int, fields: dict, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Hand control to the group")
        self.setMinimumWidth(460)
        self._single_id, self._fields = single_id, fields
        lay = QVBoxLayout(self); lay.setSpacing(8)
        self.info = QLabel(""); self.info.setWordWrap(True); self.info.setObjectName("join_info")
        lay.addWidget(self.info)
        lay.addWidget(_label("How the case is priced from the group"))
        self.rule = CasePriceRule(); lay.addWidget(self.rule)
        row = QHBoxLayout(); row.addStretch()
        cancel = QPushButton("Cancel"); self.ok = QPushButton("Hand over to the group")
        for b in (cancel, self.ok):
            b.setFixedHeight(32); b.setCursor(Qt.CursorShape.PointingHandCursor)
        self.ok.setStyleSheet(f"QPushButton{{background:{AMBER};color:{DARK};border:none;border-radius:7px;"
                              f"font-weight:700;padding:0 14px;}}QPushButton:disabled{{background:#e8e2d6;color:{MUTED};}}")
        cancel.clicked.connect(self.reject); self.ok.clicked.connect(self.accept)
        row.addWidget(cancel); row.addWidget(self.ok)
        lay.addLayout(row)
        self.rule.changed.connect(self._refresh)
        self._refresh()

    def packaging(self) -> dict:
        return {"kind": "join_group", **self.rule.values()}

    def _refresh(self):
        try:
            pv = preview_join_group(self._single_id, self._fields, self.packaging())
        except ValueError as e:
            self.info.setText(str(e)); self.info.setStyleSheet(f"color:{RED};font-weight:600;")
            self.ok.setEnabled(False)
            return
        c = pv["case"]
        lines = [f"{pv['group']} becomes the master of {pv['single']}: it will use the group's cost and price, "
                 f"and the case no longer follows its own price.",
                 f"{c['name']} (×{c['qty']}): cost {format_currency(c['old_cost'])} → {format_currency(c['new_cost'])}, "
                 f"price {format_currency(c['old_price'])} → {format_currency(c['new_price'])}."]
        if pv["moved_stock"]:
            lines.append(f"{pv['moved_stock']} units of {pv['single']} stock move into the group's shared stock "
                         f"({pv['group_stock_before']} → {pv['group_stock_after']}).")
        self.info.setText("\n\n".join(lines)); self.info.setStyleSheet(f"color:{DARK_CARD};font-size:12px;")
        self.ok.setEnabled(True)
