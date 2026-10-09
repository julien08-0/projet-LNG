# core/pricing.py
# Contract price formulas: price = slope x average(index over a period) + constant.
#
# Every formula is evaluated twice:
#   estimate : as seen on the decision date (as_of). Closes published up to
#              as_of are used as-is; any day of the averaging period after
#              as_of is assumed to stay at the last known close — the same
#              "price doesn't move" first approximation as core/spot.py.
#   realized : with the real closes over the whole period — what the
#              contract actually paid once the period is over.
#
# The gap is the market risk the contract carries. It depends on the
# formula, not just on the market: a 3-month-lagged oil-indexed price is
# often fully known at decision time (zero surprise), while a
# delivery-month hub average is mostly still in the future.
#
# Formula shape and period names: see config.py ("Contract pricing formulas").

import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from datetime import date, timedelta

from config import TERMINAL_PRICE_MARKER
from core.market import get_price_on, load_market_history, _to_date

PERIOD_LABEL = {
    "delivery_month":     "delivery-month avg",
    "loading_month":      "loading-month avg",
    "3m_before_delivery": "3-month avg before delivery",
    "3m_before_loading":  "3-month avg before loading",
    "arrival_day":        "close on arrival day",
}

INDEX_LABEL = {"JKM": "JKM", "TTF": "TTF", "HH": "HH", "BRENT": "Brent"}


def _month_start(d):
    return date(d.year, d.month, 1)


