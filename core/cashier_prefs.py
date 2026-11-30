"""
core/cashier_prefs.py
Each cashier's own search settings, kept in config.db's settings table under
keys that carry the user id, so one cashier's choice never changes another's.
"""
from core import db_config
from core.db_products import SEARCH_MODES

# after_add:   'keep'   stay on the last search type used
#              'return' go back to `return_mode` once an item has been added
_DEFAULTS = {"search_mode": "hybrid", "after_add": "keep", "return_mode": "hybrid"}
_CHOICES = {"search_mode": SEARCH_MODES, "after_add": ("keep", "return"),
            "return_mode": SEARCH_MODES}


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
