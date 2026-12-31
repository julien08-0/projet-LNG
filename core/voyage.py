# core/voyage.py
# The one voyage model: timeline, boil-off, fuel and shipping cost of
# sending a vessel from where it is to a loading terminal (ballast leg),
# loading, and delivering to a discharge terminal (laden leg).
#
# Contract P&L, the optimizer, the spot desk, the Gantt chart, the alerts
# and the Fleet Map all read the same plan — no page recomputes an ETA its
# own way, so they can never disagree.
#
# Price-free by design: it returns volumes and dollar COSTS only. What the
# cargo is bought and sold for is core/pricing.py's job; core/pnl.py and
# core/spot.py put the two together.
#
# Timeline rules
#   - Just-in-time ballast: a vessel free early doesn't sail to wait at
#     anchor — it leaves so as to arrive at laycan start.
#   - Laycan: arriving after laycan end is a missed lifting -> infeasible.
#   - Delivery window (fixed-destination contracts): arriving early means
#     waiting at anchor (hire + reduced boil-off); arriving after the window
#     is a contract breach -> infeasible.
#   - Terminal outages (disruption scenarios): a berth can't be used while
#     its terminal is offline — loading or discharge waits for it to reopen,
#     and becomes infeasible if that pushes it past the laycan / window.
#   - Shipping cost = hire x days from ballast departure to end of
#     discharge + bunkers + canal tolls (both legs) + port costs (2 calls).

import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from datetime import datetime, timedelta

from config import CHARTER_RATE_USD_PER_DAY, PORT_COST_USD_PER_CALL, VLSFO_PRICE_USD_MMBTU
from core.routing import build_route, route_options
from core.physics import calculate_boiloff, boiloff_and_fuel, calculate_eta, loadable_volume_mmbtu
from core.constraints import check_draft_compatibility


def _dt(value):
    if value is None or isinstance(value, datetime):
        return value
    return datetime.fromisoformat(str(value))


def _days(a, b):
    return (b - a).total_seconds() / 86400.0


def _infeasible(reason):
    return {"feasible": False, "reason": reason}


def _after_outages(terminal_id, start, duration, outages):
    """Earliest start >= `start` such that [start, start + duration] avoids
    every outage window of the terminal."""
    windows = sorted((_dt(a), _dt(b)) for a, b in (outages or {}).get(terminal_id, []))
    moved = True
    while moved:
        moved = False
        for a, b in windows:
            if start < b and a < start + duration:
                start, moved = b, True
    return start


