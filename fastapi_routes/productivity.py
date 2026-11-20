"""RevelaAI productivity tools: global research, Office exports and optional safe execution."""
from __future__ import annotations

import logging
import os
from time import monotonic as monotonic_time
import threading
from collections import deque
from datetime import datetime, time, timezone
from typing import Any
from zoneinfo import ZoneInfo
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from fastapi_routes.auth import authenticate_identity
from fastapi_routes.admin_auth import require_platform_admin
from services.revenue_entitlements import check_entitlement
from services.productivity_guard import ProductivitySafetyError, guard_productivity_tool
from services.productivity_service import (
    create_csv, create_powerpoint, create_spreadsheet, create_word_document,
    read_signed_file,
)
from research_global.engine import list_regions, search_global
from ai.context_guardian_adapters import prepare_programming_workload, prepare_research_workload
from services.runtime_config import get_active_text_provider, get_active_text_model
from core_meter.meter import record_usage
from revela_platform.database import SessionLocal, UsageEvent, ProductivityToolControl

router = APIRouter(prefix="/api/productivity", tags=["Productivity"])
LOG = logging.getLogger("revelaai.productivity")

_DOWNLOAD_RATE_LOCK = threading.Lock()
_DOWNLOAD_RATE_BUCKETS: dict[str, deque[float]] = {}


def _rate_limit_signed_download(key: str, limit: int = 30) -> None:
    now = monotonic_time()
    with _DOWNLOAD_RATE_LOCK:
        bucket = _DOWNLOAD_RATE_BUCKETS.setdefault(key, deque())
        while bucket and now - bucket[0] > 60:
            bucket.popleft()
        if len(bucket) >= limit:
            raise HTTPException(status_code=429, detail={"code": "ARTIFACT_RATE_LIMITED", "message": "Too many downloads. Try again shortly."})
        bucket.append(now)

TOOL_CATALOG = [
    {"id":"research_global","label":"Deep Search","description":"Search global scientific, economic, government and news sources across regions and languages.","phase":1,"free":True,"plus":True},
    {"id":"spreadsheet","label":"Spreadsheets","description":"Create real XLSX workbooks with formulas, formatting, tables and CSV exports.","phase":1,"free":True,"plus":True},
    {"id":"word","label":"Word Documents","description":"Generate editable DOCX reports, proposals, letters and other structured documents.","phase":1,"free":True,"plus":True},
    {"id":"powerpoint","label":"PowerPoint","description":"Generate editable PPTX slide decks and PDF previews.","phase":1,"free":True,"plus":True},
    {"id":"workspace_execute","label":"Workspace Engine","description":"Execute authenticated document, source-code, image-design, image-editing, promotional and dataset-analysis tasks with signed artifact delivery.","phase":1,"free":True,"plus":True},
    {"id":"artifact_upload","label":"Artifact Uploads","description":"Store user uploads in the private artifact workspace with signed exports.","phase":1,"free":True,"plus":True},
    {"id":"image_generation","label":"Image Generation","description":"Create image, banner and logo assets with signed export delivery.","phase":1,"free":True,"plus":True},
    {"id":"sandbox_python","label":"Python Sandbox","description":"Run approved Python workloads in an isolated, no-network container.","phase":1,"free":True,"plus":True},
    {"id":"analytics","label":"Data Analytics","description":"Profile, clean, query and analyze CSV/XLSX/JSON data.","phase":2,"free":False,"plus":True},
    {"id":"accounting","label":"Accounting","description":"Double-entry accounting, financial statements, budgets and reconciliations.","phase":2,"free":False,"plus":True},
    {"id":"publications","label":"Publications","description":"Research writing, verified citations, BibTeX/RIS and manuscript exports.","phase":2,"free":False,"plus":True},
    {"id":"quantum","label":"Quantum Science","description":"Symbolic physics, quantum circuits, state vectors and simulation.","phase":3,"free":False,"plus":True},
    {"id":"robotics","label":"Robotics","description":"Kinematics, control design, URDF and safe robotics engineering.","phase":3,"free":False,"plus":True},
]

