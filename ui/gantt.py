# ui/gantt.py
# Fleet schedule: one row per vessel, every voyage split into its phases —
# ballast, loading, laden, waiting at anchor, discharge — straight from the
# voyage plans (core/voyage.py), so it can't disagree with the P&L or the map.

import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import streamlit as st
import plotly.graph_objects as go

from ui.theme import chart_layout, TEXT_MUTED, ACCENT, STATUS_WARNING, PAGE_BG, SPOT_COLOR

# A spot voyage's laden leg takes SPOT_COLOR instead of ACCENT: the one
# visual difference between a contract cargo and a spot trade.
PHASES = [  # (legend label, start key, end key, color)
    ("Ballast",            "ballast_depart",  "load_start",      "#3a3d48"),
    ("At berth",           "load_start",      "load_end",        TEXT_MUTED),
    ("Laden",              "load_end",        "arrival",         ACCENT),
    ("Waiting at anchor",  "arrival",         "discharge_start", STATUS_WARNING),
    ("At berth",           "discharge_start", "discharge_end",   TEXT_MUTED),
]


def render_gantt_chart(jobs_by_vessel, vessels):
    fig = go.Figure()
    shown = set()
    order = [v["id"] for v in vessels]
    for vid in order:
        for job in jobs_by_vessel.get(vid, []):
            p = job["plan"]
            for label, a, b, color in PHASES:
                if label == "Laden" and job.get("kind") == "spot":
                    label, color = "Laden — spot", SPOT_COLOR
                elif label == "Laden":
                    label = "Laden — contract"
                start, end = p[a], p[b]
                if (end - start).total_seconds() <= 0:
                    continue
                fig.add_trace(go.Bar(
                    x=[(end - start).total_seconds() * 1000], base=[start], y=[vid], orientation="h",
                    marker=dict(color=color, line=dict(color=PAGE_BG, width=2)),
                    name=label, legendgroup=label, showlegend=label not in shown,
                    hovertemplate=(f"<b>{vid} · {job['label']}</b><br>{'Loading' if a == 'load_start' else 'Discharge' if a == 'discharge_start' else label}: "
                                   f"{start:%d %b %H:%M} → {end:%d %b %H:%M}<br>"
                                   f"{p['load_terminal_id']} → {p['dest_terminal_id']}<extra></extra>"),
                ))
                shown.add(label)
            mid = p["load_end"] + (p["arrival"] - p["load_end"]) / 2
            fig.add_annotation(x=mid, y=vid, text=job["label"], showarrow=False,
                               font=dict(size=10, color="#ffffff"))
    chart_layout(fig, height=90 + 46 * len(order))
    fig.update_layout(barmode="overlay", bargap=0.45)
    fig.update_xaxes(type="date")
    fig.update_yaxes(categoryorder="array", categoryarray=list(reversed(order)))
    st.plotly_chart(fig, width="stretch")
