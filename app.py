# app.py
# Entry point for the Streamlit application.
# Run with: streamlit run app.py

import streamlit as st

st.set_page_config(page_title="LNG Scheduler & Trading Desk", page_icon="🚢", layout="wide")

from ui.map        import render_map
from ui.pnl        import render_pnl
from ui.spot       import render_spot
from ui.risk       import render_risk
from ui.disruption import render_disruption
from ui.fleet      import render_fleet

PAGES = {
    "Fleet Map":            render_map,
    "Contract Book — P&L":  render_pnl,
    "Spot Desk":            render_spot,
    "Risk":                 render_risk,
    "Disruption Scenarios": render_disruption,
    "Fleet Management":     render_fleet,
}

page = st.sidebar.radio("Navigation", list(PAGES))
PAGES[page]()