FREE_CAPS = {"research_global":5,"spreadsheet":2,"word":1,"powerpoint":1,"sandbox_python":1,"workspace_execute":2,"artifact_upload":5,"image_generation":7}
PLUS_CAPS = {"research_global":60,"spreadsheet":40,"word":20,"powerpoint":20,"sandbox_python":10,"workspace_execute":30,"artifact_upload":50,"image_generation":150}
PRO_CAPS = {"research_global":250,"spreadsheet":150,"word":80,"powerpoint":80,"sandbox_python":60,"workspace_execute":100,"artifact_upload":200,"image_generation":500}


def _identity(request: Request, payload: dict[str, Any] | None = None) -> tuple[str, str]:
    headers = dict(request.headers)
    oid, user_id, error = authenticate_identity(
        request.headers.get("Authorization", ""), headers, payload or {},
    )
    if error:
        raise HTTPException(status_code=401, detail="A valid RevelaCode login is required.")
    return str(oid or ""), str(user_id or "")


def _entitlement(request: Request) -> dict[str, Any]:
    info, _error = check_entitlement(
        request.headers.get("Authorization", ""),
        hub="smart_ai", feature="advanced_ai", request_id=getattr(request.state, "request_id", None),
    )
    return info if isinstance(info, dict) else {"allowed": False, "tier": "free"}


def _plan_tier(entitlement: dict[str, Any]) -> str:
    if entitlement.get("allowed") is not True:
        return "free"
    subscription = entitlement.get("subscription")
    plan_code = ""
    if isinstance(subscription, dict):
        plan_code = str(subscription.get("plan_code") or subscription.get("plan") or "").lower()
    plan_code = plan_code or str(entitlement.get("plan_code") or "").lower()
    if "pro" in plan_code or "enterprise" in plan_code:
        return "pro"
    tier = str(entitlement.get("tier") or "").lower()
    return "plus" if tier in {"paid","trial"} or plan_code == "ai_plus" else "free"


def _tool_enabled(tool_id: str) -> bool:
    # A database value set by a platform administrator overrides the default.
    try:
        with SessionLocal() as session:
            row = session.get(ProductivityToolControl, tool_id)
            if row is not None:
                return bool(row.enabled)
    except Exception:
        LOG.exception("Could not read tool control; applying fail-closed state")
        return False
    raw = os.getenv("REVELAAI_TOOL_" + tool_id.upper() + "_ENABLED")
    if raw is not None:
        configured = raw.strip().lower() in {"1", "true", "yes", "on"}
    else:
        item = next((x for x in TOOL_CATALOG if x["id"] == tool_id), None)
        configured = bool(item and item.get("phase") == 1)
    if tool_id == "sandbox_python" and not os.getenv("SANDBOX_SERVICE_URL", "").strip():
        return False
    return configured


def _caps(tier: str) -> dict[str, int]:
    return dict(PRO_CAPS if tier == "pro" else PLUS_CAPS if tier == "plus" else FREE_CAPS)


def _request_timezone(request: Request) -> str:
    """Use a validated browser timezone; default globally to UTC, never a Kenya-only zone."""
    candidate = str(request.headers.get("X-Timezone") or os.getenv("REVELAAI_QUOTA_TIMEZONE") or "UTC").strip()
    try:
        ZoneInfo(candidate)
        return candidate
    except Exception:
        return "UTC"


def _usage_today(user_id: str, tool_id: str, timezone_name: str = "UTC") -> int:
    try:
        zone = ZoneInfo(timezone_name)
    except Exception:
        zone = ZoneInfo("UTC")
        timezone_name = "UTC"
    local_now = datetime.now(zone)
    local_midnight = local_now.replace(hour=0, minute=0, second=0, microsecond=0)
    start = local_midnight.astimezone(timezone.utc)
    with SessionLocal() as session:
        return int(session.scalar(
            select(func.count(UsageEvent.id)).where(
                UsageEvent.user_id == user_id,
                UsageEvent.tool_id == tool_id,
                UsageEvent.created_at >= start,
            )
        ) or 0)


