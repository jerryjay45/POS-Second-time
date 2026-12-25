"""
WeightDialog: asks the cashier for the weight of a product sold by lb or kg.

The box opens in the product's own unit. If the scale reads in the other one, the cashier switches and
the weight is converted, so .weight is always in the product's unit (the unit its price is per).
"""
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QDialog, QFrame, QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout

from ui.shared.theme import AMBER, BORDER, DARK_CARD, RED, WHITE
from utils.currency import format_currency
from utils.quantity import convert_weight, fmt_qty, parse_qty

MAX_WEIGHT = 999.999      # also stops a barcode scanned into this box from being taken as a weight


class WeightDialog(QDialog):
    def __init__(self, name: str, price: float, unit: str, gct_rate: float = 0.0,
                 weight: float | None = None, parent=None, confirm: str = "Add"):
        super().__init__(parent)
        self.price, self.unit, self.gct_rate = price, unit, gct_rate
        self.entry_unit = unit
        self.weight = None
        self.setWindowTitle("Enter Weight")
        self.setFixedWidth(340)
        self.setStyleSheet(f"QDialog{{background:{WHITE};}} QLabel{{color:{DARK_CARD};background:transparent;}}")

        # Everything sits on a white panel of its own. A desktop style can leave the dialog's own
        # background dark, which made the dark text unreadable.
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        body = QFrame()
        body.setObjectName("weightBody")
        body.setStyleSheet(f"QFrame#weightBody{{background:{WHITE};}}")
        outer.addWidget(body)
        lay = QVBoxLayout(body)
        lay.setContentsMargins(20, 18, 20, 18)
        lay.setSpacing(8)
        title = QLabel(name)
        title.setWordWrap(True)
        title.setStyleSheet("font-size:15px;font-weight:700;")
        lay.addWidget(title)
        lay.addWidget(QLabel(f"{format_currency(price)} per {unit}"))

        row = QHBoxLayout()
        self.input = QLineEdit("" if weight is None else fmt_qty(weight))
        self.input.setPlaceholderText("Weight")
        self.input.setFixedHeight(44)
        self.input.setStyleSheet(
            f"QLineEdit{{background:{WHITE};color:{DARK_CARD};border:2px solid {AMBER};border-radius:6px;"
            f"font-size:22px;font-weight:700;padding:0 10px;}}")
        self.input.textChanged.connect(self._refresh)
        row.addWidget(self.input, 1)
        self.unit_buttons = {}
        for u in ("lb", "kg"):
            b = QPushButton(u)
            b.setCheckable(True)
            b.setAutoDefault(False)
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)     # typing stays in the weight box
            b.setFixedSize(52, 44)
            b.setStyleSheet(
                f"QPushButton{{background:{WHITE};color:{DARK_CARD};border:1px solid {BORDER};border-radius:6px;"
                f"padding:0;font-size:15px;}}"          # the app's button padding cut "kg" off
                f"QPushButton:checked{{background:{AMBER};color:{DARK_CARD};font-weight:700;border:none;}}")
            b.clicked.connect(lambda _, u=u: self.set_entry_unit(u))
            self.unit_buttons[u] = b
            row.addWidget(b)
        lay.addLayout(row)

        self.total_lbl = QLabel()
        self.total_lbl.setWordWrap(True)
        lay.addWidget(self.total_lbl)

        buttons = QHBoxLayout()
        cancel = QPushButton("Cancel (Esc)")
        cancel.setAutoDefault(False)
        cancel.clicked.connect(self.reject)
        self.ok = QPushButton(f"{confirm} (Enter)")
        self.ok.setDefault(True)
        self.ok.clicked.connect(self._accept)
        for b, bg in ((cancel, WHITE), (self.ok, AMBER)):
            b.setFixedHeight(38)
            b.setStyleSheet(f"QPushButton{{background:{bg};color:{DARK_CARD};border:1px solid {BORDER};"
                            f"border-radius:6px;font-weight:700;}}")
            buttons.addWidget(b)
        lay.addLayout(buttons)

        self.set_entry_unit(unit)
        self.input.setFocus()
        self.input.selectAll()

    def set_entry_unit(self, unit: str):
        self.entry_unit = unit
        for u, b in self.unit_buttons.items():
            b.setChecked(u == unit)
        self._refresh()

    def _weight_in_product_unit(self):
        typed = parse_qty(self.input.text())
        if typed is None or not 0 < typed <= MAX_WEIGHT:      # also rejects nan / inf
            return None
        w = convert_weight(typed, self.entry_unit, self.unit)
        return w if w > 0 else None

    def _refresh(self, *_):
        w = self._weight_in_product_unit()
        self.total_lbl.setStyleSheet("font-size:15px;font-weight:700;")
        if w is None:
            self.total_lbl.setText("Total: —")
            return
        converted = f"{fmt_qty(w)} {self.unit}  ·  " if self.entry_unit != self.unit else ""
        gct = "  + GCT" if self.gct_rate else ""
        self.total_lbl.setText(f"{converted}Total: {format_currency(self.price * w)}{gct}")

    def _accept(self):
        w = self._weight_in_product_unit()
        if w is None:
            self.total_lbl.setStyleSheet(f"font-size:13px;font-weight:700;color:{RED};")
            self.total_lbl.setText(f"Enter a weight above 0, up to {MAX_WEIGHT}.")
            self.input.selectAll()
            return
        self.weight = w
        self.accept()
