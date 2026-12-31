# core/risk.py
# Market risk of the contract book on the decision date.
#
#   exposure   : $ change in the book's margin per $1 move of each open
#                index contract (JKM, TTF, HH in $/mmBtu; Brent in $/bbl),
#                summed from each price leg's exposure (core/pricing.py):
#                a sale leg is LONG its index (volume delivered), a purchase
#                leg is SHORT it (volume loaded). Settled contracts and
#                averages already fixed carry none.
#   VaR / ES   : historical simulation — the book's exposures revalued on
#                every daily price change of the look-back window that ENDS
#                on the decision date (no look-ahead), scaled to the holding
#                period with sqrt(time). Every contract month of an index is
#                moved by that index's front-month change (parallel shift),
#                a standard first approximation without a full forward curve.
#   attribution: decision-vs-realized margin per cargo, split into the sale
#                price effect and the purchase price effect. Physical costs
#                are fixed at decision, so these two explain the whole gap.

import sys
import os
import math
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from datetime import timedelta

from config import SIM_START_DATE, VAR_CONFIDENCE, VAR_LOOKBACK_DAYS, VAR_HOLDING_DAYS
from core.market import daily_changes, _to_date

INDICES = ("JKM", "TTF", "HH", "BRENT")


def exposure_ladder(positions):
    """
    positions: iterable of {"cargo_id", "exposure": [{index, contract, volume}]}.
    Returns rows {index, contract, delta, cargoes} sorted by index then month,
    and the net delta per index.
    """
    buckets = {}
    for p in positions:
        for e in p["exposure"]:
            key = (e["index"], e["contract"])
            row = buckets.setdefault(key, {"index": e["index"], "contract": e["contract"], "delta": 0.0, "cargoes": set()})
            row["delta"] += e["volume"]
            row["cargoes"].add(p["cargo_id"])
    rows = sorted(buckets.values(), key=lambda r: (INDICES.index(r["index"]), r["contract"]))
    for r in rows:
        r["cargoes"] = sorted(r["cargoes"])
    net = {i: sum(r["delta"] for r in rows if r["index"] == i) for i in INDICES}
    return {"rows": rows, "net": net}


def contract_positions(enriched):
    return [{"cargo_id": e["cargo_id"], "exposure": e["margin"]["exposure"]} for e in enriched if e["feasible"]]


def _quantile(sorted_values, q):
    """Linear-interpolated quantile of an ascending list."""
    pos = q * (len(sorted_values) - 1)
    lo, hi = math.floor(pos), math.ceil(pos)
    return sorted_values[lo] + (sorted_values[hi] - sorted_values[lo]) * (pos - lo)


def historical_var(net_delta, as_of=SIM_START_DATE, confidence=VAR_CONFIDENCE,
                   lookback_days=VAR_LOOKBACK_DAYS, holding_days=VAR_HOLDING_DAYS, history=None):
    """
    Historical-simulation VaR and expected shortfall of a set of net deltas.
    Returns 1-day and holding-period figures (positive = loss), the
    simulated daily P&L series and the worst day.
    """
    indices = [i for i in INDICES if abs(net_delta.get(i, 0.0)) > 0]
    if not indices:
        return None
    ch = daily_changes(tuple(indices), _to_date(as_of), lookback_days, history)
    pnl = [sum(net_delta[i] * ch["changes"][i][t] for i in indices) for t in range(len(ch["dates"]))]
    ordered = sorted(pnl)
    var_1d = -_quantile(ordered, 1.0 - confidence)
    tail = [x for x in pnl if x <= -var_1d]
    es_1d = -sum(tail) / len(tail)
    worst = min(range(len(pnl)), key=lambda t: pnl[t])
    scale = math.sqrt(holding_days)
    return {
        "observations": len(pnl),
        "rolls_excluded": ch["rolls_excluded"],
        "window":       (ch["dates"][0], ch["dates"][-1]),
        "var_1d":       var_1d,
        "es_1d":        es_1d,
        "var_holding":  var_1d * scale,
        "es_holding":   es_1d * scale,
        "holding_days": holding_days,
        "confidence":   confidence,
        "pnl_series":   list(zip(ch["dates"], pnl)),
        "worst_day":    (ch["dates"][worst], pnl[worst]),
        "indices":      indices,
    }


def stress_tests(net_delta, shocks=(-2.0, -1.0, 1.0, 2.0)):
    """P&L of parallel shocks, one index at a time ($/mmBtu; Brent shocked by x5 in $/bbl)."""
    out = []
    for i in INDICES:
        d = net_delta.get(i, 0.0)
        if abs(d) == 0:
            continue
        unit = 5.0 if i == "BRENT" else 1.0
        out.append({"index": i, "pnl": {s * unit: d * s * unit for s in shocks}})
    return out


