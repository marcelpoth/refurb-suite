"""Emissions avoided by reusing a machine instead of buying a new one.

A fixed study average, not a measurement of this device: making a new laptop costs about 331 kg CO2e, refurbishing
one about 21 kg (Cranfield University study of remanufactured laptops, the figure most refurbishers quote). The
numbers are settings, so a manufacturer's own product carbon footprint can replace them per workshop. Equivalents use
0.17 kg CO2e per km for an average petrol car and 21 kg CO2 absorbed per tree per year.
"""
from __future__ import annotations

from ..config import settings

CAR_KG_PER_KM = 0.17
TREE_KG_PER_YEAR = 21


def estimate(chassis: str | None = None) -> dict:
    new_kg = settings.co2e_new_device_kg
    refurb_kg = settings.co2e_refurbished_device_kg
    saved = max(new_kg - refurb_kg, 0)
    return {
        "new_kg": new_kg,
        "refurbished_kg": refurb_kg,
        "saved_kg": saved,
        "car_km": int(round(saved / CAR_KG_PER_KM, -1)),
        "tree_years": int(round(saved / TREE_KG_PER_YEAR)),
        "source": settings.co2e_source,
        "chassis": chassis,
    }
