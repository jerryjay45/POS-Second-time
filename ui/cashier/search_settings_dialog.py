"""
ui/cashier/search_settings_dialog.py
The gear button's window: one cashier's own search settings.
"""
from PyQt6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QComboBox,
)

from core.db_products import SEARCH_MODES
from ui.shared.theme import AMBER, AMBER_DARK, DARK, DARK_CARD, WHITE, BORDER


class SearchSettingsDialog(QDialog):
    """After accept, values() holds the choices."""

    def __init__(self, prefs: dict, cashier_name: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Cashier Settings")
        self.setModal(True)
        self.setFixedWidth(360)
        self.setStyleSheet(f"""
            QDialog{{background:{WHITE};}}
            QLabel{{color:{DARK_CARD};font-size:12px;}}
            QComboBox{{background:white;color:{DARK_CARD};border:1px solid {BORDER};
                       border-radius:6px;padding:4px 8px;font-size:12px;min-height:24px;}}
            QComboBox QAbstractItemView{{background:white;color:{DARK_CARD};}}
            QPushButton{{background:white;color:{DARK_CARD};border:1px solid {BORDER};
                         border-radius:15px;padding:0 18px;min-height:30px;font-weight:600;}}
            QPushButton#save{{background:{AMBER};color:{DARK};border:none;}}
            QPushButton#save:hover{{background:{AMBER_DARK};}}
        """)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 18, 20, 18)
        lay.setSpacing(8)

        title = QLabel(f"Search settings for {cashier_name}")
        title.setStyleSheet("font-size:14px;font-weight:700;")
        lay.addWidget(title)

        lay.addWidget(QLabel("After an item is added from the search box:"))
        self.after_box = QComboBox()
        self.after_box.addItem("Keep the last search type", "keep")
        self.after_box.addItem("Switch back", "return")
        self.after_box.setCurrentIndex(self.after_box.findData(prefs["after_add"]))
        lay.addWidget(self.after_box)

        self.return_lbl = QLabel("Switch back to:")
        lay.addWidget(self.return_lbl)
        self.return_box = QComboBox()
        for mode in SEARCH_MODES:
            self.return_box.addItem(mode.title(), mode)
        self.return_box.setCurrentIndex(self.return_box.findData(prefs["return_mode"]))
        lay.addWidget(self.return_box)

        self.after_box.currentIndexChanged.connect(self._sync)
        self._sync()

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

    def _sync(self):
        returning = self.after_box.currentData() == "return"
        self.return_lbl.setEnabled(returning)
        self.return_box.setEnabled(returning)

    def values(self) -> dict:
        return {"after_add": self.after_box.currentData(),
                "return_mode": self.return_box.currentData()}