def pnl_attribution(enriched):
    """Decision -> realized margin per cargo: sale price effect + purchase price effect."""
    rows = []
    for e in enriched:
        if not e["feasible"] or e["margin"]["realized_net_margin_usd"] is None:
            continue
        m = e["margin"]
        sale_effect = m["volume_delivered"] * (m["sale_price_realized"] - m["sale_price"])
        purchase_effect = -m["volume_loaded"] * (m["purchase_price_realized"] - m["purchase_price"])
        rows.append({
            "cargo_id":        e["cargo_id"],
            "decision_usd":    m["net_margin_usd"],
            "sale_effect":     round(sale_effect, 0),
            "purchase_effect": round(purchase_effect, 0),
            "realized_usd":    m["realized_net_margin_usd"],
            "sale_basis":      m["sale_basis"],
            "purchase_basis":  m["purchase_basis"],
        })
    return rows


def volatility_and_correlation(indices, as_of=SIM_START_DATE, lookback_days=VAR_LOOKBACK_DAYS, history=None):
    """Annualized volatility of daily log-returns of each index, and their
    correlation matrix, over the look-back window ending on as_of."""
    ch = daily_changes(tuple(indices), _to_date(as_of), lookback_days, history)
    rets = {i: [math.log(cur / prev) for prev, cur in ch["levels"][i]] for i in indices}
    n = len(next(iter(rets.values())))
    mean = {i: sum(r) / n for i, r in rets.items()}
    std = {i: math.sqrt(sum((x - mean[i]) ** 2 for x in rets[i]) / (n - 1)) for i in indices}
    corr = {(a, b): sum((rets[a][t] - mean[a]) * (rets[b][t] - mean[b]) for t in range(n)) / ((n - 1) * std[a] * std[b])
            for a in indices for b in indices}
    return {"vol": {i: std[i] * math.sqrt(252) for i in indices}, "corr": corr, "observations": n}


# ---------------------------------------------------------------------------
# Self-test
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    from data.cargoes   import CARGOES
    from data.vessels   import VESSELS
    from data.terminals import TERMINALS
    from core.desk      import run_desk

    print("=== core/risk.py ===")
    desk = run_desk(VESSELS, CARGOES, TERMINALS, spot=False)
    enriched = desk["contracts"]

    ladder = exposure_ladder(contract_positions(enriched))
    print(f"\n-- Exposure ladder on {SIM_START_DATE} ($ per $1 move) --")
    for r in ladder["rows"]:
        print(f"  {r['index']:<5} {r['contract']:%b-%y}  {r['delta']:>+14,.0f}  {', '.join(r['cargoes'])}")
    print(f"  net: " + "  ".join(f"{i} {d:+,.0f}" for i, d in ladder["net"].items()))
    assert ladder["net"]["JKM"] > 0 and ladder["net"]["TTF"] > 0, "the book is long the hubs it sells into"

    var = historical_var(ladder["net"])
    print(f"\n-- Historical VaR, {var['observations']} days {var['window'][0]} -> {var['window'][1]} --")
    print(f"  1-day {var['confidence']:.0%} VaR ${var['var_1d']/1e6:.2f}M, ES ${var['es_1d']/1e6:.2f}M")
    print(f"  {var['holding_days']}-day VaR ${var['var_holding']/1e6:.2f}M, ES ${var['es_holding']/1e6:.2f}M")
    print(f"  worst day {var['worst_day'][0]}: ${var['worst_day'][1]/1e6:+.2f}M")
    assert var["window"][1] <= _to_date(SIM_START_DATE), "VaR must only use data known on the decision date"
    assert var["es_1d"] >= var["var_1d"] > 0

    print("\n-- Attribution decision -> realized --")
    total_gap = 0.0
    for r in pnl_attribution(enriched):
        gap = r["realized_usd"] - r["decision_usd"]
        total_gap += gap
        print(f"  {r['cargo_id']}  ${r['decision_usd']/1e6:6.2f}M  sale {r['sale_effect']/1e6:+.2f}M  "
              f"purchase {r['purchase_effect']/1e6:+.2f}M  -> ${r['realized_usd']/1e6:6.2f}M")
        assert abs(r["sale_effect"] + r["purchase_effect"] - gap) <= 2
    print(f"  book surprise ${total_gap/1e6:+.2f}M vs {var['holding_days']}-day VaR ${var['var_holding']/1e6:.2f}M")

    vc = volatility_and_correlation(("JKM", "TTF"))
    print(f"\n-- Vol / correlation ({vc['observations']} returns before {SIM_START_DATE}) --")
    print(f"  JKM {vc['vol']['JKM']:.0%}  TTF {vc['vol']['TTF']:.0%}  corr {vc['corr'][('JKM', 'TTF')]:+.2f}")
    assert 0.0 < vc["corr"][("JKM", "TTF")] <= 1.0
    print("\nOK")
