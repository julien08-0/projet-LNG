# core/routing.py
# Maritime routing between any two points of the network.
#
# A route is picked from a table of LANES between broad sea regions. Each
# lane lists the chokepoints it needs, ordered from the preferred (shortest)
# option to the fallbacks. The router takes the first lane whose
# chokepoints are all open — so closing Bab-el-Mandeb sends Qatar -> Europe
# around the Cape, closing Panama sends US Gulf -> Japan around the Cape
# too, closing Hormuz blocks every Gulf export.
#
# Closed chokepoints = the scenario's set (None = the base case,
# config.BASELINE_CLOSED_CHOKEPOINTS: the Red Sea in 2025) + vessel limits
# (a Q-Max cannot use Panama). Lanes are written in one direction and reversed for the other,
# so a ballast leg (e.g. Japan -> US Gulf) follows the same sea lane as the
# laden leg, never a straight line across a continent.

import sys
import os
import math
import random
import zlib
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from data.waypoints import CHOKEPOINTS
from config import (WEATHER_DELAY_VOLATILITY_FRACTION, WEATHER_DELAY_SEED, BASELINE_CLOSED_CHOKEPOINTS,
                    PANAMA_INELIGIBLE_CLASSES, SUEZ_TRANSIT_HOURS, SUEZ_TOLL_USD,
                    PANAMA_TRANSIT_HOURS, PANAMA_TOLL_USD)

CANALS = {
    "SUEZ":   {"delay_hours": SUEZ_TRANSIT_HOURS,   "toll_usd": SUEZ_TOLL_USD},
    "PANAMA": {"delay_hours": PANAMA_TRANSIT_HOURS, "toll_usd": PANAMA_TOLL_USD},
}


def _cp(chokepoint_id):
    c = CHOKEPOINTS[chokepoint_id]
    return (c["lat"], c["lon"])


# ---------------------------------------------------------------------------
# Lane segments, (lat, lon), all at sea
# ---------------------------------------------------------------------------

GULF_INNER   = [(27.50, 50.50)]                       # northern Gulf (Kuwait) to mid-Gulf
GULF_TO_OMAN = [(26.60, 53.80), _cp("HORMUZ"), (24.60, 58.40), (22.70, 60.30)]
OMAN_TO_ADEN = [(14.50, 53.50), (12.70, 47.50)]
ADEN_TO_GIBRALTAR = [                                  # Red Sea, Suez, Mediterranean
    _cp("BAB_EL_MANDEB"), (19.00, 39.00), (24.50, 36.00), (27.60, 33.90), _cp("SUEZ"),
    (31.40, 32.35), (33.80, 27.00), (35.60, 15.50), (37.35, 11.60), (37.90, 9.00),
    (36.10, -2.00), _cp("GIBRALTAR"),
]
EUROPE_APPROACH    = [(48.60, -6.00), (50.00, -2.00), (51.00, 1.50)]   # Ushant, Channel, Dover
GIBRALTAR_TO_EUROPE = [(36.60, -9.60), (43.20, -10.20)] + EUROPE_APPROACH
GIBRALTAR_TO_US_GULF = [(36.60, -9.60), (35.00, -30.00), (28.00, -65.00), (28.50, -79.40),
                        _cp("FLORIDA"), (24.20, -81.00), (25.00, -86.00), (28.60, -93.60)]
OMAN_TO_CAPE = [(10.00, 58.00), (-3.00, 49.00)]
ADEN_TO_CAPE = [(12.00, 52.50), (5.00, 50.50), (-3.00, 49.00)]
MOZAMBIQUE_TO_CAPE = [(-10.50, 42.00), (-16.00, 41.50), (-21.00, 38.50), (-26.00, 35.50),
                      (-31.00, 31.50), (-34.60, 26.00), _cp("CAPE_GOOD_HOPE")]
CAPE_TO_EUROPE = [(-28.00, 12.00), (-10.00, 0.00), (5.00, -15.00), (14.00, -20.50),
                  (27.00, -19.00), (36.60, -12.00), (43.20, -10.20)] + EUROPE_APPROACH
