# data/cargoes.py
# The desk's contract programme on day 0 (2025-03-01): the firm cargoes it
# must lift between March and June 2025, as agreed in the annual delivery
# programme (ADP) with its suppliers and buyers — running on past the
# 90-day backtest window, as a real programme does. Liftings are spread
# over the period, the way term contracts run. The programme deliberately
# leaves room: about 60% of the fleet's voyages are contract liftings,
# the rest are spot trades the desk fits in between (core/desk.py).
#
#   - Qatari supply at Ras Laffan (11.5% Brent): the backbone — monthly
#     term sales to Kuwait (oil-indexed) and Zeebrugge (TTF), plus
#     uncommitted equity cargoes.
#   - US SPA at Sabine Pass (115% HH + $3.00): the two March liftings are
#     under contract; after that the US ships work the spot market.
#
# Every cargo carries its two price legs (formula shape in config.py,
# evaluation in core/pricing.py):
#   purchase_pricing : omitted -> config.SUPPLY_PRICING_BY_TERMINAL for the
#                      loading terminal (the desk's supply contract).
#   sale_pricing     : how the buyer pays. A cargo with a named buyer has a
#                      fixed destination and its own formula. A cargo with
#                      no buyer yet has possible_destinations instead and
#                      no sale_pricing: it is sold at the hub of whichever
#                      market it is sent to, on arrival — the destination
#                      choice is the desk's arbitrage decision.
#   delivery window  : contractual arrival window at a fixed destination. A
#                      ship arriving early waits at anchor; arriving after
#                      the window is a breach, so that vessel is infeasible.
#                      Uncommitted cargoes have no window (None).

TTF_ZEEBRUGGE = {"index": "TTF", "slope": 1.0, "constant": -0.40, "period": "delivery_month"}
TTF_GATE      = {"index": "TTF", "slope": 1.0, "constant": -0.40, "period": "delivery_month"}
JKM_FUTTSU    = {"index": "JKM", "slope": 1.0, "constant": 0.0, "period": "delivery_month"}
KUWAIT_BRENT  = {"index": "BRENT", "slope": 0.122, "constant": 0.30, "period": "3m_before_delivery"}
OPEN_FROM_US  = ["GATE-ROTTERDAM", "ZEEBRUGGE", "ADRIATIC-LNG", "FUTTSU"]
OPEN_FROM_QATAR = ["FUTTSU", "DAHEJ", "GATE-ROTTERDAM", "ZEEBRUGGE", "ADRIATIC-LNG"]


def _fixed(cid, volume, load, dest, pricing, laycan, window, notes):
    return {"id": cid, "volume_mmbtu": volume, "loading_terminal": load, "discharge_terminal": dest,
            "sale_pricing": pricing,
            "laycan_start": f"2025-{laycan[0]}T00:00", "laycan_end": f"2025-{laycan[1]}T00:00",
            "delivery_window_start": f"2025-{window[0]}T00:00", "delivery_window_end": f"2025-{window[1]}T00:00",
            "contract_type": "DES", "notes": notes}


def _open(cid, volume, load, destinations, laycan, notes):
    return {"id": cid, "volume_mmbtu": volume, "loading_terminal": load, "discharge_terminal": None,
            "possible_destinations": destinations,
            "laycan_start": f"2025-{laycan[0]}T00:00", "laycan_end": f"2025-{laycan[1]}T00:00",
            "delivery_window_start": None, "delivery_window_end": None,
            "contract_type": "FOB", "notes": notes}


