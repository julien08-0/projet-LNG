# core/pnl.py
# Contract P&L: net margin of one (cargo, vessel, destination), and the
# economic destination choice for uncommitted cargoes.
#
#   net margin = sale price x volume delivered      (boil-off never reaches the buyer)
#              - purchase price x volume loaded
#              - shipping (hire + bunkers + canal tolls + port costs, core/voyage.py)
#
# Two figures per cargo:
#   net_margin_usd          : on the decision date (config.SIM_START_DATE) —
#                             each leg at its forward / known price that day.
#   realized_net_margin_usd : the same legs at what they actually paid
#                             (final settlements, full averages, price on arrival).
# The vessel (core/optimizer.py) and the destination are chosen on the
# decision figure only — the realized one is the backtest.
#
# Margin attribution (decision time): a term supply contract bought below
# the market is worth money whatever the desk does with the cargo. So
#   supply contract value = (market FOB price - contract purchase price) x volume loaded
#   trading margin        = net margin - supply contract value
# The market FOB price is the netback from the loading port's natural
# outlet (core/netback.py). The trading margin is what the desk's own
# decisions (destination, vessel, timing) add on top — usually thin.

import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from config import SIM_START_DATE, SUPPLY_PRICING_BY_TERMINAL, TERMINAL_MARKET
from core.voyage import plan_contract_voyage
from core.pricing import price_leg, hub_sale_formula
from core.netback import fob_market_price


def sale_formula_for(cargo, destination_id):
    """The cargo's own sale formula, or the destination hub on arrival."""
    if "sale_pricing" in cargo:
        return cargo["sale_pricing"]
    return hub_sale_formula(destination_id)


def purchase_formula_for(cargo):
    return cargo.get("purchase_pricing", SUPPLY_PRICING_BY_TERMINAL[cargo["loading_terminal"]])


def calculate_cargo_margin(cargo, vessel, destination_terminal, terminals_by_id,
                           closed_chokepoints=None, outages=None, as_of=SIM_START_DATE, laden_via=None):
    """
    Full P&L for delivering `cargo` with `vessel` to `destination_terminal`.

    vessel: its current_lat/lon and available_from are where and when it
    starts this voyage (core/optimizer.vessel_at for a later voyage).
    laden_via forces the sea lane (a voyage already decided); otherwise
    every open sea lane is priced and the most profitable kept: with a fixed
    delivery window, the long way round can beat a canal (no toll, and the
    days saved would only be spent at anchor).

    Returns {"feasible": False, "reason", "destination_id"} or the full
    breakdown: prices (estimate + realized), volumes, costs, margins,
    price exposures, the voyage plan and the lanes compared.
    """
    dest_id = destination_terminal["id"]
    if "sale_pricing" not in cargo and dest_id not in TERMINAL_MARKET:
        return {"feasible": False, "reason": f"{dest_id} has no hub price to sell at", "destination_id": dest_id}

    plan = plan_contract_voyage(cargo, vessel, destination_terminal, terminals_by_id, closed_chokepoints, outages,
                                laden_via)
    if not plan["feasible"]:
        return {"feasible": False, "reason": plan["reason"], "destination_id": dest_id}
    results = [_price_voyage(cargo, plan, dest_id, closed_chokepoints, as_of)]
    for via in ([] if laden_via else plan["laden_options"][1:]):
        alt = plan_contract_voyage(cargo, vessel, destination_terminal, terminals_by_id, closed_chokepoints,
                                   outages, laden_via=via)
        if alt["feasible"]:
            results.append(_price_voyage(cargo, alt, dest_id, closed_chokepoints, as_of))
    best = max(results, key=lambda r: r["net_margin_usd"])
    best["routes_compared"] = [{"via": r["via"], "net_margin_usd": r["net_margin_usd"]} for r in results]
    return best


