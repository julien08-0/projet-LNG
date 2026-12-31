# ui/risk.py
# Market risk of the contract book on the decision date: where the open
# price exposure sits (index × contract month), how much it could lose
# (historical VaR / ES, no look-ahead), and — with hindsight — which price
# moves explain the gap between the margin at decision and the realized one.

import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import streamlit as st
import pandas as pd
import plotly.graph_objects as go

from config import SIM_START_DATE
from core.risk import exposure_ladder, contract_positions, historical_var, stress_tests, pnl_attribution
from ui.book import contract_book
from ui.fleet_state import get_fleet
from ui.theme import (inject_theme, hero_metric, compact_metric, chart_layout, fmt_musd,
                      INDEX_COLOR, LONG_COLOR, SHORT_COLOR, TEXT_MUTED, TEXT_PRIMARY, BORDER, STATUS_CRITICAL)


def _ladder_chart(rows):
    labels = [f"{r['index']} {r['contract']:%b-%y}" for r in rows]
    fig = go.Figure(go.Bar(
        x=labels, y=[r["delta"] / 1e6 for r in rows],
        marker=dict(color=[LONG_COLOR if r["delta"] >= 0 else SHORT_COLOR for r in rows],
                    line=dict(color="#0d0d0d", width=2)),
        customdata=[", ".join(r["cargoes"]) for r in rows],
        hovertemplate="<b>%{x}</b><br>%{y:+.2f} M mmBtu<br>%{customdata}<extra></extra>"))
    chart_layout(fig, height=280, y_title="$M per +1/mmBtu move", legend=False)
    fig.update_layout(bargap=0.5)
    st.plotly_chart(fig, width="stretch")


def _var_chart(var):
    dates, pnl = zip(*var["pnl_series"])
    fig = go.Figure(go.Histogram(x=[p / 1e6 for p in pnl], nbinsx=30, marker=dict(color=TEXT_MUTED, line=dict(color="#0d0d0d", width=1)),
                                 hovertemplate="%{x} $M: %{y} days<extra></extra>"))
    fig.add_vline(x=-var["var_1d"] / 1e6, line=dict(color=STATUS_CRITICAL, width=2),
                  annotation_text=f"VaR {var['confidence']:.0%}", annotation_font_color=TEXT_PRIMARY)
    chart_layout(fig, height=260, x_title="Simulated 1-day P&L of today's book, $M", y_title="days", legend=False)
    st.plotly_chart(fig, width="stretch")


def _attribution_chart(rows):
    ids = [r["cargo_id"] for r in rows]
    fig = go.Figure()
    for name, key, color in (("Sale price effect", "sale_effect", LONG_COLOR),
                             ("Purchase price effect", "purchase_effect", SHORT_COLOR)):
        if all(abs(r[key]) < 1 for r in rows):
            continue
        fig.add_trace(go.Bar(x=ids, y=[r[key] / 1e6 for r in rows], name=name,
                             marker=dict(color=color, line=dict(color="#0d0d0d", width=2)),
                             hovertemplate=f"<b>%{{x}}</b><br>{name}: %{{y:+.2f}} $M<extra></extra>"))
    chart_layout(fig, height=280, y_title="$M, realized − decision", legend=len(fig.data) > 1)
    fig.update_layout(barmode="relative", bargap=0.45)
    fig.add_hline(y=0, line=dict(color=BORDER, width=1))
    st.plotly_chart(fig, width="stretch")


def render_risk():
    inject_theme()
    st.title("Risk")
    _, enriched = contract_book(get_fleet())
    ladder = exposure_ladder(contract_positions(enriched))
    if not ladder["rows"]:
        st.info("The book carries no open price exposure.")
        return
    var = historical_var(ladder["net"])

    hero_metric(f"{var['holding_days']}-day VaR {var['confidence']:.0%} · {SIM_START_DATE}",
                fmt_musd(var["var_holding"]),
                f"Expected shortfall {fmt_musd(var['es_holding'])}")

    st.subheader("Exposure ladder")
    _ladder_chart(ladder["rows"])
    st.caption(f"Total book · as of {SIM_START_DATE}")
    cols = st.columns(4)
    for col, idx in zip(cols, ("JKM", "TTF", "HH", "BRENT")):
        unit = "$/bbl" if idx == "BRENT" else "$/mmBtu"
        with col:
            compact_metric(f"Net {idx} (per $1 {unit})", fmt_musd(ladder["net"][idx], signed=True, decimals=2))

    st.subheader("Value at Risk")
    c1, c2 = st.columns([3, 2])
    with c1:
        _var_chart(var)
        st.caption("Single day · total book")
    with c2:
        compact_metric(f"1-day VaR {var['confidence']:.0%}", fmt_musd(var["var_1d"]))
        compact_metric("1-day expected shortfall", fmt_musd(var["es_1d"]))
        compact_metric(f"Worst day ({var['worst_day'][0]:%d %b %Y})", fmt_musd(var["worst_day"][1], signed=True))
    stress = stress_tests(ladder["net"])
    if stress:
        st.caption("Stress — parallel shift of one index at a time ($M):")
        st.dataframe(pd.DataFrame([{"Index": s["index"], **{f"{k:+g}": round(v / 1e6, 2) for k, v in s["pnl"].items()}}
                                   for s in stress]), hide_index=True, width="stretch")

    rows = pnl_attribution(enriched)
    if rows:
        st.subheader("Decision → realized attribution")
        _attribution_chart(rows)
        st.caption("Above 0: money gained vs plan · Below 0: money lost vs plan — for both sales and purchases")
        st.caption("Total over the whole period · decision to delivery, by cargo")
        st.dataframe(pd.DataFrame([{
            "Cargo": r["cargo_id"], "Sale basis": r["sale_basis"], "Purchase basis": r["purchase_basis"],
            "Decision $M": round(r["decision_usd"] / 1e6, 2), "Sale effect $M": round(r["sale_effect"] / 1e6, 2),
            "Purchase effect $M": round(r["purchase_effect"] / 1e6, 2), "Realized $M": round(r["realized_usd"] / 1e6, 2),
        } for r in rows]), hide_index=True, width="stretch")
