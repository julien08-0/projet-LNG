# core/optionality.py
# Value of destination flexibility.
#
# An uncommitted cargo (LNG-C02: US FOB, LNG-C04: Qatari equity) can be
# sent to Asia (JKM) or Europe (TTF). The optimizer picks the best
# destination at TODAY's forward prices — that is the INTRINSIC value.
# But the desk doesn't have to commit today: it can wait until the cargo
# loads and send it wherever nets back more then. That right is an option
# on the JKM-TTF spread, and it is worth more than its intrinsic value
# whenever the spread can move before the decision deadline:
#
#   option value    = E[ max_d margin_d(T) ]       (decide at loading, time T)
#   intrinsic value = max_d E[ margin_d(T) ]       (decide today)
#   time value      = option value - intrinsic value  >= 0
#
#   margin_d(T) = volume_delivered_d x (F_d(T) + basis_d) - volume_loaded x purchase - shipping_d
#
# Hub forwards are martingales under the pricing measure: F(T) = F(0)
# exp(sigma sqrt(T) Z - sigma^2 T / 2), JKM and TTF correlated. Volatility
# and correlation are estimated from daily returns over the look-back
# window ending on the decision date (core/risk.py) — no look-ahead.
# Monte Carlo with antithetic draws; deterministic seed.

import sys
import os
import math
import random
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from config import SIM_START_DATE, OPTION_MC_PATHS, OPTION_MC_SEED, TERMINAL_MARKET
from core.risk import volatility_and_correlation
from core.market import _to_date