def plan_voyage(vessel, start_position, available_from, load_terminal, dest_terminal,
                laycan_start=None, laycan_end=None, delivery_window=None,
                volume_mmbtu=None, closed_chokepoints=None, outages=None, laden_via=None):
    """
    Plan one voyage.

    start_position : {"id", "lat", "lon"} where the vessel is when it becomes free
    available_from : datetime/ISO — when it becomes free there
    laycan_start/end : loading window (None = load as soon as it arrives)
    delivery_window  : (start, end) at the discharge terminal, or None
    volume_mmbtu     : cargo to load (None = everything the vessel can take)
    closed_chokepoints : full scenario closure set (None = base case)
    outages          : {terminal_id: [(start, end), ...]} terminals offline
    laden_via        : lane for the laden leg (default: the shortest open one);
                       the plan lists every open lane in "laden_options"

    Returns {"feasible": False, "reason"} or the full plan (see keys below).
    """
    cls = vessel["vessel_class"]
    for term in (load_terminal, dest_terminal):
        if not check_draft_compatibility(cls, term["max_draft_m"])["compatible"]:
            return _infeasible(f"draft: a {cls} can't berth at {term['id']}")

    available_from, laycan_start, laycan_end = _dt(available_from), _dt(laycan_start), _dt(laycan_end)

    # Ballast leg
    ballast_route = build_route(start_position, load_terminal, closed_chokepoints, cls)
    if ballast_route["blocked"]:
        return _infeasible(f"no sea route to {load_terminal['id']} ({', '.join(ballast_route['blocked_by'])} closed)")
    if ballast_route["distance_nm"] > 0:
        ballast = calculate_eta(available_from, ballast_route["distance_nm"], vessel["ballast_speed_knots"],
                                ballast_route["weather_delay_hours"], ballast_route["canal_delay_hours"])
        ballast_sea_days = ballast["sea_days"]
    else:
        ballast_sea_days = 0.0
    earliest_arrival = available_from + timedelta(days=ballast_sea_days)
    if laycan_end is not None and earliest_arrival > laycan_end:
        return _infeasible(f"can't reach {load_terminal['id']} before laycan end "
                           f"(earliest {earliest_arrival:%d %b %H:%M})")
    load_start = max(earliest_arrival, laycan_start) if laycan_start is not None else earliest_arrival
    load_duration = timedelta(hours=load_terminal["avg_turnaround_hours"])
    load_start = _after_outages(load_terminal["id"], load_start, load_duration, outages)
    if laycan_end is not None and load_start > laycan_end:
        return _infeasible(f"{load_terminal['id']} offline through the laycan")
    ballast_depart = load_start - timedelta(days=ballast_sea_days)          # just-in-time
    load_end = load_start + load_duration

    loadable = loadable_volume_mmbtu(vessel, ballast_days=ballast_sea_days)
    volume = loadable if volume_mmbtu is None else volume_mmbtu
    if volume > loadable + 1e-6:
        return _infeasible(f"capacity: {loadable:,.0f} mmBtu loadable < {volume:,.0f} mmBtu cargo")

    # Laden leg
    laden_options = route_options(load_terminal, dest_terminal, closed_chokepoints, cls)
    laden_route = laden_options[0] if laden_via is None else next(
        (r for r in laden_options if r["via"] == laden_via), None)
    if laden_route is None:
        return _infeasible(f"lane {laden_via} not open to {dest_terminal['id']}")
    if laden_route["blocked"]:
        return _infeasible(f"no sea route to {dest_terminal['id']} ({', '.join(laden_route['blocked_by'])} closed)")
    laden = calculate_eta(load_end, laden_route["distance_nm"], vessel["laden_speed_knots"],
                          laden_route["weather_delay_hours"], laden_route["canal_delay_hours"])
    arrival = laden["eta"]
    discharge_start = arrival
    if delivery_window is not None:
        window_start, window_end = _dt(delivery_window[0]), _dt(delivery_window[1])
        if arrival > window_end:
            return _infeasible(f"misses the delivery window at {dest_terminal['id']} "
                               f"(arrives {arrival:%d %b}, window ends {window_end:%d %b})")
        discharge_start = max(arrival, window_start)
    discharge_duration = timedelta(hours=dest_terminal["avg_turnaround_hours"])
    discharge_start = _after_outages(dest_terminal["id"], discharge_start, discharge_duration, outages)
    if delivery_window is not None and discharge_start > _dt(delivery_window[1]):
        return _infeasible(f"{dest_terminal['id']} offline through the delivery window")
    wait_days = _days(arrival, discharge_start)
    discharge_end = discharge_start + discharge_duration

    # Boil-off and fuel
    bog_sea = calculate_boiloff(volume, laden["sea_days"], cls)
    bog_anchor = calculate_boiloff(bog_sea["volume_delivered_mmbtu"], wait_days, cls, at_anchor=True)
    fuel = boiloff_and_fuel(cls, laden["sea_days"], ballast_sea_days,
                            bog_sea["gross_bog_mmbtu"], bog_anchor["gross_bog_mmbtu"])
    delivered = bog_anchor["volume_delivered_mmbtu"] + fuel["bog_reliquefied_mmbtu"]

    # Shipping cost
    hire_days = _days(ballast_depart, discharge_end)
    hire_usd = CHARTER_RATE_USD_PER_DAY[cls] * hire_days
    fuel_usd = fuel["fuel_bought_mmbtu"] * VLSFO_PRICE_USD_MMBTU
    canal_usd = ballast_route["canal_toll_usd"] + laden_route["canal_toll_usd"]
    port_usd = 2 * PORT_COST_USD_PER_CALL
    shipping_usd = hire_usd + fuel_usd + canal_usd + port_usd

    return {
        "feasible":          True,
        "reason":            "ok",
        "vessel_id":         vessel["id"],
        "vessel_class":      cls,
        "load_terminal_id":  load_terminal["id"],
        "dest_terminal_id":  dest_terminal["id"],
        # timeline
        "ballast_depart":    ballast_depart,
        "load_start":        load_start,
        "load_end":          load_end,
        "arrival":           arrival,
        "discharge_start":   discharge_start,
        "discharge_end":     discharge_end,
        "ballast_sea_days":  round(ballast_sea_days, 3),
        "laden_sea_days":    round(laden["sea_days"], 3),
        "wait_days":         round(wait_days, 3),
        "hire_days":         round(hire_days, 3),
        "ballast_route":     ballast_route,
        "laden_route":       laden_route,
        "laden_options":     [r["via"] for r in laden_options if not r["blocked"]],
        # volumes (mmBtu)
        "volume_loaded":     round(volume, 0),
        "volume_delivered":  round(delivered, 0),
        "boiloff_mmbtu":     round(volume - delivered, 0),
        "bog_gross_mmbtu":   round(bog_sea["gross_bog_mmbtu"] + bog_anchor["gross_bog_mmbtu"], 0),
        "bog_burnt_mmbtu":   fuel["bog_burnt_mmbtu"],
        "bog_reliquefied_mmbtu": fuel["bog_reliquefied_mmbtu"],
        "bog_flared_mmbtu":  fuel["bog_flared_mmbtu"],
        "fuel_bought_mmbtu": fuel["fuel_bought_mmbtu"],
        # costs (USD)
        "hire_usd":          round(hire_usd, 0),
        "fuel_usd":          round(fuel_usd, 0),
        "canal_usd":         round(canal_usd, 0),
        "port_usd":          round(port_usd, 0),
        "shipping_usd":      round(shipping_usd, 0),
    }


