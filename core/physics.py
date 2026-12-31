# core/physics.py
# Physical calculations: boil-off, fuel, heel, ETA.
# All parameters come from config.py — no magic numbers here.

import sys
import os
import math
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from datetime import datetime, timedelta

from config import (
    BOILOFF_RATE, HEEL_FRACTION, DAILY_FUEL_CONSUMPTION_MMBTU, BOG_TEMP_REFERENCE_CELSIUS,
    BOG_TEMP_SENSITIVITY_PER_5C, BOG_WARMUP_PENALTY_MULTIPLIER, BOG_ANCHOR_RATE_FRACTION,
    AMBIENT_TEMP_CELSIUS, LNG_ENERGY_DENSITY_MMBTU_PER_M3, BOG_HANDLING, RELIQUEFACTION_FUEL_PER_MMBTU,
)


# ---------------------------------------------------------------------------
# Boil-off
# ---------------------------------------------------------------------------

def calculate_boiloff(cargo_volume_mmbtu, days, vessel_class, ambient_temp_celsius=AMBIENT_TEMP_CELSIUS,
                      heel_was_sufficient=True, at_anchor=False):
    """
    Boil-off over `days` — exponential, not linear: the gas that evaporates
    each day is a fraction of what is still in the tank, not of the
    original load (a linear model overstates the loss on long voyages).

    Returns gross_bog_mmbtu (gas evolved) and volume_delivered_mmbtu.
    """
    temp_factor = 1.0 + max(0.0, ambient_temp_celsius - BOG_TEMP_REFERENCE_CELSIUS) / 5.0 * BOG_TEMP_SENSITIVITY_PER_5C
    if not heel_was_sufficient:
        temp_factor *= BOG_WARMUP_PENALTY_MULTIPLIER
    rate = BOILOFF_RATE[vessel_class] * temp_factor * (BOG_ANCHOR_RATE_FRACTION if at_anchor else 1.0)

    delivered = cargo_volume_mmbtu * math.exp(-rate * max(days, 0.0))
    return {
        "gross_bog_mmbtu":        round(cargo_volume_mmbtu - delivered, 2),
        "volume_delivered_mmbtu": round(delivered, 2),
    }


# ---------------------------------------------------------------------------
# Fuel
# ---------------------------------------------------------------------------

def boiloff_and_fuel(vessel_class, laden_sea_days, ballast_sea_days, laden_bog_mmbtu, anchor_bog_mmbtu=0.0):
    """
    Where the boil-off goes, and how much propulsion fuel must be bought
    (config.BOG_HANDLING):
      1. burnt as fuel — laden, up to the engines' demand, if they burn gas;
      2. reliquefied — a share of what isn't burnt (surplus at sea, all
         the boil-off at anchor) goes back to the tanks, for a fuel cost;
      3. flared in the gas combustion unit — the rest, lost.
    Ballast propulsion is all bought fuel.

    Returns energy_demand_mmbtu, bog_burnt_mmbtu, bog_reliquefied_mmbtu,
    bog_flared_mmbtu, fuel_bought_mmbtu.
    """
    handling = BOG_HANDLING[vessel_class]
    daily = DAILY_FUEL_CONSUMPTION_MMBTU[vessel_class]
    laden_demand, ballast_demand = daily * laden_sea_days, daily * ballast_sea_days
    burnt = min(laden_bog_mmbtu, laden_demand) if handling["burns_gas"] else 0.0
    surplus = laden_bog_mmbtu - burnt + anchor_bog_mmbtu
    reliquefied = surplus * handling["reliq"]
    fuel_bought = laden_demand - burnt + ballast_demand + reliquefied * RELIQUEFACTION_FUEL_PER_MMBTU
    return {
        "energy_demand_mmbtu":   round(laden_demand + ballast_demand, 1),
        "bog_burnt_mmbtu":       round(burnt, 1),
        "bog_reliquefied_mmbtu": round(reliquefied, 1),
        "bog_flared_mmbtu":      round(surplus - reliquefied, 1),
        "fuel_bought_mmbtu":     round(fuel_bought, 1),
    }


# ---------------------------------------------------------------------------
# Heel
# ---------------------------------------------------------------------------

def calculate_heel_requirement(vessel_capacity_m3, vessel_class, actual_heel_m3=None, ballast_days=0.0):
    """
    Heel a vessel must carry at departure so that HEEL_FRACTION of its
    capacity is still on board when it arrives to load — the heel boils
    off during the ballast leg like any cargo.

    Returns required_heel_m3, actual_heel_m3, is_sufficient, deficit_m3, erosion_m3.
    """
    base_required = vessel_capacity_m3 * HEEL_FRACTION[vessel_class]
    if ballast_days > 0:
        retention = calculate_boiloff(base_required, ballast_days, vessel_class)["volume_delivered_mmbtu"] / base_required
        required = base_required / retention
    else:
        required = base_required
    actual = required if actual_heel_m3 is None else actual_heel_m3
    return {
        "required_heel_m3": round(required, 1),
        "actual_heel_m3":   round(actual, 1),
        "is_sufficient":    actual >= required,
        "deficit_m3":       round(max(0.0, required - actual), 1),
        "erosion_m3":       round(required - base_required, 1),
    }


