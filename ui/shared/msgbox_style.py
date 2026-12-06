"""
ui/shared/msgbox_style.py - one readable look for every message box in the program.

A confirmation box takes its colours from the widget it is shown from. A tab that sets a stylesheet
with no selector (just `background: ...;`) hands that background to every child, message boxes
included, so on a dark desktop theme the box turned light while its text stayed white and the Yes /
No buttons looked empty. The product delete confirmation looked fine only because it is shown from
the main window, which has no such rule.

install_message_box_style(app) styles each QMessageBox as it opens, so the 190-odd boxes in the
program need no change and a new one can't be missed. Call it once, after the QApplication is made.
"""
from PyQt6.QtCore import QEvent, QObject
from PyQt6.QtWidgets import QMessageBox

_STYLED = "_pos_msgbox_styled"


def message_box_style() -> str:
    """The stylesheet, built from the theme in use when the box opens."""
    from ui.shared import theme as t
    return f"""
        QMessageBox {{ background: {t.WHITE}; }}
        QMessageBox QLabel {{ background: transparent; color: {t.DARK_CARD}; font-size: 13px; }}
        QMessageBox QCheckBox {{ background: transparent; color: {t.DARK_CARD}; }}
        QMessageBox QPushButton {{
            background: {t.WARM_WHITE}; color: {t.DARK_CARD};
            border: 1.5px solid {t.BORDER}; border-radius: 8px;
            padding: 6px 18px; min-width: 72px; min-height: 24px; font-weight: 600;
        }}
        QMessageBox QPushButton:hover {{ border-color: {t.AMBER}; background: {t.AMBER_BG}; }}
        QMessageBox QPushButton:focus {{ border-color: {t.AMBER_DARK}; }}
        QMessageBox QPushButton:default {{ background: {t.AMBER}; color: {t.DARK}; border-color: {t.AMBER}; }}
    """


class _MessageBoxStyler(QObject):
    def eventFilter(self, obj, event):
        if event.type() == QEvent.Type.Show and isinstance(obj, QMessageBox) and not obj.property(_STYLED):
            obj.setProperty(_STYLED, True)
            obj.setStyleSheet(message_box_style())
        return False


def install_message_box_style(app) -> None:
    styler = _MessageBoxStyler(app)
    app._msgbox_styler = styler          # keep it alive as long as the application
    app.installEventFilter(styler)
