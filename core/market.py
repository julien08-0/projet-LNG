# core/market.py
# Market data: real daily closes for JKM, TTF, Henry Hub and Brent, and the
# forward prices a desk actually trades against.
#
# Prices come from data/market_history.csv — real daily closes of the
# continuous front-month futures (config.MARKET_HISTORY_TICKERS), stored in
# the repo so the app runs offline and deterministically.
# Re-download with:  python core/market.py --refresh
#
# Two rules every getter obeys:
#   1. No look-ahead. The price "on" a date is the last close published on
#      or before it; weekends and holidays carry the previous close forward.
#   2. A price always belongs to a contract month. A continuous front-month
#      series is a chain of contracts: contract M is the front month between
#      the expiry of M-1 and its own expiry (config.CONTRACT_EXPIRY_RULE).
#      So on any date the series gives the forward price of exactly one
#      delivery month, and the close on M's expiry day is M's final
#      settlement. A month further out than the front month has no free
#      daily history (expired contract months aren't published) — its
#      forward is taken equal to the front month, i.e. a flat curve beyond
#      the prompt, and flagged "extrapolated".

import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import bisect
import csv
from datetime import datetime, date, timedelta, timezone
from functools import lru_cache

import requests

from config import (SIM_START_DATE, SPOT_HORIZON_DAYS, MARKET_HISTORY_FILE, MARKET_HISTORY_START,
                    MARKET_HISTORY_TICKERS, MMBTU_PER_MWH, CONTRACT_EXPIRY_RULE)

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HISTORY_PATH = os.path.join(PROJECT_ROOT, MARKET_HISTORY_FILE)

YAHOO_CHART_ENDPOINT = "https://query1.finance.yahoo.com/v8/finance/chart/{ticker}"

GAS_MARKERS = ("JKM", "TTF", "HH")
UNIT = {"JKM": "$/mmBtu", "TTF": "$/mmBtu", "HH": "$/mmBtu", "BRENT": "$/bbl"}

# A close older than this is "no data for that date" rather than carried
# forward — longer than any market holiday, short enough to catch a date
# outside the downloaded window.
MAX_STALE_DAYS = 7


def _to_date(value):
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value)[:10])


class MarketDataError(LookupError):
    """The price history doesn't cover a date the simulation needs."""


# ---------------------------------------------------------------------------
# Download (only used by --refresh)
# ---------------------------------------------------------------------------

def fetch_daily_closes(ticker, start_date, end_date):
    """Daily closes for one Yahoo ticker, {date: close}. Each bar's timestamp
    is shifted by the exchange's UTC offset so it lands on its trading day."""
    start_dt = datetime.combine(_to_date(start_date), datetime.min.time(), tzinfo=timezone.utc)
    end_dt   = datetime.combine(_to_date(end_date) + timedelta(days=1), datetime.min.time(), tzinfo=timezone.utc)

    resp = requests.get(
        YAHOO_CHART_ENDPOINT.format(ticker=ticker),
        params={"period1": int(start_dt.timestamp()), "period2": int(end_dt.timestamp()), "interval": "1d"},
        headers={"User-Agent": "Mozilla/5.0"},
        timeout=15,
    )
    resp.raise_for_status()
    result = resp.json()["chart"]["result"][0]
    gmtoffset = result["meta"].get("gmtoffset", 0)
    closes = result["indicators"]["quote"][0]["close"]

    out = {}
    for ts, close in zip(result.get("timestamp", []), closes):
        if close is not None:
            out[datetime.fromtimestamp(ts + gmtoffset, tz=timezone.utc).date()] = float(close)
    return out


