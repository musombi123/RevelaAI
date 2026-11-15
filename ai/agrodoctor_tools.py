"""Deterministic AgroDoctor calculators exposed through RevelaAI's existing tool gateway.

These tools do not call a model, remote service, or external database. They calculate
from explicit user-supplied agronomic inputs and never invent crop requirements,
diagnoses, pesticide rates, or laboratory measurements.
"""
from __future__ import annotations

import math
import re
from typing import Any, Callable

_AREA_M2 = {
    "square_meter": 1.0,
    "hectare": 10_000.0,
    "acre": 4_046.8564224,
}


def _number(
    arguments: dict[str, Any],
    key: str,
    *,
    minimum: float,
    maximum: float,
    default: float | None = None,
) -> float:
    value = arguments.get(key, default)
    if value is None or isinstance(value, bool):
        raise ValueError(f"{key} is required and must be a number.")
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        raise ValueError(f"{key} must be a number.") from None
    if not math.isfinite(number) or number < minimum or number > maximum:
        raise ValueError(f"{key} must be between {minimum:g} and {maximum:g}.")
    return number


def _area(arguments: dict[str, Any]) -> tuple[float, float, str]:
    area_value = _number(arguments, "area_value", minimum=0.0001, maximum=10_000_000)
    unit = str(arguments.get("area_unit") or "").strip().lower()
    if unit not in _AREA_M2:
        raise ValueError("area_unit must be square_meter, hectare, or acre.")
    area_m2 = area_value * _AREA_M2[unit]
    return area_m2, area_m2 / 10_000.0, unit


def _round(value: float, digits: int = 3) -> float:
    result = round(float(value), digits)
    return 0.0 if result == 0 else result


def _fertilizer(arguments: dict[str, Any]) -> dict[str, Any]:
    area_m2, area_ha, area_unit = _area(arguments)
    target_rate = _number(
        arguments, "target_nutrient_kg_per_ha", minimum=0.001, maximum=5_000
    )
    nutrient_percent = _number(
        arguments, "nutrient_percent", minimum=0.1, maximum=100
    )
    nutrient = str(arguments.get("nutrient") or "specified nutrient").strip()[:40]
    product_kg = target_rate * area_ha / (nutrient_percent / 100.0)
    result: dict[str, Any] = {
        "area_hectares": _round(area_ha, 6),
        "nutrient": nutrient,
        "target_nutrient_kg_per_hectare": _round(target_rate),
        "nutrient_percent_in_product": _round(nutrient_percent, 2),
        "total_nutrient_required_kg": _round(target_rate * area_ha),
        "fertilizer_product_required_kg": _round(product_kg),
    }
    bag_size = arguments.get("bag_size_kg")
    if bag_size is not None:
        bag_size_kg = _number(arguments, "bag_size_kg", minimum=0.1, maximum=1_000)
        result["bag_size_kg"] = _round(bag_size_kg, 2)
        result["equivalent_bags"] = _round(product_kg / bag_size_kg, 3)
    return {
        "calculator": "fertilizer_requirement",
        "inputs": {
            "area_value": _round(float(arguments["area_value"]), 4),
            "area_unit": area_unit,
            "area_square_metres": _round(area_m2, 3),
            "target_nutrient_kg_per_ha": _round(target_rate),
            "nutrient_percent": _round(nutrient_percent, 2),
            "nutrient": nutrient,
        },
        "result": result,
        "assumptions": [
            "The target nutrient rate is supplied by the user or a qualified agronomist.",
            "The fertilizer percentage is the guaranteed label analysis for that nutrient.",
            "This is a mass-balance calculation, not a recommendation to apply fertilizer.",
            "It does not account for soil-test credits, nutrient losses, placement, or local regulations.",
        ],
    }


