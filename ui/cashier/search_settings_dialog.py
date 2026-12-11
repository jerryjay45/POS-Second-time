"""
ui/cashier/search_settings_dialog.py
The gear button's window: one cashier's own search settings.
"""
from PyQt6.QtWidgets import (
    QButtonGroup, QDialog, QFrame, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
)

from core.db_products import SEARCH_MODES
from ui.shared.theme import AMBER, AMBER_DARK, DARK, DARK_CARD, WHITE, BORDER, MUTED


class SearchSettingsDialog(QDialog):
    """After accept, values() holds the choices."""

    def __init__(self, prefs: dict, cashier_name: str, parent=None, receipt_locked: bool = False,
                 shop_prints: bool = True):
        super().__init__(parent)
        self.setWindowTitle("Cashier Settings")
        self.setModal(True)
        self.setFixedWidth(400)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        # The white background is painted by this frame, which covers the whole
        # window, so it does not depend on the desktop theme's dialog colour.
        body = QFrame()
        body.setObjectName("body")
        body.setStyleSheet(f"""
            QFrame#body{{background:{WHITE};}}
            QLabel{{background:transparent;color:{DARK_CARD};font-size:12px;}}
            QLabel:disabled{{color:{MUTED};}}
            QPushButton{{background:white;color:{DARK_CARD};border:1px solid {BORDER};
                         border-radius:15px;padding:0 12px;min-height:30px;font-weight:600;}}
            QPushButton:checked{{background:{AMBER};color:{DARK};border:1px solid {AMBER_DARK};}}
            QPushButton:disabled{{background:white;color:{MUTED};border:1px solid {BORDER};}}
            QPushButton#save{{background:{AMBER};color:{DARK};border:none;}}
            QPushButton#save:hover{{background:{AMBER_DARK};}}
        """)
        outer.addWidget(body)

        lay = QVBoxLayout(body)
        lay.setContentsMargins(20, 18, 20, 18)
        lay.setSpacing(8)

        title = QLabel(f"Settings for {cashier_name}")
        title.setStyleSheet("font-size:14px;font-weight:700;")
        lay.addWidget(title)

        lay.addWidget(QLabel("After an item is added from the search box:"))
        self.after_group, _ = self._choices(
            lay, [("keep", "Keep last type"), ("return", "Switch back")],
            prefs["after_add"])

        self.return_lbl = QLabel("Switch back to:")
        lay.addWidget(self.return_lbl)
        self.return_group, self._return_btns = self._choices(
            lay, [(m, m.title()) for m in SEARCH_MODES], prefs["return_mode"])

        self.after_group.buttonClicked.connect(self._sync)
        self._sync()

        # The Print receipt box at checkout: what it starts as for this cashier. Locked (and shown
        # greyed out) when the shop has turned the permission off for cashiers.
        lay.addSpacing(6)
        lay.addWidget(QLabel("At checkout, the Print receipt box starts:"))
        shop_word = "ticked" if shop_prints else "unticked"
        self.receipt_group, self._receipt_btns = self._choices(
            lay, [("default", f"Shop setting ({shop_word})"), ("on", "Ticked"), ("off", "Unticked")],
            prefs.get("print_receipt", "default"))
        if receipt_locked:
            for btn in self._receipt_btns:
                btn.setEnabled(False)
            note = QLabel("Your supervisor has set this for everyone.")
            note.setStyleSheet(f"color:{MUTED};font-size:11px;")
            lay.addWidget(note)

        row = QHBoxLayout()
        row.addStretch()
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        save = QPushButton("Save")
        save.setObjectName("save")
        save.setDefault(True)
        save.clicked.connect(self.accept)
        row.addWidget(cancel)
        row.addWidget(save)
        lay.addSpacing(8)
        lay.addLayout(row)

    def _choices(self, lay, options, current):
        """A row of buttons where exactly one is selected: all choices stay visible."""
        row = QHBoxLayout()
        group = QButtonGroup(self)
        buttons = []
        for value, text in options:
            btn = QPushButton(text)
            btn.setCheckable(True)
            btn.setAutoDefault(False)
            btn.setProperty("value", value)
            btn.setChecked(value == current)
            group.addButton(btn)
            row.addWidget(btn)
            buttons.append(btn)
        lay.addLayout(row)
        return group, buttons

    def _sync(self, *_):
        returning = self.after_group.checkedButton().property("value") == "return"
        self.return_lbl.setEnabled(returning)
        for btn in self._return_btns:
            btn.setEnabled(returning)

    def values(self) -> dict:
        out = {"after_add": self.after_group.checkedButton().property("value"),
               "return_mode": self.return_group.checkedButton().property("value")}
        if self._receipt_btns[0].isEnabled():            # a locked cashier's choice is never saved
            out["print_receipt"] = self.receipt_group.checkedButton().property("value")
        return out