CAPE_TO_US_GULF = [(-20.00, 0.00), (0.00, -30.00), (12.00, -55.00), (14.25, -61.00),
                   (16.00, -75.00), (19.00, -84.00), (21.80, -85.60), (25.00, -88.00), (28.60, -93.60)]
US_GULF_TO_EUROPE = [(28.60, -93.60), (25.00, -86.00), (24.20, -81.00), _cp("FLORIDA"),
                     (28.50, -79.40), (32.00, -74.00), (40.00, -50.00), (46.00, -20.00)] + EUROPE_APPROACH
US_GULF_TO_PANAMA_TO_JAPAN = [(28.60, -93.60), (25.00, -88.00), (21.80, -85.60), (17.00, -82.00),
                              (12.00, -80.50), (9.60, -79.90), _cp("PANAMA"), (8.40, -79.40),
                              (6.80, -80.00), (15.00, -110.00), (28.00, -150.00), (33.80, 145.00)]
JAPAN_APPROACH = [(34.70, 139.60), (35.15, 139.72)]   # between Izu Oshima and Boso, into Tokyo Bay
SOUTH_INDIA = [(6.50, 77.00), (5.30, 80.60)]          # round Cape Comorin and Sri Lanka
INDIA_TO_MALACCA_TO_JAPAN = [(6.20, 94.50), (6.00, 97.50), (4.00, 99.50), _cp("MALACCA"), (2.00, 102.00),
                             (1.15, 103.60), (1.25, 104.40), (5.00, 106.00), (12.00, 112.00),
                             (20.80, 121.00), (30.00, 132.00)] + JAPAN_APPROACH
MAKASSAR_TO_JAPAN = [(-8.20, 115.85), (-4.00, 117.80), (-0.50, 118.60), (2.50, 119.50),
                     (4.50, 124.00), (5.50, 127.50), (20.00, 132.00)] + JAPAN_APPROACH
INDIA_TO_LOMBOK_TO_JAPAN = [(-6.50, 100.00), (-10.00, 112.00), (-9.00, 115.85)] + MAKASSAR_TO_JAPAN
CAPE_TO_LOMBOK_TO_JAPAN = [(-38.00, 40.00), (-25.00, 90.00), (-12.00, 110.00), (-9.00, 115.85)] + MAKASSAR_TO_JAPAN
CAPE_TO_GIBRALTAR = [(-28.00, 12.00), (-10.00, 0.00), (5.00, -15.00), (14.00, -20.50), (27.00, -19.00),
                     (34.50, -9.00), _cp("GIBRALTAR")]

# West coast of India (Dahej, in the Gulf of Khambhat)
INDIA_OUT     = [(20.00, 71.00)]                       # Gulf of Khambhat to the Arabian Sea
INDIA_TO_ADEN = INDIA_OUT + [(14.50, 53.50), (12.70, 47.50)]
INDIA_TO_SOUTH_INDIA = INDIA_OUT + [(15.00, 72.50), (10.00, 75.50)] + SOUTH_INDIA
INDIA_TO_MOZAMBIQUE  = INDIA_OUT + [(10.00, 62.00), (-3.00, 49.00)]

# Mediterranean (Adriatic LNG, off the Po delta)
RED_SEA_TO_PORT_SAID = [_cp("BAB_EL_MANDEB"), (19.00, 39.00), (24.50, 36.00), (27.60, 33.90), _cp("SUEZ"),
                        (31.40, 32.35)]
PORT_SAID_TO_ADRIATIC = [(31.40, 32.35), (33.80, 27.00), (34.30, 24.00), (35.80, 21.00), (39.60, 19.20),
                         (42.00, 17.00), (44.30, 13.40)]          # south of Crete, Otranto, up the Adriatic
GIBRALTAR_TO_ADRIATIC = [_cp("GIBRALTAR"), (36.10, -2.00), (37.90, 9.00), (37.35, 11.60), (36.40, 15.60),
                         (39.60, 19.20), (42.00, 17.00), (44.30, 13.40)]   # Sicily channel, Ionian, Otranto


def _rev(points):
    return list(reversed(points))


