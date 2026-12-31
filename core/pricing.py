# core/pricing.py
# Contract price formulas: price = slope x index value for the period + constant.
#
# Every price leg is evaluated twice:
#   estimate : as known on the decision date (as_of) — a contract month's
#              forward price that day (core/market.contract_price), or for
#              an average, the closes known so far with the remaining days
#              held at the last known close.
#   realized : what the leg actually paid — the contract's final
#              settlement, the full average, or the price on arrival.
# The gap is the market risk the leg carried, and it depends on the
# formula, not just the market: a Brent average lagged 3 months is often
# fully known when deciding, a delivery-month hub contract is not.
#
# Each leg also reports its EXPOSURE: how much its price moves for a $1
# move in each index contract still open on as_of (core/risk.py builds the
# book's exposure ladder from these).
#
# Formula shape and period names: config.py ("Contract pricing formulas").

import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from datetime import timedelta

from config import TERMINAL_MARKET
from core.market import (contract_price, contract_expiry, front_contract, average_close, month_start,
                         shift_months, _to_date, MarketDataError)

MONTH_PERIODS   = {"delivery_month", "loading_month"}
AVERAGE_PERIODS = {"3m_before_delivery", "3m_before_loading"}

PERIOD_LABEL = {
    "delivery_month":     "delivery-month contract",
    "loading_month":      "loading-month contract",
    "3m_before_delivery": "3-month avg before delivery",
    "3m_before_loading":  "3-month avg before loading",
    "arrival":            "prompt contract on arrival",
}
INDEX_LABEL = {"JKM": "JKM", "TTF": "TTF", "HH": "HH", "BRENT": "Brent"}


def hub_sale_formula(destination_id):
    """Formula for a cargo sold at the destination's hub on arrival
    (config.TERMINAL_MARKET: hub + locational basis)."""
    if destination_id not in TERMINAL_MARKET:
        raise ValueError(f"{destination_id} is not a hub-priced market")
    m = TERMINAL_MARKET[destination_id]
    return {"index": m["hub"], "slope": 1.0, "constant": m["basis_usd_mmbtu"], "period": "arrival"}


def formula_text(formula):
    """Human-readable formula, e.g. '12.2% × Brent (3-month avg before delivery) + $0.30'."""
    label = INDEX_LABEL[formula["index"]]
    slope, constant = formula["slope"], formula["constant"]
    core = f"{slope * 100:g}% × {label}" if formula["index"] == "BRENT" or abs(slope - 1.0) > 1e-9 else label
    text = f"{core} ({PERIOD_LABEL[formula['period']]})"
    if constant > 1e-9:
        text += f" + ${constant:.2f}"
    elif constant < -1e-9:
        text += f" − ${-constant:.2f}"
    return text


def _average_window(period, cargo):
    anchor = cargo["delivery_window_start"] if period == "3m_before_delivery" else cargo["laycan_start"]
    first = month_start(_to_date(anchor))
    return shift_months(first, -3), first - timedelta(days=1)


def _business_days(start, end):
    d, out = start, []
    while d <= end:
        if d.weekday() < 5:
            out.append(d)
        d += timedelta(days=1)
    return out


def price_leg(formula, cargo, arrival_date, as_of, history=None):
    """
    Evaluate one formula for one cargo arriving on arrival_date, decided on as_of.

    Returns {"index", "text", "basis" (what the leg is priced on),
             "estimate", "realized" (None if not yet knowable from the history),
             "status" ("settled" | "traded" | "extrapolated" | "averaging" | "known"),
             "exposure": [{"index", "contract", "weight"}]}   # $ per $1 index move
    """
    idx, slope, const, period = formula["index"], formula["slope"], formula["constant"], formula["period"]
    as_of = _to_date(as_of)

    def apply(x):
        return None if x is None else round(slope * x + const, 4)

    if period in MONTH_PERIODS or period == "arrival":
        if period == "arrival":
            arrival = _to_date(arrival_date)
            contract = front_contract(idx, arrival)
            settle_on = arrival
        else:
            anchor = cargo["delivery_window_start"] if period == "delivery_month" else cargo["laycan_start"]
            contract = month_start(_to_date(anchor))
            settle_on = contract_expiry(idx, contract)
        est = contract_price(idx, contract, as_of, history)
        try:
            real = contract_price(idx, contract, settle_on, history)["price"]
        except MarketDataError:
            real = None
        exposure = [] if est["status"] == "settled" else [{"index": idx, "contract": contract, "weight": slope}]
        return {"index": idx, "text": formula_text(formula), "basis": f"{idx} {contract:%b-%y}",
                "estimate": apply(est["price"]), "realized": apply(real), "status": est["status"],
                "exposure": exposure}

    if period in AVERAGE_PERIODS:
        start, end = _average_window(period, cargo)
        days = _business_days(start, end)
        est = average_close(idx, start, end, as_of=as_of, history=history)
        try:
            real = average_close(idx, start, end, history=history)
        except MarketDataError:
            real = None
        open_days = [d for d in days if d > as_of]
        exposure = {}
        for d in open_days:
            m = month_start(d)
            exposure[m] = exposure.get(m, 0.0) + slope / len(days)
        status = "known" if not open_days else "averaging"
        return {"index": idx, "text": formula_text(formula), "basis": f"{idx} avg {start:%b-%y}–{end:%b-%y}",
                "estimate": apply(est), "realized": apply(real), "status": status,
                "exposure": [{"index": idx, "contract": m, "weight": w} for m, w in sorted(exposure.items())]}

    raise ValueError(f"unknown pricing period: {period}")


