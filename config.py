# config.py
# Single source of truth for all parameters.
# No logic, no imports, just values.

# ---------------------------------------------------------------------------
# Physical — LNG properties
# ---------------------------------------------------------------------------

LNG_ENERGY_DENSITY_MMBTU_PER_M3 = 21.0   # mmBtu per m³ at -162°C
LNG_BOILING_POINT_CELSIUS        = -162.0

# ---------------------------------------------------------------------------
# Boil-off rates by vessel class (fraction of cargo per day)
# ---------------------------------------------------------------------------

BOILOFF_RATE = {
    "Q-Max":  0.00150,   # 0.150% /day
    "Q-Flex": 0.00150,   # 0.150% /day
    "TFDE":   0.00100,   # 0.100% /day — re-liquefaction capable
    "STEAM":  0.00150,   # 0.150% /day — older vessels
}

# ---------------------------------------------------------------------------
# Heel fractions by vessel class (fraction of total capacity, non-commercial)
# ---------------------------------------------------------------------------

HEEL_FRACTION = {
    "Q-Max":  0.030,   # 3%
    "Q-Flex": 0.030,   # 3%
    "TFDE":   0.040,   # 4%
    "STEAM":  0.050,   # 5%
}

# ---------------------------------------------------------------------------
# Max draft by vessel class (meters, laden)
# ---------------------------------------------------------------------------

MAX_DRAFT_M = {
    "Q-Max":  12.5,
    "Q-Flex": 12.0,
    "TFDE":   11.5,
    "STEAM":  11.5,
}

# ---------------------------------------------------------------------------
# Daily fuel consumption by vessel class (mmBtu/day)
# ---------------------------------------------------------------------------

DAILY_FUEL_CONSUMPTION_MMBTU = {
    "Q-Max":  700.0,
    "Q-Flex": 650.0,
    "TFDE":   580.0,
    "STEAM":  750.0,
}

# ---------------------------------------------------------------------------
# Boil-off corrections
# ---------------------------------------------------------------------------

BOG_TEMP_REFERENCE_CELSIUS    = 15.0   # baseline temperature
BOG_TEMP_SENSITIVITY_PER_5C   = 0.01   # +1% BOG rate per +5°C above reference
BOG_WARMUP_PENALTY_MULTIPLIER = 1.40   # +40% BOG if tanks insufficiently cooled
BOG_ANCHOR_RATE_FRACTION      = 0.50   # BOG rate at anchor vs underway

# ---------------------------------------------------------------------------
# Simulation calendar
# ---------------------------------------------------------------------------

# Day 0 of every simulation (contracts, spot, Fleet Map). Deliberately in
# the past: every price the simulation needs — including the sell price
# on a voyage's arrival day — is a real, already-published market close.
SIM_START_DATE = "2025-03-01"

# ---------------------------------------------------------------------------
# Market prices — real historical closes (core/market.py)
# ---------------------------------------------------------------------------

# Daily closes, stored in data/market_history.csv (refresh with
# `python core/market.py --refresh`). Front-month futures are used as the
# spot proxy for each benchmark — the only free daily series available
# for JKM/TTF (Platts / ICE spot assessments are paid feeds).
MARKET_HISTORY_FILE = "data/market_history.csv"
MARKET_HISTORY_TICKERS = {
    "JKM":    "JKM=F",      # NYMEX JKM (Platts) LNG futures, USD/mmBtu
    "TTF":    "TTF=F",      # ICE Dutch TTF futures, EUR/MWh -> converted to USD/mmBtu
    "HH":     "NG=F",       # NYMEX Henry Hub futures, USD/mmBtu
    "BRENT":  "BZ=F",       # ICE Brent futures, USD/bbl — informational only
    "EURUSD": "EURUSD=X",   # used to convert TTF from EUR/MWh
}
MMBTU_PER_MWH = 3.412