CARGOES = [
    # --- March ---------------------------------------------------------------
    _fixed("LNG-C01", 3_600_000, "RAS-LAFFAN", "ZEEBRUGGE", TTF_ZEEBRUGGE, ("03-02", "03-04"), ("04-01", "04-07"),
           "Qatari supply resold DES Zeebrugge, TTF-linked. Round the Cape: Red Sea closed to LNG since Dec 2023."),
    _fixed("LNG-C03", 4_000_000, "RAS-LAFFAN", "AL-ZOUR", KUWAIT_BRENT, ("03-03", "03-05"), ("03-06", "03-10"),
           "Monthly term sale to Kuwait, oil-indexed both ways: a lagged Brent margin, no hub exposure."),
    _fixed("LNG-C05", 3_000_000, "SABINE-PASS", "FUTTSU", JKM_FUTTSU, ("03-05", "03-07"), ("04-01", "04-08"),
           "US offtake resold DES Futtsu, JKM-linked, via Panama (a Q-Max is too wide for the locks)."),
    _open("LNG-C04", 3_100_000, "RAS-LAFFAN", OPEN_FROM_QATAR, ("03-07", "03-09"),
          "Uncommitted Qatari equity cargo: North Asia vs Europe round the Cape."),
    _open("LNG-C02", 3_000_000, "SABINE-PASS", OPEN_FROM_US, ("03-15", "03-17"),
          "US FOB offtake, unsold: Europe vs Asia on netback — the classic US destination option."),
    # --- April ---------------------------------------------------------------
    _fixed("LNG-C06", 4_000_000, "RAS-LAFFAN", "AL-ZOUR", KUWAIT_BRENT, ("04-01", "04-03"), ("04-04", "04-08"),
           "Kuwait term sale, April lifting."),
    _fixed("LNG-C07", 3_500_000, "RAS-LAFFAN", "ZEEBRUGGE", TTF_ZEEBRUGGE, ("04-10", "04-12"), ("05-09", "05-15"),
           "Zeebrugge term sale, April lifting."),
    _open("LNG-C08", 3_100_000, "RAS-LAFFAN", OPEN_FROM_QATAR, ("04-20", "04-22"),
          "Uncommitted Qatari equity cargo."),
    # --- May -----------------------------------------------------------------
    _fixed("LNG-C09", 4_000_000, "RAS-LAFFAN", "AL-ZOUR", KUWAIT_BRENT, ("05-02", "05-04"), ("05-05", "05-09"),
           "Kuwait term sale, May lifting."),
    _fixed("LNG-C10", 3_500_000, "RAS-LAFFAN", "ZEEBRUGGE", TTF_ZEEBRUGGE, ("05-12", "05-14"), ("06-10", "06-16"),
           "Zeebrugge term sale, May lifting."),
    # --- June: the programme runs on past the backtest window -----------------
    _fixed("LNG-C11", 4_000_000, "RAS-LAFFAN", "AL-ZOUR", KUWAIT_BRENT, ("06-01", "06-03"), ("06-04", "06-08"),
           "Kuwait term sale, June lifting."),
    _open("LNG-C12", 3_100_000, "RAS-LAFFAN", OPEN_FROM_QATAR, ("06-08", "06-10"),
          "Uncommitted Qatari equity cargo."),
]
CARGOES.sort(key=lambda c: c["laycan_start"])


if __name__ == "__main__":
    print("=== cargoes.py ===")
    print(f"  {len(CARGOES)} contract cargoes, {CARGOES[0]['laycan_start'][:10]} -> {CARGOES[-1]['laycan_end'][:10]}\n")
    ids = [c["id"] for c in CARGOES]
    assert len(set(ids)) == len(ids), "cargo ids must be unique"
    for c in CARGOES:
        destination = c["discharge_terminal"] or f"open ({', '.join(c['possible_destinations'])})"
        assert (c["discharge_terminal"] is None) == ("sale_pricing" not in c), \
            f"{c['id']}: a fixed destination needs a sale formula, an open one must not have one"
        assert c["laycan_start"] < c["laycan_end"]
        if c["delivery_window_start"]:
            assert c["laycan_end"] < c["delivery_window_end"]
        print(f"  [{c['id']}] laycan {c['laycan_start'][5:10]}  {c['volume_mmbtu']:>10,} mmBtu  "
              f"{c['loading_terminal']:<12} -> {destination}")
    print("\nOK")
