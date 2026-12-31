# config.py
# Single source of truth for every physical, commercial and market
# parameter. No logic, no imports — just values, each with where it comes
# from or why it was chosen.

# ---------------------------------------------------------------------------
# Simulation calendar
# ---------------------------------------------------------------------------

# Day 0 of every simulation (contract decisions, spot desk, Fleet Map).
# Deliberately in the past: every price the simulation needs — including
# the settlement of a contract month that was still in the future on day 0
# — is a real, already-published market close.
SIM_START_DATE = "2025-03-01"

# Spot desk / Fleet Map horizon. Long enough for a US Gulf -> Asia round
# trip (~50 days) to settle inside the window.
SPOT_HORIZON_DAYS = 90

# ---------------------------------------------------------------------------
# LNG physics
# ---------------------------------------------------------------------------

LNG_ENERGY_DENSITY_MMBTU_PER_M3 = 21.0   # mmBtu per m³ of LNG at -162°C (typical lean LNG)

# Natural boil-off rate of the cargo tanks, fraction of the cargo per day.
BOILOFF_RATE = {
    "Q-Max":  0.0013,   # membrane, 2008-10 builds
    "Q-Flex": 0.0013,
    "MEGI":   0.0010,   # modern 174k two-stroke (ME-GI / X-DF), the 2025 market standard
    "TFDE":   0.0012,   # tri-fuel diesel-electric, 2006-2015 builds
    "STEAM":  0.0015,   # steam turbine, older and less insulated
}

# Boil-off at anchor (waiting for a laycan or a delivery window) vs underway.
BOG_ANCHOR_RATE_FRACTION = 0.50

# Temperature correction: warmer sea and air -> more heat ingress.
BOG_TEMP_REFERENCE_CELSIUS  = 15.0   # baseline temperature
BOG_TEMP_SENSITIVITY_PER_5C = 0.01   # +1% BOG rate per +5°C above reference
BOG_WARMUP_PENALTY_MULTIPLIER = 1.40 # +40% BOG if the tanks arrive insufficiently cooled
AMBIENT_TEMP_CELSIUS = 28.0          # used for every voyage (tropical legs dominate the routes)

# Heel: LNG deliberately kept on board after discharge so the tanks stay
# cold for the next loading. Fraction of tank capacity, never sold.
HEEL_FRACTION = {
    "Q-Max":  0.030,
    "Q-Flex": 0.030,
    "MEGI":   0.030,
    "TFDE":   0.040,
    "STEAM":  0.050,
}

# Laden draft by class (m) — checked against each terminal's max draft.
MAX_DRAFT_M = {
    "Q-Max":  12.5,
    "Q-Flex": 12.0,
    "MEGI":   11.5,
    "TFDE":   11.5,
    "STEAM":  11.5,
}

# Propulsion energy demand at service speed, mmBtu/day (all fuels).
# Order of magnitude from published consumption: ~110-130 t/day LNG-eq for
# a TFDE at 18 kn, ~70-80 t/day for a two-stroke 174k, ~150-170 t/day for
# a steam turbine (1 t LNG ≈ 52 mmBtu, 1 t VLSFO ≈ 39 mmBtu).
DAILY_FUEL_CONSUMPTION_MMBTU = {
    "Q-Max":  4_600,
    "Q-Flex": 4_000,
    "MEGI":   3_400,
    "TFDE":   4_200,
    "STEAM":  5_600,
}

# Bunker fuel (VLSFO) price. Fuel bought = propulsion not covered by
# burnt boil-off + the energy to run a reliquefaction plant. Ballast, all
# propulsion fuel is bought (heel boil-off burnt in ballast is ignored —
# a conservative simplification).
VLSFO_PRICE_USD_PER_TONNE = 530.0    # Rotterdam / Singapore VLSFO, Q1 2025 (~$500-560/t)
VLSFO_MMBTU_PER_TONNE     = 39.0
VLSFO_PRICE_USD_MMBTU     = VLSFO_PRICE_USD_PER_TONNE / VLSFO_MMBTU_PER_TONNE

