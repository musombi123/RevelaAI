"""Gateway registration and entitlement tests for AgroDoctor tools."""
from __future__ import annotations

from fastapi.responses import JSONResponse

from ai import agrodoctor_tools, gemini_tool_gateway
from services import revenue_entitlements


def _fertilizer_arguments():
    return {
        "area_value": 1,
        "area_unit": "hectare",
        "target_nutrient_kg_per_ha": 60,
        "nutrient_percent": 46,
        "nutrient": "N",
    }


def test_agrodoctor_functions_are_only_declared_when_shamba_access_is_granted():
    default_names = {
        item["name"] for item in gemini_tool_gateway.gemini_tool_declarations()
    }
    shamba_names = {
        item["name"]
        for item in gemini_tool_gateway.gemini_tool_declarations(include_agrodoctor=True)
    }

    assert not (set(agrodoctor_tools.AGRODOCTOR_TOOL_BY_NAME) & default_names)
    assert set(agrodoctor_tools.AGRODOCTOR_TOOL_BY_NAME) <= shamba_names
    assert all(
        gemini_tool_gateway.is_gateway_tool(name)
        for name in agrodoctor_tools.AGRODOCTOR_TOOL_BY_NAME
    )


def test_agrodoctor_dispatch_requires_authenticated_user():
    outcome = gemini_tool_gateway._dispatch_gemini_tool_impl(
        "revelaai_agro_fertilizer_calculator",
        _fertilizer_arguments(),
        user_id=None,
        authorization="",
    )

    assert outcome["status"] == "blocked"
    assert outcome["reason"] == "authentication_required"
    assert outcome["executed"] is False


def test_agrodoctor_dispatch_fails_closed_when_shamba_entitlement_is_denied(monkeypatch):
    denial = JSONResponse(
        {"code": "premium_entitlement_required", "message": "Shamba premium required."},
        status_code=402,
    )
    calls = []

    def denied(authorization, *, hub, feature, timeout_seconds):
        calls.append((authorization, hub, feature, timeout_seconds))
        return None, denial

    monkeypatch.setattr(revenue_entitlements, "check_entitlement", denied)
    outcome = gemini_tool_gateway._dispatch_gemini_tool_impl(
        "revelaai_agro_fertilizer_calculator",
        _fertilizer_arguments(),
        user_id="user-1",
        authorization="Bearer test-token",
    )

    assert calls == [("Bearer test-token", "shamba", "advanced_analytics", 1.0)]
    assert outcome["status"] == "blocked"
    assert outcome["executed"] is False
    assert outcome["reason"] == "premium_entitlement_required"
    assert outcome["http_status"] == 402


def test_agrodoctor_dispatch_runs_deterministic_calculator_after_entitlement(monkeypatch):
    calls = []

    def allowed(authorization, *, hub, feature, timeout_seconds):
        calls.append((authorization, hub, feature, timeout_seconds))
        return {"allowed": True}, None

    monkeypatch.setattr(revenue_entitlements, "check_entitlement", allowed)
    outcome = gemini_tool_gateway._dispatch_gemini_tool_impl(
        "revelaai_agro_fertilizer_calculator",
        _fertilizer_arguments(),
        user_id="user-1",
        authorization="Bearer valid-token",
    )

    assert calls == [("Bearer valid-token", "shamba", "advanced_analytics", 1.0)]
    assert outcome["status"] == "executed"
    assert outcome["executed"] is True
    assert outcome["result"]["calculator"] == "fertilizer_requirement"
    assert outcome["safety"]["deterministic"] is True
    assert outcome["safety"]["model_called"] is False
    assert outcome["safety"]["external_service_called"] is False


def test_agrodoctor_is_registered_as_its_own_tool_runtime():
    runtime = gemini_tool_gateway.CORE_ENGAGEMENT["agrodoctor"]

    assert runtime["module"] == "ai.agrodoctor_tools"
    assert set(runtime["tools"]) == set(agrodoctor_tools.AGRODOCTOR_TOOL_BY_NAME)
