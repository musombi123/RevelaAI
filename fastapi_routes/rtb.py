"""Authenticated API for the Revela Real-Time Brain control plane."""
from __future__ import annotations

import os
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from fastapi_routes.auth import resolve_revelacode_user
from revelai.core.rtb import (
    autonomy_policy,
    capability_inventory,
    create_upgrade_proposal,
    recent_events,
    record_cycle,
    run_diagnostics,
)
from revelai.core.rtb_services import service_health_snapshot

router = APIRouter(prefix="/api/rtb", tags=["Revela RTB"])


def _operator_allowed(user_id: str) -> bool:
    configured = (
        os.getenv("REVELAAI_RTB_ADMIN_USER_IDS", "").strip()
        or os.getenv("CORE_MESH_ADMIN_USER_IDS", "").strip()
        or os.getenv("META_ENGINEER_ADMIN_USER_IDS", "").strip()
    )
    allowed = {item.strip() for item in configured.split(",") if item.strip()}
    return bool(allowed) and user_id in allowed


async def _identity(request: Request, operator: bool = False):
    user_id, error = await run_in_threadpool(
        resolve_revelacode_user,
        request.headers.get("Authorization", ""),
    )
    if error:
        return None, error
    if not user_id:
        return None, JSONResponse(
            {"status": "error", "code": "authentication_required"},
            status_code=401,
        )
    if operator and not _operator_allowed(user_id):
        code = "rtb_operator_not_configured" if not (
            os.getenv("REVELAAI_RTB_ADMIN_USER_IDS", "").strip()
            or os.getenv("CORE_MESH_ADMIN_USER_IDS", "").strip()
            or os.getenv("META_ENGINEER_ADMIN_USER_IDS", "").strip()
        ) else "rtb_operator_required"
        return None, JSONResponse(
            {
                "status": "error",
                "error": {
                    "code": code,
                    "message": "Configure an approved RTB operator ID or use an authorized Core Mesh administrator account.",
                },
            },
            status_code=503 if code.endswith("not_configured") else 403,
        )
    return user_id, None


@router.get("/dashboard")
async def rtb_dashboard(request: Request):
    user_id, error = await _identity(request)
    if error:
        return error
    enabled = os.getenv("REVELAAI_RTB_ENABLED", "true").strip().lower() in {
        "1", "true", "yes", "on"
    }
    services = await run_in_threadpool(service_health_snapshot)
    return {
        "status": "ok",
        "service": "revela-rtb",
        "enabled": enabled,
        "brain": "real_time_brain",
        "policy": autonomy_policy(),
        "capabilities": capability_inventory(),
        "services": services,
        "last_known_cycles": await run_in_threadpool(recent_events, 10),
        "identity_scope": "authenticated_platform_session",
    }


@router.get("/services")
async def rtb_services(request: Request):
    user_id, error = await _identity(request, operator=True)
    if error:
        return error
    return {
        "status": "ok",
        "services": await run_in_threadpool(service_health_snapshot),
    }


@router.post("/diagnostics/run")
async def rtb_run_diagnostics(request: Request):
    user_id, error = await _identity(request, operator=True)
    if error:
        return error
    if os.getenv("REVELAAI_RTB_ENABLED", "true").strip().lower() not in {
        "1", "true", "yes", "on"
    }:
        return JSONResponse(
            {"status": "disabled", "code": "rtb_disabled"},
            status_code=503,
        )
    cycle = await run_in_threadpool(run_diagnostics)
    services = await run_in_threadpool(service_health_snapshot)
    cycle["ecosystem"] = services
    cycle["external_network_calls"] = any(
        item.get("id") == "revelacode_backend"
        and item.get("status") not in {"not_configured", "blocked"}
        for item in services.get("services", [])
    )
    if services.get("status") == "degraded":
        cycle["status"] = "warning"
        cycle["findings"].append({
            "check_id": "ecosystem_services",
            "severity": "warning",
            "summary": "One or more configured first-party services did not pass their health check.",
        })
    try:
        audit = await run_in_threadpool(record_cycle, cycle, user_id)
    except Exception:
        return JSONResponse(
            {
                "status": "error",
                "code": "rtb_audit_unavailable",
                "message": "Diagnostics ran read-only, but the audit record could not be persisted.",
            },
            status_code=503,
        )
    return {"status": cycle["status"], "cycle": cycle, "audit": audit}


@router.get("/events")
async def rtb_events(request: Request, limit: int = 30):
    user_id, error = await _identity(request, operator=True)
    if error:
        return error
    if limit < 1 or limit > 100:
        return JSONResponse(
            {"status": "error", "code": "invalid_limit", "message": "limit must be from 1 to 100."},
            status_code=400,
        )
    return {"status": "ok", "events": await run_in_threadpool(recent_events, limit)}


@router.post("/evolution/proposals")
async def rtb_upgrade_proposal(request: Request):
    user_id, error = await _identity(request, operator=True)
    if error:
        return error
    try:
        body: Any = await request.json()
    except Exception:
        body = None
    if not isinstance(body, dict):
        return JSONResponse(
            {"status": "error", "code": "invalid_json", "message": "Send title and description."},
            status_code=400,
        )
    try:
        proposal = await run_in_threadpool(
            create_upgrade_proposal,
            body.get("title", ""),
            body.get("description", ""),
            user_id,
        )
    except ValueError as exc:
        return JSONResponse(
            {"status": "error", "code": "invalid_proposal", "message": str(exc)},
            status_code=422,
        )
    except Exception:
        return JSONResponse(
            {"status": "error", "code": "rtb_storage_unavailable"},
            status_code=503,
        )
    return JSONResponse({"status": "proposal_created", "proposal": proposal}, status_code=202)
