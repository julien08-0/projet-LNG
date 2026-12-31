# core/spot.py
# Spot voyages: buy a cargo FOB, sell it DES at a hub. Each day, a vessel
# that is idle between two contract voyages can be offered one
# (core/desk.py decides, together with the contract programme). A spot
# voyage is only a candidate when its expected margin clears the desk's
# hurdle (config.SPOT_MIN_MARGIN_USD_MMBTU).
#
# Prices a trader would actually face, all known on the dispatch day:
#   buy  : market FOB at the loading terminal = netback from its natural
#          outlet on a market-standard ship (core/netback.py) — the seller
#          won't let the cargo go for less. Fixed on the dispatch day.
#   sell : forward price of the hub contract that will be prompt on the
#          arrival date (core/pricing.price_leg, period "arrival"), plus
#          the terminal's basis. Realized: that contract's real close on
#          the arrival date.
#
# So there is no free arbitrage: sending a US cargo to Europe on our own
# ship earns roughly what the netback already priced in. An edge only
# comes from (a) an open arb — the far market netting back more than the
# natural outlet, (b) a cheaper ship than the market reference, or (c) the
# vessel already being well positioned. Most days, the right answer is to
# do nothing — and the backtest says so.

import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from config import SIM_START_DATE, SPOT_HORIZON_DAYS, SPOT_MIN_MARGIN_USD_MMBTU, TERMINAL_MARKET, FOB_NETBACK_REFERENCE
from core.voyage import plan_voyage
from core.pricing import price_leg, hub_sale_formula
from core.netback import fob_market_price
from datetime import timedelta

from core.market import get_price_paths, _to_date


def evaluate_spot_voyage(vessel, position, free_at, load_terminal, market_terminal, as_of, closed_chokepoints=None):
    """Expected economics of one candidate spot voyage, decided on as_of."""
    fob = fob_market_price(load_terminal["id"], as_of, closed_chokepoints)
    if fob is None:
        return None
    plan = plan_voyage(vessel, position, free_at, load_terminal, market_terminal,
                       closed_chokepoints=closed_chokepoints)
    if not plan["feasible"]:
        return None
    sale = price_leg(hub_sale_formula(market_terminal["id"]), {}, plan["discharge_start"], as_of)
    expected = plan["volume_delivered"] * sale["estimate"] - plan["volume_loaded"] * fob - plan["shipping_usd"]
    realized = None
    if sale["realized"] is not None:
        realized = plan["volume_delivered"] * sale["realized"] - plan["volume_loaded"] * fob - plan["shipping_usd"]
    return {
        "load_terminal_id":      load_terminal["id"],
        "discharge_terminal_id": market_terminal["id"],
        "via":                   plan["laden_route"]["via"],
        "fob_price":             round(fob, 3),
        "sale_basis":            sale["basis"],
        "sale_status":           sale["status"],
        "expected_sale_price":   sale["estimate"],
        "realized_sale_price":   sale["realized"],
        "volume_loaded":         plan["volume_loaded"],
        "volume_delivered":      plan["volume_delivered"],
        "shipping_usd":          plan["shipping_usd"],
        "expected_margin_usd":   round(expected, 0),
        "expected_margin_usd_mmbtu": round(expected / plan["volume_delivered"], 3),
        "realized_margin_usd":   None if realized is None else round(realized, 0),
        "exposure":              [{**e, "volume": plan["volume_delivered"] * e["weight"]} for e in sale["exposure"]],
        "plan":                  plan,
    }


def spot_candidates(vessel, state, terminals_by_id, as_of, closed_chokepoints=None, top=3, hurdle=True):
    """The best spot voyages a vessel starting from `state` is offered on
    as_of: every loading terminal x hub market, priced on that day's
    prices, best first. hurdle=True keeps only those whose own margin
    clears the hurdle; the desk passes False and applies the hurdle to
    what the voyage adds to the whole book instead (a voyage that also
    repositions the ship for its next contract is worth more than its
    own margin)."""
    position = {"id": vessel["id"], "lat": state["lat"], "lon": state["lon"]}
    out = []
    for load_id in FOB_NETBACK_REFERENCE:
        for market_id in TERMINAL_MARKET:
            c = evaluate_spot_voyage(vessel, position, state["free_at"], terminals_by_id[load_id],
                                     terminals_by_id[market_id], as_of, closed_chokepoints)
            if c is not None and (not hurdle or c["expected_margin_usd_mmbtu"] >= SPOT_MIN_MARGIN_USD_MMBTU):
                out.append(c)
    return sorted(out, key=lambda c: c["expected_margin_usd"], reverse=True)[:top]


