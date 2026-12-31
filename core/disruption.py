# core/disruption.py
# Disruption scenarios — vessel delay, terminal outage, chokepoint closure —
# run through the same optimizer and P&L as the base case, so the impact is
# a dollar figure, not a qualitative "this is bad".
#
# Book value = sum of contract margins - non-delivery damages on any
# contract the scenario makes impossible to lift. Both runs price on the
# same decision date, so the delta is the disruption alone, never a market
# move.

import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from datetime import datetime, timedelta

from config import NON_DELIVERY_PENALTY_USD_MMBTU
from core.optimizer import schedule_contracts


def apply_vessel_delay_to_vessels(vessels, vessel_id, delay_hours):
    """Copy of `vessels` with vessel_id available delay_hours later."""
    return [{**v, "available_from": (datetime.fromisoformat(v["available_from"])
                                     + timedelta(hours=delay_hours)).isoformat(timespec="minutes")}
            if v["id"] == vessel_id else v for v in vessels]


def _run(cargoes, vessels, terminals, closed, outages, all_cargo_ids, volume_by_id):
    """The contract programme re-planned on day 0 under the scenario."""
    s = schedule_contracts(cargoes, vessels, terminals, closed, outages)
    by_cargo = {m["cargo_id"]: {"vessel_id": vid, "discharge_terminal": m["destination_id"], "margin": m}
                for vid, chain in s["chains"].items() for m in chain}
    unserved = [cid for cid in all_cargo_ids if cid not in by_cargo]
    margin = sum(e["margin"]["net_margin_usd"] for e in by_cargo.values())
    penalty = sum(volume_by_id[cid] * NON_DELIVERY_PENALTY_USD_MMBTU for cid in unserved)
    return {"by_cargo": by_cargo, "unserved": unserved, "margin_usd": margin, "penalty_usd": penalty,
            "book_value_usd": margin - penalty, "chains": s["chains"], "unassigned": s["unassigned"]}


def simulate_disruption_impact(cargoes, vessels, terminals, scenario_vessels=None,
                               scenario_closed_chokepoints=None, scenario_outages=None):
    """
    Base case vs scenario.
      scenario_vessels            : e.g. a delayed vessel (apply_vessel_delay_to_vessels)
      scenario_closed_chokepoints : the FULL closure set (None = base case)
      scenario_outages            : {terminal_id: [(start_iso, end_iso)]} terminals offline —
                                    loading/discharge waits for the berth, or the
                                    pairing becomes infeasible (core/voyage.py)
    A contract no vessel can lift any more counts as unserved: damages are owed.

    Returns {"baseline", "scenario", "delta_usd", "cargo_diffs"}.
    """
    ids = [c["id"] for c in cargoes]
    volume_by_id = {c["id"]: c["volume_mmbtu"] for c in cargoes}
    baseline = _run(cargoes, vessels, terminals, None, None, ids, volume_by_id)
    scenario = _run(cargoes, scenario_vessels if scenario_vessels is not None else vessels,
                    terminals, scenario_closed_chokepoints, scenario_outages, ids, volume_by_id)

    diffs = []
    for cid in ids:
        b, s = baseline["by_cargo"].get(cid), scenario["by_cargo"].get(cid)
        b_val = b["margin"]["net_margin_usd"] if b else -volume_by_id[cid] * NON_DELIVERY_PENALTY_USD_MMBTU
        s_val = s["margin"]["net_margin_usd"] if s else -volume_by_id[cid] * NON_DELIVERY_PENALTY_USD_MMBTU
        changed = (b is None) != (s is None) or bool(b and s and (
            b["vessel_id"] != s["vessel_id"] or b["discharge_terminal"] != s["discharge_terminal"]
            or abs(s_val - b_val) > 1))
        diffs.append({
            "cargo_id":             cid,
            "baseline_vessel":      b["vessel_id"] if b else None,
            "baseline_destination": b["discharge_terminal"] if b else None,
            "baseline_value_usd":   b_val,
            "scenario_vessel":      s["vessel_id"] if s else None,
            "scenario_destination": s["discharge_terminal"] if s else None,
            "scenario_via":         s["margin"]["via"] if s else None,
            "scenario_value_usd":   s_val,
            "delta_usd":            s_val - b_val,
            "changed":              changed,
        })
    return {"baseline": baseline, "scenario": scenario,
            "delta_usd": scenario["book_value_usd"] - baseline["book_value_usd"], "cargo_diffs": diffs}


# ---------------------------------------------------------------------------
# Self-test
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    from data.vessels   import VESSELS
    from data.cargoes   import CARGOES
    from data.terminals import TERMINALS
    from config import BASELINE_CLOSED_CHOKEPOINTS

    print("=== core/disruption.py ===")

    def report(name, impact):
        print(f"\n-- {name} --")
        print(f"  book value ${impact['baseline']['book_value_usd']/1e6:,.2f}M -> "
              f"${impact['scenario']['book_value_usd']/1e6:,.2f}M  (delta ${impact['delta_usd']/1e6:+,.2f}M)")
        for d in impact["cargo_diffs"]:
            if d["changed"]:
                print(f"  {d['cargo_id']}: {d['baseline_vessel']}->{d['baseline_destination']}  =>  "
                      f"{d['scenario_vessel']}->{d['scenario_destination']} via {d['scenario_via']}  "
                      f"{d['delta_usd']/1e6:+.2f}M")
        assert abs(sum(d["delta_usd"] for d in impact["cargo_diffs"]) - impact["delta_usd"]) < 2

    none = simulate_disruption_impact(CARGOES, VESSELS, TERMINALS)
    assert none["delta_usd"] == 0 and not any(d["changed"] for d in none["cargo_diffs"])

    report("VESSEL-TFDE-02 delayed 72h (the re-plan absorbs it: no cost)",
           simulate_disruption_impact(CARGOES, VESSELS, TERMINALS,
                                      scenario_vessels=apply_vessel_delay_to_vessels(VESSELS, "VESSEL-TFDE-02", 72)))

    impact = simulate_disruption_impact(CARGOES, VESSELS, TERMINALS,
                                        scenario_outages={"FUTTSU": [("2025-03-20T00:00", "2025-04-05T00:00")]})
    report("Futtsu offline 20 Mar - 5 Apr (cargoes wait for the berth)", impact)

    impact = simulate_disruption_impact(CARGOES, VESSELS, TERMINALS,
                                        scenario_outages={"RAS-LAFFAN": [("2025-03-01T00:00", "2025-03-05T00:00")]})
    report("Ras Laffan offline 1-5 Mar (C01 laycan lost, C03 loads on the last laycan day)", impact)
    assert "LNG-C01" in impact["scenario"]["unserved"] and "LNG-C03" not in impact["scenario"]["unserved"]

    base = set(BASELINE_CLOSED_CHOKEPOINTS)
    panama = simulate_disruption_impact(CARGOES, VESSELS, TERMINALS, scenario_closed_chokepoints=base | {"PANAMA"})
    report("Panama closed", panama)
    assert panama["delta_usd"] < 0

    hormuz = simulate_disruption_impact(CARGOES, VESSELS, TERMINALS, scenario_closed_chokepoints=base | {"HORMUZ"})
    report("Hormuz closed", hormuz)
    assert set(hormuz["scenario"]["unserved"]) >= {"LNG-C01", "LNG-C04"}

    reopened = simulate_disruption_impact(CARGOES, VESSELS, TERMINALS, scenario_closed_chokepoints=set())
    report("Red Sea reopens (Suez open again)", reopened)
    assert reopened["delta_usd"] >= 0, "reopening a lane only adds options: it can't make the book worse"
    print("\nOK")