# Static fallback prices (USD/mmBtu), used ONLY if data/market_history.csv
# is missing or doesn't cover the requested dates — roughly the real
# market levels around SIM_START_DATE, so a fallback run stays plausible.
PRICE_TTF = 13.30   # Title Transfer Facility (European spot)
PRICE_HH  =  4.30   # Henry Hub (US benchmark)
PRICE_HFO = 12.00   # Heavy fuel oil equivalent (bunker saving calc)
PRICE_BRENT = 73.00 # $/bbl — informational only, not consumed by core/pnl.py yet
PRICE_JKM = 14.00   # Japan/Korea Marker (Asian spot)

# Static fallback FX rates (USD -> quote currency). Informational only —
# nothing in core/pnl.py converts currency yet.
FX_RATE_USD_TO = {
    "EUR": 0.96,
    "JPY": 150.00,
}

# ---------------------------------------------------------------------------
# Operations
# ---------------------------------------------------------------------------

DEFAULT_LAYTIME_LOADING_HOURS   = 24.0   # Free berth time at load port
DEFAULT_LAYTIME_DISCHARGE_HOURS = 24.0   # Free berth time at discharge port

# Ballast (empty) vs laden (loaded) speed — a ship rides higher and meets
# less resistance empty, so ballast speed is a bit faster in practice.
# BALLAST_SPEED_BONUS_KNOTS is the default gap used when a vessel is added
# via Fleet Management (only laden speed is asked for there); vessels in
# data/vessels.py carry both explicitly.
DEFAULT_LADEN_SPEED_KNOTS   = 17.0   # Planning speed (eco), loaded
BALLAST_SPEED_BONUS_KNOTS   = 0.5
DEFAULT_BALLAST_SPEED_KNOTS = DEFAULT_LADEN_SPEED_KNOTS + BALLAST_SPEED_BONUS_KNOTS
FULL_SPEED_KNOTS            = 19.0   # Catch-up speed after disruption

DEMURRAGE_RATE = {
    "Q-Max":  150_000,
    "Q-Flex": 120_000,
    "TFDE":    95_000,
    "STEAM":   80_000,
}

# ---------------------------------------------------------------------------
# Canal parameters
# ---------------------------------------------------------------------------

SUEZ_TRANSIT_HOURS   = 16.0
SUEZ_TOLL_USD        = 600_000

PANAMA_TRANSIT_HOURS = 24.0
PANAMA_TOLL_USD      = 350_000

# ---------------------------------------------------------------------------
# Weather delay — core/routing.py used to add a single flat constant per
# route branch (every Gulf->Europe voyage got the identical +18h, forever).
# Real weather varies leg to leg. Reproducible per route instead of a live
# marine-weather feed (a full route spans many waypoints over many transit
# days — not the single fixed point train_ops/core/weather.py can query):
# each (origin, destination, branch) draws its own value, seeded so it's
# stable within a run rather than jittering on every rerun.
# ---------------------------------------------------------------------------

WEATHER_DELAY_VOLATILITY_FRACTION = 0.30   # +/-30% around the base estimate
WEATHER_DELAY_SEED                = 11

# ---------------------------------------------------------------------------
# Market price marker by terminal (for P&L / destination choice, and for
# core/spot.py's regional buy/sell prices). Live/fallback price resolution
# lives in core/market.py, not here.
#
# Loading terminals are included too (RAS-LAFFAN, SABINE-PASS) — they only
# matter for core/spot.py, which needs a "buy" price on the loading side.
# core/pnl.py only ever looks up the destination terminal, so adding these
# is additive and doesn't change existing contract P&L.
# ---------------------------------------------------------------------------

TERMINAL_PRICE_MARKER = {
    "FUTTSU":         "JKM",
    "ZEEBRUGGE":      "TTF",
    "GATE-ROTTERDAM": "TTF",
    "AL-ZOUR":        "JKM",   # no dedicated MENA marker modeled — Asia/MENA proxy
    "RAS-LAFFAN":     "JKM",   # Qatari cargoes commonly netback-priced off Asian benchmarks
    "SABINE-PASS":    "HH",    # standard US LNG feedgas indexation (HH + liquefaction fee)
}

# ---------------------------------------------------------------------------
# Spot market simulation (core/spot.py) — daily regional price paths and
# the opportunistic dispatch decision.
# ---------------------------------------------------------------------------

