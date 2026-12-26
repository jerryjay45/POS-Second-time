"""The date button on Sales > Transactions: quick ranges and a calendar.

One click picks a day; a second click on a later day makes it a range. Days that have sales
carry a dot."""
from datetime import date, timedelta

from PyQt6.QtCore import QDate, QPoint, QRect, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QPalette
from PyQt6.QtWidgets import (QCalendarWidget, QFrame, QHBoxLayout, QPushButton,
                             QVBoxLayout)

AMBER, AMBER_LIGHT, DARK = "#EF9F27", "#FBEEDB", "#0D0D0D"


class _Calendar(QCalendarWidget):
    """Draws the chosen range and a dot under each day with sales."""

    def __init__(self, owner):
        super().__init__()
        self.owner = owner
        self.days: set[str] = set()
        self.setVerticalHeaderFormat(QCalendarWidget.VerticalHeaderFormat.NoVerticalHeader)
        self.setGridVisible(False)

    def paintCell(self, painter, rect, day: QDate):
        d = day.toPyDate()
        start, end = self.owner.start, self.owner.end
        chosen = start is not None and start <= d <= end
        painter.save()
        painter.fillRect(rect, QColor(AMBER_LIGHT if chosen else "white"))
        if chosen and d in (start, end):
            painter.fillRect(rect.adjusted(1, 1, -1, -1), QColor(AMBER))
        inside = day.month() == self.monthShown()
        painter.setPen(QColor(DARK if inside else "#B5B3AA"))
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, str(day.day()))
        if d.isoformat() in self.days:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(DARK if chosen and d in (start, end) else AMBER))
            painter.drawEllipse(QRect(rect.center().x() - 2, rect.bottom() - 6, 5, 5))
        painter.restore()


class DateFilterButton(QPushButton):
    """`start` / `end` are dates, or both None for every date; `changed` fires on a choice."""

    changed = pyqtSignal()

    def __init__(self, days_with_sales, parent=None):
        super().__init__(parent)
        self.start = self.end = None
        self._picking = False           # one day chosen; a later click ends the range
        self._days_with_sales = days_with_sales
        self.setFixedHeight(32)
        self.setMinimumWidth(170)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        self.popup = QFrame(self, Qt.WindowType.Popup)
        self.popup.setStyleSheet(
            f"QFrame{{background:white;border:1px solid #C5C3B8;}}"
            f"QPushButton{{border:none;text-align:left;padding:6px 12px;color:{DARK};}}"
            f"QPushButton:hover{{background:{AMBER_LIGHT};}}")
        row = QHBoxLayout(self.popup)
        quick = QVBoxLayout()
        for text, key in (("Today", "today"), ("Yesterday", "yesterday"),
                          ("Last 7 days", "week"), ("This month", "month"), ("All dates", "all")):
            b = QPushButton(text)
            b.clicked.connect(lambda _=False, k=key: self.choose(k))
            quick.addWidget(b)
        quick.addStretch()
        row.addLayout(quick)
        self.calendar = _Calendar(self)
        palette = self.calendar.palette()
        palette.setColor(QPalette.ColorRole.Base, QColor("white"))
        palette.setColor(QPalette.ColorRole.Text, QColor(DARK))
        self.calendar.setPalette(palette)
        self.calendar.setStyleSheet(
            f"QCalendarWidget QWidget#qt_calendar_navigationbar{{background:{DARK};}}"
            "QCalendarWidget QToolButton{color:white;background:transparent;}")
        self.calendar.clicked.connect(self.pick_day)
        self.calendar.currentPageChanged.connect(self._mark_days)
        row.addWidget(self.calendar)

        self.clicked.connect(self._open)
        self._label()

    def _open(self):
        self._picking = False
        shown = self.end or date.today()
        self.calendar.setCurrentPage(shown.year, shown.month)
        self._mark_days(shown.year, shown.month)
        self.popup.adjustSize()
        corner = self.mapToGlobal(QPoint(self.width(), self.height()))
        self.popup.move(corner.x() - self.popup.width(), corner.y() + 2)
        self.popup.show()

    def _mark_days(self, year: int, month: int):
        self.calendar.days = self._days_with_sales(f"{year:04d}-{month:02d}")
        self.calendar.updateCells()

    def choose(self, key: str):
        today = date.today()
        self.start, self.end = {
            "today":     (today, today),
            "yesterday": (today - timedelta(1), today - timedelta(1)),
            "week":      (today - timedelta(6), today),
            "month":     (today.replace(day=1), today),
            "all":       (None, None),
        }[key]
        self._picking = False
        self.popup.hide()
        self._done()

    def pick_day(self, day: QDate):
        d = day.toPyDate()
        if self._picking and d > self.start:
            self.end, self._picking = d, False
            self.popup.hide()
        else:
            self.start, self.end, self._picking = d, d, True
        self._done()

    def _done(self):
        self._label()
        self.calendar.updateCells()
        self.changed.emit()

    def _label(self):
        def short(d):
            return f"{d.day} {d:%b}" + ("" if d.year == date.today().year else f" {d.year}")
        if self.start is None:
            text = "All dates"
        elif self.start == self.end:
            text = short(self.start)
        else:
            text = f"{short(self.start)} – {short(self.end)}"
        self.setText(f"📅  {text}  ▾")

    def range(self) -> tuple[str, str]:
        """('YYYY-MM-DD', 'YYYY-MM-DD'), or two empty strings for every date."""
        if self.start is None:
            return "", ""
        return self.start.isoformat(), self.end.isoformat()
