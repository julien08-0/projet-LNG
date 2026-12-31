# core/optimizer.py
# Fleet scheduling as a set-partitioning MILP (PuLP / CBC).
#
# Each vessel works a CHAIN of contract voyages: it discharges one cargo,
# ballasts to the next loading port, lifts the next cargo — a chain is
# feasible only if every leg makes its laycan and delivery window
# (core/voyage.py). For every vessel and every way it can start (stay as
# it is, or first sail a spot voyage offered today), the scheduler
# enumerates its feasible chains and keeps, for each SET of contracts a
# chain covers, the most profitable one. The MILP then picks one
# (start, chain) per vessel:
#
#   maximize  sum  value[v, k] * y[v, k]  -  sum  penalty[c] * (1 - covered[c])
#   s.t.      each vessel takes exactly one option (possibly "do nothing")
#             each contract is covered by at most one vessel
#
#   value = spot margin (if the option starts with a spot voyage)
#           + margins of the contracts in the chain
#
# That is the trade-off a desk makes every morning: a spot voyage is only
# taken if the book as a whole is worth more with it — the vessel still
# makes its next contract, or another vessel can take that contract for
# less than the spot trade earns. Leaving a firm contract unlifted costs
# non-delivery damages (config.NON_DELIVERY_PENALTY_USD_MMBTU), so it only
# happens when no vessel can physically lift it.
#
# Hire is charged only while a vessel works a voyage (ballast to
# discharge): idle time between voyages costs nothing here because it is
# exactly the time the spot desk can use.

import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from datetime import timedelta, datetime

import pulp

from config import NON_DELIVERY_PENALTY_USD_MMBTU, SIM_START_DATE
from core.pnl import best_destination_for_cargo


def _dt(x):
    return x if isinstance(x, datetime) else datetime.fromisoformat(x)


def start_state(vessel):
    """Where and when a vessel starts on day 0."""
    return {"lat": vessel["current_lat"], "lon": vessel["current_lon"], "at": vessel["current_position"],
            "free_at": _dt(vessel["available_from"])}


def end_state(plan, terminals_by_id):
    """Where and when a vessel is free after a voyage."""
    t = terminals_by_id[plan["dest_terminal_id"]]
    free = plan["discharge_end"]
    if free.second or free.microsecond:             # round UP to the minute: vessel_at() keeps minutes only
        free = free.replace(second=0, microsecond=0) + timedelta(minutes=1)
    return {"lat": t["lat"], "lon": t["lon"], "at": t["name"], "free_at": free}


def vessel_at(vessel, state):
    """The vessel as core/voyage.py sees it when it starts from `state`."""
    return {**vessel, "current_lat": state["lat"], "current_lon": state["lon"], "current_position": state["at"],
            "available_from": state["free_at"].isoformat(timespec="minutes")}


class ChainBuilder:
    """Enumerates and prices the contract chains a vessel can work from a
    given state, with every voyage priced on prices known `as_of`.
    Memoized per state: a chain's continuation only depends on where and
    when the vessel becomes free."""

    def __init__(self, cargoes, terminals_by_id, as_of=SIM_START_DATE, closed=None, outages=None):
        self.cargoes = sorted(cargoes, key=lambda c: c["laycan_start"])
        self.terminals_by_id = terminals_by_id
        self.as_of, self.closed, self.outages = as_of, closed, outages
        self._steps, self._chains = {}, {}

    def _key(self, vessel, state):
        return (vessel["id"], state["lat"], state["lon"], state["free_at"])

    def steps(self, vessel, state, cargo):
        """Feasible ways to lift `cargo` from `state`: the best voyage per
        destination (one per destination of an open cargo)."""
        key = self._key(vessel, state) + (cargo["id"],)
        if key not in self._steps:
            res = best_destination_for_cargo(cargo, vessel_at(vessel, state), self.terminals_by_id,
                                             self.closed, self.outages, self.as_of)
            self._steps[key] = (res["candidates"], res["infeasible"])
        return self._steps[key][0]

    def chains(self, vessel, state):
        """{frozenset(cargo ids): (value, [margin, ...])} — the most
        profitable chain for each set of contracts, the empty chain included."""
        key = self._key(vessel, state)
        if key in self._chains:
            return self._chains[key]
        best = {frozenset(): (0.0, [])}
        for cargo in self.cargoes:
            if _dt(cargo["laycan_end"]) < state["free_at"]:
                continue
            for step in self.steps(vessel, state, cargo):
                tail = self.chains(vessel, end_state(step["plan"], self.terminals_by_id))
                for covered, (value, margins) in tail.items():
                    if cargo["id"] in covered:
                        continue
                    k = covered | {cargo["id"]}
                    v = step["net_margin_usd"] + value
                    if k not in best or v > best[k][0]:
                        best[k] = (v, [{**step, "cargo_id": cargo["id"]}] + margins)
        self._chains[key] = best
        return best

    def why_not(self, vessel, state, cargo):
        """Reasons a vessel can't lift a cargo from a state (for reporting)."""
        self.steps(vessel, state, cargo)
        return sorted({r["reason"] for r in self._steps[self._key(vessel, state) + (cargo["id"],)][1]})


