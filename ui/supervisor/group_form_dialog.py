"""
ui/supervisor/group_form_dialog.py - the New / Edit form for an alias or variant group.

One form for the group's name, cost, price and its two discount slots, with a searchable list of
products to tick in or untick out. Saving is all-or-nothing (core.db_products.save_item_group).
A product that already sits in another group is only moved after you say so; a case, or a single that
follows a case, is never listed. Every colour is set here so the box never depends on the platform
style (it went black on some Windows PCs with Qt's own boxes).
"""
from __future__ import annotations
from ui.shared.checkbox import table_checkbox_style
from utils.currency import format_currency

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QColor, QPalette
from PyQt6.QtWidgets import (
    QAbstractItemView, QComboBox, QDialog, QDoubleSpinBox, QFrame, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
    QMessageBox, QPushButton, QSpinBox, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from core.db_products import (
    get_alias_group_by_id, get_discount_levels, get_groups, markup_price, get_group_members, get_variant_group_by_id,
    item_group_change_notes, list_groupable_products, save_item_group,
)
from ui.shared.theme import (
    AMBER, AMBER_BG, AMBER_DARK, BORDER, BORDER_LIGHT, DARK_CARD, LABEL_TEXT, MUTED, RED, WARM_WHITE, WHITE,
)

_CUSTOM = "custom"
_LIST_LIMIT = 300


def _plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


class GroupFormDialog(QDialog):
    """`group_id` None makes a new group of `kind` ('alias' | 'variant'); otherwise edits that group."""

    def __init__(self, kind: str, group_id: int | None, user: dict, parent=None):
        super().__init__(parent)
        self.kind, self.group_id, self.user = kind, group_id, user
        self.saved_id: int | None = None
        self._label = "alias" if kind == "alias" else "variant"
        self._members = get_group_members(kind, group_id) if group_id else []
        self._initial = {m["id"] for m in self._members}
        self._ticked: set[int] = set(self._initial)       # who should be in the group when saved
        self._moves: set[int] = set()                      # ticked products that leave another group
        self._building = False
        self._price = 0.0
        self._markup_touched = False
        self._product_markup: dict[int, int | None] = {m["id"]: m["group_id"] for m in self._members}
        self.setObjectName("groupForm")
        self.setWindowTitle(f"{'Edit' if group_id else 'New'} {self._label} group")
        self.setModal(True)
        self.resize(820, 700)
        # white however the platform or the app's global style paints dialogs: the dialog, its palette
        # and a body frame that holds everything are all set (on one PC the labels sat on dark grey)
        self.setStyleSheet(f"QDialog#groupForm{{background:{WHITE};}}QFrame#groupFormBody{{background:{WHITE};}}")
        pal = self.palette()
        pal.setColor(QPalette.ColorRole.Window, QColor(WHITE))
        self.setPalette(pal)
        self.setAutoFillBackground(True)
        self._build_ui()
        self._fill_from_group()
        self.reload_products()

    # ── build ───────────────────────────────────────────────────────────────
    def _lab(self, text: str) -> QLabel:
        w = QLabel(text)
        w.setStyleSheet(f"background:transparent;color:{LABEL_TEXT};font-size:12px;font-weight:700;border:none;")
        return w

    def _field_css(self) -> str:
        return (f"QLineEdit,QDoubleSpinBox,QSpinBox,QComboBox{{background:{WARM_WHITE};color:{DARK_CARD};"
                f"border:1.5px solid {BORDER};border-radius:7px;padding:0 8px;font-size:13px;}}"
                f"QLineEdit:focus,QDoubleSpinBox:focus,QSpinBox:focus,QComboBox:focus{{border-color:{AMBER};"
                f"background:{WHITE};}}"
                f"QComboBox QAbstractItemView{{background:{WHITE};color:{DARK_CARD};"
                f"selection-background-color:{AMBER_BG};selection-color:{DARK_CARD};}}")

    def _build_ui(self):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        body = QFrame()
        body.setObjectName("groupFormBody")
        outer.addWidget(body)
        lay = QVBoxLayout(body)
        lay.setContentsMargins(20, 16, 20, 14)
        lay.setSpacing(10)

        what = ("shares a cost, price and discount" if self.kind == "alias"
                else "shares a cost, price, discount and stock")
        hint = QLabel(f"A {self._label} group {what} between its products. Products in the group sell at the "
                      "group's cost and price. A discount left empty here lets each product keep its own.")
        hint.setWordWrap(True)
        hint.setStyleSheet(f"background:transparent;color:{LABEL_TEXT};font-size:12px;border:none;")
        lay.addWidget(hint)

        css = self._field_css()
        top = QHBoxLayout()
        top.setSpacing(10)
        c = QVBoxLayout(); c.setSpacing(3)
        c.addWidget(self._lab("Group name"))
        self.f_name = QLineEdit(); self.f_name.setFixedHeight(34); self.f_name.setStyleSheet(css)
        self.f_name.setPlaceholderText("Name…")
        c.addWidget(self.f_name)
        top.addLayout(c, stretch=3)
        c = QVBoxLayout(); c.setSpacing(3)
        c.addWidget(self._lab("Cost"))
        self.f_cost = QDoubleSpinBox(); self.f_cost.setDecimals(4); self.f_cost.setRange(0, 9_999_999)
        self.f_cost.setFixedHeight(34); self.f_cost.setStyleSheet(css)
        c.addWidget(self.f_cost)
        top.addLayout(c, stretch=1)
        c = QVBoxLayout(); c.setSpacing(3)
        c.addWidget(self._lab("Markup group"))
        self.f_markup = QComboBox(); self.f_markup.setFixedHeight(34); self.f_markup.setStyleSheet(css)
        self.f_markup.addItem("— None —", None)
        for mg in get_groups():
            self.f_markup.addItem(f"{mg['name']}  ({(mg['profit_margin'] or 0) * 100:.0f}%)", mg["id"])
        c.addWidget(self.f_markup)
        top.addLayout(c, stretch=2)
        c = QVBoxLayout(); c.setSpacing(3)
        c.addWidget(self._lab("Price (calculated)"))
        self.f_price = QLineEdit(); self.f_price.setReadOnly(True); self.f_price.setFixedHeight(34)
        self.f_price.setStyleSheet(css + f"QLineEdit{{background:{BORDER_LIGHT};}}")
        c.addWidget(self.f_price)
        top.addLayout(c, stretch=1)
        lay.addLayout(top)
        self.price_hint = QLabel("")
        self.price_hint.setStyleSheet(f"background:transparent;color:{MUTED};font-size:11px;border:none;")
        lay.addWidget(self.price_hint)
        self.f_cost.valueChanged.connect(lambda _v: self._recalc_price())
        self.f_markup.currentIndexChanged.connect(self._on_markup_changed)

        disc = QHBoxLayout()
        disc.setSpacing(10)
        disc.setAlignment(Qt.AlignmentFlag.AlignTop)
        self._disc: dict[int, dict] = {}
        for n in (1, 2):
            col = QVBoxLayout(); col.setSpacing(3)
            col.addWidget(self._lab(f"Discount {n}"))
            combo = QComboBox(); combo.setFixedHeight(34); combo.setStyleSheet(css)
            combo.addItem("— None —", None)
            for lvl in get_discount_levels():
                combo.addItem(f"{lvl['name']}  ({lvl['percent'] * 100:.0f}% off, min qty {lvl['min_qty']})",
                              lvl["id"])
            combo.addItem("Custom…", _CUSTOM)
            col.addWidget(combo)
            row = QWidget(); row.setStyleSheet("background:transparent;")
            rl = QHBoxLayout(row); rl.setContentsMargins(0, 0, 0, 0); rl.setSpacing(6)
            qty = QSpinBox(); qty.setRange(1, 9999); qty.setSuffix(" for"); qty.setFixedHeight(32)
            qty.setStyleSheet(css)
            pct = QDoubleSpinBox(); pct.setRange(0.1, 99.9); pct.setDecimals(1); pct.setSuffix(" % off")
            pct.setFixedHeight(32); pct.setStyleSheet(css)
            rl.addWidget(qty); rl.addWidget(pct)
            row.setVisible(False)
            col.addWidget(row)
            combo.currentIndexChanged.connect(lambda _i, r=row, cb=combo: r.setVisible(cb.currentData() == _CUSTOM))
            self._disc[n] = {"combo": combo, "row": row, "qty": qty, "pct": pct}
            disc.addLayout(col, stretch=1)
        lay.addLayout(disc)

        lay.addWidget(self._lab("Products in this group"))
        self.search = QLineEdit(); self.search.setFixedHeight(34); self.search.setStyleSheet(self._field_css())
        self.search.setPlaceholderText("Search products by name or barcode, then tick the ones in the group…")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(lambda _t: self.reload_products())
        lay.addWidget(self.search)

        self.table = QTableWidget()
        self.table.setColumnCount(5)
        self.table.setHorizontalHeaderLabels(["In group", "Product", "Stock", "Price", "Now in"])
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed); self.table.setColumnWidth(0, 80)
        hh.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        hh.setSectionResizeMode(2, QHeaderView.ResizeMode.Fixed); self.table.setColumnWidth(2, 70)
        hh.setSectionResizeMode(3, QHeaderView.ResizeMode.Fixed); self.table.setColumnWidth(3, 90)
        hh.setSectionResizeMode(4, QHeaderView.ResizeMode.Fixed); self.table.setColumnWidth(4, 190)
        self.table.verticalHeader().setVisible(False)
        self.table.setShowGrid(False)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.table.setStyleSheet(
            f"QTableWidget{{background:{WHITE};color:{DARK_CARD};border:1px solid {BORDER};font-size:13px;}}"
            f"QTableWidget::item{{padding:4px 8px;border-bottom:1px solid {BORDER_LIGHT};color:{DARK_CARD};}}"
            f"QHeaderView::section{{background:{DARK_CARD};color:{AMBER};font-size:12px;font-weight:700;"
            f"padding:6px 8px;border:none;}}"
            + table_checkbox_style())
        self.table.itemChanged.connect(self._on_item_changed)
        lay.addWidget(self.table, stretch=1)

        self.count = QLabel("")
        self.count.setStyleSheet(f"background:transparent;color:{MUTED};font-size:12px;border:none;")
        lay.addWidget(self.count)
        self.error = QLabel("")
        self.error.setWordWrap(True)
        self.error.setStyleSheet(f"background:transparent;color:{RED};font-size:12px;font-weight:600;border:none;")
        self.error.setVisible(False)
        lay.addWidget(self.error)

        row = QHBoxLayout(); row.setSpacing(8); row.addStretch()
        cancel = QPushButton("Cancel"); cancel.setFixedHeight(36); cancel.setAutoDefault(False)
        cancel.setCursor(Qt.CursorShape.PointingHandCursor)
        cancel.setStyleSheet(
            f"QPushButton{{background:{WARM_WHITE};color:{DARK_CARD};border:1px solid {BORDER};"
            f"border-radius:8px;padding:0 18px;font-size:13px;font-weight:600;}}"
            f"QPushButton:hover{{border-color:{AMBER};}}")
        cancel.clicked.connect(self.reject)
        self.save_btn = QPushButton("Save group"); self.save_btn.setFixedHeight(36); self.save_btn.setAutoDefault(False)
        self.save_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.save_btn.setStyleSheet(
            f"QPushButton{{background:{AMBER};color:{DARK_CARD};border:none;border-radius:8px;"
            f"padding:0 22px;font-size:13px;font-weight:700;}}QPushButton:hover{{background:{AMBER_DARK};}}")
        self.save_btn.clicked.connect(self.save)
        row.addWidget(cancel); row.addWidget(self.save_btn)
        lay.addLayout(row)

    # ── fill / read ─────────────────────────────────────────────────────────
    def _recalc_price(self):
        self._price = markup_price(self.f_cost.value(), self.f_markup.currentData())
        self.f_price.setText(f"{self._price:.2f}")
        m = self.f_markup.currentData()
        cost = self.f_cost.value()
        if m is None:
            self.price_hint.setText("No markup group: the price is the cost. Pick one to add a profit margin.")
        else:
            pct = next(((g["profit_margin"] or 0) * 100 for g in get_groups() if g["id"] == m), 0)
            self.price_hint.setText(f"= {cost:.4f} × (1 + {pct:.0f}%) = {self._price:.2f}")

    def _on_markup_changed(self, _i):
        if not self._building:
            self._markup_touched = True
        self._recalc_price()

    def _suggest_markup(self):
        """Until you pick one yourself, use the markup group the ticked products share."""
        if self._markup_touched:
            return
        ids = {self._product_markup.get(pid) for pid in self._ticked}
        if len(ids) == 1 and None not in ids:
            i = self.f_markup.findData(next(iter(ids)))
            if i >= 0 and i != self.f_markup.currentIndex():
                self._building = True
                self.f_markup.setCurrentIndex(i)
                self._building = False

    def _fill_from_group(self):
        if not self.group_id:
            self._recalc_price()
            return
        g = (get_alias_group_by_id if self.kind == "alias" else get_variant_group_by_id)(self.group_id)
        if not g:
            return
        self.f_name.setText(g["name"])
        self._building = True
        self.f_cost.setValue(float(g["cost"] or 0))
        shared = {m["group_id"] for m in self._members}
        if len(shared) == 1 and None not in shared:
            self.f_markup.setCurrentIndex(max(self.f_markup.findData(next(iter(shared))), 0))
        self._building = False
        # show the stored price as it is: it is only worked out again when you change the cost or markup
        self._price = float(g["selling_price"] or 0)
        self.f_price.setText(f"{self._price:.2f}")
        self.price_hint.setText("The price is calculated from the cost and the markup group.")
        for n in (1, 2):
            d = self._disc[n]
            qty, pct, lvl = g.get(f"inline_discount{n}_qty"), g.get(f"inline_discount{n}_pct"), g.get(f"discount_level{n}_id")
            if qty and pct:
                d["combo"].setCurrentIndex(d["combo"].findData(_CUSTOM))
                d["qty"].setValue(int(qty)); d["pct"].setValue(float(pct))
            elif lvl is not None:
                i = d["combo"].findData(lvl)
                d["combo"].setCurrentIndex(max(i, 0))

    def discounts(self) -> dict:
        out = {}
        for n in (1, 2):
            d = self._disc[n]
            data = d["combo"].currentData()
            if data == _CUSTOM:
                out[n] = {"qty": d["qty"].value(), "pct": d["pct"].value()}
            elif data is None:
                out[n] = {}
            else:
                out[n] = {"level_id": data}
        return out

    # ── product list ────────────────────────────────────────────────────────
    def reload_products(self):
        rows = list_groupable_products(self.kind, self.group_id, self.search.text(), _LIST_LIMIT + 1)
        more = len(rows) > _LIST_LIMIT
        rows = rows[:_LIST_LIMIT]
        self._building = True
        self.table.setRowCount(0)
        for r in rows:
            self._product_markup.setdefault(r["id"], r["markup_group_id"])
            i = self.table.rowCount()
            self.table.insertRow(i)
            self.table.setRowHeight(i, 32)
            tick = QTableWidgetItem()
            tick.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled)
            tick.setCheckState(Qt.CheckState.Checked if r["id"] in self._ticked else Qt.CheckState.Unchecked)
            tick.setData(Qt.ItemDataRole.UserRole, r["id"])
            tick.setData(Qt.ItemDataRole.UserRole + 1, (r["other_kind"], r["other_name"]))
            self.table.setItem(i, 0, tick)
            name = QTableWidgetItem(f"{r['name']}   ·   {r['barcode']}")
            self.table.setItem(i, 1, name)
            stock = QTableWidgetItem(str(r["stock"]))
            stock.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            self.table.setItem(i, 2, stock)
            now = ""
            if r["other_name"]:
                now = f"{r['other_kind']} group {r['other_name']}"
            price = QTableWidgetItem(format_currency(r["price"]))
            price.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            self.table.setItem(i, 3, price)
            self.table.setItem(i, 4, QTableWidgetItem(now))
        self._building = False
        self._update_count(more)

    def _on_item_changed(self, item: QTableWidgetItem):
        if self._building or item.column() != 0:
            return
        pid = item.data(Qt.ItemDataRole.UserRole)
        other_kind, other_name = item.data(Qt.ItemDataRole.UserRole + 1)
        if item.checkState() == Qt.CheckState.Checked:
            if other_name and pid not in self._initial:
                name = self.table.item(item.row(), 1).text().split("   ·   ")[0]
                box = QMessageBox(self)
                box.setIcon(QMessageBox.Icon.Question)
                box.setWindowTitle("Move to this group?")
                box.setText(f"{name} is already in the {other_kind} group {other_name}.\n\n"
                            "Move it here? It leaves that group, and this group's cost, price and discounts "
                            "apply to it from now on.")
                box.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
                box.setDefaultButton(QMessageBox.StandardButton.No)
                if box.exec() != QMessageBox.StandardButton.Yes:
                    self._building = True
                    item.setCheckState(Qt.CheckState.Unchecked)
                    self._building = False
                    return
                self._moves.add(pid)
            self._ticked.add(pid)
            if self.group_id is None:
                self._suggest_markup()
        else:
            self._ticked.discard(pid)
            self._moves.discard(pid)
        self._update_count(False)

    def _update_count(self, more: bool):
        add, rem = len(self._ticked - self._initial), len(self._initial - self._ticked)
        bits = [f"{_plural(len(self._ticked), 'product')} in the group"]
        if add:
            bits.append(f"{add} to add")
        if rem:
            bits.append(f"{rem} to take out")
        if more:
            bits.append(f"showing the first {_LIST_LIMIT}: search to narrow the list")
        self.count.setText("  ·  ".join(bits))

    # ── save ────────────────────────────────────────────────────────────────
    def _confirm_text(self, add_ids, remove_ids) -> str:
        notes = item_group_change_notes(self.kind, self.group_id, add_ids, self._moves & set(add_ids), remove_ids)
        lines = []
        if notes["moved"]:
            lines.append("Leaving their current group: " + ", ".join(f"{p} (from {g})" for p, g in notes["moved"]) + ".")
        if notes["stock_in"]:
            lines.append(f"{notes['stock_in']} units of the added products' own stock move into the group's shared stock.")
        mg = self.f_markup.currentData()
        if mg is not None:
            final = self._ticked
            changing = [pid for pid in final if self._product_markup.get(pid) != mg]
            if changing:
                lines.append(f"{_plural(len(changing), 'product')} will be put in the markup group "
                             f"{self.f_markup.currentText().split('  (')[0]}, so the price is worked out the same "
                             "way if you edit one of them later.")
        if notes["removed"]:
            what = "cost, price and discounts"
            lines.append(f"{_plural(notes['removed'], 'product')} taken out will become ordinary products and keep the "
                         f"group's {what}.")
            if notes["removed_lose_stock"]:
                lines.append("A product leaving a variant group starts at 0 stock of its own; the group keeps its "
                             "stock. Count and enter it again afterwards.")
        return "\n\n".join(lines)

    def save(self):
        self.error.setVisible(False)
        add_ids = sorted(self._ticked - self._initial)
        remove_ids = sorted(self._initial - self._ticked)
        move_ids = sorted(self._moves & set(add_ids))
        text = self._confirm_text(add_ids, remove_ids)
        if text:
            box = QMessageBox(self)
            box.setIcon(QMessageBox.Icon.Question)
            box.setWindowTitle("Save group")
            box.setText(f"Save the {self._label} group {self.f_name.text().strip().upper() or ''}?\n\n{text}")
            box.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
            box.setDefaultButton(QMessageBox.StandardButton.Yes)
            if box.exec() != QMessageBox.StandardButton.Yes:
                return
        try:
            res = save_item_group(self.kind, self.group_id, self.f_name.text(), self.f_cost.value(),
                                  self._price, self.discounts(), add_ids, move_ids, remove_ids,
                                  adjusted_by=self.user.get("id"), markup_group_id=self.f_markup.currentData())
        except Exception as e:
            self.error.setText(str(e))
            self.error.setVisible(True)
            return
        self.saved_id = res["id"]
        self.result_info = res
        self.accept()
