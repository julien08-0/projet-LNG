# ui/map.py
# Fleet Map: where every vessel is on a given day, what it is doing, and
# what it carries — read straight from the voyage plans of the contract
# book and the spot desk (core/voyage.py), so the map, the Gantt and the
# P&L can never disagree. One clock (the day slider) drives everything.

import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import math
import time
from datetime import datetime, timedelta

import streamlit as st
import pandas as pd
import plotly.graph_objects as go

from config import SIM_START_DATE, BASELINE_CLOSED_CHOKEPOINTS, LNG_ENERGY_DENSITY_MMBTU_PER_M3
from data.terminals import TERMINALS
from data.waypoints import CHOKEPOINTS
from core.voyage import vessel_position
from ui.book import contract_book, spot_book, vessel_jobs, book_marks
from ui.fleet_state import get_fleet
from ui.theme import (inject_theme, hero_metric, badge_html, fmt_musd, PAGE_BG, CHART_BG, VESSEL_PALETTE, BORDER,
                      TEXT_MUTED, TEXT_PRIMARY, SURFACE, STATUS_GOOD, STATUS_CRITICAL, STATUS_WARNING,
                      TERMINAL_LOAD_COLOR, TERMINAL_DISCHARGE_COLOR, MAP_LAND_COLOR, MAP_OCEAN_COLOR,
                      MAP_COAST_COLOR, MAP_COUNTRY_COLOR)

SIM_START = datetime.fromisoformat(SIM_START_DATE)
SHIP_GLYPH = "⛴"
LABEL_POSITION = {"ZEEBRUGGE": "middle left", "GATE-ROTTERDAM": "top right", "AL-ZOUR": "top left",
                  "RAS-LAFFAN": "bottom right"}


# ---------------------------------------------------------------------------
# Position along a plan
# ---------------------------------------------------------------------------

def _lon_delta(a, b):
    """Signed shortest longitude step — routes across the Pacific don't wrap the long way."""
    return (b - a + 180) % 360 - 180


def _along(waypoints, fraction):
    if fraction <= 0 or len(waypoints) < 2:
        return waypoints[0]
    if fraction >= 1:
        return waypoints[-1]
    seg = [math.hypot(waypoints[i + 1][0] - waypoints[i][0], _lon_delta(waypoints[i][1], waypoints[i + 1][1]))
           for i in range(len(waypoints) - 1)]
    target, cum = fraction * sum(seg), 0.0
    for i, s in enumerate(seg):
        if cum + s >= target:
            f = (target - cum) / s if s else 0.0
            lat = waypoints[i][0] + f * (waypoints[i + 1][0] - waypoints[i][0])
            lon = waypoints[i][1] + f * _lon_delta(waypoints[i][1], waypoints[i + 1][1])
            return [lat, (lon + 180) % 360 - 180]
        cum += s
    return waypoints[-1]


def _frac(t, a, b):
    span = (b - a).total_seconds()
    return 1.0 if span <= 0 else min(1.0, max(0.0, (t - a).total_seconds() / span))