def _gulf_out(point):
    """From a Persian Gulf point out to the Arabian Sea."""
    return (GULF_INNER if point[1] < 51.0 else []) + GULF_TO_OMAN


# ---------------------------------------------------------------------------
# Regions and lanes
# ---------------------------------------------------------------------------

def _region(lat, lon):
    if 23.0 <= lat <= 31.5 and 47.0 <= lon <= 57.0:
        return "GULF"
    if 10.0 <= lat <= 16.5 and 42.0 <= lon <= 52.0:
        return "ADEN"
    if 15.0 <= lat <= 25.0 and 65.0 <= lon <= 80.0:
        return "INDIA"
    if 30.0 <= lat <= 46.5 and -6.0 <= lon <= 37.0:
        return "MED"
    if lon >= 100.0:
        return "ASIA"
    if lon <= -60.0 and lat > 0.0:
        return "AMERICAS"
    if -15.0 <= lon <= 32.0 and lat >= 35.0:
        return "EUROPE"
    return None


def _lane(via, needs, waypoints, weather_hours, canals=()):
    return {"via": via, "needs": set(needs), "waypoints": waypoints,
            "weather_hours": weather_hours, "canals": list(canals)}


def _lanes(a, b, pa, pb):
    """Lane options from region a (point pa) to region b (point pb), preferred
    first. None if this direction isn't defined (the reverse may be)."""
    if a == b:
        return [_lane("direct", [], [], 4.0)]

    if (a, b) == ("GULF", "EUROPE"):
        out = _gulf_out(pa)
        return [_lane("Suez", ["HORMUZ", "BAB_EL_MANDEB", "SUEZ"],
                      out + OMAN_TO_ADEN + ADEN_TO_GIBRALTAR + GIBRALTAR_TO_EUROPE, 18.0, ["SUEZ"]),
                _lane("Cape of Good Hope", ["HORMUZ"], out + OMAN_TO_CAPE + MOZAMBIQUE_TO_CAPE + CAPE_TO_EUROPE, 36.0)]
    if (a, b) == ("GULF", "ASIA"):
        out = _gulf_out(pa)
        return [_lane("Malacca", ["HORMUZ", "MALACCA"], out + SOUTH_INDIA + INDIA_TO_MALACCA_TO_JAPAN, 12.0),
                _lane("Lombok", ["HORMUZ"], out + SOUTH_INDIA + INDIA_TO_LOMBOK_TO_JAPAN, 18.0)]
    if (a, b) == ("GULF", "AMERICAS"):
        out = _gulf_out(pa)
        return [_lane("Suez", ["HORMUZ", "BAB_EL_MANDEB", "SUEZ"],
                      out + OMAN_TO_ADEN + ADEN_TO_GIBRALTAR + GIBRALTAR_TO_US_GULF, 42.0, ["SUEZ"]),
                _lane("Cape of Good Hope", ["HORMUZ"], out + OMAN_TO_CAPE + MOZAMBIQUE_TO_CAPE + CAPE_TO_US_GULF, 48.0)]
    if (a, b) == ("ADEN", "GULF"):
        return [_lane("Arabian Sea", ["HORMUZ"], [(12.70, 47.50), (14.50, 53.50)] + _rev(_gulf_out(pb)), 4.0)]
    if (a, b) == ("ADEN", "EUROPE"):
        return [_lane("Suez", ["BAB_EL_MANDEB", "SUEZ"], ADEN_TO_GIBRALTAR + GIBRALTAR_TO_EUROPE, 18.0, ["SUEZ"]),
                _lane("Cape of Good Hope", [], ADEN_TO_CAPE + MOZAMBIQUE_TO_CAPE + CAPE_TO_EUROPE, 30.0)]
    if (a, b) == ("ADEN", "AMERICAS"):
        return [_lane("Suez", ["BAB_EL_MANDEB", "SUEZ"], ADEN_TO_GIBRALTAR + GIBRALTAR_TO_US_GULF, 36.0, ["SUEZ"]),
                _lane("Cape of Good Hope", [], ADEN_TO_CAPE + MOZAMBIQUE_TO_CAPE + CAPE_TO_US_GULF, 42.0)]
    if (a, b) == ("ADEN", "ASIA"):
        start = [(12.70, 47.50), (12.00, 52.50)]
        return [_lane("Malacca", ["MALACCA"], start + SOUTH_INDIA + INDIA_TO_MALACCA_TO_JAPAN, 12.0),
                _lane("Lombok", [], start + SOUTH_INDIA + INDIA_TO_LOMBOK_TO_JAPAN, 18.0)]
    if (a, b) == ("AMERICAS", "EUROPE"):
        return [_lane("North Atlantic", [], US_GULF_TO_EUROPE, 24.0)]
    if (a, b) == ("AMERICAS", "ASIA"):
        return [_lane("Panama", ["PANAMA"], US_GULF_TO_PANAMA_TO_JAPAN + JAPAN_APPROACH, 18.0, ["PANAMA"]),
                _lane("Cape of Good Hope", [], _rev(CAPE_TO_US_GULF) + [_cp("CAPE_GOOD_HOPE")]
                      + CAPE_TO_LOMBOK_TO_JAPAN, 48.0)]

    # --- West India (Dahej) -------------------------------------------------
    if (a, b) == ("GULF", "INDIA"):
        return [_lane("Arabian Sea", ["HORMUZ"], _gulf_out(pa) + INDIA_OUT, 4.0)]
    if (a, b) == ("ADEN", "INDIA"):
        return [_lane("Arabian Sea", [], _rev(INDIA_TO_ADEN), 4.0)]
    if (a, b) == ("INDIA", "ASIA"):
        return [_lane("Malacca", ["MALACCA"], INDIA_TO_SOUTH_INDIA + INDIA_TO_MALACCA_TO_JAPAN, 10.0),
                _lane("Lombok", [], INDIA_TO_SOUTH_INDIA + INDIA_TO_LOMBOK_TO_JAPAN, 16.0)]
    if (a, b) == ("INDIA", "EUROPE"):
        return [_lane("Suez", ["BAB_EL_MANDEB", "SUEZ"], INDIA_TO_ADEN + ADEN_TO_GIBRALTAR + GIBRALTAR_TO_EUROPE,
                      18.0, ["SUEZ"]),
                _lane("Cape of Good Hope", [], INDIA_TO_MOZAMBIQUE + MOZAMBIQUE_TO_CAPE + CAPE_TO_EUROPE, 34.0)]
    if (a, b) == ("INDIA", "AMERICAS"):
        return [_lane("Suez", ["BAB_EL_MANDEB", "SUEZ"], INDIA_TO_ADEN + ADEN_TO_GIBRALTAR + GIBRALTAR_TO_US_GULF,
                      36.0, ["SUEZ"]),
                _lane("Cape of Good Hope", [], INDIA_TO_MOZAMBIQUE + MOZAMBIQUE_TO_CAPE + CAPE_TO_US_GULF, 44.0)]

    # --- Mediterranean (Adriatic) -----------------------------------------------
    if (a, b) == ("AMERICAS", "MED"):
        return [_lane("Gibraltar", ["GIBRALTAR"], _rev(GIBRALTAR_TO_US_GULF) + GIBRALTAR_TO_ADRIATIC, 24.0)]
    if (a, b) == ("MED", "EUROPE"):
        return [_lane("Gibraltar", ["GIBRALTAR"], _rev(GIBRALTAR_TO_ADRIATIC) + GIBRALTAR_TO_EUROPE, 12.0)]
    if (a, b) == ("GULF", "MED"):
        out = _gulf_out(pa)
        return [_lane("Suez", ["HORMUZ", "BAB_EL_MANDEB", "SUEZ"],
                      out + OMAN_TO_ADEN + RED_SEA_TO_PORT_SAID + PORT_SAID_TO_ADRIATIC, 12.0, ["SUEZ"]),
                _lane("Cape of Good Hope", ["HORMUZ", "GIBRALTAR"],
                      out + OMAN_TO_CAPE + MOZAMBIQUE_TO_CAPE + CAPE_TO_GIBRALTAR + GIBRALTAR_TO_ADRIATIC, 36.0)]
    if (a, b) == ("ADEN", "MED"):
        return [_lane("Suez", ["BAB_EL_MANDEB", "SUEZ"], RED_SEA_TO_PORT_SAID + PORT_SAID_TO_ADRIATIC, 12.0, ["SUEZ"]),
                _lane("Cape of Good Hope", ["GIBRALTAR"],
                      ADEN_TO_CAPE + MOZAMBIQUE_TO_CAPE + CAPE_TO_GIBRALTAR + GIBRALTAR_TO_ADRIATIC, 30.0)]
    if (a, b) == ("INDIA", "MED"):
        return [_lane("Suez", ["BAB_EL_MANDEB", "SUEZ"], INDIA_TO_ADEN + RED_SEA_TO_PORT_SAID + PORT_SAID_TO_ADRIATIC,
                      12.0, ["SUEZ"]),
                _lane("Cape of Good Hope", ["GIBRALTAR"],
                      INDIA_TO_MOZAMBIQUE + MOZAMBIQUE_TO_CAPE + CAPE_TO_GIBRALTAR + GIBRALTAR_TO_ADRIATIC, 34.0)]
    if (a, b) == ("MED", "ASIA"):
        return [_lane("Suez", ["BAB_EL_MANDEB", "SUEZ", "MALACCA"],
                      _rev(PORT_SAID_TO_ADRIATIC) + _rev(RED_SEA_TO_PORT_SAID) + [(12.70, 47.50), (12.00, 52.50)]
                      + SOUTH_INDIA + INDIA_TO_MALACCA_TO_JAPAN, 14.0, ["SUEZ"]),
                _lane("Cape of Good Hope", ["GIBRALTAR"],
                      _rev(GIBRALTAR_TO_ADRIATIC) + _rev(CAPE_TO_GIBRALTAR) + [_cp("CAPE_GOOD_HOPE")]
                      + CAPE_TO_LOMBOK_TO_JAPAN, 40.0)]
    return None