def refresh_market_history(start_date, end_date, path=HISTORY_PATH):
    """Download every ticker and write the CSV (raw units: TTF in EUR/MWh)."""
    series = {name: fetch_daily_closes(ticker, start_date, end_date)
              for name, ticker in MARKET_HISTORY_TICKERS.items()}
    all_dates = sorted(set().union(*(s.keys() for s in series.values())))
    with open(path, "w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["date"] + list(series))
        for d in all_dates:
            writer.writerow([d.isoformat()] + [f"{series[n][d]:.4f}" if d in series[n] else "" for n in series])
    load_market_history.cache_clear()
    return {name: len(s) for name, s in series.items()}


# ---------------------------------------------------------------------------
# Load + point-in-time lookup
# ---------------------------------------------------------------------------

@lru_cache(maxsize=None)
def load_market_history(path=HISTORY_PATH):
    """{column: (sorted_dates, values)} in raw units."""
    if not os.path.exists(path):
        raise MarketDataError(f"{path} missing — run: python core/market.py --refresh")
    columns = {}
    with open(path, newline="") as f:
        for row in csv.DictReader(f):
            d = date.fromisoformat(row["date"])
            for name, raw in row.items():
                if name != "date" and raw not in ("", None):
                    columns.setdefault(name, []).append((d, float(raw)))
    return {name: ([d for d, _ in rows], [v for _, v in rows])
            for name, rows in ((n, sorted(r)) for n, r in columns.items())}


def _close_on_or_before(history, column, on_date):
    """(close, close_date) for the last close on or before on_date, or None."""
    if column not in history:
        return None
    dates, values = history[column]
    i = bisect.bisect_right(dates, on_date) - 1
    if i < 0 or (on_date - dates[i]).days > MAX_STALE_DAYS:
        return None
    return values[i], dates[i]


def get_price_on(marker, on_date, history=None):
    """
    Front-month price of `marker` known on `on_date`, in $/mmBtu ($/bbl for
    BRENT). TTF is converted from EUR/MWh at that day's EUR/USD.
    Returns {"price", "close_date"} or None if the history doesn't cover it.
    """
    history = history or load_market_history()
    on_date = _to_date(on_date)
    close = _close_on_or_before(history, marker, on_date)
    if close is None:
        return None
    price, close_date = close
    if marker == "TTF":
        fx = _close_on_or_before(history, "EURUSD", close_date)
        if fx is None:
            return None
        price = price * fx[0] / MMBTU_PER_MWH
    return {"price": round(price, 4), "close_date": close_date}


def require_price_on(marker, on_date, history=None):
    p = get_price_on(marker, on_date, history)
    if p is None:
        raise MarketDataError(f"no {marker} close on or before {on_date} in {MARKET_HISTORY_FILE}")
    return p


# ---------------------------------------------------------------------------
# Contract months
# ---------------------------------------------------------------------------

def month_start(d):
    return date(d.year, d.month, 1)


def shift_months(d, months):
    """First day of the month `months` away from d's month."""
    total = d.year * 12 + (d.month - 1) + months
    return date(total // 12, total % 12 + 1, 1)


def _previous_business_day(d):
    while d.weekday() >= 5:
        d -= timedelta(days=1)
    return d


@lru_cache(maxsize=None)
def contract_expiry(index, contract_month):
    """Last trading day of `index`'s futures for delivery month `contract_month`
    (weekends only — no exchange holiday calendar)."""
    rule, n = CONTRACT_EXPIRY_RULE[index]
    first = month_start(contract_month)
    if rule == "business_days_before_month":
        d, counted = first, 0
        while counted < n:
            d -= timedelta(days=1)
            if d.weekday() < 5:
                counted += 1
        return d
    if rule == "day_of_prior_month":
        prior = shift_months(first, -1)
        return _previous_business_day(date(prior.year, prior.month, n))
    if rule == "last_business_day_months_prior":
        return _previous_business_day(shift_months(first, -n + 1) - timedelta(days=1))
    raise ValueError(f"unknown expiry rule {rule}")


def front_contract(index, on_date):
    """Delivery month of the front-month contract trading on `on_date`."""
    on_date = _to_date(on_date)
    m = month_start(on_date)
    while contract_expiry(index, m) < on_date:
        m = shift_months(m, 1)
    return m


def contract_price(index, contract_month, as_of, history=None):
    """
    Price of `index` for delivery month `contract_month`, as known on `as_of`.

    status:
      "settled"      — as_of is on/after expiry: the final settlement
      "traded"       — the contract is the front month on as_of: its real close
      "extrapolated" — a later month than the front: front-month close, flat curve
    Raises MarketDataError if the history doesn't cover the date needed.
    """
    contract_month = month_start(_to_date(contract_month))
    as_of = _to_date(as_of)
    expiry = contract_expiry(index, contract_month)
    lookup = min(as_of, expiry)
    p = require_price_on(index, lookup, history)
    if as_of >= expiry:
        status = "settled"
    else:
        status = "traded" if front_contract(index, p["close_date"]) == contract_month else "extrapolated"
    return {"index": index, "contract": contract_month, "price": p["price"],
            "close_date": p["close_date"], "status": status}


_AVERAGE_CACHE = {}


def average_close(index, start, end, as_of=None, history=None):
    """Average of business-day closes over [start, end]. With as_of, days
    after as_of use the last close known on as_of (no look-ahead).
    Memoized per history object (a substituted history is never served
    from the cache)."""
    as_of = _to_date(as_of) if as_of is not None else None
    hist = history if history is not None else load_market_history()
    key = (id(hist), index, _to_date(start), _to_date(end), as_of)
    hit = _AVERAGE_CACHE.get(key)
    if hit is None or hit[0] is not hist:           # keep hist alive so its id can't be reused
        hit = _AVERAGE_CACHE[key] = (hist, _average_close(index, _to_date(start), _to_date(end), as_of, hist))
    return hit[1]


def _average_close(index, start, end, as_of, history):
    prices, d = [], start
    while d <= end:
        if d.weekday() < 5:
            lookup = d if as_of is None or d <= as_of else as_of
            prices.append(require_price_on(index, lookup, history)["price"])
        d += timedelta(days=1)
    return sum(prices) / len(prices)


# ---------------------------------------------------------------------------
# Series for charts, the spot desk and risk
# ---------------------------------------------------------------------------

def get_price_paths(start_date, n_days, markers=GAS_MARKERS, history=None):
    """One front-month price per CALENDAR day for each marker, from start_date."""
    start = _to_date(start_date)
    dates = [start + timedelta(days=i) for i in range(n_days)]
    return {"dates": dates,
            "paths": {m: [require_price_on(m, d, history)["price"] for d in dates] for m in markers}}


def daily_changes(markers, end_date, lookback_days, history=None):
    """
    Day-on-day changes of each marker's front-month price, in its own unit,
    over the `lookback_days` calendar days ending on end_date (inclusive),
    business days only, aligned across markers — strictly from data known
    on end_date. Used for historical VaR and volatility estimates.

    Roll days are dropped: when the front month rolls to the next contract,
    the continuous series jumps by the spread between two contracts, which
    is not a price move anyone holding a position experienced.

    Returns {"dates", "changes": {marker: [...]}, "levels": {marker: [(prev, cur), ...]},
             "rolls_excluded"}.
    """
    end = _to_date(end_date)
    days = [end - timedelta(days=i) for i in range(lookback_days, -1, -1)]
    days = [d for d in days if d.weekday() < 5]
    quotes = {m: [require_price_on(m, d, history) for d in days] for m in markers}
    out_dates, changes, levels, rolls = [], {m: [] for m in markers}, {m: [] for m in markers}, 0
    for i in range(1, len(days)):
        if any(front_contract(m, quotes[m][i - 1]["close_date"]) != front_contract(m, quotes[m][i]["close_date"])
               for m in markers if m in CONTRACT_EXPIRY_RULE):
            rolls += 1
            continue
        out_dates.append(days[i])
        for m in markers:
            prev, cur = quotes[m][i - 1]["price"], quotes[m][i]["price"]
            changes[m].append(cur - prev)
            levels[m].append((prev, cur))
    return {"dates": out_dates, "changes": changes, "levels": levels, "rolls_excluded": rolls}


# ---------------------------------------------------------------------------
# Self-test  (python core/market.py [--refresh])
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    print("=== core/market.py ===")
    sim_start = _to_date(SIM_START_DATE)

    if "--refresh" in sys.argv:
        start = _to_date(MARKET_HISTORY_START)
        end   = sim_start + timedelta(days=SPOT_HORIZON_DAYS + 90)
        print(f"\n-- Downloading {start} -> {end} --")
        for name, count in refresh_market_history(start, end).items():
            print(f"  {name:<7} {count} daily closes")

    history = load_market_history()
    print("\n-- History coverage --")
    for name, (dates, values) in history.items():
        print(f"  {name:<7} {dates[0]} -> {dates[-1]}  ({len(dates)} closes)")

    print("\n-- Contract expiries (exchange rules) --")
    assert contract_expiry("HH", date(2025, 4, 1)) == date(2025, 3, 27)    # NG Apr-25 expired 27 Mar 2025
    assert contract_expiry("TTF", date(2025, 4, 1)) == date(2025, 3, 28)
    assert contract_expiry("JKM", date(2025, 4, 1)) == date(2025, 3, 14)   # 15 Mar 2025 was a Saturday
    for idx in GAS_MARKERS:
        print(f"  {idx:<4} Apr-25 expires {contract_expiry(idx, date(2025, 4, 1))}, "
              f"front month on {sim_start}: {front_contract(idx, sim_start):%b-%y}")

    print(f"\n-- Forward prices as of {sim_start} vs final settlement --")
    for idx in GAS_MARKERS:
        for m in (date(2025, 3, 1), date(2025, 4, 1), date(2025, 5, 1)):
            f = contract_price(idx, m, sim_start)
            s = contract_price(idx, m, date(2025, 12, 31))
            print(f"  {idx:<4} {m:%b-%y}: {f['status']:<12} ${f['price']:7.3f} -> settled ${s['price']:7.3f} "
                  f"(close of {s['close_date']})")
            assert s["status"] == "settled"
    assert contract_price("HH", date(2025, 3, 1), sim_start)["status"] == "settled"
    assert contract_price("TTF", date(2025, 4, 1), sim_start)["status"] == "traded"
    assert contract_price("TTF", date(2025, 5, 1), sim_start)["status"] == "extrapolated"

    print("\n-- No look-ahead: a weekend carries the PREVIOUS close --")
    for marker in GAS_MARKERS:
        p = get_price_on(marker, sim_start)
        assert p["close_date"] <= sim_start
        print(f"  {marker:<4} on {sim_start} ({sim_start:%a}) -> close of {p['close_date']} = ${p['price']}")

    print("\n-- TTF conversion EUR/MWh -> USD/mmBtu --")
    raw_ttf = _close_on_or_before(history, "TTF", sim_start)
    raw_fx  = _close_on_or_before(history, "EURUSD", raw_ttf[1])
    expected = raw_ttf[0] * raw_fx[0] / MMBTU_PER_MWH
    print(f"  {raw_ttf[0]:.3f} EUR/MWh x {raw_fx[0]:.4f} / {MMBTU_PER_MWH} = ${expected:.3f}/mmBtu")
    assert abs(get_price_on("TTF", sim_start)["price"] - expected) < 0.001

    print("\n-- Outside the history: an explicit error, never an invented price --")
    try:
        contract_price("JKM", date(2015, 1, 1), date(2014, 12, 1))
        raise AssertionError("expected MarketDataError")
    except MarketDataError as e:
        print(f"  OK, {e}")

    print("\n-- Spot window and VaR look-back covered --")
    window = get_price_paths(sim_start, SPOT_HORIZON_DAYS + 60)
    for marker, series in window["paths"].items():
        print(f"  {marker:<4} day0 ${series[0]:.2f}  min ${min(series):.2f}  max ${max(series):.2f}")
    from config import VAR_LOOKBACK_DAYS
    ch = daily_changes(GAS_MARKERS + ("BRENT",), sim_start, VAR_LOOKBACK_DAYS)
    print(f"  {len(ch['dates'])} daily changes before {sim_start} for VaR ({ch['rolls_excluded']} roll days excluded)")
    assert contract_expiry("BRENT", date(2025, 5, 1)) == date(2025, 3, 31)   # ICE Brent May-25
    print("\nOK")
