"""
Quantities: whole numbers or decimals (0.5, 3.5), kept to three decimal places.

A sold or stocked quantity is an int when it is a whole number and a float when it isn't, so
everything that works on whole numbers keeps working and a half is a half. Always pass a quantity
through clean_qty() when it comes from a person or a calculation, and through fmt_qty() when it is
shown or printed ("3", "0.5", "3.5", never "3.0" or "0.30000000000000004").
"""

QTY_DECIMALS = 3


def clean_qty(q) -> int | float:
    """Round to three decimals (the file's precision); a whole number comes back as an int."""
    try:
        r = round(float(q), QTY_DECIMALS)
    except (TypeError, ValueError):
        return 0
    return int(r) if r == int(r) else r


def fmt_qty(q) -> str:
    """The quantity as people write it: 3, 0.5, 3.5, 0.125."""
    return str(clean_qty(q))


LB_PER_KG = 2.20462262


def convert_weight(q: float, from_unit: str, to_unit: str) -> int | float:
    """A weight in 'lb' or 'kg' expressed in the other, to three decimals."""
    if from_unit == to_unit:
        return clean_qty(q)
    return clean_qty(q * LB_PER_KG if from_unit == "kg" else q / LB_PER_KG)


def qty_unit(q, unit: str | None) -> str:
    """'3' for pieces, '2.35 lb' for weighed goods."""
    return f"{fmt_qty(q)} {unit}" if unit else fmt_qty(q)


def parse_qty(text: str) -> float | None:
    """What a person typed ('3.5', ' .5 ', '3,5'), or None if it isn't a number."""
    t = (text or "").strip().replace(",", ".")
    if not t or t == ".":
        return None
    try:
        return float(t)
    except ValueError:
        return None