def _weather_draw(base_hours, *route_key_parts):
    """Route-specific but reproducible weather delay, seeded by a stable hash
    of the route, so it doesn't jitter between Streamlit reruns."""
    key = "-".join(str(p) for p in route_key_parts)
    rng = random.Random(WEATHER_DELAY_SEED + zlib.crc32(key.encode()))
    return rng.uniform(base_hours * (1.0 - WEATHER_DELAY_VOLATILITY_FRACTION),
                       base_hours * (1.0 + WEATHER_DELAY_VOLATILITY_FRACTION))


# ---------------------------------------------------------------------------
# Distance
# ---------------------------------------------------------------------------

def haversine_nm(lat1, lon1, lat2, lon2):
    """Great-circle distance in nautical miles."""
    R = 3440.065
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi    = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2) ** 2
    return R * 2 * math.asin(math.sqrt(a))


def total_distance(waypoints):
    return round(sum(haversine_nm(*waypoints[i], *waypoints[i + 1]) for i in range(len(waypoints) - 1)), 0)


# ---------------------------------------------------------------------------
# Route builder
# ---------------------------------------------------------------------------

def effective_closures(closed_chokepoints=None, vessel_class=None):
    """The full set of closed chokepoints — None means the base case
    (config.BASELINE_CLOSED_CHOKEPOINTS) — plus what this vessel class
    can't use."""
    closed = set(BASELINE_CLOSED_CHOKEPOINTS if closed_chokepoints is None else closed_chokepoints)
    if vessel_class in PANAMA_INELIGIBLE_CLASSES:
        closed.add("PANAMA")
    return closed