# Shared by ui/map.py (day slider range) and ui/spot.py (simulation window +
# price chart) — the two MUST agree, otherwise the map can show a vessel
# still mid-voyage on the last visible day while the Trade Log already
# reports that same voyage as fully settled (realized price, GAIN/LOSS).
# 90 days, not 46: real-routed ballast + laden legs on a long haul (e.g.
# Sabine Pass <-> Futtsu, ~25-30 days each way) can settle past day 60 —
# the window has to comfortably outlast the longest voyage it dispatches,
# not just the shortest.
SPOT_HORIZON_DAYS = 90

# --- Synthetic price model: FALLBACK ONLY ---
# By default the spot simulation runs on real historical closes
# (data/market_history.csv). The parameters below drive the synthetic
# random walk used only when that history is unavailable for the window.
#
# Daily volatility of each regional benchmark, as a fraction of price
# (e.g. 0.02 = 2%/day standard deviation of the daily log-return). Applied
# as a bounded random walk seeded by SPOT_PRICE_SEED — same seed, same
# price path, every run (reproducible for demos and tests).
SPOT_DAILY_VOLATILITY = {
    "JKM": 0.030,
    "TTF": 0.030,
    "HH":  0.050,   # HH is historically more volatile than the LNG spot markers
}
SPOT_PRICE_SEED = 2650

# Mean reversion: commodity prices don't drift forever — new supply shows
# up when prices run high, producers cut back when they run low, both pull
# the price back toward a level the market can sustain. Modeled as an
# Ornstein-Uhlenbeck-style pull toward the anchor each day, proportional to
# how far the (log) price has drifted. 0.03 = ~3% of the gap closes daily.
SPOT_MEAN_REVERSION_SPEED = 0.03

# Correlation: JKM and TTF arbitrage each other via floating LNG cargoes
# (a cargo can be redirected from Europe to Asia and back, which pulls the
# two prices together), so they mostly move on a shared "world gas market"
# shock each day, with their own idiosyncratic noise on top. HH is a
# domestic US benchmark, structurally decoupled from both — drawn fully
# independently (0 loading on the shared factor).
SPOT_JKM_TTF_CORRELATION = 0.70

# A spot voyage is only dispatched if its expected margin (computed with
# today's prices — the only prices known at decision time) clears this
# floor. 0 = dispatch anything with a positive expected margin.
SPOT_MIN_EXPECTED_MARGIN_USD = 0.0

# US Gulf Coast FOB cargo cost is NOT the raw Henry Hub commodity price —
# HH is wellhead/feedgas, not delivered LNG. Standard US offtake SPA
# formula (Cheniere-style): 115% of Henry Hub, plus a liquefaction tolling
# fee. Applied only to HH-linked loading terminals in core/spot.py — JKM/TTF
# loading terminals are already a landed-price proxy, no fee on top.
HH_INDEXATION_FACTOR       = 1.15
LIQUEFACTION_FEE_USD_MMBTU = 3.00

# ---------------------------------------------------------------------------
# Contract pricing formulas (core/pricing.py)
# ---------------------------------------------------------------------------
# A formula is {"index", "slope", "constant", "period"}:
#   price ($/mmBtu) = slope x average(index over period) + constant
#   index  : "JKM" | "TTF" | "HH" | "BRENT" ($/bbl — slope is then the usual
#            "% of Brent" oil-indexation slope) | "DESTINATION" (the hub of
#            whichever terminal the cargo is delivered to)
#   period : "delivery_month"      — calendar month of the contractual delivery window
#            "loading_month"       — calendar month of the laycan
#            "3m_before_delivery"  — the 3 calendar months before the delivery month
#            "3m_before_loading"   — the 3 calendar months before the loading month
#            "arrival_day"         — single close on the actual arrival date (spot sale)
#
# Supply (purchase) side, by loading terminal — a cargo can override it
# with its own "purchase_pricing".
SUPPLY_PRICING_BY_TERMINAL = {
    # US Gulf FOB offtake, Cheniere-style SPA: 115% HH (loading month) + tolling fee.
    "SABINE-PASS": {"index": "HH", "slope": HH_INDEXATION_FACTOR,
                    "constant": LIQUEFACTION_FEE_USD_MMBTU, "period": "loading_month"},
    # Qatari term supply, oil-indexed FOB with a 3-month Brent lag (assumed
    # slope — typical term slopes sit around 11-13% of Brent).
    "RAS-LAFFAN":  {"index": "BRENT", "slope": 0.115, "constant": 0.0,
                    "period": "3m_before_loading"},
}