def _simulate(candidates, purchase_price, volume_loaded, years, vol, corr, n_paths, seed):
    """Monte Carlo of max over destinations of the margin at the decision deadline."""
    hubs = sorted({c["hub"] for c in candidates})
    rng = random.Random(seed)
    rho = corr.get(("JKM", "TTF"), 0.0)
    total_max, sums = 0.0, {c["destination_id"]: 0.0 for c in candidates}
    for _ in range(n_paths // 2):
        z1, z2 = rng.gauss(0.0, 1.0), rng.gauss(0.0, 1.0)
        for sign in (1.0, -1.0):                                    # antithetic pair
            shocks = {"JKM": sign * z1, "TTF": sign * (rho * z1 + math.sqrt(max(0.0, 1 - rho * rho)) * z2)}
            factor = {h: math.exp(vol[h] * math.sqrt(years) * shocks[h] - 0.5 * vol[h] ** 2 * years) for h in hubs}
            best = -float("inf")
            for c in candidates:
                m = (c["volume_delivered"] * (c["forward"] * factor[c["hub"]] + c["basis"])
                     - volume_loaded * purchase_price - c["shipping_usd"])
                sums[c["destination_id"]] += m
                best = max(best, m)
            total_max += best
    n = 2 * (n_paths // 2)
    return total_max / n, {d: s / n for d, s in sums.items()}


def destination_option(enriched_entry, cargo, as_of=SIM_START_DATE, n_paths=OPTION_MC_PATHS, seed=OPTION_MC_SEED,
                       vol_override=None, corr_override=None):
    """
    Value of keeping `cargo`'s destination open until it loads, for the
    vessel the optimizer assigned. Returns None for a committed cargo.
    """
    candidates = enriched_entry["candidates"]
    if cargo.get("discharge_terminal") or len(candidates) < 2:
        return None
    as_of = _to_date(as_of)
    deadline = candidates[0]["plan"]["load_start"].date()
    years = max((deadline - as_of).days, 0) / 365.0

    stats = volatility_and_correlation(("JKM", "TTF"), as_of)
    vol = vol_override or stats["vol"]
    corr = corr_override or stats["corr"]

    legs = [{
        "destination_id":   c["destination_id"],
        "hub":              TERMINAL_MARKET[c["destination_id"]]["hub"],
        "basis":            TERMINAL_MARKET[c["destination_id"]]["basis_usd_mmbtu"],
        "forward":          c["sale_price"] - TERMINAL_MARKET[c["destination_id"]]["basis_usd_mmbtu"],
        "volume_delivered": c["volume_delivered"],
        "shipping_usd":     c["shipping_usd"],
        "decision_margin":  c["net_margin_usd"],
        "realized_margin":  c["realized_net_margin_usd"],
    } for c in candidates]
    purchase_price, volume_loaded = candidates[0]["purchase_price"], candidates[0]["volume_loaded"]

    option_value, expected = _simulate(legs, purchase_price, volume_loaded, years, vol, corr, n_paths, seed)
    intrinsic = max(l["decision_margin"] for l in legs)
    chosen = max(legs, key=lambda l: l["decision_margin"])
    ex_post = max((l for l in legs if l["realized_margin"] is not None), key=lambda l: l["realized_margin"], default=None)
    return {
        "cargo_id":         cargo["id"],
        "deadline":         deadline,
        "years":            years,
        "vol":              vol,
        "corr":             corr.get(("JKM", "TTF")),
        "intrinsic_usd":    intrinsic,
        "option_usd":       option_value,
        "time_value_usd":   max(option_value - intrinsic, 0.0),
        "mc_check_usd":     {d: v for d, v in expected.items()},   # ~ decision margins (martingale check)
        "chosen_today":     chosen["destination_id"],
        "ex_post_best":     None if ex_post is None else ex_post["destination_id"],
        "ex_post_gain_usd": None if ex_post is None else ex_post["realized_margin"] - chosen["realized_margin"],
        "legs":             legs,
    }


# ---------------------------------------------------------------------------
# Self-test
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    from data.cargoes   import CARGOES
    from data.vessels   import VESSELS
    from data.terminals import TERMINALS
    from core.desk      import run_desk

    print("=== core/optionality.py ===")
    desk = run_desk(VESSELS, CARGOES, TERMINALS, spot=False)
    enriched = desk["contracts"]
    cargoes_by_id = {c["id"]: c for c in CARGOES}

    for e in enriched:
        opt = destination_option(e, cargoes_by_id[e["cargo_id"]])
        if opt is None:
            continue
        print(f"\n-- {opt['cargo_id']}: decide by {opt['deadline']} ({opt['years']*365:.0f} days), "
              f"vol JKM {opt['vol']['JKM']:.0%} / TTF {opt['vol']['TTF']:.0%}, corr {opt['corr']:+.2f} --")
        for l in opt["legs"]:
            mc = opt["mc_check_usd"][l["destination_id"]]
            print(f"  {l['destination_id']:<15} decision ${l['decision_margin']/1e6:6.2f}M  "
                  f"MC mean ${mc/1e6:6.2f}M  realized ${l['realized_margin']/1e6:6.2f}M")
            assert abs(mc - l["decision_margin"]) / abs(l["decision_margin"]) < 0.01, "forwards must be martingales"
        print(f"  intrinsic ${opt['intrinsic_usd']/1e6:.2f}M  option ${opt['option_usd']/1e6:.2f}M  "
              f"time value ${opt['time_value_usd']/1e6:.2f}M")
        print(f"  chosen today {opt['chosen_today']}, best ex post {opt['ex_post_best']} "
              f"({opt['ex_post_gain_usd']/1e6:+.2f}M)")
        assert opt["option_usd"] >= opt["intrinsic_usd"] - 1e-6

        flat = destination_option(e, cargoes_by_id[e["cargo_id"]], vol_override={"JKM": 1e-9, "TTF": 1e-9})
        assert flat["time_value_usd"] < 1e3, "no volatility -> no time value"
        hi = destination_option(e, cargoes_by_id[e["cargo_id"]], corr_override={("JKM", "TTF"): 0.99})
        lo = destination_option(e, cargoes_by_id[e["cargo_id"]], corr_override={("JKM", "TTF"): 0.0})
        assert lo["time_value_usd"] > hi["time_value_usd"], "less correlated hubs -> more valuable switch"
        print(f"  sanity: zero vol -> ${flat['time_value_usd']:,.0f}; corr 0 -> ${lo['time_value_usd']/1e6:.2f}M "
              f"> corr 0.99 -> ${hi['time_value_usd']/1e6:.2f}M")
    print("\nOK")
