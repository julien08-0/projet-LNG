# ui/pnl.py
# Contract book: which vessel lifts which cargo, where it goes, and what it
# makes — priced on the forward curve known on the decision date, then
# compared with what the market actually did (backtest).
#
# P&L = sales - purchases - shipping. It is then explained (not a second
# result: the two parts add up to the P&L), the way a trading house does:
#   bought below market = (market FOB - contract purchase price) x volume
#       what the long-term SPA is worth versus buying the same cargo FOB today
#   sold vs market      = the rest: what the sale and the voyage add or lose
#       versus reselling FOB at the market (a committed sale below market...).

import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import streamlit as st
import pandas as pd
import plotly.graph_objects as go

from config import SIM_START_DATE
from data.cargoes   import CARGOES
from data.terminals import TERMINALS
from core.optionality import destination_option
from ui.book   import contract_book, spot_book, vessel_jobs
from ui.alerts import detect_alerts, render_alerts_section
from ui.gantt  import render_gantt_chart
from ui.fleet_state import get_fleet
from ui.theme import inject_theme, hero_metric, compact_metric, chart_layout, fmt_musd, LONG_COLOR, SHORT_COLOR, TEXT_PRIMARY

CARGOES_BY_ID = {c["id"]: c for c in CARGOES}


@st.cache_data(show_spinner="Pricing the destination options…")
def _options(vessels):
    _, enriched = contract_book(vessels)
    out = []
    for e in enriched:
        if e["feasible"]:
            opt = destination_option(e, CARGOES_BY_ID[e["cargo_id"]])
            if opt:
                out.append(opt)
    return out


def _margin_chart(feasible):
    order = sorted(feasible, key=lambda e: e["margin"]["net_margin_usd"])
    ids = [e["cargo_id"] for e in order]
    fig = go.Figure()
    for name, key, color in (("Bought below market", "supply_value_usd", LONG_COLOR),
                             ("Sold vs market", "trading_margin_usd", SHORT_COLOR)):
        fig.add_trace(go.Bar(
            y=ids, x=[e["margin"][key] / 1e6 for e in order], orientation="h", name=name,
            marker=dict(color=color, line=dict(color="#0d0d0d", width=2)),
            hovertemplate=f"<b>%{{y}}</b><br>{name}: %{{x:+.2f}} $M<extra></extra>"))
    fig.add_trace(go.Scatter(
        y=ids, x=[e["margin"]["net_margin_usd"] / 1e6 for e in order], mode="markers", name="P&L",
        marker=dict(symbol="line-ns", size=18, line=dict(width=3, color=TEXT_PRIMARY)),
        hovertemplate="<b>%{y}</b><br>P&L: %{x:.2f} $M<extra></extra>"))
    chart_layout(fig, height=80 + 52 * len(ids), x_title="$M at decision")
    fig.update_layout(barmode="relative", bargap=0.35)
    st.plotly_chart(fig, width="stretch")


def _musd(v):
    return None if v is None else round(v / 1e6, 2)


def _px(v):
    return None if v is None else round(v, 2)


def _cargo_detail(e):
    m, p = e["margin"], e["margin"]["plan"]
    names = {t["id"]: t["name"] for t in TERMINALS}
    st.markdown(f"**{names[p['load_terminal_id']]} → {names[m['destination_id']]}** via {m['via']} · "
                f"loads {p['load_start']:%d %b} · arrives {p['arrival']:%d %b} "
                f"({p['laden_sea_days']:.0f} days at sea)")

    st.dataframe(pd.DataFrame([
        {"": "Sale", "Formula": m["sale_formula"],
         "Expected $/mmBtu": round(m["sale_price"], 2), "Realized $/mmBtu": _px(m["sale_price_realized"])},
        {"": "Purchase", "Formula": m["purchase_formula"],
         "Expected $/mmBtu": round(m["purchase_price"], 2), "Realized $/mmBtu": _px(m["purchase_price_realized"])},
    ]), hide_index=True, width="stretch")

    def real(price, volume):
        return None if price is None else price * volume
    sales_real = real(m["sale_price_realized"], m["volume_delivered"])
    purchase_real = real(m["purchase_price_realized"], m["volume_loaded"])
    costs = [("Ship hire", m["hire_usd"]), ("Fuel", m["fuel_usd"]), ("Canals", m["canal_usd"]),
             ("Port calls", m["port_usd"])]
    rows = [("Sales", m["revenue_usd"], sales_real), ("Purchase", -m["purchase_cost_usd"],
            None if purchase_real is None else -purchase_real)]
    rows += [(k, -v, -v) for k, v in costs]
    rows += [("P&L", m["net_margin_usd"], m["realized_net_margin_usd"])]
    st.dataframe(pd.DataFrame([{"": k, "Expected $M": _musd(a), "Realized $M": _musd(b)} for k, a, b in rows]),
                 hide_index=True, width="stretch")
    st.markdown(f"Boil-off lost: {m['boiloff_mmbtu']:,.0f} mmBtu "
                f"({m['boiloff_mmbtu'] / m['volume_loaded']:.1%} of the cargo)")

    cands = e.get("candidates") or []
    if len(cands) > 1:
        st.markdown("**Destinations compared**")
        st.dataframe(pd.DataFrame([{
            "Destination": names.get(c["destination_id"], c["destination_id"]), "Route": c["via"],
            "Expected $M": _musd(c["net_margin_usd"]), "Realized $M": _musd(c["realized_net_margin_usd"]),
        } for c in cands]), hide_index=True, width="stretch")


