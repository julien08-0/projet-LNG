# core/market.py
# Market data: real historical daily closes for JKM, TTF, HH (and Brent).
#
# Prices come from data/market_history.csv — a snapshot of real daily
# closes downloaded from Yahoo Finance's public chart endpoint (front-month
# futures, see config.MARKET_HISTORY_TICKERS). The simulation window is in
# the past (config.SIM_START_DATE), so the history never changes once
# downloaded: storing it in the repo keeps the app fast, offline and
# deterministic, and avoids depending on an unofficial endpoint at runtime.
# Re-download with:  python core/market.py --refresh
#
# The one rule every getter here obeys: the price "on" a date is the last
# close published ON OR BEFORE that date — never a later one. Weekends and
# holidays carry the previous close forward; nothing is ever back-filled
# from the future.

import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import bisect
import csv
from datetime import datetime, date, timedelta, timezone
from functools import lru_cache

import requests

from config import (
    SIM_START_DATE, MARKET_HISTORY_FILE, MARKET_HISTORY_TICKERS, MMBTU_PER_MWH,
    PRICE_JKM, PRICE_TTF, PRICE_HH, PRICE_BRENT,
)

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HISTORY_PATH = os.path.join(PROJECT_ROOT, MARKET_HISTORY_FILE)

YAHOO_CHART_ENDPOINT = "https://query1.finance.yahoo.com/v8/finance/chart/{ticker}"

GAS_MARKERS = ("JKM", "TTF", "HH")

# A close older than this is treated as "no data for that date" rather than
# carried forward — longer than any real market holiday (Lunar New Year,
# Christmas), short enough to catch a date outside the downloaded window.
MAX_STALE_DAYS = 7

FALLBACK_PRICE = {"JKM": PRICE_JKM, "TTF": PRICE_TTF, "HH": PRICE_HH, "BRENT": PRICE_BRENT}


def _to_date(value):
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value)[:10])


# ---------------------------------------------------------------------------
# Download (only used by --refresh)
# ---------------------------------------------------------------------------

def fetch_daily_closes(ticker, start_date, end_date):
    """
    Daily closes for one Yahoo ticker between two dates (inclusive).
    Returns {date: close}. Each bar's timestamp is shifted by the
    exchange's own UTC offset before taking the date, so a bar stamped
    05:00 UTC on a New York exchange lands on the right trading day.
    """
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
        if close is None:
            continue
        day = datetime.fromtimestamp(ts + gmtoffset, tz=timezone.utc).date()
        out[day] = float(close)
    return out