def _irrigation(arguments: dict[str, Any]) -> dict[str, Any]:
    area_m2, area_ha, area_unit = _area(arguments)
    et0 = _number(arguments, "reference_et_mm_day", minimum=0.0, maximum=30)
    kc = _number(arguments, "crop_coefficient", minimum=0.0, maximum=3.0)
    rainfall = _number(arguments, "effective_rainfall_mm_day", minimum=0.0, maximum=100)
    efficiency = _number(arguments, "application_efficiency_percent", minimum=1.0, maximum=100)
    crop_et = et0 * kc
    net_depth = max(0.0, crop_et - rainfall)
    gross_depth = net_depth / (efficiency / 100.0)
    litres = gross_depth * area_m2
    return {
        "calculator": "daily_irrigation_water_budget",
        "inputs": {
            "area_value": _round(float(arguments["area_value"]), 4),
            "area_unit": area_unit,
            "reference_et_mm_day": _round(et0, 3),
            "crop_coefficient": _round(kc, 3),
            "effective_rainfall_mm_day": _round(rainfall, 3),
            "application_efficiency_percent": _round(efficiency, 2),
        },
        "result": {
            "area_hectares": _round(area_ha, 6),
            "crop_evapotranspiration_mm_day": _round(crop_et, 3),
            "net_irrigation_depth_mm_day": _round(net_depth, 3),
            "gross_irrigation_depth_mm_day": _round(gross_depth, 3),
            "water_volume_litres_per_day": _round(litres, 1),
            "water_volume_cubic_metres_per_day": _round(litres / 1_000.0, 4),
        },
        "assumptions": [
            "Reference ET, crop coefficient, effective rainfall, and application efficiency are user-supplied.",
            "One millimetre applied over one square metre equals one litre.",
            "This simplified daily water budget excludes leaching requirements, conveyance losses outside the stated efficiency, soil-water storage, and irrigation-system scheduling constraints.",
            "Confirm the water budget against local weather, soil moisture, crop stage, and available water before operating an irrigation system.",
        ],
    }


def _plant_population(arguments: dict[str, Any]) -> dict[str, Any]:
    area_m2, area_ha, area_unit = _area(arguments)
    row_spacing = _number(arguments, "row_spacing_metres", minimum=0.05, maximum=20)
    plant_spacing = _number(arguments, "plant_spacing_metres", minimum=0.01, maximum=10)
    occupied_m2 = row_spacing * plant_spacing
    plants_per_m2 = 1.0 / occupied_m2
    population = area_m2 * plants_per_m2
    return {
        "calculator": "plant_population",
        "inputs": {
            "area_value": _round(float(arguments["area_value"]), 4),
            "area_unit": area_unit,
            "row_spacing_metres": _round(row_spacing, 4),
            "plant_spacing_metres": _round(plant_spacing, 4),
        },
        "result": {
            "area_hectares": _round(area_ha, 6),
            "theoretical_plants_in_area": int(round(population)),
            "theoretical_plants_per_hectare": int(round(plants_per_m2 * 10_000)),
            "theoretical_plants_per_acre": int(round(plants_per_m2 * _AREA_M2["acre"])),
            "ground_area_per_plant_square_metres": _round(occupied_m2, 6),
        },
        "assumptions": [
            "The calculation assumes a uniform rectangular grid and one plant at each spacing position.",
            "Headlands, paths, borders, missing plants, thinning, germination failure, and field shape are not deducted.",
            "Use the result as a theoretical stand estimate, not a guaranteed surviving plant count.",
        ],
    }


def _seed_rate(arguments: dict[str, Any]) -> dict[str, Any]:
    _area_m2, area_ha, area_unit = _area(arguments)
    target_stand = _number(arguments, "target_plants_per_hectare", minimum=1, maximum=100_000_000)
    tkw = _number(arguments, "thousand_seed_weight_grams", minimum=0.1, maximum=5_000)
    germination = _number(arguments, "germination_percent", minimum=1, maximum=100)
    purity = _number(arguments, "physical_purity_percent", minimum=1, maximum=100)
    buffer = _number(arguments, "sowing_buffer_percent", minimum=0, maximum=25, default=0)
    viable_fraction = (germination / 100.0) * (purity / 100.0)
    required_seed_count = (target_stand * area_ha / viable_fraction) * (1 + buffer / 100.0)
    seed_kg = required_seed_count * tkw / 1_000_000.0
    return {
        "calculator": "seed_rate",
        "inputs": {
            "area_value": _round(float(arguments["area_value"]), 4),
            "area_unit": area_unit,
            "target_plants_per_hectare": int(round(target_stand)),
            "thousand_seed_weight_grams": _round(tkw, 3),
            "germination_percent": _round(germination, 2),
            "physical_purity_percent": _round(purity, 2),
            "sowing_buffer_percent": _round(buffer, 2),
        },
        "result": {
            "area_hectares": _round(area_ha, 6),
            "target_established_plants": int(round(target_stand * area_ha)),
            "combined_germination_purity_fraction": _round(viable_fraction, 5),
            "estimated_seeds_to_sow": int(math.ceil(required_seed_count)),
            "estimated_seed_required_kg": _round(seed_kg, 4),
        },
        "assumptions": [
            "Target stand and thousand-seed weight are user-supplied values for the selected crop and seed lot.",
            "Germination and physical purity are taken from a valid seed test or supplier label.",
            "The optional sowing buffer is applied after correcting for germination and purity.",
            "This calculation does not determine the agronomically appropriate target plant population.",
        ],
    }