def vessel_state(vessel, jobs, t, terminals_by_id):
    """Phase, position and LNG on board of a vessel at time t."""
    job = None
    for j in jobs:
        if j["plan"]["ballast_depart"] <= t:
            job = j
    if job is None:
        pos = vessel_position(vessel)
        lat, lon = pos["lat"], pos["lon"]
        nxt = jobs[0] if jobs else None
        return {"phase": "Idle", "lat": lat, "lon": lon, "on_board": 0.0, "job": None, "next": nxt}
    p = job["plan"]
    load, dest = terminals_by_id[p["load_terminal_id"]], terminals_by_id[p["dest_terminal_id"]]
    loaded, delivered = p["volume_loaded"], p["volume_delivered"]
    if t < p["load_start"]:
        pos, phase, vol = _along(p["ballast_route"]["waypoints"], _frac(t, p["ballast_depart"], p["load_start"])), "Ballast", 0.0
    elif t < p["load_end"]:
        pos, phase, vol = [load["lat"], load["lon"]], "Loading", loaded * _frac(t, p["load_start"], p["load_end"])
    elif t < p["arrival"]:
        f = _frac(t, p["load_end"], p["arrival"])
        laden_end = loaded - (loaded - delivered) * (p["laden_sea_days"] / max(p["laden_sea_days"] + p["wait_days"], 1e-9))
        pos, phase, vol = _along(p["laden_route"]["waypoints"], f), "Laden", loaded - (loaded - laden_end) * f
    elif t < p["discharge_start"]:
        pos, phase, vol = [dest["lat"] - 0.4, dest["lon"] - 0.4], "At anchor", delivered
    elif t < p["discharge_end"]:
        pos, phase, vol = [dest["lat"], dest["lon"]], "Discharging", delivered * (1 - _frac(t, p["discharge_start"], p["discharge_end"]))
    else:
        later = [j for j in jobs if j["plan"]["ballast_depart"] > t]
        return {"phase": "Idle", "lat": dest["lat"], "lon": dest["lon"], "on_board": 0.0, "job": job,
                "next": later[0] if later else None}
    return {"phase": phase, "lat": pos[0], "lon": pos[1], "on_board": vol, "job": job, "next": None}


# ---------------------------------------------------------------------------
# Drawing
# ---------------------------------------------------------------------------

def _legend_traces():
    """Key to the map's symbols — neutral grey: each vessel keeps its own color, the
    legend only explains line styles and markers. Empty traces, legend only."""
    def key(name, **style):
        return go.Scattergeo(lat=[None], lon=[None], name=name, hoverinfo="skip", showlegend=True, **style)
    return [
        key("Ballast (empty)", mode="lines", line=dict(color=TEXT_MUTED, width=2, dash="dot")),
        key("Laden", mode="lines", line=dict(color=TEXT_MUTED, width=2)),
        key("Loading terminal", mode="markers", marker=dict(symbol="square", size=9, color=TERMINAL_LOAD_COLOR)),
        key("Discharge terminal", mode="markers", marker=dict(symbol="circle", size=9, color=TERMINAL_DISCHARGE_COLOR)),
        key("Chokepoint closed (Red Sea)", mode="markers", marker=dict(symbol="x", size=11, color=STATUS_CRITICAL)),
    ]


def _map_figure(states, colors, terminals):
    traces = []
    for vid, s in states.items():
        if s["job"] is None or s["phase"] == "Idle":
            continue
        p = s["job"]["plan"]
        route = p["ballast_route"] if s["phase"] == "Ballast" else p["laden_route"]
        traces.append(go.Scattergeo(lat=[w[0] for w in route["waypoints"]], lon=[w[1] for w in route["waypoints"]],
                                    mode="lines", hoverinfo="skip", showlegend=False, opacity=0.6,
                                    line=dict(width=2, color=colors[vid], dash="dot" if s["phase"] == "Ballast" else "solid")))
    for t in terminals:
        is_load = t["type"] == "loading"
        traces.append(go.Scattergeo(
            lat=[t["lat"]], lon=[t["lon"]], mode="markers+text", showlegend=False,
            marker=dict(size=9, symbol="square" if is_load else "circle",
                        color=TERMINAL_LOAD_COLOR if is_load else TERMINAL_DISCHARGE_COLOR),
            text=[t["name"].replace(" LNG Terminal", "").replace(" Terminal", "")],
            textposition=LABEL_POSITION.get(t["id"], "top center"), textfont=dict(size=10, color=TEXT_MUTED),
            hovertemplate=f"<b>{t['name']}</b><br>{t['type']} · {t['berth_count']} berths · draft {t['max_draft_m']} m<extra></extra>"))
    for cp in BASELINE_CLOSED_CHOKEPOINTS:
        c = CHOKEPOINTS[cp]
        traces.append(go.Scattergeo(
            lat=[c["lat"]], lon=[c["lon"]], mode="markers+text", showlegend=False,
            marker=dict(size=12, symbol="x", color=STATUS_CRITICAL), text=["closed"], textposition="bottom center",
            textfont=dict(size=9, color=TEXT_MUTED),
            hovertemplate=f"<b>{c['name']}</b> closed in the base case — ships divert via the Cape<extra></extra>"))
    for vid, s in states.items():
        label = s["job"]["label"] if s["job"] and s["phase"] != "Idle" else "idle"
        hover = (f"<b>{vid}</b><br>{s['phase']} · {label}<br>"
                 f"On board {s['on_board']/1e6:,.2f}M mmBtu<extra></extra>")
        traces.append(go.Scattergeo(lat=[s["lat"]], lon=[s["lon"]], mode="markers", showlegend=False,
                                    marker=dict(size=26, color=colors[vid], opacity=0.25), hovertemplate=hover))
        traces.append(go.Scattergeo(lat=[s["lat"]], lon=[s["lon"]], mode="text", text=[SHIP_GLYPH], showlegend=False,
                                    textfont=dict(size=20, color=colors[vid]), hoverinfo="skip"))
    traces += _legend_traces()
    fig = go.Figure(traces)
    fig.update_layout(
        paper_bgcolor=PAGE_BG, height=560, margin=dict(l=0, r=0, t=0, b=0),
        showlegend=True, legend=dict(x=0.01, y=0.02, xanchor="left", yanchor="bottom", bgcolor="rgba(13,13,13,0.75)",
                                     bordercolor=BORDER, borderwidth=1, font=dict(color=TEXT_MUTED, size=11)),
        geo=dict(showland=True, landcolor=MAP_LAND_COLOR, showocean=True, oceancolor=MAP_OCEAN_COLOR,
                 showcoastlines=True, coastlinecolor=MAP_COAST_COLOR, showcountries=True,
                 countrycolor=MAP_COUNTRY_COLOR, bgcolor=CHART_BG, projection_type="natural earth"))
    return fig


