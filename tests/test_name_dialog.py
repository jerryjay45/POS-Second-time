"""
The "New group" name popup draws its own colours, so a platform or app style that paints widgets
black can no longer turn it black (it did on some Windows PCs, with Qt's built-in QInputDialog).

Run from the project folder:   python -m unittest tests.test_name_dialog -v
"""
import os
import sys
import tempfile
import unittest

_TMP = tempfile.mkdtemp(prefix="pos_name_")
os.environ["MERCHANTPOS_HOME"] = _TMP
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.makedirs(os.path.join(_TMP, "data"), exist_ok=True)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PyQt6.QtCore import Qt                                              # noqa: E402
from PyQt6.QtTest import QTest                                           # noqa: E402
from PyQt6.QtWidgets import QApplication                                 # noqa: E402
_app = QApplication.instance() or QApplication([])

from core import init_all_databases                                      # noqa: E402
init_all_databases()
from core import db_products as P                                        # noqa: E402
from ui.shared.name_dialog import NameDialog                             # noqa: E402
from ui.shared.searchable_group_combo import SearchableGroupCombo        # noqa: E402

BLACKOUT = "QWidget{background-color:#000000;color:#000000;}QDialog{background-color:#000000;}"


def _brightness(img, x, y):
    c = img.pixelColor(x, y)
    return (c.red() + c.green() + c.blue()) / 3


class NameDialogColours(unittest.TestCase):
    def tearDown(self):
        _app.setStyleSheet("")

    def _shown(self):
        d = NameDialog(None, "New variant group")
        d.show()
        _app.processEvents()
        return d

    def test_it_is_not_black_even_when_the_app_style_paints_everything_black(self):
        _app.setStyleSheet(BLACKOUT)
        d = self._shown()
        img = d.grab().toImage()
        self.assertGreater(_brightness(img, 3, 3), 200, "dialog background")
        e = d.edit.geometry()
        self.assertGreater(_brightness(img, e.x() + 6, e.y() + e.height() // 2), 200, "text box background")
        o = d.ok.geometry()
        self.assertGreater(_brightness(img, o.x() + 4, o.y() + 4), 80, "OK button")
        d.close()

    def test_typed_text_is_dark_on_light_so_it_can_be_read(self):
        _app.setStyleSheet(BLACKOUT)
        d = self._shown()
        d.edit.setText("COOL FRUIT")
        _app.processEvents()
        img = d.grab().toImage()
        e = d.edit.geometry()
        dark = sum(1 for x in range(e.x() + 10, e.x() + 120) for y in range(e.y() + 8, e.y() + e.height() - 8)
                   if _brightness(img, x, y) < 110)
        self.assertGreater(dark, 20, "no dark text pixels found in the text box")
        d.close()


class NameDialogBehaviour(unittest.TestCase):
    def test_ok_needs_a_name_and_enter_accepts_it(self):
        d = NameDialog(None, "New alias group")
        d.show()
        self.assertFalse(d.ok.isEnabled())
        QTest.keyClicks(d.edit, "  fanta  ")
        self.assertTrue(d.ok.isEnabled())
        QTest.keyClick(d.edit, Qt.Key.Key_Return)
        self.assertEqual((d.result(), d.name()), (1, "fanta"))

    def test_enter_on_an_empty_box_does_nothing_and_escape_cancels(self):
        d = NameDialog(None, "New alias group")
        d.show()
        QTest.keyClick(d.edit, Qt.Key.Key_Return)
        self.assertTrue(d.isVisible())
        QTest.keyClick(d, Qt.Key.Key_Escape)
        self.assertFalse(d.isVisible())
        self.assertEqual(d.result(), 0)


class PickerUsesIt(unittest.TestCase):
    def test_a_new_group_named_in_the_popup_is_created_in_capitals_and_selected(self):
        import ui.shared.name_dialog as nd
        orig = nd.ask_name
        nd.ask_name = lambda parent, title, label="": "pop group x1"
        try:
            combo = SearchableGroupCombo("variant")
            got = []
            combo.selectionChanged.connect(lambda gid, nm: got.append(nm))
            combo._create_new_group()
        finally:
            nd.ask_name = orig
        self.assertEqual(got, ["POP GROUP X1"])
        self.assertIsNotNone(combo.selected_id())

    def test_cancelling_the_popup_creates_nothing(self):
        import ui.shared.name_dialog as nd
        orig = nd.ask_name
        nd.ask_name = lambda parent, title, label="": None
        before = len(P.get_alias_groups())
        try:
            SearchableGroupCombo("alias")._create_new_group()
        finally:
            nd.ask_name = orig
        self.assertEqual(len(P.get_alias_groups()), before)


if __name__ == "__main__":
    unittest.main()
