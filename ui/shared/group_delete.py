"""
ui/shared/group_delete.py - the one way to delete an alias or variant group from the screen.

Used by the group picker in the product dialog and by the Item Groups tab, so both say the same
thing and refuse the same cases. The database rules live in core/db_products.py.
"""
from __future__ import annotations

from PyQt6.QtWidgets import QMessageBox

from core.db_products import (delete_alias_group, delete_variant_group, delete_block_reason,
                              group_usage)


def _plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def delete_message(kind: str, name: str, usage: dict) -> str:
    """The confirmation text: what the delete will and will not change."""
    lines = [f"Delete the {kind} group {name}?"]
    if usage["members"]:
        what = "its cost and price" + (" and discounts" if usage.get("has_discounts") else "")
        lines.append(f"{_plural(usage['members'], 'product')} in it will become ordinary "
                     f"{'products' if usage['members'] != 1 else 'product'} and keep {what}.")
    else:
        lines.append("No products are in it.")
    if kind == "variant" and usage["stock"]:
        lines.append(f"Its shared stock of {usage['stock']} will be lost: the products go back to their own "
                     "stock, which starts at 0, so count and enter it again afterwards.")
    return "\n\n".join(lines)


def confirm_and_delete(parent, kind: str, group_id: int, name: str) -> bool:
    """Ask, then delete. Returns True only if the group was deleted. A variant group that a case
    is made of is refused with the reason, never asked about."""
    why = delete_block_reason(kind, group_id)
    if why:
        QMessageBox.warning(parent, "Can't delete this group", why)
        return False
    usage = group_usage(kind, group_id)
    box = QMessageBox(parent)
    box.setIcon(QMessageBox.Icon.Warning)
    box.setWindowTitle(f"Delete {kind} group")
    box.setText(delete_message(kind, name, usage))
    box.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
    box.setDefaultButton(QMessageBox.StandardButton.No)
    if box.exec() != QMessageBox.StandardButton.Yes:
        return False
    try:
        (delete_alias_group if kind == "alias" else delete_variant_group)(group_id)
    except Exception as e:
        QMessageBox.critical(parent, "Couldn't delete", str(e))
        return False
    return True