# ---------------------------------------------------------------------------
# Self-test
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    from datetime import date
    from config import SIM_START_DATE, SUPPLY_PRICING_BY_TERMINAL
    from data.cargoes import CARGOES
    from core.market import load_market_history

    print("=== core/pricing.py ===")
    as_of = _to_date(SIM_START_DATE)
    history = load_market_history()
    cargo = {"delivery_window_start": "2025-04-02T00:00", "laycan_start": "2025-03-05T00:00"}

    print("\n-- Oil-indexed, 3-month lag: fully known at decision -> no exposure, estimate == realized --")
    oil = {"index": "BRENT", "slope": 0.122, "constant": 0.30, "period": "3m_before_loading"}
    p = price_leg(oil, cargo, None, as_of, history)
    print(f"  {p['text']}: estimate ${p['estimate']} / realized ${p['realized']} [{p['status']}]")
    assert p["estimate"] == p["realized"] and p["exposure"] == [] and p["status"] == "known"

    print("\n-- 3-month lag still averaging: exposure = slope x share of open days --")
    p = price_leg({**oil, "period": "3m_before_delivery"}, cargo, None, as_of, history)
    total = sum(e["weight"] for e in p["exposure"])
    months = ", ".join(e["contract"].strftime("%b") for e in p["exposure"])
    print(f"  {p['text']}: {p['status']}, Brent exposure {total:.4f} $/mmBtu per $/bbl ({months})")
    assert p["status"] == "averaging" and 0 < total < 0.122

    print("\n-- Delivery-month hub contract: traded forward at decision, final settlement realized --")
    ttf = {"index": "TTF", "slope": 1.0, "constant": -0.40, "period": "delivery_month"}
    p = price_leg(ttf, cargo, None, as_of, history)
    print(f"  {p['text']}: {p['basis']} {p['status']} ${p['estimate']} -> settled ${p['realized']}")
    assert p["status"] == "traded" and p["exposure"][0]["weight"] == 1.0 and p["realized"] != p["estimate"]

    print("\n-- Loading-month HH already settled on the decision date: no surprise --")
    p = price_leg(SUPPLY_PRICING_BY_TERMINAL["SABINE-PASS"], {**cargo, "laycan_start": "2025-03-05"}, None, as_of, history)
    print(f"  {p['text']}: {p['basis']} {p['status']} ${p['estimate']} -> ${p['realized']}")
    assert p["status"] == "settled" and p["estimate"] == p["realized"] and not p["exposure"]

    print("\n-- Hub sale on arrival: the prompt contract on the arrival date --")
    p = price_leg(hub_sale_formula("FUTTSU"), cargo, "2025-04-10", as_of, history)
    print(f"  {p['text']}: {p['basis']} {p['status']} ${p['estimate']} -> ${p['realized']} on arrival")
    assert p["basis"] == "JKM May-25" and p["status"] == "extrapolated"

    print("\n-- No look-ahead: corrupting every close after the decision date leaves estimates unchanged --")
    corrupted = {col: (dates, [999.0 if d > as_of else v for d, v in zip(dates, values)])
                 for col, (dates, values) in history.items()}
    for f in [oil, ttf, SUPPLY_PRICING_BY_TERMINAL["SABINE-PASS"], hub_sale_formula("GATE-ROTTERDAM")]:
        clean = price_leg(f, cargo, "2025-04-10", as_of, history)
        dirty = price_leg(f, cargo, "2025-04-10", as_of, corrupted)
        assert clean["estimate"] == dirty["estimate"], f"look-ahead leak in {f}"
        print(f"  OK  {clean['text']:<52} estimate ${clean['estimate']}")

    print("\n-- Contract book formulas --")
    for c in CARGOES:
        purchase = c.get("purchase_pricing", SUPPLY_PRICING_BY_TERMINAL[c["loading_terminal"]])
        sale = formula_text(c["sale_pricing"]) if "sale_pricing" in c else "destination hub + basis, on arrival"
        print(f"  {c['id']}  buy  {formula_text(purchase)}")
        print(f"  {'':<7}  sell {sale}")
    print("\nOK")
