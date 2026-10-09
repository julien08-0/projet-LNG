# core/pnl.py
# Contract P&L: net margin per (cargo, vessel, destination), and the
# economic destination choice for flexible cargoes.
#
# Every cargo has a purchase formula (its supply contract) and a sale
# formula (how the buyer pays) — see core/pricing.py and data/cargoes.py.
#   net margin = sale x delivered volume - purchase x loaded volume
#                - freight - canal toll - demurrage  (+ BOG burnt as fuel)
#
# Two figures per cargo, same principle as core/spot.py:
#   net_margin_usd          : at decision time (config.SIM_START_DATE) —
#                             formulas evaluated on the closes known then,
#                             unknown future closes assumed flat.
#   realized_net_margin_usd : the same formulas on the real closes of
#                             their averaging periods.
# The destination (flexible cargoes) and the vessel (core/optimizer.py)
# are chosen on the decision-time figure — the only one known when deciding.

import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from datetime import datetime, timedelta

from config import (FREIGHT_RATE_USD_PER_DAY, DEMURRAGE_RATE, SIM_START_DATE,
                    SUPPLY_PRICING_BY_TERMINAL, DEFAULT_SALE_PRICING)
from core.routing import build_route
from core.physics import calculate_eta, calculate_boiloff, calculate_demurrage
from core.constraints import check_draft_compatibility, check_laycan_compliance
from core.market import get_market_snapshot
from core.pricing import price_formula


def _delivery_status(eta_iso, cargo):
    """'early' / 'in window' / 'late' vs the contractual delivery window."""
    eta = datetime.fromisoformat(eta_iso)
    if eta < datetime.fromisoformat(cargo["delivery_window_start"]):
        return "early"
    if eta > datetime.fromisoformat(cargo["delivery_window_end"]):
        return "late"
    return "in window"


# ---------------------------------------------------------------------------
# Margin for one (cargo, vessel, destination) combination
# ---------------------------------------------------------------------------

