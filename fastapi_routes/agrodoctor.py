"""Authenticated AgroDoctor deterministic agricultural tools."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from agrodoctor.engine import AgroDoctorInputError, catalog, run_tool
from fastapi_routes.auth import authenticate_identity
from services.revenue_entitlements import check_entitlement

router = APIRouter(prefix="/api/agrodoctor", tags=["AgroDoctor"])


async def _authorize(request: Request):
    _oid, user_id, auth_error = await run_in_threadpool(
        authenticate_identity, request.headers.get("authorization", ""),
        dict(request.headers), {},
    )
    if auth_error:
        return None, auth_error
    _claims, entitlement_error = await run_in_threadpool(
        check_entitlement, request.headers.get("authorization", ""),
        hub="shamba", feature="advanced_analytics",
    )
    if entitlement_error is not None:
        return None, entitlement_error
    return user_id, None


@router.get("/tools")
async def list_agrodoctor_tools(request: Request):
    _user_id, error = await _authorize(request)
    if error:
        return error
    return {"status": "success", "data": {
        "tools": catalog(), "runtime": "deterministic", "model_required": False,
    }}


@router.post("/tools/{tool_name}")
async def execute_agrodoctor_tool(tool_name: str, request: Request):
    user_id, error = await _authorize(request)
    if error:
        return error
    try:
        payload: Any = await request.json()
    except Exception:
        return JSONResponse({"status": "error", "code": "invalid_json",
                             "message": "Request body must be valid JSON."}, status_code=400)
    if not isinstance(payload, dict):
        return JSONResponse({"status": "error", "code": "invalid_payload",
                             "message": "Request body must be a JSON object."}, status_code=422)
    arguments = payload.get("arguments", payload)
    if not isinstance(arguments, dict):
        return JSONResponse({"status": "error", "code": "invalid_arguments",
                             "message": "arguments must be a JSON object."}, status_code=422)
    try:
        result = await run_in_threadpool(run_tool, tool_name, arguments)
    except AgroDoctorInputError as exc:
        return JSONResponse({"status": "error", "code": "invalid_agricultural_input",
                             "message": str(exc)}, status_code=422)
    return {"status": "success", "data": {
        "userId": user_id, "result": result,
        "runtime": "deterministic", "model_required": False,
    }}