def vessel_position(vessel):
    return {"id": vessel["id"], "lat": vessel["current_lat"], "lon": vessel["current_lon"]}


_PLAN_CACHE = {}


def plan_contract_voyage(cargo, vessel, dest_terminal, terminals_by_id, closed_chokepoints=None, outages=None,
                         laden_via=None):
    """plan_voyage for a contract cargo, from the vessel's current position.
    Memoized: a plan is pure physics — it doesn't depend on prices, so the
    scheduler re-pricing the same voyage on another day reuses it."""
    key = (tuple(vessel.get(k) for k in ("id", "vessel_class", "capacity_m3", "current_lat", "current_lon",
                                          "available_from", "laden_speed_knots", "ballast_speed_knots")),
           tuple(cargo.get(k) for k in ("id", "loading_terminal", "laycan_start", "laycan_end", "volume_mmbtu",
                                         "delivery_window_start", "delivery_window_end")),
           dest_terminal["id"],
           None if closed_chokepoints is None else frozenset(closed_chokepoints),
           None if not outages else tuple(sorted((k, tuple(map(tuple, v))) for k, v in outages.items())),
           laden_via)
    if key not in _PLAN_CACHE:
        _PLAN_CACHE[key] = _plan_contract_voyage(cargo, vessel, dest_terminal, terminals_by_id, closed_chokepoints,
                                                 outages, laden_via)
    return _PLAN_CACHE[key]


def _plan_contract_voyage(cargo, vessel, dest_terminal, terminals_by_id, closed_chokepoints, outages, laden_via):
    window = None
    if cargo.get("delivery_window_start"):
        window = (cargo["delivery_window_start"], cargo["delivery_window_end"])
    return plan_voyage(vessel, vessel_position(vessel), vessel["available_from"],
                       terminals_by_id[cargo["loading_terminal"]], dest_terminal,
                       cargo["laycan_start"], cargo["laycan_end"], window,
                       cargo["volume_mmbtu"], closed_chokepoints, outages, laden_via)