def solve(options_by_vessel, cargoes, slot_capacity=None, slots_used=None):
    """
    options_by_vessel: {vessel_id: [{"value_before": spot margin or 0,
                                     "spot": spot voyage or None,
                                     "chains": ChainBuilder.chains(...)}]}
    slot_capacity: if set, at most this many spot voyages per spot["slot"]
                   (a buyer's tender), less slots_used[slot] already sold.
    Returns ({vessel_id: {"spot", "chain": [margins], "value"}},
             covered cargo ids, objective).
    """
    penalty = {c["id"]: c["volume_mmbtu"] * NON_DELIVERY_PENALTY_USD_MMBTU for c in cargoes}
    cols = []                                       # (vessel, option, covered set, value, chain)
    for vid, options in options_by_vessel.items():
        for oi, opt in enumerate(options):
            for covered, (value, chain) in opt["chains"].items():
                cols.append((vid, oi, covered, opt["value_before"] + value, chain))

    y = [pulp.LpVariable(f"y{i}", cat="Binary") for i in range(len(cols))]
    prob = pulp.LpProblem("fleet_schedule", pulp.LpMaximize)
    covered_expr = {cid: [] for cid in penalty}
    by_vessel = {vid: [] for vid in options_by_vessel}
    for i, col in enumerate(cols):
        by_vessel[col[0]].append(y[i])
        for cid in col[2]:
            covered_expr[cid].append(y[i])
    prob += (pulp.lpSum(col[3] * y[i] for i, col in enumerate(cols))
             - pulp.lpSum(penalty[cid] * (1 - pulp.lpSum(v)) for cid, v in covered_expr.items()))
    for vid, vars_ in by_vessel.items():
        prob += pulp.lpSum(vars_) == 1
    for cid, vars_ in covered_expr.items():
        if vars_:
            prob += pulp.lpSum(vars_) <= 1
    if slot_capacity is not None:
        by_slot = {}
        for i, col in enumerate(cols):
            spot = options_by_vessel[col[0]][col[1]]["spot"]
            if spot is not None and spot.get("slot") is not None:
                by_slot.setdefault(spot["slot"], []).append(y[i])
        for slot, vars_ in by_slot.items():
            prob += pulp.lpSum(vars_) <= slot_capacity - (slots_used or {}).get(slot, 0)
    prob.solve(pulp.PULP_CBC_CMD(msg=0))
    if pulp.LpStatus[prob.status] != "Optimal":
        raise RuntimeError(f"MILP not solved to optimality: {pulp.LpStatus[prob.status]}")

    choice, covered = {}, set()
    for i, col in enumerate(cols):
        if pulp.value(y[i]) > 0.5:
            vid, oi, cov, value, chain = col
            choice[vid] = {"spot": options_by_vessel[vid][oi]["spot"], "chain": chain, "value": value}
            covered |= cov
    objective = (sum(ch["value"] for ch in choice.values())   # recomputed: pulp gives None for an all-zero objective
                 - sum(p for cid, p in penalty.items() if cid not in covered))
    return choice, covered, objective


def unserved_reason(builder, vessels, cargo):
    reasons = []
    for v in vessels:
        why = builder.why_not(v, start_state(v), cargo)
        if not why:
            return ("the fleet is fully committed on other contracts around this laycan; "
                    "paying non-delivery damages is the cheaper option")
        reasons.append(f"{v['id']}: {'; '.join(why)}")
    return "no vessel can lift it — " + " | ".join(reasons)