def refresh_market_history(start_date, end_date, path=HISTORY_PATH):
    """Download every ticker in config.MARKET_HISTORY_TICKERS and write the CSV (raw units)."""
    series = {name: fetch_daily_closes(ticker, start_date, end_date)
              for name, ticker in MARKET_HISTORY_TICKERS.items()}
    all_dates = sorted(set().union(*(s.keys() for s in series.values())))

    with open(path, "w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["date"] + list(series.keys()))
        for d in all_dates:
            writer.writerow([d.isoformat()] + [
                f"{series[name][d]:.4f}" if d in series[name] else "" for name in series
            ])

    load_market_history.cache_clear()
    return {name: len(s) for name, s in series.items()}


# ---------------------------------------------------------------------------
# Load + point-in-time lookup
# ---------------------------------------------------------------------------

@lru_cache(maxsize=None)
def load_market_history(path=HISTORY_PATH):
    """
    {column: (sorted_dates, values)} in raw units (TTF in EUR/MWh), or
    None if the file doesn't exist.
    """
    if not os.path.exists(path):
        return None

    columns = {}
    with open(path, newline="") as f:
        for row in csv.DictReader(f):
            d = date.fromisoformat(row["date"])
            for name, raw in row.items():
                if name == "date" or raw in ("", None):
                    continue
                columns.setdefault(name, []).append((d, float(raw)))

    return {name: ([d for d, _ in rows], [v for _, v in rows])
            for name, rows in ((n, sorted(r)) for n, r in columns.items())}


def _close_on_or_before(history, column, on_date):
    """(close, close_date) for the last close on or before on_date, or None."""
    if history is None or column not in history:
        return None
    dates, values = history[column]
    i = bisect.bisect_right(dates, on_date) - 1
    if i < 0 or (on_date - dates[i]).days > MAX_STALE_DAYS:
        return None
    return values[i], dates[i]


def get_price_on(marker, on_date, history=None):
    """
    Real price of `marker` known on `on_date`, in USD/mmBtu (USD/bbl for
    BRENT). TTF is converted from EUR/MWh with that same day's EUR/USD.
    Returns {"price", "close_date"} or None if the history doesn't cover it.
    """
    if history is None:
        history = load_market_history()
    on_date = _to_date(on_date)

    close = _close_on_or_before(history, marker, on_date)
    if close is None:
        return None
    price, close_date = close

    if marker == "TTF":
        fx = _close_on_or_before(history, "EURUSD", on_date)
        if fx is None:
            return None
        price = price * fx[0] / MMBTU_PER_MWH

    return {"price": round(price, 3), "close_date": close_date}


def get_price_paths(start_date, n_days, history=None):
    """
    One real price per CALENDAR day for each gas marker (JKM, TTF, HH),
    starting at start_date — the shape core/spot.py's day-indexed
    simulation expects. Returns {"paths": {marker: [...]}, "dates": [...]}
    or None if any day of the window isn't covered by the history (the
    caller then falls back to the synthetic model rather than silently
    mixing real and invented prices).
    """
    if history is None:
        history = load_market_history()
    if history is None:
        return None

    start = _to_date(start_date)
    dates = [start + timedelta(days=i) for i in range(n_days)]
    paths = {}
    for marker in GAS_MARKERS:
        series = []
        for d in dates:
            p = get_price_on(marker, d, history)
            if p is None:
                return None
            series.append(p["price"])
        paths[marker] = series
    return {"paths": paths, "dates": dates}


# ---------------------------------------------------------------------------
# Snapshot — public entry point for core/pnl.py / optimizer / disruption
# ---------------------------------------------------------------------------

def get_market_snapshot(as_of=SIM_START_DATE):
    """
    One consistent set of prices — the real closes known on `as_of`
    (default: the simulation start date, i.e. decision time). Fetched once
    and reused across a whole assignment batch by core/pnl.py.
    Falls back to the static config.py values per marker if the history
    doesn't cover that date.
    """
    history = load_market_history()
    snapshot = {}
    for marker in GAS_MARKERS + ("BRENT",):
        unit_key = "price_usd_bbl" if marker == "BRENT" else "price_usd_mmbtu"
        real = get_price_on(marker, as_of, history)
        if real is not None:
            snapshot[marker] = {
                unit_key: real["price"],
                "source": f"real close {real['close_date'].isoformat()} ({MARKET_HISTORY_TICKERS[marker]})",
            }
        else:
            snapshot[marker] = {unit_key: FALLBACK_PRICE[marker], "source": "fallback (config.py)"}
    return snapshot


# ---------------------------------------------------------------------------
# Self-test  (python core/market.py [--refresh])
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    from config import SPOT_HORIZON_DAYS

    print("=== core/market.py ===")

    sim_start = _to_date(SIM_START_DATE)

    if "--refresh" in sys.argv:
        # Covers the full spot window (horizon + core/spot.py's 60-day
        # settlement buffer), and starts ~3 months before day 0: oil-indexed
        # contracts average Brent over the 3 months BEFORE delivery/loading
        # (core/pricing.py), and day 0 needs a prior close to carry forward.
        start = sim_start - timedelta(days=100)
        end   = sim_start + timedelta(days=SPOT_HORIZON_DAYS + 60 + 10)
        print(f"\n-- Downloading {start} -> {end} --")
        for name, count in refresh_market_history(start, end).items():
            print(f"  {name:<7} {count} daily closes")

    history = load_market_history()
    assert history is not None, f"{HISTORY_PATH} missing — run: python core/market.py --refresh"

    print("\n-- History coverage --")
    for name, (dates, values) in history.items():
        print(f"  {name:<7} {dates[0]} -> {dates[-1]}  ({len(dates)} closes)")

    print(f"\n-- Snapshot as of sim start ({SIM_START_DATE}) --")
    for marker, data in get_market_snapshot().items():
        key = "price_usd_bbl" if marker == "BRENT" else "price_usd_mmbtu"
        unit = "bbl" if marker == "BRENT" else "mmBtu"
        print(f"  {marker:<6} ${data[key]}/{unit}  [{data['source']}]")
        assert "fallback" not in data["source"], f"{marker} should come from the real history"

    print("\n-- No look-ahead: a weekend date carries the PREVIOUS close, never the next one --")
    saturday = sim_start   # 2025-03-01
    for marker in GAS_MARKERS:
        p = get_price_on(marker, saturday)
        assert p["close_date"] <= saturday, f"{marker}: used a close from after {saturday}"
        print(f"  {marker:<4} on {saturday} ({saturday.strftime('%a')}) -> close of {p['close_date']} = ${p['price']}")

    print("\n-- TTF conversion EUR/MWh -> USD/mmBtu --")
    raw_ttf = _close_on_or_before(history, "TTF", sim_start)
    raw_fx  = _close_on_or_before(history, "EURUSD", sim_start)
    expected = raw_ttf[0] * raw_fx[0] / MMBTU_PER_MWH
    print(f"  {raw_ttf[0]:.3f} EUR/MWh x {raw_fx[0]:.4f} / {MMBTU_PER_MWH} = ${expected:.3f}/mmBtu")
    assert abs(get_price_on("TTF", sim_start)["price"] - expected) < 0.001

    print("\n-- A date outside the downloaded window is NOT covered (no invented price) --")
    assert get_price_on("JKM", date(2015, 1, 1)) is None
    assert get_market_snapshot(as_of="2015-01-01")["JKM"]["source"] == "fallback (config.py)"
    print("  OK, 2015-01-01 -> None, snapshot falls back to config.py")

    print("\n-- Calendar-day price paths over the spot window --")
    window = get_price_paths(sim_start, SPOT_HORIZON_DAYS + 60)
    assert window is not None, "history doesn't cover the full spot window — run --refresh"
    for marker, series in window["paths"].items():
        print(f"  {marker:<4} day0 ${series[0]:.2f}  min ${min(series):.2f}  max ${max(series):.2f}  last ${series[-1]:.2f}")

    print("\nOK")
