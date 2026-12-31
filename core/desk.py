# core/desk.py
# The desk, day by day: contract programme and spot trading run together.
#
# Every morning, with only the prices known that day:
#   1. each vessel idle today is offered the best spot voyages of the day
#      (core/spot.py);
#   2. the scheduler (core/optimizer.py) re-plans ALL the contracts not
#      yet started, for every vessel, under each possible first move
#      (stay ready, or take one of today's spot offers) and keeps the plan
#      that maximizes the book: spot margins + contract margins - damages.
#      A spot voyage is taken only if it adds at least the desk's hurdle
#      (config.SPOT_MIN_MARGIN_USD_MMBTU x its volume) to the WHOLE book:
#      the vessel still makes its next contract — or another vessel takes
#      that contract for less than the spot trade earns — and a voyage that
#      ends where the ship's next contract loads saves that ballast leg;
#   3. what starts today is committed: spot voyages dispatched, contract
#      voyages whose ballast leg begins today. An open cargo's destination
#      is fixed then, on that day's prices — the destination option is
#      exercised as late as the ship allows.
#
# The contract programme is known from day 0 (an annual delivery
# programme); spot offers are only known on the day they appear. The
# result is the fleet mixing contract and spot voyages, each vessel going
# back to its next contract in time.
#
# Reported margins: a contract is valued on the decision date (1 March,
# the day the book is priced — same basis as the risk page); a spot trade
# on its dispatch day, the only day it existed.

import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from datetime import datetime, timedelta

from config import (SIM_START_DATE, SPOT_HORIZON_DAYS, NON_DELIVERY_PENALTY_USD_MMBTU, SPOT_MIN_MARGIN_USD_MMBTU,
                    SPOT_CARGOES_PER_TERMINAL_MONTH)
from core.optimizer import ChainBuilder, solve, start_state, end_state, vessel_at, unserved_reason
from core.pnl import calculate_cargo_margin, best_destination_for_cargo
from core.spot import spot_candidates, spot_book


SPOT_OFFERS_PER_VESSEL = 4     # best open offers per free ship and day fed to the MILP


def _dominated(value_before, offer_chains, stay_chains):
    """A spot offer is useless if, for every set of contracts it could still
    lift afterwards, staying ready lifts the same set for at least as much."""
    return all(k in stay_chains and stay_chains[k][0] >= value_before + v for k, (v, _) in offer_chains.items())


