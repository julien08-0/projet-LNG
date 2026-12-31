# ui/spot.py
# Spot desk backtest. Every morning the desk re-plans the whole fleet: the
# contract programme still to lift AND the spot cargoes on offer to the
# ships that are free (core/desk.py). A spot voyage is taken when it adds
# value to the whole book — the ship can still make its next contract, or
# another ship takes that contract — by at least a hurdle. Every decision
# only uses prices known on its dispatch date; realized P&L uses the
# settlements that followed.

import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import streamlit as st
import pandas as pd
import plotly.graph_objects as go

from config import SIM_START_DATE, SPOT_HORIZON_DAYS, FOB_NETBACK_REFERENCE
from core.netback import arb_monitor
from ui.book import desk_run, contracts_only_run
from ui.fleet_state import get_fleet
from ui.theme import (inject_theme, hero_metric, compact_metric, chart_layout, fmt_musd,
                      INDEX_COLOR, LONG_COLOR, SHORT_COLOR, TEXT_MUTED, BORDER, STATUS_GOOD, STATUS_CRITICAL)

ARB_PAIRS = {"SABINE-PASS": ("US Gulf (Sabine Pass)", LONG_COLOR), "RAS-LAFFAN": ("Qatar (Ras Laffan)", SHORT_COLOR)}


@st.cache_data(show_spinner="Computing daily netbacks…")
def _arb(n_days):
    mon = arb_monitor(SIM_START_DATE, n_days)
    series = {}
    for load_id in FOB_NETBACK_REFERENCE:
        asia, europe = mon[load_id]["FUTTSU"], mon[load_id]["GATE-ROTTERDAM"]
        series[load_id] = [None if a is None or b is None else a["netback"] - b["netback"] for a, b in zip(asia, europe)]
    return mon["dates"], series


def _hub_chart(spot):
    fig = go.Figure()
    for idx in ("JKM", "TTF", "HH"):
        path = spot["price_paths"].get(idx)
        if path is None:
            continue
        fig.add_trace(go.Scatter(x=spot["price_dates"], y=path, name=idx, mode="lines",
                                 line=dict(color=INDEX_COLOR[idx], width=2, dash="dot" if idx == "HH" else "solid"),
                                 hovertemplate=f"{idx} %{{y:.2f}} $/mmBtu<extra></extra>"))
        fig.add_annotation(x=spot["price_dates"][-1], y=path[-1], text=idx, xanchor="left", showarrow=False,
                           font=dict(color=TEXT_MUTED, size=11))
    chart_layout(fig, height=300, y_title="$/mmBtu (front month)")
    fig.update_layout(hovermode="x unified", margin=dict(r=40))
    st.plotly_chart(fig, width="stretch")


def _arb_chart(dates, series, decisions):
    fig = go.Figure()
    fig.add_hline(y=0, line=dict(color=BORDER, width=1))
    for load_id, values in series.items():
        name, color = ARB_PAIRS[load_id]
        fig.add_trace(go.Scatter(x=dates, y=values, name=name, mode="lines", line=dict(color=color, width=2),
                                 hovertemplate=f"{name}: %{{y:+.2f}} $/mmBtu<extra></extra>"))
    for d in decisions:
        fig.add_vline(x=d["dispatch_date"], line=dict(color=TEXT_MUTED, width=1, dash="dot"))
    chart_layout(fig, height=300, y_title="Asia − Europe netback, $/mmBtu")
    fig.update_layout(hovermode="x unified")
    st.plotly_chart(fig, width="stretch")


def _blotter(decisions):
    rows = []
    for d in decisions:
        p = d["plan"]
        rows.append({
            "Dispatch":       d["dispatch_date"].strftime("%d %b"),
            "Vessel":         d["vessel_id"],
            "Route":          f"{d['load_terminal_id']} → {d['discharge_terminal_id']}",
            "Via":            d["via"],
            "Load":           p["load_start"].strftime("%d %b"),
            "Arrive":         p["arrival"].strftime("%d %b"),
            "Buy FOB $":      round(d["fob_price"], 2),
            "Sell basis":     d["sale_basis"],
            "Sell exp. $":    round(d["expected_sale_price"], 2),
            "Sell real. $":   round(d["realized_sale_price"], 2) if d["settled"] else None,
            "Exp. $M":        round(d["expected_margin_usd"] / 1e6, 2),
            "Book uplift $M": round(d["book_uplift_usd"] / 1e6, 2),
            "Back for":       d["back_for"] or "—",
            "Real. $M":       round(d["realized_margin_usd"] / 1e6, 2) if d["settled"] else None,
            "Status":         {"gain": "Gain", "loss": "Loss"}.get(d["outcome"], "Open at day 90"),
        })
    st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")


def render_spot():
    inject_theme()
    st.title("Spot Desk — Backtest")
    fleet = get_fleet()
    desk, alone = desk_run(fleet), contracts_only_run(fleet)
    spot = desk["spot"]
    s, decisions = spot["summary"], spot["decisions"]

    def realized(run):
        return (sum(e["margin"]["realized_net_margin_usd"] for e in run["contracts"] if e["feasible"])
                + sum(d["realized_margin_usd"] for d in run["spot"]["decisions"]) - run["penalty_usd"])

    value = realized(desk) - realized(alone)
    uplift = sum(d["book_uplift_usd"] for d in decisions)
    hero_metric("Value of the spot desk (realized)", fmt_musd(value, signed=True),
                f"Contracts + spot {fmt_musd(realized(desk))} vs the contract programme alone "
                f"{fmt_musd(realized(alone))} · expected at dispatch {fmt_musd(uplift, signed=True)}",
                accent=STATUS_GOOD if value > 0 else STATUS_CRITICAL,
                help="Both runs lift every contract. The difference is what trading the free ships on the spot "
                     "market earned, after its knock-on effects on the contract programme (other ships, other "
                     "ballast legs), at the prices that actually settled.")
    cols = st.columns(5)
    with cols[0]: compact_metric("Voyages dispatched", f"{s['voyage_count']}")
    with cols[1]: compact_metric("Between two contracts", f"{sum(1 for d in decisions if d['back_for'])}")
    with cols[2]: compact_metric("Markets sold into", f"{len({d['discharge_terminal_id'] for d in decisions})}")
    with cols[3]: compact_metric("Settled · gain / loss", f"{s['settled_count']} · {s['wins']} / {s['losses']}")
    with cols[4]: compact_metric("Spot P&L to delivery",
                                 fmt_musd(sum(d["realized_margin_usd"] for d in decisions), signed=True))
    if not decisions:
        st.info("No spot trade cleared the hurdle over the horizon.")
        return

    st.subheader("Trade blotter")
    _blotter(decisions)

    st.subheader("Inter-basin arbitrage")
    dates, series = _arb(SPOT_HORIZON_DAYS)
    _arb_chart(dates, series, decisions)

    st.subheader("Hub prices")
    _hub_chart(spot)
