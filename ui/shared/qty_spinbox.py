"""
QtySpinBox: a quantity box that takes whole numbers and decimals (0.5, 3.5, 0.125), shown the way
people write them (3, not 3.000), with '.' as the decimal point on every computer.

Use it wherever a person types how many (or how much) of something. Read it with .value() (a float
rounded to three decimals) and pass it through utils.quantity.clean_qty before storing.
"""
from PyQt6.QtCore import QLocale
from PyQt6.QtWidgets import QDoubleSpinBox

from utils.quantity import QTY_DECIMALS, fmt_qty, parse_qty


class QtySpinBox(QDoubleSpinBox):
    def __init__(self, parent=None, minimum: float = 0.001, maximum: float = 9999, value: float = 1):
        super().__init__(parent)
        loc = QLocale(QLocale.Language.English, QLocale.Country.UnitedStates)
        loc.setNumberOptions(QLocale.NumberOption.RejectGroupSeparator)
        self.setLocale(loc)
        self.setDecimals(QTY_DECIMALS)
        self.setRange(minimum, maximum)
        self.setSingleStep(1)
        self.setValue(value)

    def textFromValue(self, value: float) -> str:
        return fmt_qty(value)

    def valueFromText(self, text: str) -> float:
        v = parse_qty(text.removeprefix(self.prefix()).removesuffix(self.suffix()))
        return self.minimum() if v is None else v