def _enforce_limit(user_id: str, tool_id: str, tier: str, timezone_name: str = "UTC") -> int:
    if not _tool_enabled(tool_id):
        raise HTTPException(status_code=503, detail="This tool is currently disabled by a platform administrator.")
    limits = _caps(tier)
    limit = int(limits.get(tool_id, 0))
    used = _usage_today(user_id, tool_id, timezone_name)
    if limit <= 0:
        raise HTTPException(status_code=402, detail="This productivity tool is not enabled for your current plan.")
    if used >= limit:
        raise HTTPException(status_code=429, detail={
            "code":"DAILY_TOOL_QUOTA_REACHED",
            "message":f"Your {tier.title()} daily allowance for this tool has been used.",
            "tool":tool_id,"used":used,"daily_limit":limit,
            "upgrade":"Smart AI Plus or Pro increases the daily allowance.",
        })
    return limit


def _record(user_id: str, tool_id: str, country: str, started: float, success: bool) -> None:
    import time
    with SessionLocal() as session:
        record_usage(session,user_id=user_id,tool_id=tool_id,country=country or "GLOBAL",
                     latency_ms=(time.monotonic()-started)*1000,success=success)


def _safety(tool_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    try:
        return guard_productivity_tool(tool_id, payload)
    except ProductivitySafetyError as exc:
        status = 503 if "UNAVAILABLE" in exc.code or "REGISTRATION" in exc.code else 422
        raise HTTPException(status_code=status, detail={"code": exc.code, "message": str(exc)}) from exc


class ResearchInput(BaseModel):
    query: str = Field(min_length=1,max_length=500)
    locale: str = Field(default="en",max_length=20)
    language: str = Field(default="",max_length=12)
    country: str = Field(default="",max_length=2)
    region: str = Field(default="",max_length=40)
    source_country: str = Field(default="",max_length=2)
    limit: int = Field(default=8,ge=1,le=20)
    conflicting_views: bool = False
    preferred_regions: list[str] = Field(default_factory=list,max_length=8)
    preferred_languages: list[str] = Field(default_factory=list,max_length=8)
    trusted_sources: list[str] = Field(default_factory=list,max_length=30)
    blocked_domains: list[str] = Field(default_factory=list,max_length=50)
    citation_style: str = Field(default="APA",pattern="^(APA|MLA|Chicago|IEEE|Harvard)$")
    freshness: str = Field(default="any",pattern="^(any|year|month|week)$")


class GenerateInput(BaseModel):
    kind: str = Field(pattern="^(spreadsheet|word|powerpoint|csv)$")
    payload: dict[str,Any]


class SandboxInput(BaseModel):
    code: str = Field(min_length=1,max_length=30000)
    files: list[dict[str,str]] = Field(default_factory=list,max_length=10)
    timeout_seconds: int = Field(default=10,ge=1,le=30)


@router.get("/catalog")
def productivity_catalog(request: Request):
    _, user_id = _identity(request)
    tier = _plan_tier(_entitlement(request))
    limits = _caps(tier)
    quota_timezone = _request_timezone(request)
    return {
        "status":"success","tier":tier,"daily_limits":limits,
        "model":{"provider":get_active_text_provider(),"model":get_active_text_model(),"status":"configured_not_health_checked"},
        "tools":[{**tool,
                  "enabled":_tool_enabled(tool["id"]),
                  "locked":not _tool_enabled(tool["id"]) or (not tool["free"] and tier=="free"),
                  "daily_limit":limits.get(tool["id"],0),
                  "daily_used":_usage_today(user_id, tool["id"], quota_timezone),
                  "remaining":max(0, limits.get(tool["id"],0)-_usage_today(user_id, tool["id"], quota_timezone)),
                  "phase_status":"available" if tool["phase"]==1 and _tool_enabled(tool["id"]) else "planned"}
                 for tool in TOOL_CATALOG],
        "quota_timezone":quota_timezone,
        "quota_reset":"00:00 " + quota_timezone,
        "regions":list_regions(),
        "safety":{"meta_engineer":"required","sci_defender":"required"},
    }


@router.get("/regions")
def research_regions():
    return {"regions":list_regions()}


@router.get("/admin/tools")
def admin_productivity_tools(request: Request):
    actor, error = require_platform_admin(request.headers.get("Authorization", ""))
    if error:
        return error
    with SessionLocal() as session:
        rows = session.execute(select(ProductivityToolControl)).scalars().all()
        saved = {row.tool_id: row for row in rows}
        return {"tools":[{"id":tool["id"],"phase":tool["phase"],
                          "enabled":saved[tool["id"]].enabled if tool["id"] in saved else _tool_enabled(tool["id"]),
                          "updated_by":saved[tool["id"]].updated_by if tool["id"] in saved else None,
                          "updated_at":saved[tool["id"]].updated_at.isoformat() if tool["id"] in saved and saved[tool["id"]].updated_at else None}
                         for tool in TOOL_CATALOG]}


class AdminToolControlInput(BaseModel):
    enabled: bool
    note: str = Field(default="",max_length=500)


@router.patch("/admin/tools/{tool_id}")
def admin_set_productivity_tool(tool_id: str, body: AdminToolControlInput, request: Request):
    actor, error = require_platform_admin(request.headers.get("Authorization", ""))
    if error:
        return error
    if not any(item["id"] == tool_id for item in TOOL_CATALOG):
        raise HTTPException(status_code=404,detail="Unknown productivity tool.")
    from datetime import datetime, timezone
    with SessionLocal() as session:
        row = session.get(ProductivityToolControl, tool_id)
        if row is None:
            row = ProductivityToolControl(tool_id=tool_id,enabled=body.enabled,updated_by=str(actor),note=body.note)
            session.add(row)
        else:
            row.enabled=body.enabled
            row.updated_by=str(actor)
            row.note=body.note
            row.updated_at=datetime.now(timezone.utc)
        session.commit()
    return {"tool_id":tool_id,"enabled":body.enabled,"updated_by":str(actor)}


@router.post("/research")
def global_research(body: ResearchInput, request: Request):
    user_oid,user_id=_identity(request,body.model_dump())
    tier=_plan_tier(_entitlement(request))
    _enforce_limit(user_id,"research_global",tier,_request_timezone(request))
    safety=_safety("research_global",body.model_dump())
    import time
    started=time.monotonic()
    try:
        search_args=body.model_dump(exclude={"preferred_regions","preferred_languages","trusted_sources","blocked_domains","citation_style","freshness"})
        if not body.region and body.preferred_regions:
            search_args["region"]=body.preferred_regions[0]
        if not body.language and body.preferred_languages:
            search_args["language"]=body.preferred_languages[0]
        result=search_global(**search_args)
        sources=result.get("sources", []) if isinstance(result.get("sources"), list) else []
        blocked={str(value).strip().lower().removeprefix("www.") for value in body.blocked_domains if str(value).strip()}
        trusted={str(value).strip().lower().removeprefix("www.") for value in body.trusted_sources if str(value).strip()}
        def source_domain(source):
            try:
                return (urlsplit(str(source.get("url") or "")).hostname or "").lower().removeprefix("www.")
            except Exception:
                return ""
        sources=[source for source in sources if not any(source_domain(source)==domain or source_domain(source).endswith("."+domain) for domain in blocked)]
        freshness_days={"year":365,"month":30,"week":7}.get(body.freshness)
        if freshness_days:
            cutoff=datetime.now(timezone.utc)-__import__("datetime").timedelta(days=freshness_days)
            def is_fresh(source):
                raw_date=source.get("published_at") or source.get("date") or source.get("published")
                if not raw_date:
                    return True
                try:
                    parsed=datetime.fromisoformat(str(raw_date).replace("Z","+00:00"))
                    if parsed.tzinfo is None:
                        parsed=parsed.replace(tzinfo=timezone.utc)
                    return parsed >= cutoff
                except (TypeError,ValueError):
                    return True
            sources=[source for source in sources if is_fresh(source)]
        if trusted:
            sources.sort(key=lambda source: 0 if any(source_domain(source)==domain or source_domain(source).endswith("."+domain) for domain in trusted) else 1)
        result["sources"]=sources
        research_plan=prepare_research_workload(
            body.query,
            [{"source_id":str(source.get("url") or source.get("title") or f"source:{index}"),
              "url":source.get("url"),"title":source.get("title"),
              "publisher":source.get("publisher") or source.get("source"),
              "published_at":source.get("published_at") or source.get("date"),
              "citation_id":source.get("citation_id"),
              "content":source.get("content") or source.get("snippet") or ""}
             for index,source in enumerate(sources, start=1)],
            max_chunk_chars=12000,max_chunks=96,
        ) if sources else None
        result["context_processing"] = ({
            "service":"context_guardian","kind":research_plan.kind,
            "strategy":research_plan.strategy,"source_count":research_plan.original_source_count,
            "unit_count":research_plan.total_chunks,"estimated_tokens":research_plan.estimated_tokens,
            "warnings":list(research_plan.warnings),
            "citation_identity_preserved":True,
        } if research_plan else {
            "service":"context_guardian","kind":"research","strategy":"evidence_synthesis",
            "source_count":0,"unit_count":0,"warnings":["No evidence matched the research query."],
            "citation_identity_preserved":True,
        })
        result["research_preferences"]={"citation_style":body.citation_style,"freshness":body.freshness,"preferred_regions":body.preferred_regions,"preferred_languages":body.preferred_languages,"trusted_sources":sorted(trusted)}
        # Screen untrusted retrieved title/snippet/URL content before any
        # downstream chat model can receive it through the workspace.
        result_safety=guard_productivity_tool(
            "research_global_results",
            {"sources": result.get("sources", [])},
        )
        _record(user_id,"research_global",body.country or "GLOBAL",started,True)
    except ValueError as exc:
        raise HTTPException(status_code=422,detail=str(exc)) from exc
    except Exception as exc:
        _record(user_id,"research_global",body.country or "GLOBAL",started,False)
        LOG.warning("Global research failed | type=%s",type(exc).__name__)
        raise HTTPException(status_code=503,detail="Global research providers are temporarily unavailable.") from exc
    result["safety"]={"request":safety,"retrieved_sources":result_safety}
    result["tier"]=tier
    result["quota_remaining"]=max(0,_caps(tier)["research_global"]-_usage_today(user_id,"research_global",_request_timezone(request)))
    return result


@router.post("/generate")
def generate_workspace_artifact(body: GenerateInput, request: Request):
    _oid,user_id=_identity(request,{"kind":body.kind})
    tool_id="spreadsheet" if body.kind=="csv" else body.kind
    tier=_plan_tier(_entitlement(request))
    _enforce_limit(user_id,tool_id,tier,_request_timezone(request))
    safety=_safety(tool_id,body.payload)
    import time
    started=time.monotonic()
    try:
        if body.kind=="spreadsheet": result=create_spreadsheet(user_id,body.payload)
        elif body.kind=="word": result=create_word_document(user_id,body.payload)
        elif body.kind=="powerpoint": result=create_powerpoint(user_id,body.payload)
        else: result=create_csv(user_id,body.payload)
        _record(user_id,tool_id,request.headers.get("X-Country","GLOBAL"),started,True)
        result["safety"]=safety
        result["tier"]=tier
        result["quota_remaining"]=max(0,_caps(tier)[tool_id]-_usage_today(user_id,tool_id,_request_timezone(request)))
        return {"status":"success","artifact":result}
    except ValueError as exc:
        _record(user_id,tool_id,request.headers.get("X-Country","GLOBAL"),started,False)
        raise HTTPException(status_code=422,detail=str(exc)) from exc
    except Exception as exc:
        _record(user_id,tool_id,request.headers.get("X-Country","GLOBAL"),started,False)
        LOG.exception("Artifact generation failed | kind=%s",body.kind)
        raise HTTPException(status_code=500,detail="The requested file could not be generated.") from exc


@router.get("/files/{file_id}")
def download_productivity_file(
    file_id: str,
    expires: int,
    sig: str,
    request: Request = None,
    inline: bool = False,
):
    client_host = request.client.host if request is not None and request.client else "direct-test"
    _rate_limit_signed_download(f"{client_host}:{file_id}")
    try:
        path, meta = read_signed_file(file_id, expires, sig)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except (FileNotFoundError, ValueError) as exc:
        raise HTTPException(status_code=404, detail="File not found or expired.") from exc

    # Signed links are intentionally usable without a browser Authorization header.
    # Meta Engineer and Sci Defender still preflight every file delivery.
    _safety("artifact_delivery", {
        "operation": "download",
        "artifact_id": meta.get("artifact_id"),
        "filename": str(meta.get("filename") or "")[:180],
        "mime_type": str(meta.get("mime_type") or "")[:100],
    })
    return FileResponse(
        path,
        filename=meta["filename"],
        media_type=meta["mime_type"],
        content_disposition_type="inline" if inline else "attachment",
    )


@router.post("/sandbox")
def run_sandbox(body: SandboxInput, request: Request):
    _oid,user_id=_identity(request,{"tool":"sandbox_python"})
    tier=_plan_tier(_entitlement(request))
    _enforce_limit(user_id,"sandbox_python",tier,_request_timezone(request))
    payload=body.model_dump()
    try:
        code_files=[{"path":"main.py","language":"python","content":body.code}]
        for index,item in enumerate(body.files, start=1):
            path_value=str(item.get("path") or item.get("filename") or f"input_{index}.py")
            content_value=str(item.get("content") or "")
            if content_value:
                code_files.append({"path":path_value,"language":"python","content":content_value})
        guardian_plan=prepare_programming_workload(
            "Prepare Python sandbox source context before isolated execution.",
            code_files,max_chunk_chars=12000,max_chunks=32,
        )
        context_processing={
            "service":"context_guardian","kind":guardian_plan.kind,
            "strategy":guardian_plan.strategy,"source_count":guardian_plan.original_source_count,
            "unit_count":guardian_plan.total_chunks,"estimated_tokens":guardian_plan.estimated_tokens,
            "warnings":list(guardian_plan.warnings),
            "execution_owner":"existing_isolated_sandbox",
        }
    except ValueError as exc:
        raise HTTPException(status_code=422,detail=str(exc)) from exc
    safety=_safety("sandbox_python",payload)
    base=os.getenv("SANDBOX_SERVICE_URL","").strip().rstrip("/")
    secret=os.getenv("SANDBOX_SHARED_SECRET","").strip()
    if not base or len(secret.encode("utf-8"))<32:
        raise HTTPException(status_code=503,detail="The isolated execution service has not been provisioned. No code was executed.")
    import hashlib,hmac,json,requests,time
    started=time.monotonic()
    raw=json.dumps(payload,separators=(",",":"),ensure_ascii=False).encode("utf-8")
    signature=hmac.new(secret.encode("utf-8"),raw,hashlib.sha256).hexdigest()
    try:
        response=requests.post(base+"/v1/execute",data=raw,headers={"Content-Type":"application/json","X-Revela-Sandbox-Signature":signature},timeout=(3,body.timeout_seconds+8),allow_redirects=False,proxies={"http":"","https":""})
        if response.status_code!=200:
            raise RuntimeError("sandbox rejected the job")
        result=response.json()
        _record(user_id,"sandbox_python",request.headers.get("X-Country","GLOBAL"),started,True)
        return {"status":"success","result":result,"safety":safety,"tier":tier,"context_processing":context_processing}
    except Exception as exc:
        _record(user_id,"sandbox_python",request.headers.get("X-Country","GLOBAL"),started,False)
        LOG.warning("Sandbox request failed | type=%s",type(exc).__name__)
        raise HTTPException(status_code=503,detail="The isolated execution service is unavailable. The job was not completed.") from exc
