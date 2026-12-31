# ui/book.py
# The books every page reads, computed once per fleet and cached so all
# pages show the same numbers and the Fleet Map's Play loop never re-runs
# the desk:
#   desk           : the day-by-day desk — contract programme and spot
#                    trading re-optimized together every morning (core/desk.py)
#   contracts_only : the same programme with no spot trading — the
#                    benchmark the spot desk's value is measured against
# Pure passthrough to core/.

import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import streamlit as st

from data.cargoes   import CARGOES
from data.terminals import TERMINALS
from core.desk      import run_desk


@st.cache_data(show_spinner="Running the desk day by day (contract programme + spot)…")
def desk_run(vessels):
    return run_desk(vessels, CARGOES, TERMINALS)


@st.cache_data(show_spinner="Running the contract programme alone (benchmark)…")
def contracts_only_run(vessels):
    return run_desk(vessels, CARGOES, TERMINALS, spot=False)


def contract_book(vessels):
    """(result with unassigned/penalty, enriched contract voyages) of the desk."""
    desk = desk_run(vessels)
    return {"unassigned": desk["unassigned"], "penalty_usd": desk["penalty_usd"]}, desk["contracts"]


def spot_book(vessels):
    return desk_run(vessels)["spot"]


def vessel_jobs(enriched, spot_decisions):
    """Every voyage of every vessel, in time order: contract and spot.
    {vessel_id: [{"kind", "label", "plan", ...}]}."""
    jobs = {}
    for e in enriched:
        if e["feasible"]:
            jobs.setdefault(e["vessel_id"], []).append(
                {"kind": "contract", "label": e["cargo_id"], "plan": e["margin"]["plan"], "entry": e})
    for d in spot_decisions:
        jobs.setdefault(d["vessel_id"], []).append(
            {"kind": "spot", "label": f"Spot {d['dispatch_date']:%d %b}", "plan": d["plan"], "decision": d})
    for v in jobs.values():
        v.sort(key=lambda j: j["plan"]["ballast_depart"])
    return jobs


@st.cache_data(show_spinner="Marking the book to market…")
def book_marks(vessels, n_days):
    """Daily realized / unrealized P&L of contracts + spot (core/mtm.py)."""
    from core.mtm import book_mark_to_market
    desk = desk_run(vessels)
    return book_mark_to_market(desk["contracts"], CARGOES, desk["spot"]["decisions"], n_days)