def _price_voyage(cargo, plan, dest_id, closed_chokepoints, as_of):
    """Prices, margins and exposures of one feasible voyage plan."""
    arrival = plan["discharge_start"]
    sale = price_leg(sale_formula_for(cargo, dest_id), cargo, arrival, as_of)
    purchase = price_leg(purchase_formula_for(cargo), cargo, arrival, as_of)

    loaded, delivered = plan["volume_loaded"], plan["volume_delivered"]

    def margin(sale_price, purchase_price):
        return delivered * sale_price - loaded * purchase_price - plan["shipping_usd"]

    net = margin(sale["estimate"], purchase["estimate"])
    realized = None
    if sale["realized"] is not None and purchase["realized"] is not None:
        realized = round(margin(sale["realized"], purchase["realized"]), 0)

    fob = fob_market_price(cargo["loading_terminal"], as_of, closed_chokepoints)
    supply_value = None if fob is None else (fob - purchase["estimate"]) * loaded

    # $ change in this cargo's margin per $1 move of each open index contract.
    exposure = ([{**e, "volume": delivered * e["weight"], "leg": "sale"} for e in sale["exposure"]] +
                [{**e, "volume": -loaded * e["weight"], "leg": "purchase"} for e in purchase["exposure"]])

    return {
        "feasible":                 True,
        "destination_id":           dest_id,
        "via":                      plan["laden_route"]["via"],
        "arrival_date":             arrival.date().isoformat(),
        "sale_formula":             sale["text"],
        "sale_basis":               sale["basis"],
        "sale_status":              sale["status"],
        "sale_price":               sale["estimate"],
        "sale_price_realized":      sale["realized"],
        "purchase_formula":         purchase["text"],
        "purchase_basis":           purchase["basis"],
        "purchase_status":          purchase["status"],
        "purchase_price":           purchase["estimate"],
        "purchase_price_realized":  purchase["realized"],
        "volume_loaded":            loaded,
        "volume_delivered":         delivered,
        "boiloff_mmbtu":            plan["boiloff_mmbtu"],
        "revenue_usd":              round(delivered * sale["estimate"], 0),
        "purchase_cost_usd":        round(loaded * purchase["estimate"], 0),
        "hire_usd":                 plan["hire_usd"],
        "fuel_usd":                 plan["fuel_usd"],
        "canal_usd":                plan["canal_usd"],
        "port_usd":                 plan["port_usd"],
        "shipping_usd":             plan["shipping_usd"],
        "boiloff_value_usd":        round(plan["boiloff_mmbtu"] * sale["estimate"], 0),
        "net_margin_usd":           round(net, 0),
        "margin_usd_mmbtu":         round(net / delivered, 3),
        "realized_net_margin_usd":  realized,
        "fob_market_price":         fob,
        "supply_value_usd":         None if supply_value is None else round(supply_value, 0),
        "trading_margin_usd":       None if supply_value is None else round(net - supply_value, 0),
        "exposure":                 exposure,
        "plan":                     plan,
    }


def best_destination_for_cargo(cargo, vessel, terminals_by_id, closed_chokepoints=None, outages=None,
                               as_of=SIM_START_DATE):
    """
    Price every candidate destination ([discharge_terminal] for a committed
    cargo, possible_destinations otherwise) and rank the feasible ones by
    decision-time net margin.

    Returns {"chosen", "candidates" (sorted, best first), "infeasible"}.
    """
    candidate_ids = [cargo["discharge_terminal"]] if cargo.get("discharge_terminal") else cargo["possible_destinations"]
    results = [calculate_cargo_margin(cargo, vessel, terminals_by_id[d], terminals_by_id, closed_chokepoints, outages,
                                      as_of) for d in candidate_ids]
    feasible = sorted((r for r in results if r["feasible"]), key=lambda r: r["net_margin_usd"], reverse=True)
    return {"cargo_id": cargo["id"], "vessel_id": vessel["id"],
            "chosen": feasible[0] if feasible else None,
            "candidates": feasible,
            "infeasible": [r for r in results if not r["feasible"]]}


