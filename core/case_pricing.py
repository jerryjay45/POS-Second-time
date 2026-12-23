"""
core/case_pricing.py — what a case of N singles costs and sells for, and what a single taken
from a case costs and sells for. Pure functions: no database, no UI, so the dialog preview, the
save and every cascade give the same answer.

The Rust app (crates/pos-core/src/case_pricing.rs) implements the same rules; both are checked
against the same numbers (see docs/packaging.md and tests/test_packaging.py).

Two directions, decided by which product is the MASTER of the pair:

  single is master (the shop buys/enters the single; this is how the app has always worked)
      case cost  = single cost x units
      case price = one of three modes:
          'markup'         cost + the shop's case profit % (default 10 %)   <- NULL means this
          'pack_discount'  units x the single's price, less a pack discount %
          'manual'         a price typed for the case (never moves by itself)

  case is master (the shop buys/enters the case; the single is cut from it)
      single cost  = case cost / units          (kept to 4 decimals: $25.00 / 24 = $1.0417)
      single price = one of two modes:
          'follow'   case price / units, plus a premium % (singles sell dearer than bulk)
          'manual'   a price typed for the single (never moves by itself)

Rounding: costs to 4 decimals, prices to the cent, half-up (like the Rust f64::round on positives).
"""
from decimal import Decimal, ROUND_HALF_UP

MAX_UNITS = 9999
MIN_PACK_DISCOUNT = 0.1
MAX_PACK_DISCOUNT = 99.9
MAX_PREMIUM = 500.0

CASE_MODES = ("markup", "pack_discount", "manual")
SINGLE_MODES = ("follow", "manual")


def _round(x: float, places: int) -> float:
    q = Decimal(1).scaleb(-places)
    return float(Decimal(repr(float(x))).quantize(q, rounding=ROUND_HALF_UP))


def money(x: float) -> float:
    """A price: whole cents."""
    return _round(x, 2)


def unit_cost(x: float) -> float:
    """A cost: four decimals (a case of 24 at $25.00 gives a $1.0417 single)."""
    return _round(x, 4)


# ── validation ────────────────────────────────────────────────────────────

def check_units(units) -> int | float:
    """Pieces in a case, or the weight of a weighed case (18.5 kg)."""
    try:
        n = round(float(units), 3)
        n = int(n) if n == int(n) else n
    except (TypeError, ValueError):
        raise ValueError(f"Units per case must be between 1 and {MAX_UNITS}.")
    if not 0 < n <= MAX_UNITS:
        raise ValueError(f"Units per case must be between 1 and {MAX_UNITS}.")
    return n


def check_case_mode(mode, pack_discount_pct):
    """Normalise (mode, pct) for a case. NULL / '' mean 'markup'."""
    mode = mode or "markup"
    if mode not in CASE_MODES:
        raise ValueError(f"Unknown case price mode: {mode}")
    if mode == "pack_discount":
        try:
            pct = float(pack_discount_pct)
        except (TypeError, ValueError):
            raise ValueError("Enter the pack discount %.")
        if not (MIN_PACK_DISCOUNT <= pct <= MAX_PACK_DISCOUNT):
            raise ValueError(f"The pack discount must be between {MIN_PACK_DISCOUNT} and {MAX_PACK_DISCOUNT} %.")
        return mode, pct
    return mode, None


def check_single_mode(mode, premium_pct):
    """Normalise (mode, premium) for a single that follows a case. NULL / '' mean 'follow'."""
    mode = mode or "follow"
    if mode not in SINGLE_MODES:
        raise ValueError(f"Unknown single price mode: {mode}")
    if mode == "follow":
        try:
            pct = float(premium_pct or 0.0)
        except (TypeError, ValueError):
            raise ValueError("Enter the single's premium %.")
        if not (0.0 <= pct <= MAX_PREMIUM):
            raise ValueError(f"The single's premium must be between 0 and {MAX_PREMIUM:g} %.")
        return mode, pct
    return mode, None


# ── single is master: price the case ──────────────────────────────────────

def price_case(typed_cost: float, typed_price: float, single_cost: float, single_price: float,
               units: int, mode: str | None, pack_discount_pct: float | None,
               case_profit_pct: float) -> tuple[float, float]:
    """(cost, price) of a case of `units` singles. `typed_*` are what the form or the stored case
    holds now; they are kept wherever the single gives nothing to derive from (a single with no
    cost / price yet). `case_profit_pct` is a fraction: 0.10 = 10 %."""
    units = max(1, int(units))
    cost = unit_cost(single_cost * units) if single_cost and single_cost > 0 else typed_cost
    mode = mode or "markup"
    if mode == "manual":
        price = typed_price
    elif mode == "pack_discount":
        if single_price and single_price > 0 and pack_discount_pct:
            price = money(single_price * units * (1 - pack_discount_pct / 100.0))
        else:
            price = typed_price
    else:
        price = money(cost * (1 + case_profit_pct))
    return cost, price


def follows_single(single_cost: float, single_price: float, mode: str | None) -> bool:
    """Does a change to the single reach the case at all? ('manual' still takes the cost.)"""
    return bool(single_cost and single_cost > 0) or (
        (mode == "pack_discount") and bool(single_price and single_price > 0))


def savings(single_price: float, units: int, case_price: float) -> float:
    """What buying the case saves against `units` singles (negative = the case costs more)."""
    return money(single_price * units - case_price)


# ── case is master: price the single ──────────────────────────────────────

def price_single(case_cost: float, case_price: float, units: int, mode: str | None,
                 premium_pct: float | None, typed_price: float) -> tuple[float, float]:
    """(cost, price) of one single cut from a case. The cost always follows the case; the price
    follows it too ('follow': case price / units + premium %) unless it is 'manual'."""
    units = max(1, int(units))
    cost = unit_cost(case_cost / units) if case_cost and case_cost > 0 else 0.0
    if (mode or "follow") == "manual":
        return cost, typed_price
    if not case_price or case_price <= 0:
        return cost, typed_price
    return cost, money(case_price / units * (1 + (premium_pct or 0.0) / 100.0))
