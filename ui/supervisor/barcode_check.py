"""
A warning under a barcode box as soon as its barcode is already taken, instead of only at Save.
"""
from PyQt6.QtWidgets import QLabel, QLineEdit

from core.db_products import get_product_by_barcode
from ui.shared.theme import RED


class BarcodeWarning(QLabel):
    def __init__(self, edit: QLineEdit, own_id=lambda: None, other_box: QLineEdit | None = None):
        """own_id gives the product being edited, whose barcode is its own. other_box is a second new
        barcode on the same form (the product's, when this box is for its single or case)."""
        super().__init__()
        self.edit, self.own_id, self.other_box = edit, own_id, other_box
        self.setWordWrap(True)
        self.setStyleSheet(f"color:{RED};font-size:11px;font-weight:700;background:transparent;")
        self.setVisible(False)
        edit.textChanged.connect(self.check)
        if other_box is not None:
            other_box.textChanged.connect(self.check)

    def check(self, *_) -> bool:
        """Show or hide the warning. True if the barcode is taken."""
        code = self.edit.text().strip().upper()
        message = ""
        if code and self.edit.isEnabled():          # a locked box shows an existing linked product
            other = get_product_by_barcode(code)
            if other and other["id"] != self.own_id():
                message = f"⚠ Barcode already used by {other['name']}"
            elif self.other_box is not None and code == self.other_box.text().strip().upper():
                message = "⚠ Same barcode as this product's own"
        self.setText(message)
        self.setVisible(bool(message))
        return bool(message)
