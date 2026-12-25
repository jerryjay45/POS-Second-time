"""
utils/receipt_logo.py
The shop logo at the top of sale receipts.

The picture is kept inside the settings database (so backups carry it and the original file can be
moved or deleted). Whether to print it, and how, is set per PC because it depends on the printer:

  thermal   GS v 0 raster image
  dot       ESC * 8-dot single density (Epson TM-U220: 80 x 72 dpi, at most 200 dots across);
            impact printing is slow, so only the small size is offered

In raster (Windows driver) mode the picture is drawn with the text instead.
"""
from __future__ import annotations

import base64

from PyQt6.QtCore import QBuffer, QByteArray, QIODevice, Qt
from PyQt6.QtGui import QColor, QImage, QImageReader, QPainter, qGray

from core import db_config as cfg

KEY_IMAGE = "receipt_logo_png"
KEY_ON    = "receipt_logo_print"      # "1" / "0"
KEY_KIND  = "receipt_logo_kind"       # "thermal" / "dot"; "" = guess from the paper width
KEY_SIZE  = "receipt_logo_size"       # "small" / "medium"

# (widest, tallest) in printer dots
DOTS = {("thermal", "small"): (256, 120), ("thermal", "medium"): (384, 200), ("dot", "small"): (160, 56)}
MM_WIDE = {"small": 32, "medium": 48}        # raster mode
_KEEP = (800, 500)                           # the stored copy is never bigger than this


def _flatten(img: QImage) -> QImage:
    """On white paper: a transparent background must not come out black."""
    out = QImage(img.size(), QImage.Format.Format_RGB32)
    out.fill(QColor("white"))
    p = QPainter(out)
    p.drawImage(0, 0, img)
    p.end()
    return out


def _trim(img: QImage) -> QImage:
    """Cut the white margins off: blank rows are paper and printing time wasted."""
    w, h = img.width(), img.height()
    ink = [(x, y) for y in range(h) for x in range(w) if qGray(img.pixel(x, y)) < 128]
    if not ink:
        raise ValueError("That picture is blank or too pale to print. Use a darker one.")
    xs, ys = [x for x, _ in ink], [y for _, y in ink]
    return img.copy(min(xs), min(ys), max(xs) - min(xs) + 1, max(ys) - min(ys) + 1)


def _shrink(img: QImage, w: int, h: int) -> QImage:
    if img.width() <= w and img.height() <= h:
        return img
    return img.scaled(w, h, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)


def import_logo(path: str) -> None:
    reader = QImageReader(path)
    reader.setAutoTransform(True)
    img = reader.read()
    if img.isNull():
        raise ValueError("That file isn't a picture this program can read. Try a PNG or JPG.")
    img = _trim(_shrink(_flatten(img), *_KEEP))
    data = QByteArray()
    buf = QBuffer(data)
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    img.save(buf, "PNG")
    cfg.set(KEY_IMAGE, base64.b64encode(bytes(data)).decode("ascii"))


def remove_logo() -> None:
    cfg.set_many({KEY_IMAGE: "", KEY_ON: "0"})


def load_image() -> QImage | None:
    text = cfg.get(KEY_IMAGE, "")
    if not text:
        return None
    img = QImage.fromData(base64.b64decode(text))
    return None if img.isNull() else img


def kind() -> str:
    saved = cfg.get(KEY_KIND, "")
    if saved in ("thermal", "dot"):
        return saved
    return "dot" if cfg.get("receipt_paper_width_mm", "76").strip() == "76" else "thermal"


def size() -> str:
    return "medium" if kind() == "thermal" and cfg.get(KEY_SIZE, "small") == "medium" else "small"


def mono(img: QImage, printer_kind: str, printer_size: str) -> list[list[bool]]:
    """The logo as printer dots, row by row (True = print a dot)."""
    max_w, max_h = DOTS[(printer_kind, printer_size)]
    # a TM-U220's dots are 1/80" across and 1/72" down
    squash = 72 / 80 if printer_kind == "dot" else 1.0
    ratio = img.height() * squash / img.width()
    w = max_w if max_w * ratio <= max_h else max(1, round(max_h / ratio))
    h = max(1, round(w * ratio))
    s = img.scaled(w, h, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
    return [[qGray(s.pixel(x, y)) < 160 for x in range(w)] for y in range(h)]


def escpos_bytes(rows: list[list[bool]], printer_kind: str) -> bytes:
    """Centred logo, leaving the printer's alignment and line spacing as they were."""
    h, w = len(rows), len(rows[0])
    out = bytearray(b"\x1ba\x01")                                   # ESC a 1: centre
    if printer_kind == "dot":
        # Feed about 4 mm first (ESC J 24, in 1/144"): after a receipt is torn off the
        # paper is slack, and the first pass of the logo came out squashed.
        out += b"\x1bJ\x18"
        out += b"\x1bU\x01\x1b3\x10"       # one print direction so bands line up; 16/144" = 8 dots
        for top in range(0, h, 8):
            out += bytes([0x1B, 0x2A, 0, w & 0xFF, w >> 8])         # ESC * 0
            for x in range(w):
                out.append(sum(0x80 >> i for i in range(8) if top + i < h and rows[top + i][x]))
            out += b"\n"
        out += b"\x1b2\x1bU\x00"                                    # normal spacing and direction
    else:
        wb = (w + 7) // 8
        out += bytes([0x1D, 0x76, 0x30, 0, wb & 0xFF, wb >> 8, h & 0xFF, h >> 8])    # GS v 0
        for row in rows:
            for start in range(0, wb * 8, 8):
                out.append(sum(0x80 >> i for i in range(8) if start + i < w and row[start + i]))
    out += b"\x1ba\x00"
    return bytes(out)


def preview_image() -> QImage | None:
    """What will come out of the printer: black dots on white, at the printed proportions."""
    img = load_image()
    if img is None:
        return None
    k = kind()
    rows = mono(img, k, size())
    out = QImage(len(rows[0]), len(rows), QImage.Format.Format_RGB32)
    out.fill(QColor("white"))
    for y, row in enumerate(rows):
        for x, on in enumerate(row):
            if on:
                out.setPixelColor(x, y, QColor("black"))
    if k == "dot":
        out = out.scaled(out.width(), round(out.height() * 80 / 72))
    return out


def for_print(mode: str):
    """What the print job needs: bytes (raw mode), a picture and width in mm (raster), or None.
    Reads the settings, so call it on the GUI thread. A logo problem never stops a receipt."""
    try:
        if cfg.get(KEY_ON, "0") != "1":
            return None
        img = load_image()
        if img is None:
            return None
        if mode == "raster":
            return img, MM_WIDE[size()]
        return escpos_bytes(mono(img, kind(), size()), kind())
    except Exception as e:
        print(f"[Logo] not printed: {e}")
        return None