def calculate_cargo_margin(cargo, vessel, loading_terminal, destination_terminal,
                            closed_chokepoints=None, market_snapshot=None, as_of=SIM_START_DATE):
    """
    Full P&L for delivering `cargo`, carried by `vessel`, from
    `loading_terminal` to `destination_terminal`, decided on `as_of`.

    market_snapshot (core.market.get_market_snapshot() shape) is only the
    fallback for a formula the price history can't evaluate (e.g. cargoes
    dated outside data/market_history.csv) — fetched once by callers and
    reused across a batch.

    Returns a dict. When infeasible (draft or blocked route): {feasible: False, reason, destination_id}.
    When feasible: feasible=True plus the full cost breakdown, net_margin_usd
    (decision time) and realized_net_margin_usd (None if not yet knowable).
    """
    draft = check_draft_compatibility(vessel["vessel_class"], destination_terminal["max_draft_m"])
    if not draft["compatible"]:
        return {"feasible": False, "reason": "draft incompatible at destination",
                "destination_id": destination_terminal["id"]}

    route = build_route(loading_terminal, destination_terminal, closed_chokepoints)
    if route["blocked"]:
        return {"feasible": False, "reason": "route blocked by closed chokepoint",
                "destination_id": destination_terminal["id"]}

    if market_snapshot is None:
        market_snapshot = get_market_snapshot()

    loading_start = datetime.fromisoformat(cargo["laycan_start"])
    loading_end   = loading_start + timedelta(hours=24)

    eta = calculate_eta(
        departure_date_iso=loading_end.isoformat(timespec="minutes"),
        distance_nm=route["distance_nm"],
        speed_knots=vessel["laden_speed_knots"],
        weather_delay_hours=route["weather_delay_hours"],
        canal_delay_hours=route["canal_delay_hours"],
    )

    bog = calculate_boiloff(
        cargo_volume_mmbtu=cargo["volume_mmbtu"],
        transit_days=eta["transit_days"],
        vessel_class=vessel["vessel_class"],
        ambient_temp_celsius=28.0,
    )

    # Prices: sale and purchase formulas, decision-time estimate + realized.
    sale_formula     = cargo.get("sale_pricing", DEFAULT_SALE_PRICING)
    purchase_formula = cargo.get("purchase_pricing", SUPPLY_PRICING_BY_TERMINAL.get(cargo["loading_terminal"]))
    sale = price_formula(sale_formula, cargo, destination_terminal["id"], eta["eta_iso"], as_of, market_snapshot)
    if purchase_formula is not None:
        purchase = price_formula(purchase_formula, cargo, destination_terminal["id"], eta["eta_iso"],
                                 as_of, market_snapshot)
    else:   # no supply contract modeled for this terminal -> no purchase cost
        purchase = {"index": None, "text": "none modeled", "window": None, "estimate": 0.0, "realized": 0.0}

    transport_cost_usd = FREIGHT_RATE_USD_PER_DAY[vessel["vessel_class"]] * eta["transit_days"]
    canal_toll_usd     = route["canal_toll_usd"]

    # Demurrage: is the vessel late arriving at the loading terminal?
    # Real routed distance (consistent with core.optimizer's reachability
    # check — same physical leg, shouldn't be measured two different ways
    # in two different places) and ballast speed, since the vessel isn't
    # carrying cargo yet on this leg.
    vessel_position = {"id": "VESSEL_POSITION", "lat": vessel["current_lat"], "lon": vessel["current_lon"]}
    route_to_load = build_route(vessel_position, loading_terminal, closed_chokepoints)
    eta_to_load = calculate_eta(
        departure_date_iso=vessel["available_from"],
        distance_nm=max(route_to_load["distance_nm"], 1.0),
        speed_knots=vessel["ballast_speed_knots"],
        weather_delay_hours=route_to_load["weather_delay_hours"],
        canal_delay_hours=route_to_load["canal_delay_hours"],
    )
    laycan = check_laycan_compliance(
        eta_iso=eta_to_load["eta_iso"],
        laycan_start_iso=cargo["laycan_start"],
        laycan_end_iso=cargo["laycan_end"],
    )
    if laycan["demurrage_risk"]:
        daily_rate = cargo.get("demurrage_rate_usd_day", DEMURRAGE_RATE[vessel["vessel_class"]])
        demurrage_usd = calculate_demurrage(laycan["delay_hours"], daily_rate)["demurrage_usd"]
    else:
        demurrage_usd = 0.0

    def margin_at(sale_price, purchase_price):
        """Every price-dependent line at one (sale, purchase) price pair.
        BOG is valued at the sale price — it's gas that never gets delivered."""
        revenue       = cargo["volume_mmbtu"] * sale_price
        bog_cost      = bog["gross_bog_mmbtu"] * sale_price
        net_bog_cost  = bog_cost - bog["bunker_saving_usd"]
        purchase_cost = cargo["volume_mmbtu"] * purchase_price
        net = revenue - net_bog_cost - purchase_cost - transport_cost_usd - canal_toll_usd - demurrage_usd
        return revenue, bog_cost, net_bog_cost, purchase_cost, net

    revenue_usd, bog_cost_usd, net_bog_cost_usd, purchase_cost_usd, net_margin_usd = \
        margin_at(sale["estimate"], purchase["estimate"])

    if sale["realized"] is not None and purchase["realized"] is not None:
        realized_net_margin_usd = round(margin_at(sale["realized"], purchase["realized"])[4], 2)
    else:
        realized_net_margin_usd = None

    return {
        "feasible":           True,
        "destination_id":     destination_terminal["id"],
        "price_marker":       sale["index"],
        "price_usd_mmbtu":    sale["estimate"],
        "sale_formula":       sale["text"],
        "sale_window":        sale["window"],
        "purchase_formula":   purchase["text"],
        "purchase_window":    purchase["window"],
        "purchase_price_usd_mmbtu": purchase["estimate"],
        "transit_days":       eta["transit_days"],
        "revenue_usd":        round(revenue_usd, 2),
        "purchase_cost_usd":  round(purchase_cost_usd, 2),
        "gross_bog_mmbtu":    bog["gross_bog_mmbtu"],
        "bog_cost_usd":       round(bog_cost_usd, 2),
        "bunker_saving_usd":  bog["bunker_saving_usd"],
        "net_bog_cost_usd":   round(net_bog_cost_usd, 2),
        "transport_cost_usd": round(transport_cost_usd, 2),
        "canal_toll_usd":     round(canal_toll_usd, 2),
        "demurrage_usd":      round(demurrage_usd, 2),
        "net_margin_usd":     round(net_margin_usd, 2),
        "arrival_date":       eta["eta_iso"][:10],
        "delivery_status":    _delivery_status(eta["eta_iso"], cargo),
        "realized_price_usd_mmbtu":          sale["realized"],
        "realized_purchase_price_usd_mmbtu": purchase["realized"],
        "realized_net_margin_usd":           realized_net_margin_usd,
    }

# ---------------------------------------------------------------------------
# Best destination for a cargo
# ---------------------------------------------------------------------------