def format_decision_text(cargo_id, result):
    """Plain-text explanation of a destination decision."""
    if result["chosen"] is None:
        return f"{cargo_id} -> NO FEASIBLE DESTINATION"
    best = result["candidates"][0]
    lines = [f"{cargo_id} -> {best['destination_id']} (via {best['via']})"]
    for c in result["candidates"]:
        lines.append(f"  {c['destination_id']:<15} sell {c['sale_basis']:<11} ${c['sale_price']:.2f}  "
                     f"shipping ${c['shipping_usd']/1e6:.2f}M  margin {c['net_margin_usd']/1e6:+.2f}M$ "
                     f"({c['margin_usd_mmbtu']:+.2f} $/mmBtu)")
    if len(result["candidates"]) > 1:
        second = result["candidates"][1]
        lines.append(f"Decision: {best['destination_id']} "
                     f"(+{(best['net_margin_usd'] - second['net_margin_usd'])/1e6:.2f}M$ vs {second['destination_id']})")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Self-test
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    from datetime import date
    from data.cargoes   import CARGOES
    from data.vessels   import VESSELS
    from data.terminals import TERMINALS
    from core.desk      import run_desk

    print("=== core/pnl.py ===")
    terminals_by_id = {t["id"]: t for t in TERMINALS}
    cargoes_by_id = {c["id"]: c for c in CARGOES}
    vessels_by_id = {v["id"]: v for v in VESSELS}

    desk = run_desk(VESSELS, CARGOES, TERMINALS, spot=False)
    enriched = desk["contracts"]

    for e in enriched:
        cargo = cargoes_by_id[e["cargo_id"]]
        if cargo["discharge_terminal"] is None:
            print(f"\n-- Destination decision, {e['cargo_id']} on {e['vessel_id']} --")
            print(format_decision_text(e["cargo_id"], {"chosen": e["margin"], "candidates": e["candidates"]}))

    print("\n-- Lane choice: Red Sea reopened, C01 has a fixed Apr 1-7 window --")
    alt = calculate_cargo_margin(cargoes_by_id["LNG-C01"], vessels_by_id["VESSEL-QF-01"], terminals_by_id["ZEEBRUGGE"],
                                 terminals_by_id, closed_chokepoints=set())
    for r in alt["routes_compared"]:
        print(f"  via {r['via']:<18} ${r['net_margin_usd']/1e6:,.2f}M")
    assert alt["net_margin_usd"] == max(r["net_margin_usd"] for r in alt["routes_compared"]), "best lane kept"
    print(f"  kept: {alt['via']} (a reliquefying Q-Flex buys all its propulsion fuel, so fewer sea miles "
          f"can outweigh the toll even if the days saved are spent at anchor)")

    print("\n-- Book: decision vs realized --")
    total, total_real = 0.0, 0.0
    for e in enriched:
        assert e["feasible"], f"{e['cargo_id']} infeasible"
        m = e["margin"]
        cargo = cargoes_by_id[e["cargo_id"]]
        total += m["net_margin_usd"]
        total_real += m["realized_net_margin_usd"]
        print(f"  {e['cargo_id']} {e['vessel_id']:<15} -> {m['destination_id']:<15} via {m['via']:<18} "
              f"arrival {m['arrival_date']}")
        print(f"     buy  {m['purchase_formula']:<48} {m['purchase_basis']:<22} {m['purchase_status']:<12} "
              f"${m['purchase_price']:.3f} -> ${m['purchase_price_realized']:.3f}")
        print(f"     sell {m['sale_formula']:<48} {m['sale_basis']:<22} {m['sale_status']:<12} "
              f"${m['sale_price']:.3f} -> ${m['sale_price_realized']:.3f}")
        print(f"     margin ${m['net_margin_usd']/1e6:,.2f}M ({m['margin_usd_mmbtu']:.2f} $/mmBtu) "
              f"-> realized ${m['realized_net_margin_usd']/1e6:,.2f}M")
        print(f"     = supply contract value ${m['supply_value_usd']/1e6:,.2f}M (market FOB ${m['fob_market_price']:.2f}) "
              f"+ trading margin ${m['trading_margin_usd']/1e6:,.2f}M")
        assert abs(m["supply_value_usd"] + m["trading_margin_usd"] - m["net_margin_usd"]) <= 2

        identity = m["revenue_usd"] - m["purchase_cost_usd"] - m["shipping_usd"]
        assert abs(identity - m["net_margin_usd"]) <= 2, "P&L lines don't add up"
        d_sale = m["sale_price_realized"] - m["sale_price"]
        d_buy = m["purchase_price_realized"] - m["purchase_price"]
        expected_delta = m["volume_delivered"] * d_sale - m["volume_loaded"] * d_buy
        assert abs((m["realized_net_margin_usd"] - m["net_margin_usd"]) - expected_delta) <= 2
        for leg in ("sale", "purchase"):
            if m[f"{leg}_status"] in ("settled", "known"):
                assert m[f"{leg}_price"] == m[f"{leg}_price_realized"], f"{e['cargo_id']} {leg} known but moved"
        # exposure explains the decision-vs-realized gap for traded legs
        for x in m["exposure"]:
            assert x["contract"] >= date(2025, 3, 1)
    print(f"\n  Book: ${total/1e6:,.1f}M at decision -> ${total_real/1e6:,.1f}M realized")
    print("  OK: P&L identity, realized delta = volume x price moves, known legs carry no surprise")

    print("\n-- Kuwait is not a hub market: an open cargo can't be sold there --")
    r = calculate_cargo_margin(cargoes_by_id["LNG-C04"], vessels_by_id["VESSEL-QM-01"],
                               terminals_by_id["AL-ZOUR"], terminals_by_id)
    assert not r["feasible"]
    print(f"  {r['reason']}")
    print("\nOK")