def build_route(origin, destination, closed_chokepoints=None, vessel_class=None, via=None):
    """
    Sea route from `origin` to `destination` (dicts with id, lat, lon):
    the first open lane (the shortest), or the lane named `via` — see
    route_options() for every open lane.

    closed_chokepoints: the FULL set of closed chokepoints for the scenario;
                        None = the base case. A scenario that closes Hormuz
                        passes BASELINE | {"HORMUZ"}; one that reopens the
                        Red Sea passes a set without BAB_EL_MANDEB.
    vessel_class      : applies class limits (Q-Max: no Panama).

    Returns waypoints [[lat, lon], ...], distance_nm, via (lane label),
    canals, canal_delay_hours, canal_toll_usd, weather_delay_hours, and
    blocked (True when every lane needs a closed chokepoint).
    """
    routes = route_options(origin, destination, closed_chokepoints, vessel_class)
    if via is None:
        return routes[0]
    match = [r for r in routes if r["via"] == via]
    if not match:
        raise ValueError(f"lane {via!r} not open from {origin['id']} to {destination['id']}")
    return match[0]


_ROUTE_CACHE = {}


def route_options(origin, destination, closed_chokepoints=None, vessel_class=None):
    """Every open lane from origin to destination, shortest first (a list of
    build_route dicts). A single blocked route if none is open. A shorter
    lane is not always cheaper: a canal toll can outweigh the days saved
    when the ship would only wait at anchor for its delivery window.
    Memoized: routes are pure geometry (callers must not mutate them)."""
    closed = effective_closures(closed_chokepoints, vessel_class)
    key = (origin["id"], origin["lat"], origin["lon"], destination["id"], destination["lat"], destination["lon"],
           frozenset(closed))
    if key not in _ROUTE_CACHE:
        _ROUTE_CACHE[key] = _route_options(origin, destination, closed)
    return _ROUTE_CACHE[key]


