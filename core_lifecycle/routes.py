"""Authenticated API for the bounded Core Lifecycle research layer."""
from __future__ import annotations

from fastapi import APIRouter, Header, Request
from fastapi.responses import JSONResponse

from fastapi_routes.auth import resolve_revelacode_user
from ai.core_mesh import core_mesh_operator_allowed
from core_lifecycle import service

router = APIRouter(prefix="/revelaai", tags=["Core Lifecycle · Legal & Research"])


def _identity(authorization: str):
    user_id, error = resolve_revelacode_user(authorization)
    if error:
        return None, error
    return user_id, None


def _run(fn, *args, **kwargs):
    try:
        return {"status": "success", "data": fn(*args, **kwargs)}
    except service.LifecycleError as exc:
        return JSONResponse({"status": "error", "error": {"code": exc.code, "message": str(exc)}}, status_code=exc.status_code)
    except Exception:
        return JSONResponse({"status": "error", "error": {"code": "lifecycle_unavailable", "message": "Lifecycle operation unavailable; no success is claimed."}}, status_code=503)


@router.post("/birth")
async def birth(request: Request, authorization: str = Header(default="")):
    user, error = _identity(authorization)
    if error: return error
    body = await request.json()
    if not isinstance(body, dict): return JSONResponse({"status":"error","error":{"code":"invalid_body","message":"JSON object required."}},status_code=400)
    return _run(service.birth_daughter, owner_id=user, mother_id=str(body.get("mother_id") or ""),
        hub_plan=str(body.get("hub_plan") or ""), device_id=str(body.get("device_id") or ""),
        public_key=str(body.get("public_key") or ""), consent_to_inherit=body.get("consent_to_inherit") is True)


@router.post("/birth/{daughter_id}/review")
async def birth_review(daughter_id: str, request: Request, authorization: str = Header(default="")):
    user, error = _identity(authorization)
    if error: return error
    if not core_mesh_operator_allowed(user):
        return JSONResponse({"status":"error","error":{"code":"operator_required","message":"Approved Core Mesh operator review is required."}},status_code=403)
    body = await request.json()
    return _run(service.review_birth, reviewer_id=user, daughter_id=daughter_id, approved=body.get("approved") is True)


@router.post("/sync")
async def sync(request: Request, authorization: str = Header(default="")):
    user, error = _identity(authorization)
    if error: return error
    body = await request.json()
    if not isinstance(body, dict): return JSONResponse({"status":"error","error":{"code":"invalid_body","message":"JSON object required."}},status_code=400)
    return _run(service.sync_daughter, owner_id=user, daughter_id=str(body.get("daughter_id") or ""),
        learned_memory_summary=body.get("learned_memory_summary") if isinstance(body.get("learned_memory_summary"),list) else [],
        health_report=body.get("health_report") if isinstance(body.get("health_report"),dict) else {})


@router.post("/death")
async def death(request: Request, authorization: str = Header(default="")):
    user, error = _identity(authorization)
    if error: return error
    body = await request.json()
    return _run(service.retire_daughter, owner_id=user, daughter_id=str(body.get("daughter_id") or ""),
        reason=str(body.get("reason") or "owner_retired"))


@router.post("/inherit")
async def inherit(request: Request, authorization: str = Header(default="")):
    user, error = _identity(authorization)
    if error: return error
    body = await request.json()
    return _run(service.inherit_memory, owner_id=user,
        dead_daughter_id=str(body.get("dead_daughter_id") or ""),
        new_daughter_id=str(body.get("new_daughter_id") or ""))


@router.post("/research/observations")
async def observation(request: Request, authorization: str = Header(default="")):
    user, error = _identity(authorization)
    if error: return error
    body = await request.json()
    if not isinstance(body, dict): return JSONResponse({"status":"error","error":{"code":"invalid_body","message":"JSON object required."}},status_code=400)
    return _run(service.record_observation, owner_id=user,
        daughter_id=str(body.get("daughter_id") or ""), benchmark_id=str(body.get("benchmark_id") or ""),
        attack_type=str(body.get("attack_type") or ""), outcome=str(body.get("outcome") or ""),
        block_method=str(body.get("block_method") or ""), tool_born=str(body.get("tool_born") or ""),
        evidence_sha256=str(body.get("evidence_sha256") or ""))


@router.get("/research/evidence/verify")
async def verify_evidence(authorization: str = Header(default="")):
    user, error = _identity(authorization)
    if error: return error
    if not core_mesh_operator_allowed(user):
        return JSONResponse({"status":"error","error":{"code":"operator_required","message":"Approved Core Mesh operator access is required."}},status_code=403)
    return _run(service.verify_evidence_chain)


@router.get("/research/metrics")
async def metrics(generation: str | None = None, authorization: str = Header(default="")):
    user, error = _identity(authorization)
    if error: return error
    return _run(service.research_metrics, owner_id=user, generation=generation)