PHASE_COLOR = {"Laden": TERMINAL_LOAD_COLOR, "Loading": TEXT_PRIMARY, "Discharging": TEXT_PRIMARY,
               "At anchor": STATUS_WARNING, "Ballast": TEXT_MUTED, "Idle": TEXT_MUTED}


def _vessel_card(vessel, color, s):
    capacity = vessel["capacity_m3"] * LNG_ENERGY_DENSITY_MMBTU_PER_M3
    fill = min(100.0, 100 * s["on_board"] / capacity)
    if s["job"] is not None and s["phase"] != "Idle":
        p = s["job"]["plan"]
        what = f"{s['job']['label']} · {p['load_terminal_id']} → {p['dest_terminal_id']}"
        when = f"arrives {p['arrival']:%d %b}" if s["phase"] in ("Ballast", "Loading", "Laden") else f"free {p['discharge_end']:%d %b}"
    elif s["next"] is not None:
        what, when = f"next: {s['next']['label']}", f"sails {s['next']['plan']['ballast_depart']:%d %b}"
    else:
        what, when = "no further voyage", ""
    st.markdown(
        f"<div style='background:{SURFACE};border:1px solid {BORDER};border-left:4px solid {color};"
        f"border-radius:8px;padding:8px 10px;margin-bottom:8px;'>"
        f"<div style='display:flex;justify-content:space-between;'><b style='color:{TEXT_PRIMARY};'>{vessel['id']}</b>"
        f"{badge_html(s['phase'], PHASE_COLOR[s['phase']])}</div>"
        f"<div style='color:{TEXT_MUTED};font-size:0.78rem;margin:3px 0 6px;'>{vessel['vessel_class']} · {what}"
        f"{' · ' + when if when else ''}</div>"
        f"<div style='background:{BORDER};border-radius:5px;height:8px;overflow:hidden;'>"
        f"<div style='background:{color};width:{fill:.0f}%;height:100%;'></div></div>"
        f"<div style='color:{TEXT_MUTED};font-size:0.72rem;margin-top:3px;'>{s['on_board']/1e6:,.2f}M mmBtu on board "
        f"({fill:.0f}%)</div></div>", unsafe_allow_html=True)