def _route_options(origin, destination, closed):
    pa, pb = (origin["lat"], origin["lon"]), (destination["lat"], destination["lon"])
    ra, rb = _region(*pa), _region(*pb)
    if ra is None or rb is None:
        raise ValueError(f"no sea region for {origin['id']} {pa} or {destination['id']} {pb}")

    options = _lanes(ra, rb, pa, pb)
    if options is None:
        reverse = _lanes(rb, ra, pb, pa)
        if reverse is None:
            raise ValueError(f"no lane defined between {ra} and {rb}")
        options = [{**o, "waypoints": _rev(o["waypoints"])} for o in reverse]

    open_lanes = [o for o in options if not (o["needs"] & closed)]
    if not open_lanes:
        return [{"origin_id": origin["id"], "destination_id": destination["id"],
                "waypoints": [list(pa), list(pb)], "distance_nm": 0.0, "via": "blocked",
                "canals": [], "canal_delay_hours": 0.0, "canal_toll_usd": 0.0,
                "weather_delay_hours": 0.0, "blocked": True,
                "blocked_by": sorted(set().union(*(o["needs"] & closed for o in options)))}]
    return [_route(origin, destination, pa, pb, lane) for lane in open_lanes]


def _route(origin, destination, pa, pb, lane):
    waypoints = [list(pa)] + [list(p) for p in lane["waypoints"]] + [list(pb)]
    return {
        "origin_id":           origin["id"],
        "destination_id":      destination["id"],
        "waypoints":           waypoints,
        "distance_nm":         total_distance(waypoints),
        "via":                 lane["via"],
        "canals":              lane["canals"],
        "canal_delay_hours":   sum(CANALS[c]["delay_hours"] for c in lane["canals"]),
        "canal_toll_usd":      sum(CANALS[c]["toll_usd"] for c in lane["canals"]),
        "weather_delay_hours": _weather_draw(lane["weather_hours"], origin["id"], destination["id"], lane["via"]),
        "blocked":             False,
        "blocked_by":          [],
    }