def best_destination_for_cargo(cargo, vessel, terminals_by_id, closed_chokepoints=None, market_snapshot=None):
    """
    Test every candidate destination for `cargo` and return the one that
    maximizes net margin.

    Candidates are [discharge_terminal] for fixed (FOB) cargoes, or
    possible_destinations for flexible (DES) cargoes.

    Returns a dict with:
      chosen     : margin dict of the winning destination (None if none feasible)
      candidates : all feasible candidates, sorted by net_margin_usd descending
    """
    if market_snapshot is None:
        market_snapshot = get_market_snapshot()

    loading_terminal = terminals_by_id[cargo["loading_terminal"]]
    candidate_ids = [cargo["discharge_terminal"]] if cargo.get("discharge_terminal") \
                    else cargo["possible_destinations"]

    all_results = [
        calculate_cargo_margin(cargo, vessel, loading_terminal, terminals_by_id[dest_id],
                                closed_chokepoints, market_snapshot)
        for dest_id in candidate_ids
    ]
    feasible = sorted(
        (r for r in all_results if r["feasible"]),
        key=lambda r: r["net_margin_usd"], reverse=True,
    )

    return {
        "cargo_id":   cargo["id"],
        "vessel_id":  vessel["id"],
        "chosen":     feasible[0] if feasible else None,
        "candidates": feasible,
        "infeasible": [r for r in all_results if not r["feasible"]],
    }


# ---------------------------------------------------------------------------
# Human-readable explanation
# ---------------------------------------------------------------------------

def format_decision_text(cargo_id, result):
    """Explain a destination decision, e.g. for display in the UI."""
    if result["chosen"] is None:
        return f"{cargo_id} -> NO FEASIBLE DESTINATION"

    best = result["candidates"][0]
    lines = [f"{cargo_id} -> {best['destination_id']}"]

    price_line = " | ".join(
        f"{c['price_marker']} ({c['destination_id']}) = ${c['price_usd_mmbtu']}/mmBtu"
        for c in result["candidates"]
    )
    lines.append(price_line)

    margin_line = " | ".join(
        f"Margin {c['destination_id']} = {c['net_margin_usd']/1e6:+.1f}M$"
        for c in result["candidates"]
    )
    lines.append(margin_line)

    if len(result["candidates"]) > 1:
        second = result["candidates"][1]
        delta = (best["net_margin_usd"] - second["net_margin_usd"]) / 1e6
        lines.append(f"Decision: {best['destination_id']} (+{delta:.1f}M$ vs {second['destination_id']})")
    else:
        lines.append(f"Decision: {best['destination_id']}")

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Enrich a full assignment list with resolved destinations + margins
# ---------------------------------------------------------------------------

def enrich_assignments_with_pnl(assignments, cargoes, vessels, terminals, closed_chokepoints=None, market_snapshot=None):
    """
    For each {cargo_id, vessel_id} assignment, resolve the best destination
    and attach the full margin breakdown.

    Prices are fetched once (core.market.get_market_snapshot()) and reused
    across every cargo in the batch — consistent pricing, one fetch instead
    of N. Pass an explicit market_snapshot when comparing two runs (e.g. a
    disruption baseline vs scenario, see core/disruption.py) so both are
    priced identically and any $ delta reflects only the disruption itself.

    Returns a list of dicts: cargo_id, vessel_id, discharge_terminal,
    feasible, margin (None if infeasible), candidates.
    """
    cargoes_by_id   = {c["id"]: c for c in cargoes}
    vessels_by_id   = {v["id"]: v for v in vessels}
    terminals_by_id = {t["id"]: t for t in terminals}
    if market_snapshot is None:
        market_snapshot = get_market_snapshot()

    enriched = []
    for a in assignments:
        cargo  = cargoes_by_id[a["cargo_id"]]
        vessel = vessels_by_id[a["vessel_id"]]
        result = best_destination_for_cargo(cargo, vessel, terminals_by_id, closed_chokepoints, market_snapshot)

        enriched.append({
            "cargo_id":           a["cargo_id"],
            "vessel_id":          a["vessel_id"],
            "discharge_terminal": result["chosen"]["destination_id"] if result["chosen"] else None,
            "feasible":           result["chosen"] is not None,
            "margin":             result["chosen"],
            "candidates":         result["candidates"],
        })

    return enriched