# ---------------------------------------------------------------------------
# Self-test
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    from data.vessels import VESSELS
    from data.terminals import TERMINALS
    from data.cargoes import CARGOES

    print("=== core/voyage.py ===")
    t = {x["id"]: x for x in TERMINALS}
    v = {x["id"]: x for x in VESSELS}
    c = {x["id"]: x for x in CARGOES}

    p = plan_contract_voyage(c["LNG-C01"], v["VESSEL-QF-01"], t["ZEEBRUGGE"], t)
    print(f"\n-- LNG-C01 on VESSEL-QF-01: Ras Laffan -> Zeebrugge via {p['laden_route']['via']} --")
    for k in ("ballast_depart", "load_start", "load_end", "arrival", "discharge_start", "discharge_end"):
        print(f"  {k:<16} {p[k]:%d %b %H:%M}")
    print(f"  laden {p['laden_sea_days']:.1f}d, waits {p['wait_days']:.1f}d at anchor, hire {p['hire_days']:.1f}d")
    print(f"  loaded {p['volume_loaded']:,.0f} -> delivered {p['volume_delivered']:,.0f} mmBtu "
          f"(boil-off {p['bog_gross_mmbtu']:,.0f}: burnt {p['bog_burnt_mmbtu']:,.0f}, reliquefied "
          f"{p['bog_reliquefied_mmbtu']:,.0f}, flared {p['bog_flared_mmbtu']:,.0f})")
    print(f"  shipping ${p['shipping_usd']:,.0f} = hire ${p['hire_usd']:,.0f} + fuel ${p['fuel_usd']:,.0f} "
          f"+ canals ${p['canal_usd']:,.0f} + ports ${p['port_usd']:,.0f}")
    unit = p["shipping_usd"] / p["volume_delivered"]
    print(f"  = ${unit:.2f}/mmBtu delivered")
    assert p["load_start"] >= datetime.fromisoformat(c["LNG-C01"]["laycan_start"])
    assert p["discharge_start"] >= datetime.fromisoformat(c["LNG-C01"]["delivery_window_start"])
    assert abs(p["shipping_usd"] - p["hire_usd"] - p["fuel_usd"] - p["canal_usd"] - p["port_usd"]) <= 2
    assert 0.3 < unit < 2.5, "long-haul shipping cost should be in the usual $0.3-2.5/mmBtu range"

    print("\n-- Infeasibility is explained, not silent --")
    q = plan_contract_voyage(c["LNG-C01"], v["VESSEL-QM-01"], t["ZEEBRUGGE"], t)
    print(f"  Q-Max to Zeebrugge: {q['reason']}")
    assert not q["feasible"] and "draft" in q["reason"]
    late = plan_contract_voyage(c["LNG-C05"], v["VESSEL-QF-02"], t["FUTTSU"], t)
    print(f"  QF-02 (Zeebrugge) for a Sabine Pass laycan on 5-7 Mar: {late['reason']}")
    assert not late["feasible"] and "laycan" in late["reason"]
    small = plan_contract_voyage(c["LNG-C03"], v["VESSEL-TFDE-02"], t["AL-ZOUR"], t)
    print(f"  TFDE-02 for the 4.0M mmBtu Kuwait cargo: {small['reason']}")
    assert not small["feasible"]

    print("\n-- Just-in-time ballast: a vessel free early leaves later, it doesn't wait at anchor --")
    early = {**v["VESSEL-QF-01"], "available_from": "2025-02-20T00:00"}
    pe = plan_contract_voyage(c["LNG-C01"], early, t["ZEEBRUGGE"], t)
    assert pe["hire_days"] == p["hire_days"]
    print(f"  free 20 Feb or 1 Mar: same {pe['hire_days']:.1f} hire days")

    print("\n-- Terminal outages: wait for the berth if the window allows, else infeasible --")
    po = plan_contract_voyage(c["LNG-C01"], v["VESSEL-QF-01"], t["ZEEBRUGGE"], t,
                              outages={"ZEEBRUGGE": [("2025-03-30T00:00", "2025-04-03T00:00")]})
    print(f"  Zeebrugge offline 30 Mar-3 Apr: discharge {po['discharge_start']:%d %b %H:%M}, "
          f"waits {po['wait_days']:.1f}d")
    assert po["discharge_start"] == datetime(2025, 4, 3) and po["shipping_usd"] > p["shipping_usd"]
    pl = plan_contract_voyage(c["LNG-C01"], v["VESSEL-QF-01"], t["ZEEBRUGGE"], t,
                              outages={"RAS-LAFFAN": [("2025-03-01T00:00", "2025-03-05T00:00")]})
    print(f"  Ras Laffan offline 1-5 Mar: {pl['reason']}")
    assert not pl["feasible"]
    print("\nOK")
