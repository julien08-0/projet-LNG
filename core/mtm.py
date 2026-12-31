# core/mtm.py
# Daily mark-to-market of the whole book (contracts + spot), the way a desk
# reports P&L every morning:
#
#   realized   : voyages already discharged — their sale and purchase prices
#                are fixed, the money is made (or lost).
#   unrealized : voyages committed but not yet discharged, revalued with the
#                prices known THAT day (core/pricing.price_leg with as_of=t):
#                volume delivered x sale price(t) - volume loaded x purchase price(t)
#                - shipping (fixed once the voyage is planned).
#
# On the decision date everything is unrealized and equals the margin at
# decision; as cargoes discharge, unrealized turns into realized. A spot
# trade enters the book on its dispatch date, at its purchase price (FOB
# netback that day, fixed) — only its sale leg moves afterwards.

import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from datetime import timedelta

from config import SIM_START_DATE
from core.market import MarketDataError, _to_date
from core.pricing import price_leg, hub_sale_formula
from core.pnl import sale_formula_for, purchase_formula_for


def _positions(enriched, cargoes, spot_decisions):
    """Every voyage of the book with what is needed to revalue it."""
    cargoes_by_id = {c["id"]: c for c in cargoes}
    out = []
    for e in enriched:
        if not e["feasible"]:
            continue
        m, cargo = e["margin"], cargoes_by_id[e["cargo_id"]]
        out.append({
            "label": e["cargo_id"], "book": "contract", "plan": m["plan"], "enters": _to_date(SIM_START_DATE),
            "sale": (sale_formula_for(cargo, m["destination_id"]), cargo),
            "purchase": (purchase_formula_for(cargo), cargo), "fixed_purchase": None,
            "loaded": m["volume_loaded"], "delivered": m["volume_delivered"], "shipping": m["shipping_usd"],
            "realized": m["realized_net_margin_usd"],
        })
    for d in spot_decisions:
        out.append({
            "label": f"Spot {d['vessel_id']} {d['dispatch_date']:%d %b}", "book": "spot", "plan": d["plan"],
            "enters": d["dispatch_date"], "sale": (hub_sale_formula(d["discharge_terminal_id"]), {}),
            "purchase": None, "fixed_purchase": d["fob_price"],
            "loaded": d["volume_loaded"], "delivered": d["volume_delivered"], "shipping": d["shipping_usd"],
            "realized": d["realized_margin_usd"],
        })
    return out


def _value_on(p, t):
    """Margin of an open voyage revalued with the prices known on day t."""
    arrival = p["plan"]["discharge_start"]
    sale = price_leg(p["sale"][0], p["sale"][1], arrival, t)["estimate"]
    buy = p["fixed_purchase"] if p["purchase"] is None else price_leg(p["purchase"][0], p["purchase"][1], arrival, t)["estimate"]
    return p["delivered"] * sale - p["loaded"] * buy - p["shipping"]


def book_mark_to_market(enriched, cargoes, spot_decisions, n_days, start=SIM_START_DATE):
    """
    Book P&L on each of n_days days from `start`.
    Returns [{"date", "realized", "unrealized", "open", "closed"}] — open/closed
    are voyage counts. A day whose prices aren't in the history any more
    carries the previous mark (never a later price).
    """
    positions = _positions(enriched, cargoes, spot_decisions)
    start = _to_date(start)
    marks, last = [], {}
    for i in range(n_days):
        t = start + timedelta(days=i)
        realized = unrealized = 0.0
        n_open = n_closed = 0
        for k, p in enumerate(positions):
            if t < p["enters"]:
                continue
            if t >= p["plan"]["discharge_end"].date() and p["realized"] is not None:
                realized += p["realized"]
                n_closed += 1
                continue
            try:
                last[k] = _value_on(p, t)
            except MarketDataError:
                pass
            unrealized += last.get(k, 0.0)
            n_open += 1
        marks.append({"date": t, "realized": round(realized, 0), "unrealized": round(unrealized, 0),
                      "open": n_open, "closed": n_closed})
    return marks


# ---------------------------------------------------------------------------
# Self-test
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    from data.cargoes   import CARGOES
    from data.vessels   import VESSELS
    from data.terminals import TERMINALS
    from core.desk      import run_desk

    print("=== core/mtm.py ===")
    desk = run_desk(VESSELS, CARGOES, TERMINALS)
    enriched = desk["contracts"]

    spot = desk["spot"]["decisions"]
    last = max([e["margin"]["plan"]["discharge_end"] for e in enriched] + [d["plan"]["discharge_end"] for d in spot])
    marks_start = _to_date(SIM_START_DATE)
    n = (last.date() - marks_start).days + 2
    marks = book_mark_to_market(enriched, CARGOES, spot, n)
    decision = sum(e["margin"]["net_margin_usd"] for e in enriched)
    realized = (sum(e["margin"]["realized_net_margin_usd"] for e in enriched)
                + sum(d["realized_margin_usd"] for d in spot))
    for m in marks[::14]:
        print(f"  {m['date']}  realized ${m['realized']/1e6:7.2f}M  unrealized ${m['unrealized']/1e6:7.2f}M  "
              f"total ${(m['realized'] + m['unrealized'])/1e6:7.2f}M  ({m['closed']} closed, {m['open']} open)")
    assert abs(marks[0]["unrealized"] - decision) < 10 and marks[0]["realized"] == 0, "day 0 = contract book at decision"
    assert abs(marks[-1]["realized"] - realized) < 10 and marks[-1]["open"] == 0, "all delivered = realized"
    for d in spot:                                  # a spot trade enters the book at its expected margin
        day = (d["dispatch_date"] - marks_start).days
        jump = (marks[day]["realized"] + marks[day]["unrealized"]) - (marks[day - 1]["realized"] + marks[day - 1]["unrealized"])
        print(f"  {d['dispatch_date']}: spot dispatched, book moves ${jump/1e6:+.2f}M (incl. that day's market moves)")
    print(f"  day 0 = decision ${decision/1e6:.2f}M; last day = realized ${realized/1e6:.2f}M (contracts + spot)")

    print("\nOK")