def calculate_heel_remaining(current_heel_m3, vessel_class, days_elapsed):
    """Heel left after days_elapsed of ballast — animates the tank level."""
    if days_elapsed <= 0 or current_heel_m3 <= 0:
        return current_heel_m3
    return calculate_boiloff(current_heel_m3, days_elapsed, vessel_class)["volume_delivered_mmbtu"]


def loadable_volume_mmbtu(vessel, ballast_days=0.0):
    """Commercially loadable volume: tank capacity minus the heel it must keep."""
    heel = calculate_heel_requirement(vessel["capacity_m3"], vessel["vessel_class"], ballast_days=ballast_days)
    return (vessel["capacity_m3"] - heel["required_heel_m3"]) * LNG_ENERGY_DENSITY_MMBTU_PER_M3


# ---------------------------------------------------------------------------
# ETA
# ---------------------------------------------------------------------------

def calculate_eta(departure, distance_nm, speed_knots, weather_delay_hours=0.0, canal_delay_hours=0.0):
    """Arrival time of a sea leg. `departure` is a datetime or ISO string.
    Returns sea_days (incl. weather and canal time) and eta (datetime)."""
    if isinstance(departure, str):
        departure = datetime.fromisoformat(departure)
    hours = distance_nm / speed_knots + weather_delay_hours + canal_delay_hours
    return {"sea_days": hours / 24.0, "eta": departure + timedelta(hours=hours)}


# ---------------------------------------------------------------------------
# Self-test
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    print("=== core/physics.py ===")

    print("\n-- Exponential vs linear boil-off (30 days, TFDE, reference temperature) --")
    bog = calculate_boiloff(3_000_000, 30, "TFDE", ambient_temp_celsius=BOG_TEMP_REFERENCE_CELSIUS)
    linear = 3_000_000 * BOILOFF_RATE["TFDE"] * 30
    print(f"  exponential {bog['gross_bog_mmbtu']:,.0f} mmBtu vs linear {linear:,.0f} mmBtu")
    assert bog["gross_bog_mmbtu"] < linear

    print("\n-- At anchor the tanks boil off at a reduced rate --")
    sea = calculate_boiloff(3_000_000, 5, "TFDE")["gross_bog_mmbtu"]
    anchor = calculate_boiloff(3_000_000, 5, "TFDE", at_anchor=True)["gross_bog_mmbtu"]
    print(f"  5 days: {sea:,.0f} mmBtu at sea, {anchor:,.0f} mmBtu at anchor")
    assert anchor < sea

    print("\n-- Boil-off handling: burnt, reliquefied or flared (13d laden, 12d ballast, 2d at anchor) --")
    for cls in ("TFDE", "MEGI", "Q-Flex"):
        sea_bog = calculate_boiloff(3_200_000, 13, cls)["gross_bog_mmbtu"]
        anchor_bog = calculate_boiloff(3_200_000, 2, cls, at_anchor=True)["gross_bog_mmbtu"]
        f = boiloff_and_fuel(cls, 13, 12, sea_bog, anchor_bog)
        total = sea_bog + anchor_bog
        print(f"  {cls:<6} BOG {total:>7,.0f}: burnt {f['bog_burnt_mmbtu']:>7,.0f}  reliquefied "
              f"{f['bog_reliquefied_mmbtu']:>7,.0f}  flared {f['bog_flared_mmbtu']:>6,.0f}  fuel bought "
              f"{f['fuel_bought_mmbtu']:>7,.0f} mmBtu")
        assert abs(f["bog_burnt_mmbtu"] + f["bog_reliquefied_mmbtu"] + f["bog_flared_mmbtu"] - total) < 1
        if cls == "TFDE":
            assert f["bog_reliquefied_mmbtu"] == 0 and f["bog_flared_mmbtu"] >= anchor_bog - 1
        if cls == "Q-Flex":
            assert f["bog_burnt_mmbtu"] == 0 and f["bog_flared_mmbtu"] < 0.05 * total
            assert f["fuel_bought_mmbtu"] > f["energy_demand_mmbtu"]   # + reliquefaction power

    print("\n-- Heel: a longer ballast needs more heel at departure --")
    for days in (0, 10, 25):
        h = calculate_heel_requirement(160_000, "TFDE", ballast_days=days)
        print(f"  {days:>2}d ballast -> {h['required_heel_m3']:,.0f} m3 (+{h['erosion_m3']:,.0f})")
    assert calculate_heel_requirement(160_000, "TFDE", ballast_days=25)["erosion_m3"] > 0
    assert calculate_heel_remaining(6_400, "TFDE", 20) < 6_400

    eta = calculate_eta("2025-03-05T00:00", 5_000, 17.0, 24, 0)
    print(f"\n-- ETA: 5,000 nm at 17 kn + 24h weather -> {eta['sea_days']:.2f} days, {eta['eta']}")
    print("\nOK")
