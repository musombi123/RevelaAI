"""Deterministic agricultural calculators for AgroDoctor; no model calls."""
from __future__ import annotations
import math
from datetime import date, timedelta
from typing import Any


class AgroDoctorInputError(ValueError):
    pass


def _number(data: dict[str, Any], key: str, minimum: float = 0.0,
            maximum: float = 1_000_000.0, allow_zero: bool = True) -> float:
    value = data.get(key)
    if isinstance(value, bool):
        raise AgroDoctorInputError(f"{key} must be a number.")
    try:
        result = float(value)
    except (TypeError, ValueError):
        raise AgroDoctorInputError(f"{key} is required and must be a number.") from None
    if not math.isfinite(result) or result < minimum or result > maximum:
        raise AgroDoctorInputError(f"{key} must be between {minimum:g} and {maximum:g}.")
    if not allow_zero and result == 0:
        raise AgroDoctorInputError(f"{key} must be greater than zero.")
    return result


def fertilizer_plan(data: dict[str, Any]) -> dict[str, Any]:
    area = _number(data, "area_ha", 0.0001, 100_000, False)
    target = _number(data, "target_nutrient_kg_ha", 0.01, 2_000, False)
    grade = _number(data, "nutrient_grade_percent", 0.01, 100, False)
    total = (target / (grade / 100.0)) * area
    return {
        "tool": "fertilizer_plan", "nutrient": str(data.get("nutrient") or "selected nutrient")[:40],
        "area_ha": round(area, 4), "target_nutrient_kg_ha": round(target, 3),
        "fertilizer_grade_percent": round(grade, 3),
        "product_rate_kg_ha": round(target / (grade / 100.0), 2),
        "total_product_kg": round(total, 2),
        "total_product_50kg_bags": round(total / 50.0, 2),
        "caveat": "Arithmetic estimate only. Confirm crop recommendations, soil test, product label, timing and local agronomist guidance. This does not balance other nutrients in the product.",
    }


def irrigation_plan(data: dict[str, Any]) -> dict[str, Any]:
    eto = _number(data, "reference_et_mm_day", 0, 30)
    kc = _number(data, "crop_coefficient", 0.05, 2.5, False)
    rain = _number(data, "effective_rain_mm_day", 0, 100)
    efficiency = _number(data, "system_efficiency_percent", 1, 100, False)
    area = _number(data, "area_ha", 0.0001, 100_000, False)
    crop_use = eto * kc
    net_mm = max(0.0, crop_use - rain)
    gross_mm = net_mm / (efficiency / 100.0)
    return {
        "tool": "irrigation_plan", "crop_water_use_mm_day": round(crop_use, 2),
        "net_irrigation_mm_day": round(net_mm, 2),
        "gross_irrigation_mm_day": round(gross_mm, 2),
        "gross_volume_m3_day": round(gross_mm * area * 10.0, 2),
        "area_ha": round(area, 4),
        "caveat": "Planning estimate, not a sensor reading. Use locally appropriate ETo, crop coefficient, effective rainfall, rooting depth and soil-water measurements. Avoid waterlogging.",
    }


def farm_budget(data: dict[str, Any]) -> dict[str, Any]:
    area = _number(data, "area_ha", 0.0001, 100_000, False)
    yield_ha = _number(data, "expected_yield_kg_ha", 0, 1_000_000)
    price = _number(data, "selling_price_per_kg", 0, 1_000_000)
    costs = data.get("costs")
    if not isinstance(costs, dict) or len(costs) > 40:
        raise AgroDoctorInputError("costs must be an object containing up to 40 named cost items.")
    normalized = {}
    for key, value in costs.items():
        name = str(key).strip()[:60]
        if not name:
            continue
        if isinstance(value, bool):
            raise AgroDoctorInputError(f"Cost '{name}' must be numeric.")
        try:
            amount = float(value)
        except (TypeError, ValueError):
            raise AgroDoctorInputError(f"Cost '{name}' must be numeric.") from None
        if not math.isfinite(amount) or amount < 0 or amount > 1_000_000_000:
            raise AgroDoctorInputError(f"Cost '{name}' is outside the allowed range.")
        normalized[name] = amount
    production = yield_ha * area
    revenue = production * price
    total_cost = sum(normalized.values())
    return {
        "tool": "farm_budget", "currency": str(data.get("currency") or "KES").upper()[:8],
        "area_ha": round(area, 4), "expected_production_kg": round(production, 2),
        "gross_revenue": round(revenue, 2), "total_cost": round(total_cost, 2),
        "estimated_profit": round(revenue - total_cost, 2),
        "break_even_price_per_kg": round(total_cost / production, 2) if production else None,
        "cost_breakdown": normalized,
        "caveat": "Forecast only. Actual yield, sale price, losses, taxes, transport and financing costs may differ.",
    }


