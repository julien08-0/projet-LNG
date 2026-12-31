# ui/disruption.py
# Scenario desk: break something — a vessel, a terminal, a chokepoint —
# and see what it costs the book in dollars, after the optimizer has
# re-scheduled the fleet around it. Logic in core/disruption.py.

import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from datetime import date, datetime, time

import streamlit as st
import pandas as pd

from config import BASELINE_CLOSED_CHOKEPOINTS, NON_DELIVERY_PENALTY_USD_MMBTU
from data.cargoes   import CARGOES
from data.terminals import TERMINALS
from data.waypoints import CHOKEPOINTS
from core.disruption import simulate_disruption_impact, apply_vessel_delay_to_vessels
from ui.fleet_state import get_fleet
from ui.theme import inject_theme, hero_metric, fmt_musd, STATUS_GOOD, STATUS_CRITICAL, TEXT_MUTED

CHOKEPOINT_NAMES = {k: v["name"] for k, v in CHOKEPOINTS.items() if v.get("closeable")}


@st.cache_data(show_spinner="Re-optimizing the fleet under the scenario…")
def _impact(vessels, scenario_vessels, closed, outages):
    return simulate_disruption_impact(
        CARGOES, vessels, TERMINALS, scenario_vessels=scenario_vessels,
        scenario_closed_chokepoints=None if closed is None else set(closed), scenario_outages=outages)


def _scenario_inputs(fleet):
    kind = st.radio("Scenario", ["Chokepoint", "Vessel delay", "Terminal outage"], horizontal=True)
    if kind == "Vessel delay":
        c1, c2 = st.columns(2)
        vid = c1.selectbox("Vessel", [v["id"] for v in fleet])
        hours = c2.slider("Delay (hours)", 12, 240, 72, step=12)
        return f"{vid} delayed {hours}h", apply_vessel_delay_to_vessels(fleet, vid, hours), None, None
    if kind == "Terminal outage":
        c1, c2, c3 = st.columns(3)
        tid = c1.selectbox("Terminal", [t["id"] for t in TERMINALS],
                           format_func=lambda t: next(x["name"] for x in TERMINALS if x["id"] == t))
        start = c2.date_input("Offline from", value=date(2025, 3, 1))
        end = c3.date_input("Back online", value=date(2025, 3, 8))
        if end <= start:
            st.warning("The outage must end after it starts.")
            return None
        window = (datetime.combine(start, time()).isoformat(timespec="minutes"),
                  datetime.combine(end, time()).isoformat(timespec="minutes"))
        return f"{tid} offline {start:%d %b} → {end:%d %b}", None, None, {tid: [window]}

    base = set(BASELINE_CLOSED_CHOKEPOINTS)
    closed = st.multiselect(
        "Closed chokepoints", list(CHOKEPOINT_NAMES), default=sorted(base), format_func=CHOKEPOINT_NAMES.get,
        help="The base case already has Bab-el-Mandeb closed (Red Sea attacks, 2024-25): Qatar → Europe "
             "goes round the Cape. Remove it to price a reopening; add Hormuz or Panama to price a closure.")
    if set(closed) == base:
        st.info("This is the base case — add or remove a chokepoint to build a scenario.")
        return None
    label = ("Closed: " + ", ".join(CHOKEPOINT_NAMES[c] for c in closed)) if closed else "All chokepoints open"
    return label, None, tuple(sorted(closed)), None


def render_disruption():
    inject_theme()
    st.title("Disruption Scenarios")
    st.caption("Each scenario re-runs the MILP and the P&L on the same decision date, so the delta is the "
               f"disruption alone. A contract no vessel can lift any more costs ${NON_DELIVERY_PENALTY_USD_MMBTU:.2f}"
               "/mmBtu in non-delivery damages.")
    fleet = get_fleet()
    inputs = _scenario_inputs(fleet)
    if inputs is None:
        return
    label, scenario_vessels, closed, outages = inputs
    impact = _impact(fleet, scenario_vessels, closed, outages)

    delta = impact["delta_usd"]
    hero_metric(f"Book value impact — {label}", fmt_musd(delta, signed=True),
                f"{fmt_musd(impact['baseline']['book_value_usd'])} → {fmt_musd(impact['scenario']['book_value_usd'])}",
                accent=STATUS_CRITICAL if delta < -1 else (STATUS_GOOD if delta > 1 else None))

    lost = [d for d in impact["cargo_diffs"] if d["baseline_vessel"] and not d["scenario_vessel"]]
    for d in lost:
        reason = next((u["reason"] for u in impact["scenario"]["unassigned"] if u["cargo_id"] == d["cargo_id"]), "")
        own = [r for r in reason.split(" | ") if d["baseline_vessel"] in r]     # why its own vessel can't any more
        reason = own[0].split("— ")[-1] if own else reason
        st.error(f"🔴 **{d['cargo_id']}** can no longer be lifted — {reason}. "
                 f"Damages {fmt_musd(-d['scenario_value_usd'])}.")

    changed = [d for d in impact["cargo_diffs"] if d["changed"]]
    if not changed:
        st.success("No cargo is affected: the fleet absorbs this scenario without changing the schedule.")
        return
    rows = [{
        "Cargo":       d["cargo_id"],
        "Base":        f"{d['baseline_vessel'] or '—'} → {d['baseline_destination'] or 'unserved'}",
        "Scenario":    f"{d['scenario_vessel'] or '—'} → {d['scenario_destination'] or 'unserved'}",
        "Route":       d["scenario_via"] or "—",
        "Base $M":     round(d["baseline_value_usd"] / 1e6, 2),
        "Scenario $M": round(d["scenario_value_usd"] / 1e6, 2),
        "Δ $M":        round(d["delta_usd"] / 1e6, 2),
    } for d in changed]
    st.subheader("What changes")
    st.dataframe(pd.DataFrame(rows), width="stretch", hide_index=True)
    st.caption("A re-assignment can raise one cargo's margin (e.g. a closer ship freed up) while another "
               "contract is lost — the book total is what the desk reports.")