def _profitability(arguments: dict[str, Any]) -> dict[str, Any]:
    _area_m2, area_ha, area_unit = _area(arguments)
    yield_rate = _number(arguments, "expected_yield_kg_per_hectare", minimum=0.001, maximum=100_000_000)
    price = _number(arguments, "sale_price_per_kg", minimum=0.0, maximum=1_000_000_000)
    costs = _number(arguments, "total_production_cost", minimum=0.0, maximum=1_000_000_000_000)
    currency = str(arguments.get("currency") or "KES").strip().upper()
    if not re.fullmatch(r"[A-Z]{3}", currency):
        raise ValueError("currency must be a three-letter currency code such as KES.")
    production = yield_rate * area_ha
    revenue = production * price
    profit = revenue - costs
    return {
        "calculator": "farm_profitability",
        "inputs": {
            "area_value": _round(float(arguments["area_value"]), 4),
            "area_unit": area_unit,
            "expected_yield_kg_per_hectare": _round(yield_rate, 3),
            "sale_price_per_kg": _round(price, 2),
            "total_production_cost": _round(costs, 2),
            "currency": currency,
        },
        "result": {
            "area_hectares": _round(area_ha, 6),
            "estimated_production_kg": _round(production, 2),
            "gross_revenue": _round(revenue, 2),
            "total_production_cost": _round(costs, 2),
            "net_profit_or_loss": _round(profit, 2),
            "profit_margin_percent": _round((profit / revenue) * 100, 2) if revenue > 0 else None,
            "break_even_sale_price_per_kg": _round(costs / production, 4),
            "currency": currency,
        },
        "assumptions": [
            "Yield, selling price, and total costs are estimates supplied by the user.",
            "All costs and sale prices must use the same currency and accounting period.",
            "The result excludes financing, taxes, post-harvest losses, and costs omitted from the supplied total.",
            "This is a scenario calculation, not a guarantee of yield, market price, or profit.",
        ],
    }