def schedule_contracts(cargoes, vessels, terminals, closed=None, outages=None, as_of=SIM_START_DATE):
    """
    The contract programme alone, planned on day 0 — what the fleet must do
    to lift every firm cargo, with no spot trading.

    Returns {"chains": {vessel_id: [margin, ...]}, "unassigned": [{cargo_id, reason}],
             "penalty_usd", "objective"}.
    """
    terminals_by_id = {t["id"]: t for t in terminals}
    builder = ChainBuilder(cargoes, terminals_by_id, as_of, closed, outages)
    options = {v["id"]: [{"value_before": 0.0, "spot": None, "chains": builder.chains(v, start_state(v))}]
               for v in vessels}
    choice, covered, objective = solve(options, cargoes)
    unassigned = [{"cargo_id": c["id"], "reason": unserved_reason(builder, vessels, c)}
                  for c in cargoes if c["id"] not in covered]
    return {"chains": {vid: ch["chain"] for vid, ch in choice.items()}, "unassigned": unassigned,
            "penalty_usd": sum(c["volume_mmbtu"] * NON_DELIVERY_PENALTY_USD_MMBTU
                               for c in cargoes if c["id"] not in covered),
            "objective": objective}


# ---------------------------------------------------------------------------
# Self-test
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import itertools
    import time
    from data.cargoes   import CARGOES
    from data.vessels   import VESSELS
    from data.terminals import TERMINALS
    from config import BASELINE_CLOSED_CHOKEPOINTS

    print("=== core/optimizer.py ===\n")
    t0 = time.time()
    s = schedule_contracts(CARGOES, VESSELS, TERMINALS)
    print(f"-- Contract programme, {len(CARGOES)} cargoes, {len(VESSELS)} vessels ({time.time() - t0:.1f}s) --")
    for vid, chain in s["chains"].items():
        legs = " -> ".join(f"{m['cargo_id']}@{m['destination_id']}" for m in chain) or "(free for spot)"
        print(f"  {vid:<15} {legs}")
    for u in s["unassigned"]:
        print(f"  UNSERVED {u['cargo_id']}: {u['reason'][:140]}")
    total = sum(m["net_margin_usd"] for ch in s["chains"].values() for m in ch)
    print(f"  contract margin ${total/1e6:,.2f}M, damages ${s['penalty_usd']/1e6:,.2f}M")
    assert not s["unassigned"], "the base fleet must lift every firm contract"

    for vid, chain in s["chains"].items():          # a vessel is free before its next voyage starts
        for a, b in zip(chain, chain[1:]):
            assert a["plan"]["discharge_end"] <= b["plan"]["ballast_depart"], f"{vid}: overlapping voyages"

    print("\n-- Brute force on a sub-problem (first 6 cargoes, 3 vessels): MILP = enumeration --")
    sub_c, sub_v = CARGOES[:6], VESSELS[:3]
    terminals_by_id = {t["id"]: t for t in TERMINALS}
    builder = ChainBuilder(sub_c, terminals_by_id)
    per_vessel = [list(builder.chains(v, start_state(v)).items()) for v in sub_v]
    penalty = {c["id"]: c["volume_mmbtu"] * NON_DELIVERY_PENALTY_USD_MMBTU for c in sub_c}
    best = -float("inf")
    for combo in itertools.product(*per_vessel):
        sets = [k for k, _ in combo]
        if sum(len(k) for k in sets) != len(set().union(*sets)):
            continue
        covered = set().union(*sets)
        value = sum(v for _, (v, _) in combo) - sum(p for cid, p in penalty.items() if cid not in covered)
        best = max(best, value)
    milp = schedule_contracts(sub_c, sub_v, TERMINALS)["objective"]
    print(f"  enumeration ${best:,.0f}  MILP ${milp:,.0f}")
    assert abs(best - milp) < 1

    print("\n-- Hormuz closed: Qatari cargoes can't leave, damages are owed --")
    h = schedule_contracts(CARGOES, VESSELS, TERMINALS, closed=set(BASELINE_CLOSED_CHOKEPOINTS) | {"HORMUZ"})
    unserved = {u["cargo_id"] for u in h["unassigned"]}
    print(f"  unserved {sorted(unserved)}, damages ${h['penalty_usd']/1e6:,.1f}M")
    assert all(c["id"] in unserved for c in CARGOES
               if c["loading_terminal"] == "RAS-LAFFAN" and c["discharge_terminal"] != "AL-ZOUR")
    print("\nOK")
