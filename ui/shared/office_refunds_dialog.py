"""
ui/shared/office_refunds_dialog.py — one day's refunds paid from the office / safe. They are on
no cashier's slip, so this is where they are checked against the office cash.
"""
from __future__ import annotations

from PyQt6.QtCore import Qt, QDate
from PyQt6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QDateEdit, QTableWidget, QTableWidgetItem, QHeaderView,
    QAbstractItemView,
)

from core.db_checkout import office_refunds
from core.db_users import get_user_by_id
from ui.shared.cash_drawer_dialogs import _btn, _label, money
from ui.shared.theme import WHITE


class OfficeRefundsDialog(QDialog):
    def __init__(self, parent, input_style: str, table_style: str):
        super().__init__(parent)
        self.setWindowTitle("Office refunds")
        self.resize(760, 440)
        self.setStyleSheet(f"background:{WHITE};")
        lay = QVBoxLayout(self)
        top = QHBoxLayout()
        top.addWidget(_label("Refunds paid from the office / safe on", bold=True))
        self.day = QDateEdit(QDate.currentDate())
        self.day.setCalendarPopup(True)
        self.day.setDisplayFormat("dd/MM/yyyy")
        self.day.setStyleSheet(input_style.replace("QLineEdit", "QDateEdit"))
        self.day.setMinimumSize(150, 32)
        self.day.dateChanged.connect(self._load)
        top.addWidget(self.day)
        top.addStretch()
        lay.addLayout(top)
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["Time", "Receipt", "By", "Reason", "Amount"])
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setStyleSheet(table_style)
        lay.addWidget(self.table)
        self.total = _label("", size=14, bold=True)
        self.total.setAlignment(Qt.AlignmentFlag.AlignRight)
        lay.addWidget(self.total)
        close = _btn("Close")
        close.clicked.connect(self.accept)
        row = QHBoxLayout(); row.addStretch(); row.addWidget(close)
        lay.addLayout(row)
        self._load()

    def _load(self, *_):
        rows = office_refunds(self.day.date().toString("yyyy-MM-dd"))
        self.table.setRowCount(len(rows))
        for i, r in enumerate(rows):
            by = (get_user_by_id(r["user_id"]) or {}).get("full_name", "")
            for col, text in enumerate([str(r["created_at"])[11:16], r["receipt_number"], by,
                                        r["reason"] or "", money(r["amount"])]):
                self.table.setItem(i, col, QTableWidgetItem(text))
        self.total.setText(f"Total: {money(sum(r['amount'] for r in rows))}"
                           f"   ·   of which cash: {money(sum(r['cash'] for r in rows))}")
