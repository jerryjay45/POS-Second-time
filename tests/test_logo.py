"""
The receipt logo: import, the printer commands, and which jobs carry it.

Run from the project folder:   python -m unittest tests.test_logo -v
"""
import os
import sys
import tempfile
import unittest
from unittest import mock

_TMP = tempfile.mkdtemp(prefix="pos_logo_")
os.environ["MERCHANTPOS_HOME"] = _TMP
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.makedirs(os.path.join(_TMP, "data"), exist_ok=True)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PyQt6.QtGui import QColor, QImage, QPainter                           # noqa: E402
from PyQt6.QtWidgets import QApplication                                   # noqa: E402
_app = QApplication.instance() or QApplication([])

from core import init_all_databases                                        # noqa: E402
init_all_databases()
from core import db_config as cfg                                          # noqa: E402
from utils import receipt_logo as L, print_manager as PM                   # noqa: E402
from utils.thermal_printer import ThermalPrinter                           # noqa: E402


def _picture(w=600, h=200, ink=True) -> str:
    img = QImage(w, h, QImage.Format.Format_ARGB32)
    img.fill(QColor(0, 0, 0, 0))                  # transparent background
    if ink:
        p = QPainter(img)
        p.fillRect(50, 40, w - 100, h - 80, QColor("black"))
        p.end()
    path = os.path.join(_TMP, "logo.png")
    img.save(path)
    return path


class Logo(unittest.TestCase):
    def setUp(self):
        cfg.set_many({L.KEY_IMAGE: "", L.KEY_ON: "0", L.KEY_KIND: "", L.KEY_SIZE: "small",
                      "receipt_paper_width_mm": "76", "receipt_printer_mode": "raw"})

    def test_import_trims_and_keeps_its_own_copy(self):
        path = _picture()
        L.import_logo(path)
        os.remove(path)
        img = L.load_image()
        self.assertEqual((img.width(), img.height()), (500, 120))

    def test_blank_and_broken_files_are_refused(self):
        with self.assertRaises(ValueError):
            L.import_logo(_picture(ink=False))
        with self.assertRaises(ValueError):
            L.import_logo(__file__)

    def test_dot_matrix_commands(self):
        L.import_logo(_picture())
        cfg.set_many({L.KEY_ON: "1", L.KEY_SIZE: "medium"})       # medium is not offered on dot matrix
        data = L.for_print("raw")
        rows = L.mono(L.load_image(), "dot", "small")
        self.assertLessEqual((len(rows[0]), len(rows)), (160, 56))
        bands = (len(rows) + 7) // 8
        self.assertEqual(data.count(b"\x1b*\x00"), bands)
        self.assertEqual(data[3:6], b"\x1bJ\x18")                 # takes up paper slack first
        self.assertEqual(len(data), 3 + 3 + 6 + bands * (5 + len(rows[0]) + 1) + 5 + 3)

    def test_thermal_commands(self):
        L.import_logo(_picture())
        cfg.set_many({L.KEY_ON: "1", "receipt_paper_width_mm": "80"})
        data = L.for_print("raw")
        self.assertEqual(data[3:7], b"\x1dv0\x00")
        wb, h = data[7] + 256 * data[8], data[9] + 256 * data[10]
        self.assertEqual(len(data), 3 + 8 + wb * h + 3)

    def test_off_means_nothing(self):
        L.import_logo(_picture())
        self.assertIsNone(L.for_print("raw"))

    def test_only_sale_receipts_carry_it(self):
        L.import_logo(_picture())
        cfg.set(L.KEY_ON, "1")
        sent = []
        with mock.patch.object(ThermalPrinter, "_send_raw", lambda self, raw: sent.append(raw)):
            PM.print_test_receipt(kind="sale")
            PM.print_test_receipt(kind="void")
            PM._pool.waitForDone(10000)
        jobs = [j for j in sent if len(j) > 10]
        self.assertEqual(len(jobs), 2)
        self.assertIn(b"\x1b*\x00", jobs[0])
        self.assertNotIn(b"\x1b*\x00", jobs[1])

    def test_receipt_tab_card(self):
        from ui.manager.receipt_tab import LogoCard
        card = LogoCard()
        self.assertFalse(card.on_cb.isEnabled())
        card.choose(_picture())
        self.assertTrue(card.on_cb.isEnabled())
        self.assertFalse(card.size_combo.isEnabled())             # 76 mm: taken to be a TM-U220
        card.on_cb.setChecked(True)
        self.assertEqual(cfg.get(L.KEY_ON), "1")
        card.remove()
        self.assertEqual((cfg.get(L.KEY_ON), L.load_image()), ("0", None))


if __name__ == "__main__":
    unittest.main()
