# data/cargoes.py
# Cargoes to be scheduled: contractual obligations to deliver LNG
# from a loading terminal to a discharge terminal within set windows.
#
# Pricing (core/pricing.py, formula shape in config.py):
#   sale_pricing     : how the buyer pays. Term contracts with a named buyer
#                      have a fixed destination and their own formula.
#                      Omitted -> config.DEFAULT_SALE_PRICING: sold at the
#                      destination hub on arrival, destination chosen
#                      economically (flexible DES).
#   purchase_pricing : omitted -> config.SUPPLY_PRICING_BY_TERMINAL for the
#                      loading terminal (the supply contract).

CARGOES = [
    {
        "id":                     "LNG-C02",
        "volume_mmbtu":           3_000_000,
        "loading_terminal":       "RAS-LAFFAN",
        "discharge_terminal":     "ZEEBRUGGE",   # named buyer (Fluxys) -> fixed destination
        "sale_pricing":           {"index": "TTF", "slope": 1.0, "constant": 0.0,
                                   "period": "delivery_month"},
        "laycan_start":           "2025-03-02T00:00",
        "laycan_end":             "2025-03-04T00:00",
        "delivery_window_start":  "2025-03-24T00:00",
        "delivery_window_end":    "2025-03-27T00:00",
        "contract_type":          "DES",
        "demurrage_rate_usd_day": 110_000,
        "priority":               8,
        "notes":                  "Fluxys contract, TTF-indexed",
    },
    {
        "id":                     "LNG-C03",
        "volume_mmbtu":           2_200_000,
        "loading_terminal":       "SABINE-PASS",
        "discharge_terminal":     "ZEEBRUGGE",
        "sale_pricing":           {"index": "TTF", "slope": 1.0, "constant": 0.0,
                                   "period": "delivery_month"},
        "laycan_start":           "2025-03-14T00:00",
        "laycan_end":             "2025-03-16T00:00",
        "delivery_window_start":  "2025-03-27T00:00",
        "delivery_window_end":    "2025-04-01T00:00",
        "contract_type":          "FOB",
        "demurrage_rate_usd_day": 95_000,
        "priority":               6,
        "notes":                  "FOB purchase at Sabine Pass (we nominate the vessel), TTF-indexed resale",
    },
    {
        "id":                     "LNG-C04",
        "volume_mmbtu":           3_500_000,
        "loading_terminal":       "RAS-LAFFAN",
        "discharge_terminal":     None,   # DES — seller chooses destination, see core/pnl.py
        "possible_destinations":  ["FUTTSU", "ZEEBRUGGE", "GATE-ROTTERDAM", "AL-ZOUR"],
        "laycan_start":           "2025-03-03T00:00",
        "laycan_end":             "2025-03-04T12:00",
        "delivery_window_start":  "2025-03-06T00:00",
        "delivery_window_end":    "2025-03-10T00:00",
        "contract_type":          "DES",
        "demurrage_rate_usd_day": 130_000,
        "priority":               9,
        "notes":                  "Tight laycan, short haul",
    },
    {
        "id":                     "LNG-C05",
        "volume_mmbtu":           2_800_000,
        "loading_terminal":       "RAS-LAFFAN",
        "discharge_terminal":     None,   # DES — seller chooses destination, see core/pnl.py
        "possible_destinations":  ["FUTTSU", "ZEEBRUGGE", "GATE-ROTTERDAM", "AL-ZOUR"],
        "laycan_start":           "2025-03-06T00:00",
        "laycan_end":             "2025-03-08T00:00",
        "delivery_window_start":  "2025-03-22T00:00",
        "delivery_window_end":    "2025-03-26T00:00",
        "contract_type":          "DES",
        "demurrage_rate_usd_day": 100_000,
        "priority":               5,
        "notes":                  "Spot cargo, flexible delivery window",
    },
    {
        "id":                     "LNG-C06",
        "volume_mmbtu":           2_100_000,
        "loading_terminal":       "SABINE-PASS",
        "discharge_terminal":     "FUTTSU",
        "sale_pricing":           {"index": "JKM", "slope": 1.0, "constant": 0.0,
                                   "period": "delivery_month"},
        "laycan_start":           "2025-03-04T00:00",
        "laycan_end":             "2025-03-06T00:00",
        "delivery_window_start":  "2025-03-28T00:00",
        "delivery_window_end":    "2025-03-31T00:00",
        "contract_type":          "FOB",
        "demurrage_rate_usd_day": 90_000,
        "priority":               4,
        "notes":                  "FOB purchase at Sabine Pass, JKM-indexed resale, long haul via Panama",
    },
]


if __name__ == "__main__":
    print("=== cargoes.py ===")
    print(f"  {len(CARGOES)} cargoes loaded\n")
    for c in CARGOES:
        if c["discharge_terminal"]:
            destination = c["discharge_terminal"]
        else:
            destination = f"flexible ({len(c['possible_destinations'])} options)"
        print(f"  [{c['id']:<10}] {c['volume_mmbtu']:>10,} mmBtu  "
              f"{c['loading_terminal']:<14} -> {destination:<24} "
              f"{c['contract_type']:<4} priority={c['priority']}")
    print("\nOK")