AGRODOCTOR_TOOL_DECLARATIONS: tuple[dict[str, Any], ...] = (
    {
        "name": "revelaai_agro_fertilizer_calculator",
        "description": "Calculate the mass of fertilizer product needed to deliver a user-specified nutrient rate over a measured farm area. Use only when the target nutrient kg/ha and guaranteed product nutrient percentage are known. This calculator does not prescribe a fertilizer rate or infer soil fertility.",
        "parameters": {
            "type": "object",
            "properties": {
                "area_value": {"type": "number", "description": "Measured field area."},
                "area_unit": {"type": "string", "enum": ["square_meter", "hectare", "acre"]},
                "target_nutrient_kg_per_ha": {"type": "number", "description": "Agronomist- or user-supplied target nutrient rate in kg/ha."},
                "nutrient_percent": {"type": "number", "description": "Guaranteed percentage of the specified nutrient in the fertilizer product."},
                "nutrient": {"type": "string", "description": "Nutrient label, for example N, P2O5, K2O or another specified nutrient."},
                "bag_size_kg": {"type": "number", "description": "Optional product bag size in kilograms."},
            },
            "required": ["area_value", "area_unit", "target_nutrient_kg_per_ha", "nutrient_percent"],
        },
    },
    {
        "name": "revelaai_agro_irrigation_calculator",
        "description": "Calculate a simplified daily crop-water requirement and irrigation volume from user-supplied reference evapotranspiration, crop coefficient, effective rainfall, field area and application efficiency. Do not invent missing weather or crop-coefficient values.",
        "parameters": {
            "type": "object",
            "properties": {
                "area_value": {"type": "number", "description": "Measured field area."},
                "area_unit": {"type": "string", "enum": ["square_meter", "hectare", "acre"]},
                "reference_et_mm_day": {"type": "number", "description": "Reference evapotranspiration in mm/day."},
                "crop_coefficient": {"type": "number", "description": "Crop coefficient (Kc) for the current crop stage."},
                "effective_rainfall_mm_day": {"type": "number", "description": "Effective rainfall in mm/day; provide an explicit measured or sourced value, including 0 when appropriate."},
                "application_efficiency_percent": {"type": "number", "description": "Irrigation application efficiency from 1 to 100 percent."},
            },
            "required": ["area_value", "area_unit", "reference_et_mm_day", "crop_coefficient", "effective_rainfall_mm_day", "application_efficiency_percent"],
        },
    },
    {
        "name": "revelaai_agro_plant_population_calculator",
        "description": "Estimate theoretical plant population from measured field area, row spacing and in-row plant spacing. It does not account for emergence, field paths or crop-specific recommended spacing.",
        "parameters": {
            "type": "object",
            "properties": {
                "area_value": {"type": "number", "description": "Measured field area."},
                "area_unit": {"type": "string", "enum": ["square_meter", "hectare", "acre"]},
                "row_spacing_metres": {"type": "number", "description": "Distance between rows in metres."},
                "plant_spacing_metres": {"type": "number", "description": "Distance between plants within a row in metres."},
            },
            "required": ["area_value", "area_unit", "row_spacing_metres", "plant_spacing_metres"],
        },
    },
    {
        "name": "revelaai_agro_seed_rate_calculator",
        "description": "Calculate an estimated seed mass for a user-supplied target plant stand, thousand-seed weight, laboratory germination percentage, physical purity and field area. It does not recommend the correct target stand.",
        "parameters": {
            "type": "object",
            "properties": {
                "area_value": {"type": "number", "description": "Measured field area."},
                "area_unit": {"type": "string", "enum": ["square_meter", "hectare", "acre"]},
                "target_plants_per_hectare": {"type": "number", "description": "Agronomist- or user-supplied target established plants per hectare."},
                "thousand_seed_weight_grams": {"type": "number", "description": "Thousand-seed weight in grams."},
                "germination_percent": {"type": "number", "description": "Seed-lot germination test percentage."},
                "physical_purity_percent": {"type": "number", "description": "Seed-lot physical purity percentage."},
                "sowing_buffer_percent": {"type": "number", "description": "Optional additional sowing buffer, 0 to 25 percent; defaults to zero."},
            },
            "required": ["area_value", "area_unit", "target_plants_per_hectare", "thousand_seed_weight_grams", "germination_percent", "physical_purity_percent"],
        },
    },
    {
        "name": "revelaai_agro_profitability_calculator",
        "description": "Estimate crop production, gross revenue, net profit or loss, margin and break-even price using user-supplied yield, sale price, production cost and measured area. It does not predict market prices or guarantee harvests.",
        "parameters": {
            "type": "object",
            "properties": {
                "area_value": {"type": "number", "description": "Measured field area."},
                "area_unit": {"type": "string", "enum": ["square_meter", "hectare", "acre"]},
                "expected_yield_kg_per_hectare": {"type": "number", "description": "User-supplied expected yield in kg/ha."},
                "sale_price_per_kg": {"type": "number", "description": "Expected selling price per kilogram."},
                "total_production_cost": {"type": "number", "description": "Total production costs for the same field and season."},
                "currency": {"type": "string", "description": "Three-letter currency code; defaults to KES."},
            },
            "required": ["area_value", "area_unit", "expected_yield_kg_per_hectare", "sale_price_per_kg", "total_production_cost"],
        },
    },
)

AGRODOCTOR_TOOL_BY_NAME = {
    item["name"]: item for item in AGRODOCTOR_TOOL_DECLARATIONS
}

_HANDLERS: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] = {
    "revelaai_agro_fertilizer_calculator": _fertilizer,
    "revelaai_agro_irrigation_calculator": _irrigation,
    "revelaai_agro_plant_population_calculator": _plant_population,
    "revelaai_agro_seed_rate_calculator": _seed_rate,
    "revelaai_agro_profitability_calculator": _profitability,
}


def execute_agrodoctor_tool(name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
    """Run one registered deterministic calculator; reject unknown tools and malformed inputs."""
    tool_name = str(name or "").strip()
    handler = _HANDLERS.get(tool_name)
    if handler is None:
        raise ValueError("Unknown AgroDoctor tool.")
    if not isinstance(arguments, dict):
        raise ValueError("Tool arguments must be a JSON object.")
    return handler(arguments)


__all__ = [
    "AGRODOCTOR_TOOL_BY_NAME",
    "AGRODOCTOR_TOOL_DECLARATIONS",
    "execute_agrodoctor_tool",
]
