"""
core/cashier_prefs.py
Each cashier's own search settings, kept in config.db's settings table under
keys that carry the user id, so one cashier's choice never changes another's.
"""
from core import db_config
from core.db_products import SEARCH_MODES

# after_add:   'keep'   stay on the last search type used
#              'return' go back to `return_mode` once an item has been added
# print_receipt: what the Print receipt box at checkout starts as for this cashier
#              'default' follow the shop's setting   'on' always start ticked   'off' always start unticked
_DEFAULTS = {"search_mode": "hybrid", "after_add": "keep", "return_mode": "hybrid",
             "print_receipt": "default"}
_CHOICES = {"search_mode": SEARCH_MODES, "after_add": ("keep", "return"),
            "return_mode": SEARCH_MODES, "print_receipt": ("default", "on", "off")}


def _key(user_id: int, name: str) -> str:
    return f"cashier.{user_id}.{name}"


def load(user_id: int) -> dict:
    prefs = {}
    for name, default in _DEFAULTS.items():
        value = db_config.get(_key(user_id, name), default)
        prefs[name] = value if value in _CHOICES[name] else default
    return prefs


def save(user_id: int, **values):
    for name, value in values.items():
        if value not in _CHOICES[name]:
            raise ValueError(f"{name} cannot be {value!r}")
    db_config.set_many({_key(user_id, n): v for n, v in values.items()})


def starting_mode(prefs: dict) -> str:
    """The search type to show at login."""
    return prefs["return_mode"] if prefs["after_add"] == "return" else prefs["search_mode"]


def receipt_lock(user: dict) -> bool:
    """True when this person may NOT change the Print receipt box: the shop turned the permission
    off and they are a cashier. Supervisors and managers can always change it."""
    return (str(user.get("role", "")).lower() == "cashier"
            and not db_config.get_bool("cashier_can_skip_receipt", True))


def checkout_receipt_state(user: dict) -> tuple[bool, bool]:
    """(should the Print receipt box start ticked, can this person change it) for one sale.
    A locked cashier always gets the shop's default. Otherwise their own choice (if they made one)
    wins over the shop's default."""
    shop = db_config.get_bool("checkout_print_receipt_default", True)
    if receipt_lock(user):
        return shop, False
    mine = load(user["id"])["print_receipt"] if user.get("id") is not None else "default"
    return (shop if mine == "default" else mine == "on"), True