def plant_population(data: dict[str, Any]) -> dict[str, Any]:
    area = _number(data, "area_ha", 0.0001, 100_000, False)
    row = _number(data, "row_spacing_cm", 1, 500, False)
    plant = _number(data, "plant_spacing_cm", 1, 500, False)
    establishment = _number(data, "expected_establishment_percent", 1, 100, False)
    per_ha = 10_000.0 / ((row / 100.0) * (plant / 100.0))
    total = per_ha * area
    return {
        "tool": "plant_population", "area_ha": round(area, 4),
        "theoretical_plants_per_ha": round(per_ha),
        "theoretical_plants_total": round(total),
        "seed_or_planting_positions_allowing_for_establishment": round(total / (establishment / 100.0)),
        "caveat": "Geometric estimate assumes uniform spacing and a fully planted rectangular area. Adjust for paths, borders, intercropping, viability and crop-specific recommendations.",
    }


def crop_calendar(data: dict[str, Any]) -> dict[str, Any]:
    try:
        start = date.fromisoformat(str(data.get("planting_date") or "").strip())
    except ValueError:
        raise AgroDoctorInputError("planting_date must use YYYY-MM-DD format.") from None
    stages = data.get("stages")
    if not isinstance(stages, list) or not stages or len(stages) > 30:
        raise AgroDoctorInputError("stages must contain between 1 and 30 schedule items.")
    events = []
    for stage in stages:
        if not isinstance(stage, dict):
            raise AgroDoctorInputError("Each stage must be an object.")
        day = _number(stage, "days_after_planting", 0, 730)
        label = str(stage.get("activity") or "").strip()[:100]
        if not label:
            raise AgroDoctorInputError("Every stage needs an activity label.")
        events.append({"activity": label, "days_after_planting": int(day),
                       "planned_date": (start + timedelta(days=int(day))).isoformat()})
    events.sort(key=lambda item: (item["planned_date"], item["activity"]))
    return {
        "tool": "crop_calendar", "crop": str(data.get("crop") or "unspecified crop")[:80],
        "planting_date": start.isoformat(), "events": events,
        "caveat": "User-defined planning dates, not universal agronomic prescriptions. Confirm timing against crop variety, local season, extension advice and field conditions.",
    }


TOOLS = {
    "fertilizer_plan": fertilizer_plan, "irrigation_plan": irrigation_plan,
    "farm_budget": farm_budget, "plant_population": plant_population,
    "crop_calendar": crop_calendar,
}


def run_tool(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    if name not in TOOLS:
        raise AgroDoctorInputError("Unknown AgroDoctor tool.")
    if not isinstance(arguments, dict):
        raise AgroDoctorInputError("Tool arguments must be a JSON object.")
    return TOOLS[name](arguments)


def catalog() -> list[dict[str, str]]:
    return [
        {"name": "fertilizer_plan", "title": "Fertilizer rate calculator", "description": "Convert a nutrient target and fertilizer grade into product quantity for a measured area."},
        {"name": "irrigation_plan", "title": "Irrigation requirement calculator", "description": "Estimate net/gross irrigation depth and daily water volume from ETo, Kc, rainfall and efficiency."},
        {"name": "farm_budget", "title": "Farm profitability calculator", "description": "Estimate production, revenue, costs, profit and break-even selling price."},
        {"name": "plant_population", "title": "Plant population calculator", "description": "Estimate planting positions from field area and spacing."},
        {"name": "crop_calendar", "title": "Crop activity calendar", "description": "Turn farmer- or agronomist-defined crop stages into dated field activities."},
    ]
