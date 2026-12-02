"""
ui/supervisor/item_groups_tab.py - Inventory > Item Groups.

Lists the alias and variant groups with their products, cost, price and shared stock. New and Edit
open one form for the group's name, cost, price and discounts and for ticking products in and out;
Delete removes a group you no longer want. Deleting a group never deletes its products: they stay,
with the cost, price and discounts the group gave them.

The list is paged in the database like the Products tab (50 a page, Prev / Next), so it stays quick
with thousands of groups. Typing filters it after a short pause, Enter filters at once, the X button
clears the search and reloads, and Refresh reloads the page you are on.
"""
from __future__ import annotations

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtWidgets import (
    QAbstractItemView, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QPushButton,
    QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from core.db_products import list_item_groups, count_item_groups
from ui.shared.group_delete import confirm_and_delete
from ui.shared.icons import draw_icon
from ui.supervisor.group_form_dialog import GroupFormDialog
from ui.shared.theme import (
    AMBER, AMBER_BG, AMBER_DARK, BORDER, BORDER_LIGHT, DARK_CARD, GREEN, LABEL_TEXT, MUTED, RED, WARM_WHITE, WHITE,
)
from utils.currency import format_currency

KINDS = (("alias", "Alias groups"), ("variant", "Variant groups"))
COLUMNS = ("Group", "Products", "Cost", "Price", "Stock", "", "")
PER_PAGE = 50
SEARCH_DELAY_MS = 300          # wait for a pause in typing before searching


class ItemGroupsTab(QWidget):
    def __init__(self, user: dict, parent=None):
        super().__init__(parent)
        self.user = user
        self._kind = "alias"
        self._page = 0
        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(SEARCH_DELAY_MS)
        self._search_timer.timeout.connect(self.run_search)
        self._build_ui()
        self.load()

    # ── build ───────────────────────────────────────────────────────────────
    def _build_ui(self):
        self.setStyleSheet(f"background:{WARM_WHITE};")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 16, 20, 12)
        lay.setSpacing(10)

        hint = QLabel("Alias groups share a cost, price and discount. Variant groups also share stock. "
                      "Taking a product out of a group, or deleting the group, never deletes the product: it stays, "
                      "standalone, with the cost, price and discounts the group gave it.")
        hint.setWordWrap(True)
        hint.setStyleSheet(f"color:{LABEL_TEXT};font-size:12px;border:none;")
        lay.addWidget(hint)

        top = QHBoxLayout()
        top.setSpacing(8)
        self._kind_btns: dict[str, QPushButton] = {}
        for key, text in KINDS:
            b = QPushButton(text)
            b.setCheckable(True)
            b.setFixedHeight(34)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(lambda _=False, k=key: self.set_kind(k))
            top.addWidget(b)
            self._kind_btns[key] = b
        top.addSpacing(12)
        self.search = QLineEdit()
        self.search.setPlaceholderText("🔍  Search groups by name…")
        self.search.setFixedHeight(34)
        self.search.setStyleSheet(
            f"QLineEdit{{background:{WHITE};border:2px solid {BORDER};border-radius:7px;padding:0 10px;"
            f"font-size:13px;color:{DARK_CARD};}}QLineEdit:focus{{border-color:{AMBER};}}")
        self.search.textChanged.connect(lambda _t: self._search_timer.start())
        self.search.returnPressed.connect(self.run_search)
        top.addWidget(self.search, stretch=1)
        self.clear_btn = QPushButton()
        self.clear_btn.setFixedSize(34, 34)
        self.clear_btn.setIcon(draw_icon("clear", DARK_CARD, 16))
        self.clear_btn.setToolTip("Clear the search and reload the list")
        self.clear_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.clear_btn.setStyleSheet(
            f"QPushButton{{background:{WARM_WHITE};border:1.5px solid {BORDER};border-radius:7px;outline:none;}}"
            f"QPushButton:hover{{border-color:{AMBER};background:{AMBER_BG};}}"
            f"QPushButton:pressed{{background:{BORDER_LIGHT};}}")
        self.clear_btn.clicked.connect(self.clear_search)
        top.addWidget(self.clear_btn)
        self.refresh_btn = self._outline_button("↻  Refresh")
        self.refresh_btn.setToolTip("Reload the list from the database")
        self.refresh_btn.clicked.connect(self.refresh)
        top.addWidget(self.refresh_btn)
        self.new_btn = QPushButton("＋ New group")
        self.new_btn.setFixedHeight(34)
        self.new_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.new_btn.setStyleSheet(
            f"QPushButton{{background:{AMBER};color:{DARK_CARD};border:none;border-radius:7px;padding:0 16px;"
            f"font-size:13px;font-weight:700;}}QPushButton:hover{{background:{AMBER_DARK};}}")
        self.new_btn.clicked.connect(self.new_group)
        top.addWidget(self.new_btn)
        lay.addLayout(top)

        self.table = QTableWidget()
        self.table.setColumnCount(len(COLUMNS))
        self.table.setHorizontalHeaderLabels(COLUMNS)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for c, w in ((1, 90), (2, 110), (3, 110), (4, 90), (5, 100), (6, 80)):
            hh.setSectionResizeMode(c, QHeaderView.ResizeMode.Fixed)
            self.table.setColumnWidth(c, w)
        self.table.cellDoubleClicked.connect(lambda r, _c: self.edit_row(r))
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.verticalHeader().setVisible(False)
        self.table.setShowGrid(False)
        self.table.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.table.setStyleSheet(
            f"QTableWidget{{background:{WHITE};border:none;font-size:13px;font-weight:500;}}"
            f"QTableWidget::item{{padding:6px 12px;border-bottom:1px solid {BORDER_LIGHT};color:{DARK_CARD};}}"
            f"QTableWidget::item:selected{{background:{AMBER_BG};color:{DARK_CARD};}}"
            f"QHeaderView::section{{background:{DARK_CARD};color:{AMBER};font-size:12px;font-weight:700;"
            f"padding:8px 12px;border:none;}}")
        lay.addWidget(self.table, stretch=1)

        self.empty = QLabel("")
        self.empty.setStyleSheet(f"color:{MUTED};font-size:13px;border:none;")
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(self.empty)

        pager = QHBoxLayout()
        pager.setSpacing(8)
        self.prev_btn = self._outline_button("← Prev")
        self.prev_btn.setFixedWidth(80)
        self.prev_btn.clicked.connect(self.prev_page)
        self.page_label = QLabel("Page 1 of 1")
        self.page_label.setStyleSheet(f"color:{MUTED};font-size:11px;border:none;")
        self.page_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.next_btn = self._outline_button("Next →")
        self.next_btn.setFixedWidth(80)
        self.next_btn.clicked.connect(self.next_page)
        pager.addStretch()
        pager.addWidget(self.prev_btn)
        pager.addWidget(self.page_label)
        pager.addWidget(self.next_btn)
        pager.addStretch()
        lay.addLayout(pager)

        self.status = QLabel("")
        self.status.setWordWrap(True)
        self.status.setStyleSheet(f"color:{GREEN};font-size:12px;font-weight:600;border:none;")
        lay.addWidget(self.status)
        self._style_kind_buttons()

    @staticmethod
    def _outline_button(text: str) -> QPushButton:
        """The same rounded outline button the Products tab uses for Refresh / Prev / Next."""
        b = QPushButton(text)
        b.setFixedHeight(34)
        b.setCursor(Qt.CursorShape.PointingHandCursor)
        b.setStyleSheet(
            f"QPushButton{{background:transparent;color:{LABEL_TEXT};border:1.5px solid {BORDER};"
            f"border-radius:16px;font-size:11px;font-weight:600;padding:0 14px;outline:none;}}"
            f"QPushButton:hover{{background:{WARM_WHITE};color:{DARK_CARD};border-color:{AMBER};}}"
            f"QPushButton:pressed{{background:{BORDER_LIGHT};}}"
            f"QPushButton:disabled{{color:{MUTED};border-color:{BORDER_LIGHT};}}")
        return b

    def _style_kind_buttons(self):
        for key, b in self._kind_btns.items():
            on = key == self._kind
            b.setChecked(on)
            b.setStyleSheet(
                f"QPushButton{{background:{AMBER if on else WHITE};color:{DARK_CARD};"
                f"border:2px solid {AMBER if on else BORDER};border-radius:7px;padding:0 16px;"
                f"font-size:13px;font-weight:700;}}QPushButton:hover{{border-color:{AMBER};}}")

    # ── data ────────────────────────────────────────────────────────────────
    def set_kind(self, kind: str):
        self._kind = kind
        self._page = 0
        self._style_kind_buttons()
        self.status.setText("")
        self.load()

    def run_search(self):
        """Search now (Enter, or the pause after typing): back to the first page."""
        self._search_timer.stop()
        self._page = 0
        self.load()

    def clear_search(self):
        """The X button: empty the search box, put the cursor back in it and reload from page 1."""
        self._search_timer.stop()
        self.search.blockSignals(True)
        self.search.clear()
        self.search.blockSignals(False)
        self.search.setFocus()
        self.status.setText("")
        self._page = 0
        self.load()

    def refresh(self):
        """Reload the page you are on (groups may have changed elsewhere)."""
        self._search_timer.stop()
        self.load()

    def prev_page(self):
        if self._page > 0:
            self._page -= 1
            self.load()

    def next_page(self):
        self._page += 1
        self.load()

    def load(self):
        """Reload the table for the chosen kind, search and page. Keeps the status line."""
        search = self.search.text()
        total = count_item_groups(self._kind, search)
        pages = max(1, (total + PER_PAGE - 1) // PER_PAGE)
        self._page = max(0, min(self._page, pages - 1))      # e.g. the last row of the last page was deleted
        rows = list_item_groups(self._kind, search, limit=PER_PAGE, offset=self._page * PER_PAGE)
        self.table.setRowCount(0)
        for r in rows:
            row = self.table.rowCount()
            self.table.insertRow(row)
            self.table.setRowHeight(row, 38)

            def cell(text, right=False, color=DARK_CARD):
                it = QTableWidgetItem(text)
                it.setForeground(Qt.GlobalColor.black if color is None else _qcolor(color))
                if right:
                    it.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                return it

            name = cell(r["name"])
            name.setData(Qt.ItemDataRole.UserRole, r["id"])
            self.table.setItem(row, 0, name)
            self.table.setItem(row, 1, cell(str(r["members"]), True))
            self.table.setItem(row, 2, cell(format_currency(r["cost"]), True))
            self.table.setItem(row, 3, cell(format_currency(r["selling_price"]), True))
            self.table.setItem(row, 4, cell("—" if r["stock"] is None else str(r["stock"]), True))
            btn = QPushButton("Delete…")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setFixedHeight(28)
            btn.setStyleSheet(
                f"QPushButton{{background:{WHITE};color:{RED};border:1.5px solid {RED};border-radius:6px;"
                f"font-size:12px;font-weight:700;padding:0 10px;}}QPushButton:hover{{background:{RED};color:{WHITE};}}")
            btn.clicked.connect(lambda _=False, gid=r["id"], nm=r["name"]: self.delete_group(gid, nm))
            self.table.setCellWidget(row, 5, btn)
            edit = QPushButton("Edit")
            edit.setCursor(Qt.CursorShape.PointingHandCursor)
            edit.setFixedHeight(28)
            edit.setStyleSheet(
                f"QPushButton{{background:{WHITE};color:{DARK_CARD};border:1.5px solid {BORDER};border-radius:6px;"
                f"font-size:12px;font-weight:700;padding:0 10px;}}QPushButton:hover{{border-color:{AMBER};}}")
            edit.clicked.connect(lambda _=False, gid=r["id"]: self.edit_group(gid))
            self.table.setCellWidget(row, 6, edit)
        label = dict(KINDS)[self._kind].lower()
        self.page_label.setText(f"Page {self._page + 1} of {pages}  ({_count_text(total, bool(search.strip()))})")
        self.prev_btn.setEnabled(self._page > 0)
        self.next_btn.setEnabled(self._page < pages - 1)
        if rows:
            self.empty.setText("")
        elif self.search.text().strip():
            self.empty.setText(f"No {label} match “{self.search.text().strip()}”.")
        else:
            self.empty.setText(f"No {label} yet. Click “New group” to make one.")
        self.empty.setVisible(not rows)

    def new_group(self):
        self._open_form(None)

    def edit_row(self, row: int):
        it = self.table.item(row, 0)
        if it is not None:
            self.edit_group(it.data(Qt.ItemDataRole.UserRole))

    def edit_group(self, group_id: int):
        self._open_form(group_id)

    def _open_form(self, group_id):
        dlg = GroupFormDialog(self._kind, group_id, self.user, self)
        if dlg.exec() == GroupFormDialog.DialogCode.Accepted:
            r = dlg.result_info
            bits = [f"Saved the {self._kind} group."]
            if r["added"]:
                bits.append(f"{r['added']} added.")
            if r["removed"]:
                bits.append(f"{r['removed']} taken out.")
            if r["cases"]:
                bits.append("Repriced: " + ", ".join(c["name"] for c in r["cases"]) + ".")
            self.status.setText(" ".join(bits))
            self.load()

    def delete_group(self, group_id: int, name: str):
        if confirm_and_delete(self, self._kind, group_id, name):
            self.status.setText(f"Deleted the {self._kind} group {name}.")
            self.load()


def _count_text(total: int, searching: bool) -> str:
    """'1 group', '120 groups', or while searching '1 group matches', '12 groups match'."""
    noun = "group" if total == 1 else "groups"
    if not searching:
        return f"{total} {noun}"
    return f"{total} {noun} {'matches' if total == 1 else 'match'}"


def _qcolor(hex_color: str):
    from PyQt6.QtGui import QColor
    return QColor(hex_color)