# ---------------------------------------------------------------------------
# Self-test
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    from data.terminals import TERMINALS
    from data.vessels import VESSELS

    print("=== core/routing.py ===\n")
    t = {x["id"]: x for x in TERMINALS}

    def show(o, d, **kw):
        r = build_route(t[o], t[d], **kw)
        print(f"  {o:<12} -> {d:<15} {r['distance_nm']:>7,.0f} nm  via {r['via']:<18} "
              f"canals={r['canals']} weather={r['weather_delay_hours']:.0f}h")
        return r

    print("-- Base case (Red Sea closed to LNG since Dec 2023) --")
    for o in ("RAS-LAFFAN", "SABINE-PASS"):
        for d in ("FUTTSU", "ZEEBRUGGE", "GATE-ROTTERDAM", "AL-ZOUR"):
            show(o, d)

    # Published sea distances (sea-distances.org / ports.com tables, ±8%).
    # The Suez line reopens the Red Sea (a closed set without Bab-el-Mandeb).
    checks = [("RAS-LAFFAN", "GATE-ROTTERDAM", None, "Cape of Good Hope", 10_800, 11_900),
              ("RAS-LAFFAN", "GATE-ROTTERDAM", set(), "Suez", 6_000, 6_700),
              ("RAS-LAFFAN", "FUTTSU", None, "Malacca", 6_200, 7_000),
              ("SABINE-PASS", "GATE-ROTTERDAM", None, "North Atlantic", 4_800, 5_400),
              ("SABINE-PASS", "FUTTSU", None, "Panama", 9_000, 9_900),
              ("RAS-LAFFAN", "DAHEJ", None, "Arabian Sea", 1_250, 1_450),
              ("SABINE-PASS", "ADRIATIC-LNG", None, "Gibraltar", 6_200, 6_900),
              ("RAS-LAFFAN", "ADRIATIC-LNG", set(), "Suez", 4_100, 4_700)]
    print("\n-- Sanity check vs published distances --")
    for o, d, closed, via, lo, hi in checks:
        r = build_route(t[o], t[d], closed_chokepoints=closed)
        print(f"  {o} -> {d} via {r['via']}: {r['distance_nm']:,.0f} nm (published {lo:,}-{hi:,})")
        assert r["via"] == via and lo <= r["distance_nm"] <= hi, f"{o}->{d} off the published range"

    print("\n-- Every ballast leg the fleet can sail has a sea lane (no straight line over land) --")
    positions = [{"id": v["id"], "lat": v["current_lat"], "lon": v["current_lon"]} for v in VESSELS] + TERMINALS
    for p in positions:
        for load in ("RAS-LAFFAN", "SABINE-PASS"):
            r = build_route(p, t[load])
            assert not r["blocked"]
            if p["id"] != load:
                assert r["via"] != "direct" or _region(p["lat"], p["lon"]) == _region(t[load]["lat"], t[load]["lon"])
    print(f"  OK, {len(positions) * 2} legs routed")

    print("\n-- Lanes are symmetric: the ballast leg retraces the laden leg --")
    there = build_route(t["SABINE-PASS"], t["FUTTSU"])
    back  = build_route(t["FUTTSU"], t["SABINE-PASS"])
    assert there["waypoints"] == list(reversed(back["waypoints"])) and there["distance_nm"] == back["distance_nm"]
    print(f"  OK, {there['distance_nm']:,.0f} nm both ways via {there['via']}")

    print("\n-- Scenarios --")
    base = set(BASELINE_CLOSED_CHOKEPOINTS)
    show("SABINE-PASS", "FUTTSU", closed_chokepoints=base | {"PANAMA"})
    q = build_route(t["SABINE-PASS"], t["FUTTSU"], vessel_class="Q-Max")
    assert q["via"] == "Cape of Good Hope", "a Q-Max can't transit Neopanamax locks"
    print(f"  Q-Max SABINE-PASS -> FUTTSU forced via {q['via']} ({q['distance_nm']:,.0f} nm)")
    show("RAS-LAFFAN", "FUTTSU", closed_chokepoints=base | {"MALACCA"})
    h = build_route(t["RAS-LAFFAN"], t["FUTTSU"], closed_chokepoints=base | {"HORMUZ"})
    assert h["blocked"] and h["blocked_by"] == ["HORMUZ"]
    print("  Hormuz closed: every Qatari export lane blocked -> OK")

    repeat = build_route(t["RAS-LAFFAN"], t["ZEEBRUGGE"])["weather_delay_hours"]
    assert repeat == build_route(t["RAS-LAFFAN"], t["ZEEBRUGGE"])["weather_delay_hours"]
    print("\nOK")