# What happens to the boil-off gas (BOG), by class:
#   burns_gas : the engines can run on BOG (dual-fuel / steam). Laden, BOG
#               is burnt as fuel first, up to the engines' demand.
#   reliq     : share of the BOG NOT burnt as fuel (surplus at sea, all of
#               it at anchor) that a reliquefaction plant returns to the
#               tanks as LNG. The rest goes to the gas combustion unit (GCU):
#               flared, lost.
#   - Q-Max / Q-Flex (as built): slow-speed diesels on fuel oil that can't
#     burn gas -> full reliquefaction plant, all BOG back to the cargo.
#   - MEGI (ME-GI / X-DF): BOG burnt first, partial reliquefaction (PRS)
#     of the surplus.
#   - TFDE / STEAM: burn BOG, no reliquefaction; the surplus is flared.
BOG_HANDLING = {
    "Q-Max":  {"burns_gas": False, "reliq": 0.98},
    "Q-Flex": {"burns_gas": False, "reliq": 0.98},
    "MEGI":   {"burns_gas": True,  "reliq": 0.50},
    "TFDE":   {"burns_gas": True,  "reliq": 0.0},
    "STEAM":  {"burns_gas": True,  "reliq": 0.0},
}
# Fuel energy to reliquefy 1 mmBtu of BOG: a Q-Max plant draws ~6 MW from
# diesel generators to handle ~0.1%/day of a 266k m3 cargo -> ~0.2.
RELIQUEFACTION_FUEL_PER_MMBTU = 0.20

# Canal size limits: a Q-Max (beam ~55 m) does not fit the Neopanamax
# locks (51.25 m), so it can never route via Panama.
PANAMA_INELIGIBLE_CLASSES = {"Q-Max"}

# ---------------------------------------------------------------------------
# Speeds
# ---------------------------------------------------------------------------

DEFAULT_LADEN_SPEED_KNOTS   = 17.0   # planning (eco) speed, loaded
BALLAST_SPEED_BONUS_KNOTS   = 0.5    # an empty ship rides higher and is a bit faster
DEFAULT_BALLAST_SPEED_KNOTS = DEFAULT_LADEN_SPEED_KNOTS + BALLAST_SPEED_BONUS_KNOTS

# ---------------------------------------------------------------------------
# Shipping costs
# ---------------------------------------------------------------------------

# Cost of using a ship for one day, by class, in USD/day. The fleet is
# time-chartered: the hire itself is paid whatever the ship does, so the
# economic cost of committing it to a voyage is what it could earn
# re-let on the spot charter market instead (opportunity cost). 2025 was
# a historically weak freight market — newbuild deliveries swamped demand:
#   - 174k two-stroke, Atlantic spot: ~$25,000/day in early March 2025
#     (Clarksons, via Riviera Maritime Media)
#   - steam turbine: ~$700/day monthly average in March 2025 (Gulf Times) —
#     effectively unemployable, $5,000 kept as a floor for crew/upkeep
#   - TFDE trades at a steep discount to two-strokes (worse fuel economy)
#   - Q-Flex/Q-Max barely trade spot (Qatar-dedicated); priced off the
#     two-stroke rate, scaled for size.
CHARTER_RATE_USD_PER_DAY = {
    "Q-Max":  35_000,
    "Q-Flex": 30_000,
    "MEGI":   25_000,
    "TFDE":   15_000,
    "STEAM":   5_000,
}

# Port and agency costs per call (pilotage, towage, berth dues, agency).
PORT_COST_USD_PER_CALL = 150_000

# Canal transits — one transit per crossing, laden or ballast.
SUEZ_TRANSIT_HOURS   = 16.0
SUEZ_TOLL_USD        = 600_000
PANAMA_TRANSIT_HOURS = 24.0
PANAMA_TOLL_USD      = 400_000   # Neopanamax LNG carrier, toll + booking slot

# Chokepoints closed in the BASE CASE, not as a scenario: since the Houthi
# attacks of December 2023, LNG carriers have stopped transiting
# Bab-el-Mandeb, so Qatar -> Europe sails around the Cape of Good Hope
# (~+9 days each way). Every route, contract and spot decision is built
# on that reality; the Disruption simulator can close further chokepoints
# on top of it (Hormuz, Panama, Malacca...).
BASELINE_CLOSED_CHOKEPOINTS = frozenset({"BAB_EL_MANDEB"})

# Weather delay: each (origin, destination, branch) draws its own value
# around a base estimate, seeded so a route is stable within a run.
WEATHER_DELAY_VOLATILITY_FRACTION = 0.30   # +/-30% around the base estimate
WEATHER_DELAY_SEED                = 11

# ---------------------------------------------------------------------------
# Market data
# ---------------------------------------------------------------------------

