"""
ui/shared/name_dialog.py - a small "type a name" popup that sets every colour itself.

It replaces Qt's built-in QInputDialog for naming a new alias or variant group. That box takes its
colours from the platform style, and on some Windows setups it came out completely black. This one
paints its own background, label, text box and buttons, like ui/shared/drawer_auth_dialog.py.
"""
from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QDialog, QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout

from ui.shared.theme import AMBER, AMBER_DARK, BORDER, DARK_CARD, LABEL_TEXT, WARM_WHITE, WHITE


class NameDialog(QDialog):
    def __init__(self, parent=None, title: str = "New group", label: str = "Group name:",
                 placeholder: str = "Type a name…"):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setModal(True)
        self.setMinimumWidth(380)
        self.setObjectName("nameDialog")
        self.setStyleSheet(f"QDialog#nameDialog{{background:{WHITE};}}")

        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 18, 20, 16)
        lay.setSpacing(10)

        self._label = QLabel(label)
        self._label.setStyleSheet(f"background:transparent;color:{LABEL_TEXT};font-size:12px;font-weight:700;")
        lay.addWidget(self._label)

        self.edit = QLineEdit()
        self.edit.setPlaceholderText(placeholder)
        self.edit.setFixedHeight(40)
        self.edit.setStyleSheet(
            f"QLineEdit{{background:{WARM_WHITE};color:{DARK_CARD};border:1.5px solid {BORDER};"
            f"border-radius:8px;padding:0 12px;font-size:14px;}}"
            f"QLineEdit:focus{{border-color:{AMBER};background:{WHITE};}}")
        self.edit.returnPressed.connect(self._accept_if_named)
        lay.addWidget(self.edit)

        row = QHBoxLayout()
        row.setSpacing(8)
        row.addStretch()
        cancel = QPushButton("Cancel")
        cancel.setFixedHeight(36)
        cancel.setAutoDefault(False)
        cancel.setCursor(Qt.CursorShape.PointingHandCursor)
        cancel.setStyleSheet(
            f"QPushButton{{background:{WARM_WHITE};color:{DARK_CARD};border:1px solid {BORDER};"
            f"border-radius:8px;padding:0 18px;font-size:13px;font-weight:600;}}"
            f"QPushButton:hover{{border-color:{AMBER};}}")
        cancel.clicked.connect(self.reject)
        self.ok = QPushButton("OK")
        self.ok.setFixedHeight(36)
        self.ok.setAutoDefault(False)
        self.ok.setCursor(Qt.CursorShape.PointingHandCursor)
        self.ok.setStyleSheet(
            f"QPushButton{{background:{AMBER};color:{DARK_CARD};border:none;border-radius:8px;"
            f"padding:0 22px;font-size:13px;font-weight:700;}}"
            f"QPushButton:hover{{background:{AMBER_DARK};}}"
            f"QPushButton:disabled{{background:{BORDER};color:{LABEL_TEXT};}}")
        self.ok.clicked.connect(self._accept_if_named)
        row.addWidget(cancel)
        row.addWidget(self.ok)
        lay.addLayout(row)
        self.edit.textChanged.connect(lambda t: self.ok.setEnabled(bool(t.strip())))
        self.ok.setEnabled(False)

    def _accept_if_named(self):
        if self.edit.text().strip():
            self.accept()

    def name(self) -> str:
        return self.edit.text().strip()


def ask_name(parent, title: str, label: str = "Group name:") -> str | None:
    """Show the popup; the typed name, or None if cancelled or left empty."""
    dlg = NameDialog(parent, title, label)
    if dlg.exec() != QDialog.DialogCode.Accepted:
        return None
    return dlg.name() or None