def run_desk(vessels, cargoes, terminals, n_days=SPOT_HORIZON_DAYS, closed=None, outages=None, spot=True):
    """
    Day-by-day backtest of the desk. spot=False runs the contract
    programme alone (the benchmark the spot desk is measured against).

    Returns {"contracts": [{cargo_id, vessel_id, discharge_terminal, feasible, margin,
                            candidates, decided_on, decided_margin_usd}],
             "unassigned": [{cargo_id, reason}], "penalty_usd",
             "spot": core.spot.spot_book(...), "solves"}.
    """
    start = datetime.fromisoformat(SIM_START_DATE)
    tb = {t["id"]: t for t in terminals}
    cargoes_by_id = {c["id"]: c for c in cargoes}
    vessels_by_id = {v["id"]: v for v in vessels}
    state = {v["id"]: start_state(v) for v in vessels}
    pending = dict(cargoes_by_id)
    last_laycan = max(datetime.fromisoformat(c["laycan_end"]) for c in cargoes) if cargoes else start
    n_loop = max(n_days, (last_laycan - start).days + 2)

    contract_jobs, spot_jobs, lapsed = [], [], []
    sold = {}                                           # spot cargoes sold per (terminal, arrival month): market depth
    plan, solves = None, 0
    for day in range(n_loop):
        today = start + timedelta(days=day)
        tomorrow = today + timedelta(days=1)
        for cid in [cid for cid, c in pending.items() if datetime.fromisoformat(c["laycan_end"]) < today]:
            lapsed.append(cid)                          # laycan gone: the contract can no longer be lifted
            del pending[cid]
            plan = None

        ready = {vid: {**s, "free_at": max(s["free_at"], today)} for vid, s in state.items()}
        offers = {}
        if spot and day < n_days:
            for v in vessels:
                if state[v["id"]]["free_at"] < tomorrow:
                    found = []
                    for c in spot_candidates(v, ready[v["id"]], tb, today.date(), closed, top=None, hurdle=False):
                        c["slot"] = (c["discharge_terminal_id"], c["plan"]["arrival"].strftime("%Y-%m"))
                        if sold.get(c["slot"], 0) < SPOT_CARGOES_PER_TERMINAL_MONTH:
                            found.append(c)             # that buyer's tender is still open
                    if found:
                        offers[v["id"]] = found[:SPOT_OFFERS_PER_VESSEL]
        departing = plan is not None and any(ch["chain"] and ch["chain"][0]["plan"]["ballast_depart"] < tomorrow
                                             for ch in plan.values())
        builder = ChainBuilder(list(pending.values()), tb, today.date(), closed, outages)
        options, live_offer = {}, False
        if plan is None or offers or departing:
            for v in vessels:
                vid = v["id"]
                stay = builder.chains(v, ready[vid])
                options[vid] = [{"value_before": 0.0, "spot": None, "chains": stay}]
                for offer in offers.get(vid, []):
                    value_before = offer["expected_margin_usd"] - SPOT_MIN_MARGIN_USD_MMBTU * offer["volume_delivered"]
                    chains = builder.chains(v, end_state(offer["plan"], tb))
                    if _dominated(value_before, chains, stay):
                        continue                        # staying ready does at least as well, whatever else happens
                    options[vid].append({"value_before": value_before, "spot": offer, "chains": chains})
                    live_offer = True
        if plan is None or live_offer or departing:
            choice, _, objective = solve(options, list(pending.values()), SPOT_CARGOES_PER_TERMINAL_MONTH, sold)
            plan = {vid: {**ch, "chain": list(ch["chain"])} for vid, ch in choice.items()}
            solves += 1

            uplift = {}                                 # what each spot trade adds to the whole book
            for vid, ch in plan.items():
                if ch["spot"] is not None:
                    without = {k: (o[:1] if k == vid else o) for k, o in options.items()}
                    _, _, obj_without = solve(without, list(pending.values()), SPOT_CARGOES_PER_TERMINAL_MONTH, sold)
                    uplift[vid] = objective - obj_without + SPOT_MIN_MARGIN_USD_MMBTU * ch["spot"]["volume_delivered"]
                    solves += 1

            for vid, ch in plan.items():                # spot voyages are dispatched today or never
                offer = ch["spot"]
                if offer is None:
                    continue
                v = vessels_by_id[vid]
                spot_jobs.append({
                    **offer, "vessel_id": vid, "vessel_class": v["vessel_class"],
                    "dispatch_date": today.date(), "dispatch_day": day,
                    "planned_next": ch["chain"][0]["cargo_id"] if ch["chain"] else None,
                    "book_uplift_usd": round(uplift[vid], 0),
                    "alternatives": [{"route": f"{o['load_terminal_id']} → {o['discharge_terminal_id']}",
                                      "expected_margin_usd": o["expected_margin_usd"]}
                                     for o in offers[vid] if o is not offer],
                })
                state[vid] = end_state(offer["plan"], tb)
                sold[offer["slot"]] = sold.get(offer["slot"], 0) + 1
                ch["spot"] = None

        for vid, ch in plan.items():                    # contract voyages whose ballast leg starts today
            while ch["chain"] and ch["chain"][0]["plan"]["ballast_depart"] < tomorrow:
                step = ch["chain"].pop(0)
                if step["cargo_id"] not in pending:
                    continue
                contract_jobs.append({"vessel_id": vid, "cargo_id": step["cargo_id"], "from": state[vid],
                                      "destination_id": step["destination_id"], "via": step["via"],
                                      "decided_on": today.date(), "decided_margin_usd": step["net_margin_usd"]})
                state[vid] = end_state(step["plan"], tb)
                del pending[step["cargo_id"]]

    contracts = []
    for job in contract_jobs:                           # value every contract on the decision date
        cargo, v = cargoes_by_id[job["cargo_id"]], vessels_by_id[job["vessel_id"]]
        at_start = vessel_at(v, job["from"])
        margin = calculate_cargo_margin(cargo, at_start, tb[job["destination_id"]], tb, closed, outages,
                                        SIM_START_DATE, laden_via=job["via"])
        candidates = best_destination_for_cargo(cargo, at_start, tb, closed, outages, SIM_START_DATE)["candidates"]
        contracts.append({"cargo_id": job["cargo_id"], "vessel_id": job["vessel_id"],
                          "discharge_terminal": job["destination_id"], "feasible": True, "margin": margin,
                          "candidates": candidates, "decided_on": job["decided_on"],
                          "decided_margin_usd": job["decided_margin_usd"]})
    contracts.sort(key=lambda e: cargoes_by_id[e["cargo_id"]]["laycan_start"])

    for d in spot_jobs:                                 # the contract each spot voyage hands the ship back to
        nxt = [j for j in contract_jobs if j["vessel_id"] == d["vessel_id"] and j["decided_on"] > d["dispatch_date"]]
        d["back_for"] = min(nxt, key=lambda j: j["decided_on"])["cargo_id"] if nxt else None

    unserved = [cargoes_by_id[cid] for cid in lapsed + list(pending)]
    builder = ChainBuilder(cargoes, tb, SIM_START_DATE, closed, outages)
    unassigned = [{"cargo_id": c["id"], "reason": unserved_reason(builder, vessels, c)} for c in unserved]
    return {
        "contracts":   contracts,
        "unassigned":  unassigned,
        "penalty_usd": sum(c["volume_mmbtu"] * NON_DELIVERY_PENALTY_USD_MMBTU for c in unserved),
        "spot":        spot_book(spot_jobs, n_days),
        "solves":      solves,
    }