def _shift_months(d, months):
    """First day of the month `months` away from d's month."""
    total = d.year * 12 + (d.month - 1) + months
    return date(total // 12, total % 12 + 1, 1)


def pricing_window(period, cargo, arrival_date):
    """(first_day, last_day) of the averaging period, both inclusive."""
    delivery = _to_date(cargo["delivery_window_start"])
    loading  = _to_date(cargo["laycan_start"])

    if period == "arrival_day":
        d = _to_date(arrival_date)
        return d, d
    if period == "delivery_month":
        return _month_start(delivery), _shift_months(delivery, 1) - timedelta(days=1)
    if period == "loading_month":
        return _month_start(loading), _shift_months(loading, 1) - timedelta(days=1)
    if period == "3m_before_delivery":
        return _shift_months(delivery, -3), _month_start(delivery) - timedelta(days=1)
    if period == "3m_before_loading":
        return _shift_months(loading, -3), _month_start(loading) - timedelta(days=1)
    raise ValueError(f"unknown pricing period: {period}")


def _averaging_days(start, end):
    """Business days (Mon-Fri) in the window — the days an index publishes.
    A single-day window (arrival_day) keeps its date even on a weekend; the
    close carried forward from the previous trading day is used."""
    if start == end:
        return [start]
    days, d = [], start
    while d <= end:
        if d.weekday() < 5:
            days.append(d)
        d += timedelta(days=1)
    return days


def average_index(index, start, end, as_of=None, history=None):
    """
    Average of `index` over [start, end]. With as_of, any day after as_of
    uses the close known on as_of instead (no look-ahead). Returns None if
    the history doesn't cover a needed day.
    """
    if history is None:
        history = load_market_history()
    as_of = _to_date(as_of) if as_of is not None else None

    prices = []
    for d in _averaging_days(start, end):
        lookup = d if as_of is None or d <= as_of else as_of
        p = get_price_on(index, lookup, history)
        if p is None:
            return None
        prices.append(p["price"])
    return sum(prices) / len(prices)


def resolve_index(formula, destination_id):
    if formula["index"] == "DESTINATION":
        return TERMINAL_PRICE_MARKER[destination_id]
    return formula["index"]


def formula_text(formula, destination_id=None):
    """Human-readable formula, e.g. '12.8% x Brent (3-month avg before delivery) + $0.50'."""
    if formula["index"] == "DESTINATION":
        label = (f"{INDEX_LABEL[resolve_index(formula, destination_id)]} (destination hub)"
                 if destination_id else "Destination hub")
    else:
        label = INDEX_LABEL[formula["index"]]

    slope, constant = formula["slope"], formula["constant"]
    # Oil indexation is always quoted as a % of Brent, even at 100%.
    if formula["index"] == "BRENT" or abs(slope - 1.0) > 1e-9:
        core = f"{slope * 100:g}% × {label}"
    else:
        core = label
    text = f"{core} ({PERIOD_LABEL[formula['period']]})"
    if constant > 0:
        text += f" + ${constant:.2f}"
    elif constant < 0:
        text += f" − ${-constant:.2f}"
    return text


def _fallback_index_price(index, market_snapshot):
    entry = (market_snapshot or {}).get(index)
    if entry is None:
        return None
    return entry.get("price_usd_mmbtu", entry.get("price_usd_bbl"))


def price_formula(formula, cargo, destination_id, arrival_date, as_of,
                  market_snapshot=None, history=None):
    """
    Evaluate one formula for one cargo delivered to destination_id.

    Returns {"index", "text", "window": (start, end), "estimate", "realized"}
    in $/mmBtu. If the history doesn't cover the estimate, it falls back to
    the flat market_snapshot price for that index (config.py fallback);
    realized is None whenever the real closes for the whole window aren't
    available.
    """
    index = resolve_index(formula, destination_id)
    start, end = pricing_window(formula["period"], cargo, arrival_date)

    est_avg  = average_index(index, start, end, as_of=as_of, history=history)
    real_avg = average_index(index, start, end, as_of=None, history=history)
    if est_avg is None:
        est_avg = _fallback_index_price(index, market_snapshot)

    def apply(avg):
        return None if avg is None else round(formula["slope"] * avg + formula["constant"], 3)

    return {
        "index":    index,
        "text":     formula_text(formula, destination_id),
        "window":   (start, end),
        "estimate": apply(est_avg),
        "realized": apply(real_avg),
    }


# ---------------------------------------------------------------------------
# Self-test
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    from config import SIM_START_DATE, SUPPLY_PRICING_BY_TERMINAL, DEFAULT_SALE_PRICING
    from data.cargoes import CARGOES

    print("=== core/pricing.py ===")
    as_of = _to_date(SIM_START_DATE)
    history = load_market_history()
    cargo = {"delivery_window_start": "2025-03-24T00:00", "laycan_start": "2025-03-02T00:00"}

    print("\n-- Averaging windows (delivery 2025-03-24, loading 2025-03-02) --")
    expected = {
        "delivery_month":     (date(2025, 3, 1),  date(2025, 3, 31)),
        "loading_month":      (date(2025, 3, 1),  date(2025, 3, 31)),
        "3m_before_delivery": (date(2024, 12, 1), date(2025, 2, 28)),
        "3m_before_loading":  (date(2024, 12, 1), date(2025, 2, 28)),
        "arrival_day":        (date(2025, 3, 20), date(2025, 3, 20)),
    }
    for period, window in expected.items():
        got = pricing_window(period, cargo, "2025-03-20")
        print(f"  {period:<20} {got[0]} -> {got[1]}")
        assert got == window, f"{period}: {got} != {window}"
    assert pricing_window("delivery_month", {"delivery_window_start": "2025-01-15", "laycan_start": "2025-01-01"},
                          None) == (date(2025, 1, 1), date(2025, 1, 31))
    assert pricing_window("3m_before_loading", {"delivery_window_start": "2025-02-01", "laycan_start": "2025-02-10"},
                          None) == (date(2024, 11, 1), date(2025, 1, 31))

    print("\n-- Oil-indexed, 3-month lag: fully known at decision time -> estimate == realized --")
    oil = {"index": "BRENT", "slope": 0.128, "constant": 0.50, "period": "3m_before_delivery"}
    p = price_formula(oil, cargo, "FUTTSU", "2025-03-20", as_of, history=history)
    print(f"  {p['text']}: estimate ${p['estimate']} / realized ${p['realized']}")
    assert p["estimate"] is not None and p["estimate"] == p["realized"]

    print("\n-- Hub delivery-month average: mostly in the future -> estimate != realized --")
    ttf = {"index": "TTF", "slope": 1.0, "constant": 0.0, "period": "delivery_month"}
    p = price_formula(ttf, cargo, "ZEEBRUGGE", "2025-03-20", as_of, history=history)
    flat = get_price_on("TTF", as_of, history)["price"]
    print(f"  {p['text']}: estimate ${p['estimate']} (= last known close ${flat}) / realized ${p['realized']}")
    assert abs(p["estimate"] - flat) < 0.001, "the whole March window is after as_of -> estimate = last known close"
    assert p["realized"] != p["estimate"]

    print("\n-- No look-ahead: corrupting every close after the decision date leaves estimates unchanged --")
    corrupted = {}
    for col, (dates, values) in history.items():
        corrupted[col] = (dates, [999.0 if d > as_of else v for d, v in zip(dates, values)])
    for formula in [oil, ttf, SUPPLY_PRICING_BY_TERMINAL["SABINE-PASS"], DEFAULT_SALE_PRICING]:
        clean = price_formula(formula, cargo, "FUTTSU", "2025-03-20", as_of, history=history)
        dirty = price_formula(formula, cargo, "FUTTSU", "2025-03-20", as_of, history=corrupted)
        assert clean["estimate"] == dirty["estimate"], f"look-ahead leak in {formula}"
        print(f"  OK  {clean['text']:<55} estimate ${clean['estimate']}")

    print("\n-- Outside the history -> estimate falls back to the snapshot price, realized is None --")
    far = {"delivery_window_start": "2030-06-01", "laycan_start": "2030-05-01"}
    p = price_formula(ttf, far, "ZEEBRUGGE", "2030-06-10", "2030-05-01",
                      market_snapshot={"TTF": {"price_usd_mmbtu": 12.0}}, history=history)
    assert p["estimate"] == 12.0 and p["realized"] is None
    print("  OK, estimate $12.0 (fallback), realized None")

    print("\n-- Formulas of the contract book --")
    for c in CARGOES:
        sale = c.get("sale_pricing", DEFAULT_SALE_PRICING)
        purchase = c.get("purchase_pricing", SUPPLY_PRICING_BY_TERMINAL.get(c["loading_terminal"]))
        dest = c["discharge_terminal"] or "(destination hub)"
        print(f"  {c['id']:<8} buy  {formula_text(purchase)}")
        print(f"  {'':<8} sell {formula_text(sale)}  -> {dest}")

    print("\nOK")
