# ui/alerts.py
# Desk alerts on the contract book: only what is actually wrong with the
# plan — a contract that can't be lifted, two ships on one berth, a ship
# left idle at anchor for days. Normal features of a working plan (a day
# early for a window, a committed sale below market) are not alerts.
# Everything is read from the voyage plans already computed.

import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import streamlit as st
import pandas as pd

from core.constraints import berth_conflicts

SEVERITY_ICON = {"CRITICAL": "🔴", "WARNING": "🟠"}
SEVERITY_RANK = {"CRITICAL": 0, "WARNING": 1}
LONG_WAIT_DAYS = 3.0     # waiting a day or two for a delivery window is normal; longer is idle hire


def detect_alerts(result, enriched, terminals):
    alerts = []
    berths = {t["id"]: t["berth_count"] for t in terminals}

    for u in result["unassigned"]:
        alerts.append(("CRITICAL", u["cargo_id"], f"Unserved firm contract — {u['reason']}"))

    slots = []
    for e in enriched:
        if not e["feasible"]:
            continue
        p = e["margin"]["plan"]
        slots.append({"terminal_id": p["load_terminal_id"], "start": p["load_start"], "end": p["load_end"],
                      "label": e["cargo_id"]})
        slots.append({"terminal_id": p["dest_terminal_id"], "start": p["discharge_start"],
                      "end": p["discharge_end"], "label": e["cargo_id"]})
        if p["wait_days"] > LONG_WAIT_DAYS:
            alerts.append(("WARNING", e["cargo_id"],
                           f"{e['vessel_id']} waits {p['wait_days']:.1f} days at anchor off {p['dest_terminal_id']} "
                           f"before its delivery window"))

    for c in berth_conflicts(slots, berths):
        alerts.append(("CRITICAL", " & ".join(c["labels"]),
                       f"Berth conflict at {c['terminal_id']} on {c['at']:%d %b %H:%M}: more vessels than berths"))
    return [{"severity": s, "cargo": c, "message": m} for s, c, m in alerts]


def render_alerts_section(alerts):
    st.subheader("Alerts")
    if not alerts:
        st.success("No alerts: every contract is lifted, on time, without berth conflict.")
        return
    counts = {s: sum(1 for a in alerts if a["severity"] == s) for s in SEVERITY_RANK}
    st.caption(" · ".join(f"{SEVERITY_ICON[s]} {n} {s.lower()}" for s, n in counts.items() if n))
    df = pd.DataFrame([{"Level": f"{SEVERITY_ICON[a['severity']]} {a['severity'].title()}",
                        "Cargo": a["cargo"], "Message": a["message"]}
                       for a in sorted(alerts, key=lambda a: SEVERITY_RANK[a["severity"]])])
    st.dataframe(df, width="stretch", hide_index=True)