# Daily closes, stored in data/market_history.csv (refresh with
# `python core/market.py --refresh`). Continuous front-month futures —
# the only free daily series for JKM and TTF (Platts and ICE assessments
# are paid feeds).
MARKET_HISTORY_FILE = "data/market_history.csv"
MARKET_HISTORY_START = "2024-06-01"   # 9 months before day 0: Brent lags + VaR look-back
MARKET_HISTORY_TICKERS = {
    "JKM":    "JKM=F",      # NYMEX JKM (Platts) LNG futures, USD/mmBtu
    "TTF":    "TTF=F",      # Dutch TTF futures, EUR/MWh -> converted to USD/mmBtu
    "HH":     "NG=F",       # NYMEX Henry Hub futures, USD/mmBtu
    "BRENT":  "BZ=F",       # ICE Brent futures, USD/bbl
    "EURUSD": "EURUSD=X",   # used to convert TTF from EUR/MWh
}
MMBTU_PER_MWH = 3.412

# Last trading day of each gas futures contract, relative to its delivery
# month M. Used to read a forward price out of a continuous front-month
# series: contract M is the front month between the expiry of M-1 and its
# own expiry, and its final settlement is the front-month close on its
# expiry day.
#   ("business_days_before_month", n): n business days before the 1st of M
#   ("day_of_prior_month", d): calendar day d of month M-1 (previous
#                               business day if it falls on a weekend)
#   ("last_business_day_months_prior", k): last business day of month M-k
CONTRACT_EXPIRY_RULE = {
    "HH":    ("business_days_before_month", 3),       # NYMEX NG
    "TTF":   ("business_days_before_month", 2),       # ICE Endex TTF
    "JKM":   ("day_of_prior_month", 15),              # NYMEX JKM: 15th of M-1
    "BRENT": ("last_business_day_months_prior", 2),   # ICE Brent: last business day of M-2
}

# ---------------------------------------------------------------------------
# Regional markets — where a DES cargo can be sold at a hub price
# ---------------------------------------------------------------------------

# A discharge terminal is a SALES MARKET only if a liquid hub prices it:
#   DES price at the terminal = hub price for the delivery month + basis.
# JKM is itself a DES Japan/Korea assessment: no basis. TTF is a pipeline
# hub price: a cargo landed in NW Europe sells below it by the regas and
# send-out cost (Platts DES NWE trades at a discount to TTF).
# AL-ZOUR (Kuwait) is deliberately absent: Kuwait buys under term,
# oil-indexed contracts, not at a hub — it can only be served by a
# contract that carries its own sale formula (data/cargoes.py).
TERMINAL_MARKET = {
    "FUTTSU":         {"hub": "JKM", "basis_usd_mmbtu":  0.00},
    "ZEEBRUGGE":      {"hub": "TTF", "basis_usd_mmbtu": -0.40},
    "GATE-ROTTERDAM": {"hub": "TTF", "basis_usd_mmbtu": -0.40},
    # Italy: the PSV hub trades over TTF (pipeline entry costs into Italy,
    # ~EUR 2/MWh in 2025), but a DES cargo nets only part of it after
    # Italian regas and entry fees — assumed $0.20 over NW Europe DES.
    "ADRIATIC-LNG":   {"hub": "TTF", "basis_usd_mmbtu": -0.20},
    # West India: spot DES cargoes price off JKM at a discount (Argus West
    # India Marker vs JKM, a few tens of cents in 2025) — assumed -$0.30.
    "DAHEJ":          {"hub": "JKM", "basis_usd_mmbtu": -0.30},
}

# Spot FOB price at a loading terminal: a seller does not let a cargo go
# FOB for less than it would net by shipping it itself to its natural
# outlet — so the market FOB price is the NETBACK from that outlet:
#   FOB = DES price at the reference terminal - reference shipping cost,
# the shipping cost being a round voyage on a market-standard 174k
# two-stroke at the spot charter rate. Europe is the outlet that cleared
# US LNG in 2025; North Asia is Qatar's.
FOB_NETBACK_REFERENCE = {
    "SABINE-PASS": "GATE-ROTTERDAM",
    "RAS-LAFFAN":  "FUTTSU",
}
REFERENCE_VESSEL = {
    "id":                  "REFERENCE-174K",
    "vessel_class":        "MEGI",
    "capacity_m3":         174_000,
    "laden_speed_knots":   17.5,
    "ballast_speed_knots": 18.0,
}

# ---------------------------------------------------------------------------
# Contract pricing formulas (core/pricing.py)
# ---------------------------------------------------------------------------
# A formula is {"index", "slope", "constant", "period"}:
#   price ($/mmBtu) = slope x index value for the period + constant
#   index  : "JKM" | "TTF" | "HH" | "BRENT" ($/bbl — the slope is then the
#            usual "% of Brent" oil-indexation slope)
#   period : "delivery_month"     — settlement of the futures contract for
#                                   the month of the delivery window
#            "loading_month"      — settlement of the contract for the
#                                   month of the laycan
#            "3m_before_delivery" — average of daily closes over the 3
#                                   calendar months before the delivery month
#            "3m_before_loading"  — same, before the loading month
# A cargo sold at a hub on arrival (no "sale_pricing") gets the
# destination's TERMINAL_MARKET price for its arrival month.