# Sale side when a cargo has no "sale_pricing" of its own: sold at the hub
# price of the destination it's delivered to, on arrival (uncommitted /
# spot-like cargo — the destination choice is then an arbitrage decision).
DEFAULT_SALE_PRICING = {"index": "DESTINATION", "slope": 1.0, "constant": 0.0, "period": "arrival_day"}

# ---------------------------------------------------------------------------
# Freight rates (simulated charter cost by vessel class, USD/day)
# ---------------------------------------------------------------------------

FREIGHT_RATE_USD_PER_DAY = {
    "Q-Max":  95_000,
    "Q-Flex": 85_000,
    "TFDE":   70_000,
    "STEAM":  60_000,
}


# ---------------------------------------------------------------------------
# Self-test
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    print("=== config.py ===")

    print("\n-- Boil-off rates --")
    for cls, rate in BOILOFF_RATE.items():
        print(f"  {cls:<8} {rate*100:.3f}% /day")

    print("\n-- Heel fractions --")
    for cls, frac in HEEL_FRACTION.items():
        print(f"  {cls:<8} {frac*100:.1f}%")

    print("\n-- Max draft --")
    for cls, draft in MAX_DRAFT_M.items():
        print(f"  {cls:<8} {draft}m")

    print("\n-- Fallback market prices (real closes: data/market_history.csv) --")
    print(f"  sim start : {SIM_START_DATE}")
    print(f"  JKM   : ${PRICE_JKM}/mmBtu")
    print(f"  TTF   : ${PRICE_TTF}/mmBtu")
    print(f"  HH    : ${PRICE_HH}/mmBtu")
    print(f"  HFO   : ${PRICE_HFO}/mmBtu")
    print(f"  Brent : ${PRICE_BRENT}/bbl (informational)")

    print("\n-- FX rates (USD ->) --")
    for currency, rate in FX_RATE_USD_TO.items():
        print(f"  {currency:<4} {rate}")

    print("\n-- Demurrage rates --")
    for cls, rate in DEMURRAGE_RATE.items():
        print(f"  {cls:<8} ${rate:,.0f}/day")

    print("\n-- Canals --")
    print(f"  Suez   : {SUEZ_TRANSIT_HOURS}h  ${SUEZ_TOLL_USD:,.0f}")
    print(f"  Panama : {PANAMA_TRANSIT_HOURS}h  ${PANAMA_TOLL_USD:,.0f}")

    print("\n-- Terminal price markers --")
    for term, marker in TERMINAL_PRICE_MARKER.items():
        print(f"  {term:<16} {marker}")

    print("\n-- Freight rates --")
    for cls, rate in FREIGHT_RATE_USD_PER_DAY.items():
        print(f"  {cls:<8} ${rate:,.0f}/day")

    print("\n-- Spot market simulation --")
    print(f"  horizon                 {SPOT_HORIZON_DAYS} days")
    for marker, vol in SPOT_DAILY_VOLATILITY.items():
        print(f"  {marker:<4} daily volatility {vol*100:.1f}%")
    print(f"  seed                    {SPOT_PRICE_SEED}")
    print(f"  min expected margin     ${SPOT_MIN_EXPECTED_MARGIN_USD:,.0f}")
    print(f"  mean reversion speed    {SPOT_MEAN_REVERSION_SPEED*100:.0f}%/day")
    print(f"  JKM/TTF correlation     {SPOT_JKM_TTF_CORRELATION*100:.0f}%")

    print("\nOK")
