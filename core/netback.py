# core/netback.py
# Netbacks: what a cargo is worth at the LOADING port once shipped to a
# given market — the number an LNG desk compares markets with.
#
#   netback(load -> market) = (DES price x volume delivered - shipping) / volume loaded
#
# computed for a market-standard ship (config.REFERENCE_VESSEL, a 174k
# two-stroke at the spot charter rate) on a ROUND voyage: it sails back
# in ballast, because a ship hired for one cargo has to be returned.
#
# Two uses:
#   - the market FOB price at a loading terminal = the netback from its
#     natural outlet (config.FOB_NETBACK_REFERENCE). No seller lets a cargo
#     go FOB for less than it would net by shipping it itself. This is the
#     spot desk's purchase price, and the yardstick that splits a contract's
#     margin into "value of the supply contract" vs "trading margin".
#   - the arbitrage monitor: netback to Asia vs netback to Europe. The arb
#     is "open" when the far market nets back more than the natural outlet.

import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from datetime import datetime, timedelta
from functools import lru_cache

from config import (REFERENCE_VESSEL, FOB_NETBACK_REFERENCE, TERMINAL_MARKET, CHARTER_RATE_USD_PER_DAY,
                    DAILY_FUEL_CONSUMPTION_MMBTU, VLSFO_PRICE_USD_MMBTU)
from data.terminals import TERMINALS
from core.voyage import plan_voyage
from core.pricing import price_leg, hub_sale_formula
from core.market import _to_date

TERMINALS_BY_ID = {t["id"]: t for t in TERMINALS}


def _closed_key(closed_chokepoints):
    return None if closed_chokepoints is None else frozenset(closed_chokepoints)


@lru_cache(maxsize=None)
def _netback(load_id, market_id, as_of, closed_key):
    load, market = TERMINALS_BY_ID[load_id], TERMINALS_BY_ID[market_id]
    ref = {**REFERENCE_VESSEL, "current_lat": load["lat"], "current_lon": load["lon"]}
    start = datetime.combine(as_of, datetime.min.time())
    plan = plan_voyage(ref, load, start, load, market,
                       closed_chokepoints=None if closed_key is None else set(closed_key))
    if not plan["feasible"]:
        return None

    # Return ballast: same sea lane back, all fuel bought, canal paid again.
    back_days = plan["laden_sea_days"]
    cls = ref["vessel_class"]
    return_cost = (CHARTER_RATE_USD_PER_DAY[cls] * back_days
                   + DAILY_FUEL_CONSUMPTION_MMBTU[cls] * back_days * VLSFO_PRICE_USD_MMBTU
                   + plan["laden_route"]["canal_toll_usd"])
    shipping = plan["shipping_usd"] + return_cost

    des = price_leg(hub_sale_formula(market_id), {}, plan["discharge_start"], as_of)
    value = (plan["volume_delivered"] * des["estimate"] - shipping) / plan["volume_loaded"]
    return {
        "load_terminal_id": load_id,
        "market_id":        market_id,
        "via":              plan["laden_route"]["via"],
        "des_price":        des["estimate"],
        "des_basis":        des["basis"],
        "shipping_usd_mmbtu": round((shipping + plan["boiloff_mmbtu"] * des["estimate"]) / plan["volume_loaded"], 3),
        "netback":          round(value, 4),
        "round_trip_days":  round(plan["hire_days"] + back_days, 1),
    }


def netback(load_terminal_id, market_id, as_of, closed_chokepoints=None):
    """Netback per mmBtu loaded at `load_terminal_id` for a sale DES at
    `market_id`, priced on `as_of` (forward for the arrival month). None if
    the route is blocked. shipping_usd_mmbtu includes boil-off."""
    return _netback(load_terminal_id, market_id, _to_date(as_of), _closed_key(closed_chokepoints))


def fob_market_price(load_terminal_id, as_of, closed_chokepoints=None):
    """Market FOB price at a loading terminal: the netback from its natural outlet."""
    n = netback(load_terminal_id, FOB_NETBACK_REFERENCE[load_terminal_id], as_of, closed_chokepoints)
    return None if n is None else n["netback"]


def arb_monitor(start_date, n_days, closed_chokepoints=None):
    """Daily netbacks from every loading terminal to every hub market.
    Returns {load_id: {market_id: [netback dict or None per day]}, "dates": [...]}."""
    start = _to_date(start_date)
    dates = [start + timedelta(days=i) for i in range(n_days)]
    out = {"dates": dates}
    for load_id in FOB_NETBACK_REFERENCE:
        out[load_id] = {m: [netback(load_id, m, d, closed_chokepoints) for d in dates] for m in TERMINAL_MARKET}
    return out


# ---------------------------------------------------------------------------
# Self-test
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    from config import SIM_START_DATE

    print("=== core/netback.py ===")
    as_of = _to_date(SIM_START_DATE)
    for load_id in FOB_NETBACK_REFERENCE:
        print(f"\n-- Netbacks from {load_id} on {as_of} (174k two-stroke, round voyage) --")
        rows = [netback(load_id, m, as_of) for m in TERMINAL_MARKET]
        for n in rows:
            print(f"  -> {n['market_id']:<15} via {n['via']:<18} DES {n['des_basis']} ${n['des_price']:.2f}  "
                  f"shipping+BOG ${n['shipping_usd_mmbtu']:.2f}  netback ${n['netback']:.2f}  ({n['round_trip_days']:.0f}d)")
            assert 0.2 < n["shipping_usd_mmbtu"] < 3.5
        print(f"  market FOB {load_id}: ${fob_market_price(load_id, as_of):.2f}/mmBtu")

    sabine_eu = netback("SABINE-PASS", "GATE-ROTTERDAM", as_of)
    sabine_asia = netback("SABINE-PASS", "FUTTSU", as_of)
    print(f"\n-- US arb to Asia on {as_of}: {sabine_asia['netback'] - sabine_eu['netback']:+.2f} $/mmBtu "
          f"({'open' if sabine_asia['netback'] > sabine_eu['netback'] else 'closed'}) --")
    assert sabine_asia["shipping_usd_mmbtu"] > sabine_eu["shipping_usd_mmbtu"], "Asia is the longer haul"

    print("\n-- Panama closed: the US -> Asia netback falls (Cape route), Europe unchanged --")
    from config import BASELINE_CLOSED_CHOKEPOINTS
    closed = set(BASELINE_CLOSED_CHOKEPOINTS) | {"PANAMA"}
    via_cape = netback("SABINE-PASS", "FUTTSU", as_of, closed)
    print(f"  Asia netback ${sabine_asia['netback']:.2f} -> ${via_cape['netback']:.2f} via {via_cape['via']}")
    assert via_cape["netback"] < sabine_asia["netback"]
    assert netback("SABINE-PASS", "GATE-ROTTERDAM", as_of, closed)["netback"] == sabine_eu["netback"]
    print("\nOK")