def _options_section(options):
    st.subheader("Destination optionality")
    rows = []
    for o in options:
        rows.append({
            "Cargo": o["cargo_id"], "Decide by": o["deadline"].strftime("%d %b"),
            "Chosen today": o["chosen_today"],
            "Intrinsic $M": round(o["intrinsic_usd"] / 1e6, 2),
            "Option value $M": round(o["option_usd"] / 1e6, 2),
            "Time value $M": round(o["time_value_usd"] / 1e6, 2),
            "Best ex post": o["ex_post_best"],
            "Ex-post regret $M": None if o["ex_post_gain_usd"] is None else round(o["ex_post_gain_usd"] / 1e6, 2),
        })
    st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")


def render_pnl():
    inject_theme()
    st.title("Contract Book — P&L")
    vessels = get_fleet()
    result, enriched = contract_book(vessels)
    feasible = [e for e in enriched if e["feasible"]]

    total = sum(e["margin"]["net_margin_usd"] for e in feasible)
    realized = [e["margin"]["realized_net_margin_usd"] for e in feasible]
    realized_total = sum(realized) if all(r is not None for r in realized) else None
    hero_metric("Realized P&L — contracts", fmt_musd(realized_total),
                f"<i>Expected at decision ({SIM_START_DATE}): {fmt_musd(total)} · "
                f"{len(feasible)}/{len(CARGOES)} contracts lifted</i>")
    if result["unassigned"]:
        st.error(f"🔴 Unserved contracts: {', '.join(u['cargo_id'] for u in result['unassigned'])} — "
                 f"non-delivery damages {fmt_musd(result['penalty_usd'])}")

    revenue = sum(e["margin"]["volume_delivered"] * e["margin"]["sale_price_realized"] for e in feasible)
    purchase = sum(e["margin"]["volume_loaded"] * e["margin"]["purchase_price_realized"] for e in feasible)
    shipping = sum(e["margin"]["shipping_usd"] for e in feasible)
    cols = st.columns(3)
    with cols[0]: compact_metric("Sales", fmt_musd(revenue))
    with cols[1]: compact_metric("Purchases", fmt_musd(-purchase, signed=True))
    with cols[2]: compact_metric("Shipping", fmt_musd(-shipping, signed=True))

    st.divider()
    supply = sum(e["margin"]["supply_value_usd"] for e in feasible)
    trading = sum(e["margin"]["trading_margin_usd"] for e in feasible)
    cols = st.columns(2)
    with cols[0]: compact_metric("Bought below market (at decision)", fmt_musd(supply, signed=True))
    with cols[1]: compact_metric("Sold vs market, after shipping (at decision)", fmt_musd(trading, signed=True))
    _margin_chart(feasible)

    st.subheader("Cargo detail")
    for e in sorted(feasible, key=lambda e: e["cargo_id"]):
        m = e["margin"]
        with st.expander(f"{e['cargo_id']} · {e['vessel_id']} → {m['destination_id']} · "
                         f"realized {fmt_musd(m['realized_net_margin_usd'])} (expected {fmt_musd(m['net_margin_usd'])})"):
            _cargo_detail(e)

    options = _options(vessels)
    if options:
        _options_section(options)

    st.subheader("Schedule")
    render_gantt_chart(vessel_jobs(enriched, spot_book(vessels)["decisions"]), vessels)
    render_alerts_section(detect_alerts(result, enriched, TERMINALS))