def vessel_timeline(desk):
    """{vessel_id: [("contract" | "spot", label, plan)]} in time order."""
    out = {}
    for e in desk["contracts"]:
        out.setdefault(e["vessel_id"], []).append(("contract", e["cargo_id"], e["margin"]["plan"]))
    for d in desk["spot"]["decisions"]:
        out.setdefault(d["vessel_id"], []).append(("spot", f"Spot {d['dispatch_date']:%d %b}", d["plan"]))
    for v in out.values():
        v.sort(key=lambda j: j[2]["ballast_depart"])
    return out


# ---------------------------------------------------------------------------
# Self-test
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import time
    from data.cargoes   import CARGOES
    from data.vessels   import VESSELS
    from data.terminals import TERMINALS

    print("=== core/desk.py ===")
    t0 = time.time()
    desk = run_desk(VESSELS, CARGOES, TERMINALS)
    print(f"\n-- Desk backtest: {desk['solves']} daily re-optimizations ({time.time() - t0:.1f}s) --")
    timeline = vessel_timeline(desk)
    for vid in [v["id"] for v in VESSELS]:
        legs = []
        for kind, label, plan in timeline.get(vid, []):
            legs.append(f"{label}[{plan['load_terminal_id'][:3]}>{plan['dest_terminal_id'][:3]} "
                        f"{plan['ballast_depart']:%d%b}-{plan['discharge_end']:%d%b}]")
        print(f"  {vid:<15} " + " | ".join(legs))
        jobs = timeline.get(vid, [])
        for (_, la, a), (_, lb, b) in zip(jobs, jobs[1:]):
            assert a["discharge_end"] <= b["ballast_depart"], f"{vid}: {la} overlaps {lb}"
            assert abs(a["discharge_end"] - b["ballast_depart"]).total_seconds() >= 0

    assert not desk["unassigned"], f"unserved: {desk['unassigned']}"
    s = desk["spot"]["summary"]
    contract_dec = sum(e["margin"]["net_margin_usd"] for e in desk["contracts"])
    contract_real = sum(e["margin"]["realized_net_margin_usd"] for e in desk["contracts"])
    print(f"\n  contracts: {len(desk['contracts'])} lifted, ${contract_dec/1e6:,.1f}M at decision -> "
          f"${contract_real/1e6:,.1f}M realized")
    print(f"  spot: {s['voyage_count']} voyages, settled {s['settled_count']} ({s['wins']} gains / {s['losses']} losses), "
          f"expected ${s['total_expected_margin_usd']/1e6:+.2f}M -> realized ${s['total_realized_margin_usd']/1e6:+.2f}M")
    for d in desk["spot"]["decisions"]:
        print(f"    {d['dispatch_date']} {d['vessel_id']:<15} {d['load_terminal_id']:<11} -> "
              f"{d['discharge_terminal_id']:<14} own margin ${d['expected_margin_usd']/1e6:+.2f}M  "
              f"book uplift ${d['book_uplift_usd']/1e6:+.2f}M  back for {d['back_for'] or '—'}")
        assert d["book_uplift_usd"] >= SPOT_MIN_MARGIN_USD_MMBTU * d["volume_delivered"] - 1, "hurdle not met"
        if d["back_for"]:
            nxt = next(e for e in desk["contracts"] if e["cargo_id"] == d["back_for"])
            assert nxt["margin"]["plan"]["ballast_depart"] >= d["plan"]["discharge_end"], "back in time"
    kinds = {vid: {k for k, _, _ in jobs} for vid, jobs in timeline.items()}
    assert any(k == {"contract", "spot"} for k in kinds.values()), "some vessel should mix contract and spot"
    assert any(d["back_for"] for d in desk["spot"]["decisions"]), "a spot voyage between two contracts"
    slots = [d["slot"] for d in desk["spot"]["decisions"]]
    assert all(slots.count(x) <= SPOT_CARGOES_PER_TERMINAL_MONTH for x in slots), "market depth respected"
    assert len({d["discharge_terminal_id"] for d in desk["spot"]["decisions"]}) >= 3, "spot sold into several markets"

    t0 = time.time()
    base = run_desk(VESSELS, CARGOES, TERMINALS, spot=False)
    print(f"\n-- Contract programme alone ({time.time() - t0:.1f}s): "
          f"${sum(e['margin']['realized_net_margin_usd'] for e in base['contracts'])/1e6:,.1f}M realized, "
          f"no spot --")
    assert not base["spot"]["decisions"] and not base["unassigned"]
    print("\nOK")
