"""Direct authenticated HTTP adapter for deterministic AgroDoctor calculators.

The handlers and schemas live in ai.agrodoctor_tools and are shared with the
existing RevelaAI function-tool gateway. This route adds no model, provider,
database, or second calculation engine.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from ai.agrodoctor_tools import AGRODOCTOR_TOOL_DECLARATIONS, execute_agrodoctor_tool
from fastapi_routes.auth import authenticate_identity
from services.revenue_entitlements import check_entitlement

router = APIRouter(prefix="/api/agrodoctor", tags=["AgroDoctor"])

_TOOL_ALIASES = {
    "fertilizer_plan": "revelaai_agro_fertilizer_calculator",
    "irrigation_plan": "revelaai_agro_irrigation_calculator",
    "plant_population": "revelaai_agro_plant_population_calculator",
    "seed_rate": "revelaai_agro_seed_rate_calculator",
    "farm_budget": "revelaai_agro_profitability_calculator",
}
_TOOL_BY_NAME = {item["name"]: item for item in AGRODOCTOR_TOOL_DECLARATIONS}


async def _authorize(request: Request):
    authorization = request.headers.get("authorization", "")
    _user_oid, user_id, auth_error = await run_in_threadpool(
        authenticate_identity, authorization, dict(request.headers), {}, ""
    )
    if auth_error is not None:
        return None, auth_error
    _entitlement, entitlement_error = await run_in_threadpool(
        check_entitlement, authorization, hub="shamba", feature="advanced_analytics"
    )
    if entitlement_error is not None:
        return None, entitlement_error
    return user_id, None


@router.get("/tools")
async def list_agrodoctor_tools(request: Request):
    user_id, error = await _authorize(request)
    if error is not None:
        return error
    tools = []
    for alias, name in _TOOL_ALIASES.items():
        declaration = _TOOL_BY_NAME[name]
        tools.append({
            "name": alias,
            "tool_name": name,
            "title": declaration["description"].split(".")[0],
            "description": declaration["description"],
            "parameters": declaration["parameters"],
        })
    return {
        "status": "success",
        "data": {"tools": tools, "runtime": "deterministic", "model_required": False},
    }


@router.post("/tools/{tool_name}")
async def run_agrodoctor_tool(tool_name: str, request: Request):
    user_id, error = await _authorize(request)
    if error is not None:
        return error
    try:
        payload: Any = await request.json()
    except Exception:
        return JSONResponse(
            {"status": "error", "code": "invalid_json", "message": "Request body must be valid JSON."},
            status_code=400,
        )
    if not isinstance(payload, dict):
        return JSONResponse(
            {"status": "error", "code": "invalid_payload", "message": "Request body must be a JSON object."},
            status_code=422,
        )
    arguments = payload.get("arguments", payload)
    if not isinstance(arguments, dict):
        return JSONResponse(
            {"status": "error", "code": "invalid_arguments", "message": "arguments must be a JSON object."},
            status_code=422,
        )
    registered_name = _TOOL_ALIASES.get(tool_name, tool_name)
    try:
        result = await run_in_threadpool(execute_agrodoctor_tool, registered_name, arguments)
    except ValueError as exc:
        return JSONResponse(
            {"status": "error", "code": "invalid_agricultural_input", "message": str(exc)},
            status_code=422,
        )
    return {
        "status": "success",
        "data": {
            "userId": user_id,
            "result": result,
            "runtime": "deterministic",
            "model_required": False,
        },
    }