def _voyage_table(jobs_by_vessel, t):
    rows = []
    for vid, jobs in jobs_by_vessel.items():
        for j in jobs:
            p = j["plan"]
            if j["kind"] == "contract":
                m = j["entry"]["margin"]
                exp, real = m["net_margin_usd"], m["realized_net_margin_usd"]
            else:
                d = j["decision"]
                exp, real = d["expected_margin_usd"], d["realized_margin_usd"]
            status = "done" if t >= p["discharge_end"] else ("under way" if t >= p["ballast_depart"] else "planned")
            rows.append({"Voyage": j["label"], "Book": j["kind"], "Vessel": vid,
                         "Route": f"{p['load_terminal_id']} → {p['dest_terminal_id']}",
                         "Load": p["load_start"].strftime("%d %b"), "Arrive": p["arrival"].strftime("%d %b"),
                         "Status": status, "Margin at decision $M": round(exp / 1e6, 2),
                         "Realized $M": None if real is None else round(real / 1e6, 2), "_t": p["ballast_depart"]})
    df = pd.DataFrame(rows).sort_values("_t").drop(columns="_t")
    st.dataframe(df, hide_index=True, width="stretch")


# ---------------------------------------------------------------------------
# Page
# ---------------------------------------------------------------------------

def render_map():
    inject_theme()
    vessels = get_fleet()
    result, enriched = contract_book(vessels)
    spot = spot_book(vessels)
    jobs = vessel_jobs(enriched, spot["decisions"])
    terminals_by_id = {t["id"]: t for t in TERMINALS}

    st.markdown("<h1>LNG Scheduler &amp; Trading Desk</h1>", unsafe_allow_html=True)
    hero_slot = st.container()          # filled once the day is known (the slider sits below it)

    last_end = max((j["plan"]["discharge_end"] for js in jobs.values() for j in js), default=SIM_START)
    last_day = max(1, (last_end - SIM_START).days + 1)
    st.session_state.setdefault("fleet_playing", False)
    st.session_state.setdefault("fleet_day", 0)
    if st.session_state.fleet_playing:                     # advance before the slider is built
        st.session_state.fleet_day = min(st.session_state.fleet_day + 1, last_day)
        if st.session_state.fleet_day >= last_day:
            st.session_state.fleet_playing = False
    st.session_state.fleet_day = min(st.session_state.fleet_day, last_day)

    c_play, c_pause, c_slider = st.columns([1, 1, 8])
    if c_play.button("▶ Play", width="stretch"):
        st.session_state.fleet_playing = True
    if c_pause.button("⏸ Pause", width="stretch"):
        st.session_state.fleet_playing = False
    day = c_slider.slider("Day", 0, last_day, key="fleet_day", label_visibility="collapsed")
    t = SIM_START + timedelta(days=day)

    mark = book_marks(vessels, last_day + 1)[day]
    realized, unrealized = mark["realized"], mark["unrealized"]
    with hero_slot:
        hero_metric(f"Realized P&L (contracts + spot) — {t:%d %b %Y}", fmt_musd(realized, signed=realized != 0),
                    f"<i>Unrealized {fmt_musd(unrealized, signed=True)} on {mark['open']} open voyage"
                    f"{'s' if mark['open'] != 1 else ''} · book value {fmt_musd(realized + unrealized)} "
                    f"(realized + unrealized) · {mark['closed']} delivered</i>",
                    accent=None if realized == 0 else (STATUS_GOOD if realized > 0 else STATUS_CRITICAL),
                    help="Realized: voyages already discharged — prices fixed, the margin is made. "
                         "Unrealized: voyages committed but not yet discharged, revalued with that day's prices. "
                         "Book value = realized + unrealized.")

    colors = {v["id"]: VESSEL_PALETTE[i % len(VESSEL_PALETTE)] for i, v in enumerate(vessels)}
    states = {v["id"]: vessel_state(v, jobs.get(v["id"], []), t, terminals_by_id) for v in vessels}

    col_map, col_panel = st.columns([3, 1])
    with col_map:
        st.plotly_chart(_map_figure(states, colors, TERMINALS), width="stretch")
    with col_panel:
        for v in vessels:
            _vessel_card(v, colors[v["id"]], states[v["id"]])

    st.subheader("Voyages")
    _voyage_table(jobs, t)

    if st.session_state.fleet_playing:
        time.sleep(0.4)
        st.rerun()
