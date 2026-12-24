"""
A taken barcode is flagged as soon as it is entered, and the weight box is readable.

Run from the project folder:   python -m unittest tests.test_barcode_and_weight_box -v
"""
import os
import sys
import tempfile
import unittest

_TMP = tempfile.mkdtemp(prefix="pos_barcode_")
os.environ["MERCHANTPOS_HOME"] = _TMP
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.makedirs(os.path.join(_TMP, "data"), exist_ok=True)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PyQt6.QtCore import QEvent, Qt                                        # noqa: E402
from PyQt6.QtGui import QFontMetrics, QKeyEvent                            # noqa: E402
from PyQt6.QtWidgets import QApplication                                   # noqa: E402
_app = QApplication.instance() or QApplication([])

from core import init_all_databases                                        # noqa: E402
init_all_databases()
from core import db_products as P, db_users as U                           # noqa: E402
from ui.shared.theme import get_stylesheet                                 # noqa: E402
from ui.cashier.weight_dialog import WeightDialog                          # noqa: E402
from ui.supervisor.product_dialog import ProductDialog                     # noqa: E402

_app.setStyleSheet(get_stylesheet())
_user = U.get_user_by_id(U.add_user("Barcode Sup", "barsup", "pass1234", "supervisor"))
_taken = P.add_product("TAKEN1", "FLOUR POUND", 10.0, 80.0)


class Barcode(unittest.TestCase):
    def test_warns_while_adding(self):
        d = ProductDialog(_user)
        d.f_barcode[1].setText("taken1")
        self.assertFalse(d.barcode_warning.isHidden())
        self.assertIn("FLOUR POUND", d.barcode_warning.text())
        d.f_barcode[1].setText("FREE1")
        self.assertTrue(d.barcode_warning.isHidden())

    def test_own_barcode_is_fine_when_editing(self):
        d = ProductDialog(_user, editing_id=_taken)
        self.assertTrue(d.barcode_warning.isHidden())

    def test_enter_stays_on_a_taken_barcode(self):
        d = ProductDialog(_user)
        box = d.f_barcode[1]
        box.setText("TAKEN1")
        enter = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Return, Qt.KeyboardModifier.NoModifier)
        self.assertTrue(d.eventFilter(box, enter))
        self.assertEqual(box.selectedText(), "TAKEN1")

    def test_single_and_case_boxes(self):
        d = ProductDialog(_user)
        for panel in (d.single_panel, d.addcase_panel):
            panel.barcode.setText("TAKEN1")
            self.assertIn("FLOUR POUND", panel.barcode_warning.text())
            panel.barcode.setText("NEW1")
            self.assertTrue(panel.barcode_warning.isHidden())
            d.f_barcode[1].setText("NEW1")           # typed into the product's own box afterwards
            self.assertFalse(panel.barcode_warning.isHidden())
            d.f_barcode[1].clear()


class WeightBox(unittest.TestCase):
    def test_unit_buttons_fit_and_background_is_white(self):
        d = WeightDialog("FLOUR POUND", 80.0, "lb")
        d.show()
        _app.processEvents()
        for b in d.unit_buttons.values():
            self.assertIn("padding:0", b.styleSheet())
            self.assertGreater(b.width(), QFontMetrics(b.font()).horizontalAdvance(b.text()) + 8)
        self.assertEqual(d.grab().toImage().pixelColor(4, 4).name(), "#ffffff")
        d.close()


if __name__ == "__main__":
    unittest.main()
