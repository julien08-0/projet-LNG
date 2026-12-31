# data/waypoints.py
# Strategic maritime chokepoints. A lane in core/routing.py lists the
# chokepoints it needs; closing one (base case or disruption scenario)
# forces the router onto the next lane that avoids it.
#
#   closeable: True if a disruption scenario can block it

CHOKEPOINTS = {
    "HORMUZ":         {"id": "HORMUZ",         "lat": 26.55, "lon":  56.45, "name": "Strait of Hormuz",     "closeable": True},
    "BAB_EL_MANDEB":  {"id": "BAB_EL_MANDEB",  "lat": 12.60, "lon":  43.35, "name": "Bab-el-Mandeb (Red Sea)", "closeable": True},
    "SUEZ":           {"id": "SUEZ",           "lat": 29.95, "lon":  32.56, "name": "Suez Canal",           "closeable": True},
    "GIBRALTAR":      {"id": "GIBRALTAR",      "lat": 35.95, "lon":  -5.60, "name": "Strait of Gibraltar",  "closeable": True},
    "MALACCA":        {"id": "MALACCA",        "lat":  2.50, "lon": 101.20, "name": "Strait of Malacca",    "closeable": True},
    "PANAMA":         {"id": "PANAMA",         "lat":  9.10, "lon": -79.70, "name": "Panama Canal",         "closeable": True},
    "FLORIDA":        {"id": "FLORIDA",        "lat": 25.50, "lon": -79.70, "name": "Florida Strait",       "closeable": False},
    "CAPE_GOOD_HOPE": {"id": "CAPE_GOOD_HOPE", "lat": -35.50, "lon": 19.50, "name": "Cape of Good Hope",    "closeable": False},
}


if __name__ == "__main__":
    print("=== waypoints.py ===")
    print(f"  {len(CHOKEPOINTS)} chokepoints defined\n")
    for cp in CHOKEPOINTS.values():
        closeable = "closeable" if cp["closeable"] else "fixed"
        print(f"  {cp['id']:<16} {cp['name']:<28} [{closeable}]")
    print("\nOK")