# ---------------------------------------------------------------------------
# Self-test
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    from data.cargoes   import CARGOES
    from data.vessels    import VESSELS
    from data.terminals import TERMINALS
    from core.optimizer  import assign_cargoes

    print("=== core/pnl.py ===")

    terminals_by_id = {t["id"]: t for t in TERMINALS}
    cargoes_by_id    = {c["id"]: c for c in CARGOES}
    vessels_by_id    = {v["id"]: v for v in VESSELS}

    result = assign_cargoes(CARGOES, VESSELS, TERMINALS)
    assigned_vessel_id = {a["cargo_id"]: a["vessel_id"] for a in result["assignments"]}

    # Destination decision for every assigned flexible cargo (fixed-destination
    # contracts have nothing to choose).
    for cargo_id in [c["id"] for c in CARGOES if c["discharge_terminal"] is None and c["id"] in assigned_vessel_id]:
        cargo  = cargoes_by_id[cargo_id]
        vessel = vessels_by_id[assigned_vessel_id[cargo_id]]
        decision = best_destination_for_cargo(cargo, vessel, terminals_by_id)
        print(f"\n-- {cargo_id} ({vessel['id']}) --")
        print(format_decision_text(cargo_id, decision))

    print("\n-- Fleet-wide enrichment --")
    enriched = enrich_assignments_with_pnl(result["assignments"], CARGOES, VESSELS, TERMINALS)
    total_margin = 0.0
    for e in enriched:
        if e["feasible"]:
            total_margin += e["margin"]["net_margin_usd"]
            print(f"  {e['cargo_id']:<10} -> {e['vessel_id']:<16} -> {e['discharge_terminal']:<16} "
                  f"margin=${e['margin']['net_margin_usd']:,.0f}")
        else:
            print(f"  {e['cargo_id']:<10} -> {e['vessel_id']:<16} -> NO FEASIBLE DESTINATION")

    print(f"\n  Total fleet net margin: ${total_margin:,.0f}")

    print("\n-- Decision (formulas on closes known at sim start) vs realized (real closes) --")
    from core.pricing import price_formula
    for e in enriched:
        if not e["feasible"]:
            continue
        m = e["margin"]
        cargo = cargoes_by_id[e["cargo_id"]]
        print(f"  {e['cargo_id']:<8} -> {m['destination_id']:<15} arrival {m['arrival_date']} ({m['delivery_status']})")
        print(f"     buy  {m['purchase_formula']:<52} ${m['purchase_price_usd_mmbtu']:>6.3f} -> ${m['realized_purchase_price_usd_mmbtu']:.3f}")
        print(f"     sell {m['sale_formula']:<52} ${m['price_usd_mmbtu']:>6.3f} -> ${m['realized_price_usd_mmbtu']:.3f}")
        print(f"     margin ${m['net_margin_usd']:,.0f} -> realized ${m['realized_net_margin_usd']:,.0f}")

        assert m["realized_net_margin_usd"] is not None, f"{e['cargo_id']}: realized not covered by the history"

        # P&L identity: net = revenue - net BOG - purchase - freight - canal - demurrage
        identity = (m["revenue_usd"] - m["net_bog_cost_usd"] - m["purchase_cost_usd"]
                    - m["transport_cost_usd"] - m["canal_toll_usd"] - m["demurrage_usd"])
        assert abs(identity - m["net_margin_usd"]) < 1.0, f"{e['cargo_id']}: P&L lines don't add up"
        assert m["purchase_cost_usd"] > 0, f"{e['cargo_id']}: purchase cost missing"

        # Realized margin moves exactly by the price changes on each leg.
        d_sale = m["realized_price_usd_mmbtu"] - m["price_usd_mmbtu"]
        d_buy  = m["realized_purchase_price_usd_mmbtu"] - m["purchase_price_usd_mmbtu"]
        expected_delta = (cargo["volume_mmbtu"] - m["gross_bog_mmbtu"]) * d_sale - cargo["volume_mmbtu"] * d_buy
        assert abs((m["realized_net_margin_usd"] - m["net_margin_usd"]) - expected_delta) < 1.0

        # A formula whose whole averaging window ends before the decision
        # date is already fully known: no surprise on that leg.
        for leg, est, real, window in [("sale", m["price_usd_mmbtu"], m["realized_price_usd_mmbtu"], m["sale_window"]),
                                       ("buy", m["purchase_price_usd_mmbtu"], m["realized_purchase_price_usd_mmbtu"], m["purchase_window"])]:
            if window[1] < datetime.fromisoformat(SIM_START_DATE).date():
                assert est == real, f"{e['cargo_id']} {leg}: window fully in the past but estimate != realized"

    print("  OK, P&L identity holds, realized delta = volume x price moves, past-only windows carry no surprise")

    print("\nOK")