# Supply (purchase) side by loading terminal — a cargo can override it.
SUPPLY_PRICING_BY_TERMINAL = {
    # US Gulf FOB offtake, Cheniere-style SPA: 115% of the Henry Hub final
    # settlement for the loading month + a fixed liquefaction fee.
    "SABINE-PASS": {"index": "HH", "slope": 1.15, "constant": 3.00, "period": "loading_month"},
    # Qatari term supply, oil-indexed FOB, 3-month Brent lag (assumed slope;
    # long-term Asian/Qatari slopes sit around 11-13% of Brent).
    "RAS-LAFFAN":  {"index": "BRENT", "slope": 0.115, "constant": 0.0, "period": "3m_before_loading"},
}

# A firm contract that is not delivered costs damages: the buyer covers
# elsewhere and claims the difference. Used by the optimizer as the price
# of leaving a contract unserved, so it only ever does so when no vessel
# can physically lift it.
NON_DELIVERY_PENALTY_USD_MMBTU = 3.00

# ---------------------------------------------------------------------------
# Spot desk (core/spot.py, core/desk.py)
# ---------------------------------------------------------------------------

# A spot voyage is only dispatched if it adds at least this much to the
# whole book, per mmBtu delivered — the desk's risk premium for carrying
# an open price position across the voyage. Measured AFTER everything the
# voyage changes elsewhere (the ballast back to the ship's next contract,
# or another ship taking that contract), so it sits below a hurdle on a
# voyage's own margin.
SPOT_MIN_MARGIN_USD_MMBTU = 0.10

# Market depth: spot DES cargoes are sold through buyers' tenders, and a
# desk wins about one per terminal per delivery month — beyond that it
# would be bidding against itself and moving the price. The desk takes at
# most this many spot cargoes per discharge terminal per arrival month.
SPOT_CARGOES_PER_TERMINAL_MONTH = 1

# ---------------------------------------------------------------------------
# Risk (core/risk.py) and destination optionality (core/optionality.py)
# ---------------------------------------------------------------------------

# Historical-simulation VaR on the open price exposures: daily price
# changes from the look-back window BEFORE the decision date only (no
# look-ahead), scaled to the holding period with sqrt(time).
VAR_CONFIDENCE       = 0.95
VAR_LOOKBACK_DAYS    = 180
VAR_HOLDING_DAYS     = 10

# Destination option: Monte Carlo on the hub forwards, with volatilities
# and correlation estimated on the same look-back window.
OPTION_MC_PATHS = 20_000
OPTION_MC_SEED  = 7


# ---------------------------------------------------------------------------
# Self-test
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    print("=== config.py ===")
    print(f"  sim start {SIM_START_DATE}, horizon {SPOT_HORIZON_DAYS} days")
    print(f"  VLSFO ${VLSFO_PRICE_USD_MMBTU:.2f}/mmBtu (${VLSFO_PRICE_USD_PER_TONNE:.0f}/t)")
    print(f"  baseline closed chokepoints: {sorted(BASELINE_CLOSED_CHOKEPOINTS)}")

    classes = set(BOILOFF_RATE)
    for name, table in [("HEEL_FRACTION", HEEL_FRACTION), ("MAX_DRAFT_M", MAX_DRAFT_M),
                        ("DAILY_FUEL_CONSUMPTION_MMBTU", DAILY_FUEL_CONSUMPTION_MMBTU),
                        ("BOG_HANDLING", BOG_HANDLING),
                        ("CHARTER_RATE_USD_PER_DAY", CHARTER_RATE_USD_PER_DAY)]:
        assert set(table) == classes, f"{name} must cover every vessel class"
    assert REFERENCE_VESSEL["vessel_class"] in classes
    assert set(FOB_NETBACK_REFERENCE.values()) <= set(TERMINAL_MARKET)
    for cls in sorted(classes):
        print(f"  {cls:<7} BOG {BOILOFF_RATE[cls]*100:.2f}%/d  fuel {DAILY_FUEL_CONSUMPTION_MMBTU[cls]:>5,} mmBtu/d  "
              f"hire ${CHARTER_RATE_USD_PER_DAY[cls]:>6,}/d  draft {MAX_DRAFT_M[cls]}m")
    print("\nOK")
