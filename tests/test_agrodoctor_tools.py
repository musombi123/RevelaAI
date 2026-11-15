"""Regression tests for the deterministic AgroDoctor tool suite."""
from __future__ import annotations

from math import isclose

import pytest

from ai.agrodoctor_tools import (
    AGRODOCTOR_TOOL_BY_NAME,
    AGRODOCTOR_TOOL_DECLARATIONS,
    execute_agrodoctor_tool,
)


def test_agrodoctor_catalogue_contains_only_registered_local_calculators():
    names = {item["name"] for item in AGRODOCTOR_TOOL_DECLARATIONS}
    assert names == set(AGRODOCTOR_TOOL_BY_NAME)
    assert len(names) == 5
    assert all(name.startswith("revelaai_agro_") for name in names)


def test_fertilizer_calculator_converts_acres_and_nutrient_grade():
    result = execute_agrodoctor_tool(
        "revelaai_agro_fertilizer_calculator",
        {
            "area_value": 2,
            "area_unit": "acre",
            "target_nutrient_kg_per_ha": 60,
            "nutrient_percent": 46,
            "nutrient": "N",
            "bag_size_kg": 50,
        },
    )
    data = result["result"]
    assert isclose(data["fertilizer_product_required_kg"], 105.57, rel_tol=1e-3)
    assert isclose(data["total_nutrient_required_kg"], 48.562, rel_tol=1e-3)
    assert isclose(data["equivalent_bags"], data["fertilizer_product_required_kg"] / 50, rel_tol=1e-3)
    assert "not a recommendation" in " ".join(result["assumptions"]).lower()


def test_irrigation_calculator_returns_depth_and_volume():
    result = execute_agrodoctor_tool(
        "revelaai_agro_irrigation_calculator",
        {
            "area_value": 1,
            "area_unit": "acre",
            "reference_et_mm_day": 5,
            "crop_coefficient": 1.1,
            "effective_rainfall_mm_day": 1.5,
            "application_efficiency_percent": 80,
        },
    )
    data = result["result"]
    assert data["crop_evapotranspiration_mm_day"] == 5.5
    assert data["net_irrigation_depth_mm_day"] == 4
    assert data["gross_irrigation_depth_mm_day"] == 5
    assert isclose(data["water_volume_litres_per_day"], 20234.3, rel_tol=1e-4)


def test_plant_population_calculator_uses_rectangular_spacing():
    result = execute_agrodoctor_tool(
        "revelaai_agro_plant_population_calculator",
        {
            "area_value": 1,
            "area_unit": "hectare",
            "row_spacing_metres": 0.75,
            "plant_spacing_metres": 0.25,
        },
    )
    assert result["result"]["theoretical_plants_in_area"] == 53333
    assert result["result"]["theoretical_plants_per_hectare"] == 53333


def test_seed_rate_calculator_corrects_for_germination_and_purity():
    result = execute_agrodoctor_tool(
        "revelaai_agro_seed_rate_calculator",
        {
            "area_value": 1,
            "area_unit": "acre",
            "target_plants_per_hectare": 50000,
            "thousand_seed_weight_grams": 300,
            "germination_percent": 90,
            "physical_purity_percent": 98,
        },
    )
    data = result["result"]
    assert data["estimated_seeds_to_sow"] > data["target_established_plants"]
    assert isclose(data["estimated_seed_required_kg"], 6.885, rel_tol=0.01)


def test_profitability_calculator_reports_loss_and_break_even():
    result = execute_agrodoctor_tool(
        "revelaai_agro_profitability_calculator",
        {
            "area_value": 1,
            "area_unit": "hectare",
            "expected_yield_kg_per_hectare": 2000,
            "sale_price_per_kg": 30,
            "total_production_cost": 70000,
            "currency": "KES",
        },
    )
    data = result["result"]
    assert data["gross_revenue"] == 60000
    assert data["net_profit_or_loss"] == -10000
    assert data["break_even_sale_price_per_kg"] == 35
    assert data["currency"] == "KES"


@pytest.mark.parametrize(
    "arguments",
    [
        {"area_value": -1, "area_unit": "acre", "target_nutrient_kg_per_ha": 10, "nutrient_percent": 20},
        {"area_value": 1, "area_unit": "miles", "target_nutrient_kg_per_ha": 10, "nutrient_percent": 20},
        {"area_value": True, "area_unit": "acre", "target_nutrient_kg_per_ha": 10, "nutrient_percent": 20},
        {"area_value": 1, "area_unit": "acre", "target_nutrient_kg_per_ha": 10, "nutrient_percent": 0},
    ],
)
def test_fertilizer_calculator_rejects_invalid_inputs(arguments):
    with pytest.raises(ValueError):
        execute_agrodoctor_tool("revelaai_agro_fertilizer_calculator", arguments)


def test_unknown_calculator_is_rejected():
    with pytest.raises(ValueError):
        execute_agrodoctor_tool("revelaai_agro_nonexistent", {})
