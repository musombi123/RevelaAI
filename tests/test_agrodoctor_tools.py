import pytest

from agrodoctor.engine import AgroDoctorInputError, run_tool


def test_fertilizer_plan_calculates_product_and_bags():
    result = run_tool("fertilizer_plan", {
        "area_ha": 2, "target_nutrient_kg_ha": 60,
        "nutrient_grade_percent": 46, "nutrient": "nitrogen",
    })
    assert result["product_rate_kg_ha"] == 130.43
    assert result["total_product_50kg_bags"] == 5.22


def test_irrigation_plan_accounts_for_rain_and_efficiency():
    result = run_tool("irrigation_plan", {
        "reference_et_mm_day": 5, "crop_coefficient": 1.1,
        "effective_rain_mm_day": 1, "system_efficiency_percent": 80,
        "area_ha": 1,
    })
    assert result["net_irrigation_mm_day"] == 4.5
    assert result["gross_volume_m3_day"] == 56.25


def test_farm_budget_reports_break_even():
    result = run_tool("farm_budget", {
        "area_ha": 1, "expected_yield_kg_ha": 2000,
        "selling_price_per_kg": 50, "currency": "KES",
        "costs": {"seed": 5000, "labour": 15000},
    })
    assert result["gross_revenue"] == 100000
    assert result["estimated_profit"] == 80000
    assert result["break_even_price_per_kg"] == 10


def test_plant_population_uses_spacing():
    result = run_tool("plant_population", {
        "area_ha": 1, "row_spacing_cm": 75,
        "plant_spacing_cm": 25, "expected_establishment_percent": 90,
    })
    assert result["theoretical_plants_per_ha"] == 53333
    assert result["seed_or_planting_positions_allowing_for_establishment"] == 59259


def test_crop_calendar_uses_user_supplied_stage_days():
    result = run_tool("crop_calendar", {
        "crop": "maize", "planting_date": "2026-03-01",
        "stages": [{"activity": "scouting", "days_after_planting": 14}],
    })
    assert result["events"][0]["planned_date"] == "2026-03-15"


def test_rejects_nan_and_unknown_tool():
    with pytest.raises(AgroDoctorInputError):
        run_tool("farm_budget", {"area_ha": float("nan")})
    with pytest.raises(AgroDoctorInputError):
        run_tool("not_a_tool", {})


def test_agrodoctor_router_is_mounted_in_native_asgi_app():
    from asgi import app

    paths = {route.path for route in app.routes if getattr(route, "path", None)}
    assert "/api/agrodoctor/tools" in paths
    assert "/api/agrodoctor/tools/{tool_name}" in paths