def spot_book(decisions, n_days=SPOT_HORIZON_DAYS, start=SIM_START_DATE):
    """Blotter summary of the spot voyages taken. A voyage is settled when
    it discharges inside the backtest window and its sale price is known;
    later ones are open positions at the end of the window."""
    start_d = _to_date(start)
    horizon_end = start_d + timedelta(days=n_days)
    for d in decisions:
        d["settled"] = d["plan"]["discharge_start"].date() < horizon_end and d["realized_margin_usd"] is not None
        d["outcome"] = ("gain" if d["realized_margin_usd"] >= 0 else "loss") if d["settled"] else "open"
    settled = [d for d in decisions if d["settled"]]
    paths = get_price_paths(start_d, n_days)
    return {
        "price_dates": paths["dates"],
        "price_paths": paths["paths"],
        "decisions":   decisions,
        "summary": {
            "voyage_count":              len(decisions),
            "settled_count":             len(settled),
            "pending_count":             len(decisions) - len(settled),
            "total_expected_margin_usd": round(sum(d["expected_margin_usd"] for d in settled), 0),
            "total_realized_margin_usd": round(sum(d["realized_margin_usd"] for d in settled), 0),
            "surprise_usd":              round(sum(d["realized_margin_usd"] - d["expected_margin_usd"] for d in settled), 0),
            "wins":                      sum(1 for d in settled if d["outcome"] == "gain"),
            "losses":                    sum(1 for d in settled if d["outcome"] == "loss"),
        },
    }


# ---------------------------------------------------------------------------
# Self-test
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    from data.vessels import VESSELS
    from data.terminals import TERMINALS
    from core.optimizer import start_state
    import core.market as market

    print("=== core/spot.py ===")
    tb = {t["id"]: t for t in TERMINALS}
    v = next(x for x in VESSELS if x["id"] == "VESSEL-MEGI-01")
    st = start_state(v)
    print(f"\n-- Spot offers to {v['id']} at Sabine Pass on {SIM_START_DATE} --")
    for c in spot_candidates(v, st, tb, SIM_START_DATE, top=6):
        print(f"  {c['load_terminal_id']:<12} -> {c['discharge_terminal_id']:<15} via {c['via']:<18} buy "
              f"${c['fob_price']:.2f}  sell {c['sale_basis']} ${c['expected_sale_price']:.2f}  "
              f"margin ${c['expected_margin_usd']/1e6:+.2f}M ({c['expected_margin_usd_mmbtu']:+.2f}/mmBtu)")
        assert c["expected_margin_usd_mmbtu"] >= SPOT_MIN_MARGIN_USD_MMBTU

    print("\n-- No look-ahead: corrupting every price after the decision date changes nothing --")
    base = [(c["discharge_terminal_id"], c["expected_margin_usd"]) for c in spot_candidates(v, st, tb, SIM_START_DATE, top=6)]
    original = market.load_market_history
    as_of = _to_date(SIM_START_DATE)
    corrupted = {col: (dates, [v * 3 if d > as_of else v for d, v in zip(dates, values)])
                 for col, (dates, values) in original().items()}
    import core.netback as nb
    market.load_market_history = lambda *a, **k: corrupted
    nb._netback.cache_clear()
    try:
        again = [(c["discharge_terminal_id"], c["expected_margin_usd"]) for c in spot_candidates(v, st, tb, SIM_START_DATE, top=6)]
    finally:
        market.load_market_history = original
        nb._netback.cache_clear()
    assert again == base, "a spot decision moved when only future prices changed"
    print(f"  {len(base)} offers unchanged")
    print("\nOK")
