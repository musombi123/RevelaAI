"""Native FastAPI implementation of the main multimodal /ai endpoint.

Provider orchestration and domain intelligence are reused from RevelaAI's
existing service layer. HTTP body parsing, upload validation, authentication
bridging, image URL construction and responses are native ASGI responsibilities.
"""
from __future__ import annotations

import io
import json
import logging
import os
import re
import time
import uuid
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Mapping

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from starlette.responses import Response
from starlette.concurrency import run_in_threadpool

from ai.ai_client import get_image_provider_status
from ai.global_brain_adapter import build_global_context
from ai.hub_prompts import HUB_LABELS, get_identity_answer
from ai.intent_router import classify_intent, is_image_revision_request
from ai.usect_zero_tools import select_tool_for_message
from ai.core_mesh import core_mesh_operator_allowed
from ai.gemini_tool_gateway import mark_core_usage, requires_automation_entitlement
from ai.json_utils import enforce_base_schema, error_response, extract_json
from fastapi_routes.auth import authenticate_identity
from revelai.core.agi_manifest import get_self_description_answer
from services.ai_service import detect_capability, is_presentation_export_request, process_message
from services.revenue_entitlements import check_entitlement
from services.conversation_store import save_image_conversation
from services.document_service import process_uploaded_document
from services.expert_law import analyze_legal_query
from services.expert_medicine import analyze_medical_query
from services.image_service import generate_image_asset, parse_image_options
from fastapi_routes.chat import _load_personalization_context, _persist_turn
from services.conversation_store import MAX_HISTORY, get_session, resolve_conversation_context, save_session
from services.user_preferences import (
    build_user_preferences_context,
    get_user_research_location,
    is_user_memory_enabled,
)
from services.runtime_config import (
    IMAGE_DIR, MAX_CONTENT_LENGTH, REVELAAI_BUILD_ID, REVELAAI_IMAGE_ENGINE_VERSION, cleanup_generated_files,
    get_active_text_provider,
)

router = APIRouter(tags=["AI"])
logger = logging.getLogger("revelaai.fastapi.ai")
MAX_BODY_BYTES = MAX_CONTENT_LENGTH


def _max_ai_message_chars() -> int:
    """Align the native /ai request ceiling with bounded Gemini context processing."""
    try:
        configured = int(os.getenv("REVELAAI_MAX_AI_MESSAGE_CHARS", "250000"))
    except (TypeError, ValueError):
        configured = 250000
    return min(max(configured, 8000), 500000)


MAX_AI_MESSAGE_CHARS = _max_ai_message_chars()


def _error(code: str, message: str, status_code: int, request_id: str | None = None):
    body = error_response(code, message)
    if isinstance(body, dict) and request_id:
        body["request_id"] = request_id
    return JSONResponse(body, status_code=status_code)


def _metered_image_response(
    message: str,
    image_options: dict[str, Any],
    session_id: str,
    session: dict[str, Any],
    request_id: str,
    base_url: str,
    *,
    user_id: str | None,
    headers: Mapping[str, str],
    entitlement: dict[str, Any],
):
    """Apply the shared per-user daily image quota to the native chat image path."""
    if not user_id:
        return _error("PREMIUM_LOGIN_REQUIRED", "Sign in to generate images.", 401, request_id)

    from fastapi_routes.productivity import (
        _enforce_limit, _plan_tier, _record, _request_timezone,
    )

    quota_request = SimpleNamespace(headers=headers)
    timezone_name = _request_timezone(quota_request)
    started = time.monotonic()
    try:
        _enforce_limit(
            user_id, "image_generation", _plan_tier(entitlement), timezone_name
        )
    except HTTPException as exc:
        detail = exc.detail if isinstance(exc.detail, dict) else {}
        return _error(
            str(detail.get("code") or "IMAGE_QUOTA_UNAVAILABLE"),
            str(detail.get("message") or "The image allowance could not be verified."),
            exc.status_code,
            request_id,
        )

    response = _image_response(
        message, image_options, session_id, session, request_id, base_url
    )
    if getattr(response, "status_code", 500) == 200:
        try:
            _record(
                user_id, "image_generation",
                str(next((v for k, v in headers.items() if str(k).casefold() == "x-country"), "GLOBAL")),
                started, True,
            )
        except Exception:
            # Preserve a successfully generated image response; log metering
            # failure so the operator can repair the usage store.
            logger.exception("Image generation succeeded but usage metering failed")
    return response


def _session_id(
    headers: Mapping[str, str],
    cookies: Mapping[str, str],
    subject: str | None,
    payload: Mapping[str, Any] | None = None,
) -> str:
    header_id = next(
        (str(v).strip() for k, v in headers.items() if str(k).casefold() == "x-session-id"),
        "",
    )
    cookie_id = str(cookies.get("revelaai_session") or "").strip()
    body = payload if isinstance(payload, Mapping) else {}
    body_id = str(body.get("sessionId") or body.get("session_id") or body.get("conversationId") or "").strip()
    session_id = (header_id or cookie_id or body_id or uuid.uuid4().hex)[:128]
    if subject:
        session_id = f"{subject}:{session_id}"[:128]
    return session_id


def _research_location_for_request(
    payload: Mapping[str, Any],
    user_id: str | None,
    headers: Mapping[str, str],
) -> tuple[dict[str, Any] | None, str]:
    """Choose explicit request location first, then a saved user preference.

    No location is inferred from the API server's address or network.
    """
    request_location = (
        payload.get("researchLocation")
        or payload.get("research_location")
        or payload.get("locationContext")
        or payload.get("location_context")
    )
    if not isinstance(request_location, (dict, str)):
        request_location = None
    saved_location = None
    if request_location is None and user_id:
        try:
            saved_location = get_user_research_location(user_id)
        except Exception:
            saved_location = None
    selected = request_location if request_location is not None else saved_location

    # Support explicit geographic selectors used by clients which submit the
    # location fields separately. These values are user-provided, not IP-derived.
    if selected is None and any(payload.get(key) for key in ("city", "region", "county", "country", "countryCode", "country_code")):
        selected = {
            "city": payload.get("city"),
            "region": payload.get("region"),
            "county": payload.get("county"),
            "country": payload.get("country"),
            "country_code": payload.get("countryCode") or payload.get("country_code"),
            "timezone": payload.get("timezone"),
            "source": "request_selection",
            "confidence": "high",
        }

    if isinstance(selected, str):
        selected = {"label": selected[:240], "source": "request_selection", "confidence": "high"}
    if not isinstance(selected, dict):
        selected = None
    elif selected is not None:
        allowed = {
            "label", "city", "locality", "region", "county", "state", "province",
            "country", "country_code", "timezone", "source", "confidence",
            "permission_granted", "latitude", "longitude", "accuracy_m",
        }
        selected = {key: value for key, value in selected.items() if key in allowed}
        if not (
            selected.get("permission_granted") is True
            and selected.get("source") == "browser_permission"
        ):
            selected.pop("latitude", None)
            selected.pop("longitude", None)
            selected.pop("accuracy_m", None)
            selected["permission_granted"] = False

    timezone_name = str(
        (selected or {}).get("timezone")
        or payload.get("timezone")
        or next((value for key, value in headers.items() if str(key).casefold() == "x-timezone"), "")
        or ""
    ).strip()[:80]
    return selected, timezone_name


def _safe_tool_metadata(ai_result: dict[str, Any]) -> dict[str, Any] | None:
    raw_tool_execution = ai_result.get("tool_execution")
    if not isinstance(raw_tool_execution, dict):
        orchestrator = ai_result.get("orchestrator")
        raw_tool_execution = (
            orchestrator.get("usect_zero_tool")
            if isinstance(orchestrator, dict) else None
        )
    if not isinstance(raw_tool_execution, dict):
        return None

    result = {
        "name": str(raw_tool_execution.get("name") or raw_tool_execution.get("tool") or "usect_zero")[:80],
        "operation": str(raw_tool_execution.get("operation") or "unknown")[:40],
        "status": str(raw_tool_execution.get("status") or "unknown")[:40],
        "executed": bool(raw_tool_execution.get("executed", False)),
        "fallback": bool(raw_tool_execution.get("fallback", False)),
    }
    for field in ("http_status", "error_code"):
        value = raw_tool_execution.get(field)
        if isinstance(value, (int, str)) and not isinstance(value, bool):
            result[field] = str(value)[:100] if isinstance(value, str) else value
    message = raw_tool_execution.get("message")
    if isinstance(message, str) and message.strip():
        result["message"] = message.strip()[:240]

    source = raw_tool_execution.get("result")
    allowed = (
        "file_count", "language_counts", "git_head", "manifest_sha256",
        "read_only", "target", "proposal_id", "id", "status", "compiled",
        "artifact_count", "source_count",
    )
    if isinstance(source, dict):
        summary: dict[str, Any] = {}
        for field in allowed:
            if field not in source:
                continue
            value = source[field]
            if isinstance(value, str):
                summary[field] = value[:240]
            elif isinstance(value, (int, float, bool)) or value is None:
                summary[field] = value
            elif isinstance(value, dict):
                summary[field] = {
                    str(k)[:60]: v
                    for k, v in list(value.items())[:12]
                    if isinstance(v, (str, int, float, bool)) or v is None
                }
            elif isinstance(value, list):
                summary[field] = [
                    item[:160] if isinstance(item, str) else item
                    for item in value[:6]
                    if isinstance(item, (str, int, float, bool)) or item is None
                ]
        if summary:
            result["result_summary"] = summary
    return result


def _image_response(
    message: str,
    image_options: dict[str, Any],
    session_id: str,
    session: dict[str, Any],
    request_id: str,
    base_url: str,
):
    if image_options.get("revision") and isinstance(session.get("last_design_brief"), dict):
        image_options = {**image_options, "previous_brief": session["last_design_brief"]}
    try:
        asset = generate_image_asset(
            message,
            image_options=image_options,
            request_base_url=base_url,
            request_id=request_id,
        )
    except ValueError as exc:
        return _error("IMAGE_REQUEST_INVALID", str(exc), 400, request_id)
    except Exception as exc:
        logger.exception("Image generation failed | request_id=%s", request_id)
        error_code = str(getattr(exc, "error_code", "") or "")
        message_text = (
            "Image generation is not configured yet. Add the Pollinations API key to the RevelaAI server environment, then redeploy."
            if error_code == "pollinations_api_key_missing"
            else "The image provider took too long. Please retry using the same prompt; no partial image was returned."
            if "timeout" in error_code.lower() or "timeout" in str(exc).lower()
            else "The image service is temporarily unavailable. Please retry in a moment."
        )
        return _error("IMAGE_GENERATION_FAILED", message_text, 502, request_id)

    # Keep design-only state in the same conversation so short natural-language
    # edits revise the previous poster/flyer/logo instead of starting from scratch.
    if asset["image_plan"].get("engine") == "design_renderer":
        session["last_design_request"] = str(image_options.get("base_request") or message)[:1800]
        session["last_design_options"] = {
            key: image_options[key]
            for key in ("aspect_ratio", "width", "height", "output_format", "template", "text", "use_ai_background")
            if key in image_options
        }
        session["last_design_brief"] = asset.get("design_brief")
    else:
        for key in ("last_design_request", "last_design_options", "last_design_brief"):
            session.pop(key, None)
    save_image_conversation(session_id, session, message, success=True)
    response = enforce_base_schema(
        query=message,
        mode="image",
        data={
            "type": "image",
            "format": asset["asset_type"],
            "urls": [asset["image_url"]],
        },
        sources=[],
        meta={
            "provider": (
                "revelaai-design-studio"
                if asset["image_plan"].get("engine") == "design_renderer"
                else "revelaai-svg" if asset["image_plan"].get("engine") == "svg"
                else "pollinations"
            ),
            "model": get_image_provider_status().get("model") if asset["image_plan"].get("engine") not in {"design_renderer", "svg"} else None,
            "build_id": REVELAAI_BUILD_ID,
            "image_engine": asset["image_plan"].get("engine"),
            "engine_version": REVELAAI_IMAGE_ENGINE_VERSION,
            "intent": "image_generation",
            "design": asset["image_plan"],
            "design_brief": asset.get("design_brief"),
            "downloads": asset.get("downloads", {}),
            "image": {
                "width": asset["width"],
                "height": asset["height"],
                "aspect_ratio": asset["aspect_ratio"],
                "seed": asset["seed"],
                "text_aware": bool(asset["image_plan"].get("has_text")),
            },
            "multimodal": {
                "type": "image",
                "format": asset["asset_type"],
                "editable": asset["asset_type"] == "svg" or asset["image_plan"].get("engine") == "design_renderer",
            },
        },
    )
    return JSONResponse(response, status_code=200)


def _ai_sync(
    payload: dict[str, Any],
    upload_name: str | None,
    upload_mime: str | None,
    upload_bytes: bytes | None,
    headers: Mapping[str, str],
    cookies: Mapping[str, str],
    request_id: str,
    base_url: str,
):
    cleanup_generated_files()
    authorization = next(
        (str(v) for k, v in headers.items() if str(k).casefold() == "authorization"),
        "",
    )
    user_id = None
    memory_user_oid = None
    settings_user_id = None
    if authorization.strip():
        memory_user_oid, user_id, auth_error = authenticate_identity(
            authorization, headers, payload
        )
        if auth_error is not None:
            # A supplied bearer credential must never silently degrade to a
            # guest request when the platform backend rejects/unavailable.
            return auth_error
        settings_user_id = user_id

    research_location, research_timezone = _research_location_for_request(payload, user_id, headers)
    session_id = _session_id(headers, cookies, user_id, payload)
    session = get_session(session_id)

    if user_id:
        _, memory_entitlement_error = check_entitlement(
            authorization,
            hub="smart_ai",
            feature="long_memory",
            request_id=request_id,
        )
        if memory_entitlement_error is not None:
            memory_user_oid = None
            logger.info("Long-term memory entitlement is unavailable; AI continues without saved memory")
        if not is_user_memory_enabled(settings_user_id):
            memory_user_oid = None

    message = ""
    attachment_metadata = None
    raw_client_context: Any = None
    brain_payload: dict[str, Any] = payload
    image_options: dict[str, Any] = {}

    if upload_name is not None:
        # The native /ai upload branch currently parses documents (PDF, DOCX,
        # text and source files). Do not infer billing permission from filenames
        # or MIME headers, both of which are supplied by the client. Every upload
        # entering this parser must pass the same central document entitlement.
        _, entitlement_error = check_entitlement(
            authorization,
            hub="smart_ai",
            feature="document_analysis",
            request_id=request_id,
        )
        if entitlement_error is not None:
            return entitlement_error
        if not upload_bytes:
            return _error("INVALID_DOCUMENT", "Uploaded file is empty.", 400, request_id)
        if len(upload_bytes) > MAX_BODY_BYTES:
            return _error("REQUEST_TOO_LARGE", "The uploaded file or request exceeds the allowed size.", 413, request_id)
        file_storage = SimpleNamespace(
            filename=upload_name,
            mimetype=upload_mime or "application/octet-stream",
            read=lambda: upload_bytes,
        )
        brain_payload = {
            "hub": payload.get("hub", "general"),
            "visionDescription": payload.get("visionDescription", ""),
        }
        raw_client_context = payload.get("context", "") or ""
        try:
            image_options = parse_image_options(payload)
        except ValueError as exc:
            return _error("INVALID_IMAGE_OPTIONS", str(exc), 400, request_id)
        try:
            message, attachment_metadata = process_uploaded_document(
                file_storage,
                prompt=str(payload.get("message") or ""),
            )
        except ValueError as exc:
            return _error("INVALID_DOCUMENT", str(exc), 400, request_id)
        except RuntimeError as exc:
            return _error("DOCUMENT_PROCESSING_FAILED", str(exc), 502, request_id)
    else:
        message = str(payload.get("message") or "").strip()
        raw_client_context = payload.get("context", [])
        try:
            image_options = parse_image_options(payload)
        except ValueError as exc:
            return _error("INVALID_IMAGE_OPTIONS", str(exc), 400, request_id)

    revision_requested = is_image_revision_request(
        message,
        has_previous_design=bool(session.get("last_design_request")),
    )
    if revision_requested:
        original_design_request = str(session.get("last_design_request") or "").strip()
        revision_text = message
        stored_options = session.get("last_design_options") if isinstance(session.get("last_design_options"), dict) else {}
        image_options = {**stored_options, **image_options, "base_request": original_design_request, "revision": revision_text}
        message = original_design_request + "\\nRevision request: " + revision_text

    if not message:
        return _error("EMPTY_MESSAGE", "Message or file required.", 400, request_id)
    if len(message) > MAX_AI_MESSAGE_CHARS:
        return _error(
            "MESSAGE_TOO_LARGE",
            (
                f"Message exceeds the configured {MAX_AI_MESSAGE_CHARS:,}-character limit. "
                "Divide the source into smaller documents and retry."
            ),
            413,
            request_id,
        )

    try:
        previous_context, memory_source = resolve_conversation_context(
            session, raw_client_context
        )
        brain_context, interaction = build_global_context(
            message=message,
            hub=brain_payload.get("hub") or "auto",
            payload=brain_payload,
        )
        mark_core_usage("global_brain_adapter", "build_global_context", "success")
        previous_context = (previous_context + [brain_context])[-MAX_HISTORY:]
        if memory_user_oid is not None:
            personalization = _load_personalization_context(memory_user_oid)
            if personalization:
                previous_context = (previous_context + [personalization])[-MAX_HISTORY:]
        preferences_context = build_user_preferences_context(settings_user_id)
        if preferences_context:
            previous_context = (previous_context + [preferences_context])[-MAX_HISTORY:]

        presentation_export_request = is_presentation_export_request(message)
        # The title and slide copy describe capabilities that may themselves
        # require premium services. They do not change the requested PPTX into
        # an image or automation action.
        intent = "general" if presentation_export_request else classify_intent(message)
        # Tool creation and Core operations use the same automation grant
        # regardless of whether the request arrives as text or an attachment.
        allow_automation_tools = (
            False if presentation_export_request
            else requires_automation_entitlement(message, intent=intent)
        )
        if allow_automation_tools:
            _, tool_entitlement_error = check_entitlement(
                authorization,
                hub="smart_ai",
                feature="automation",
                request_id=request_id,
            )
            if tool_entitlement_error is not None:
                return tool_entitlement_error

        allow_genesis_tools = bool(
            allow_automation_tools and user_id and core_mesh_operator_allowed(user_id)
        )

        capability = detect_capability(message, intent=intent)
        image_request = capability == "image_generation" or revision_requested
        if image_request:
            intent = "image_generation"
        session["topic"] = intent

        if image_request:
            # Generation costs provider credits. Entitlements are checked against
            # RevelaCode's central service; outages fail closed for this premium
            # capability without breaking free text chat.
            image_entitlement, entitlement_error = check_entitlement(
                authorization,
                hub="smart_ai",
                feature="image_generation",
                request_id=request_id,
            )
            if entitlement_error is not None:
                return entitlement_error
            return _metered_image_response(
                message, image_options, session_id, session, request_id, base_url,
                user_id=user_id, headers=headers, entitlement=image_entitlement or {},
            )

        session["messages"].append({"role": "user", "content": message})
        session["messages"] = session["messages"][-MAX_HISTORY:]

        lowered = message.lower()
        expert_payload = None
        if "law" in intent or "legal" in lowered:
            expert_payload = analyze_legal_query(message)
        elif "medical" in intent or "medicine" in lowered:
            expert_payload = analyze_medical_query(message)

        identity_reply = get_identity_answer(message, interaction.get("hub", "auto"))
        self_description_reply = get_self_description_answer(message)
        if identity_reply or self_description_reply:
            direct_reply = identity_reply or self_description_reply
            ai_result = {
                "response": direct_reply,
                "confidence": "high",
                "intent": "identity" if identity_reply else "self_description",
                "domain": interaction.get("hub", "auto"),
                "provider": "revelaai-manifest" if self_description_reply else "revelaai-hub-identity",
                "model": "agi-manifest-policy" if self_description_reply else "hub-identity-policy",
            }
        else:
            ai_result = process_message(
                message=message,
                context=previous_context,
                intent=intent,
                session_id=session_id,
                user_id=user_id,
                country=str(brain_payload.get("country") or "KE"),
                language=str(brain_payload.get("language") or ""),
                research_location=research_location,
                research_timezone=research_timezone,
                allow_genesis_tools=allow_genesis_tools,
                allow_automation_tools=allow_automation_tools,
                authorization=authorization,
                request_id=request_id,
            )

        if not isinstance(ai_result, dict):
            ai_result = {}
        if ai_result.get("action_required", False):
            action = ai_result.get("action") if isinstance(ai_result.get("action"), dict) else {}
            action_type = str(action.get("type") or "").strip().lower()
            if action_type == "image_generation":
                # A model/tool-selected image action must use the same central
                # entitlement gate as a directly classified image request.
                image_entitlement, entitlement_error = check_entitlement(
                    authorization,
                    hub="smart_ai",
                    feature="image_generation",
                    request_id=request_id,
                )
                if entitlement_error is not None:
                    return entitlement_error
                return _metered_image_response(
                    message, image_options, session_id, session, request_id, base_url,
                    user_id=user_id, headers=headers, entitlement=image_entitlement or {},
                )
            return _error(
                "UNSUPPORTED_AI_ACTION",
                "RevelaAI recognized an unsupported executable action.",
                501,
                request_id,
            )

        assistant_text = str(ai_result.get("response") or "").strip()
        if ai_result.get("error") or not assistant_text:
            error_code = str(ai_result.get("error_code") or "MODEL_UNAVAILABLE")[:80]
            error_message = (
                assistant_text
                or "RevelaAI's configured text model did not return a usable answer. Please try again shortly."
            )[:1600]
            provider_status = ai_result.get("provider_status_code")
            error_status = (
                413
                if error_code in {"gemini_input_too_large", "gemini_context_chunk_limit"}
                else 429
                if provider_status == 429
                else 502
                if error_code in {"gemini_output_incomplete", "gemini_output_truncated_empty"}
                else 503
            )
            error_body = error_response(error_code, error_message)
            error_body["request_id"] = request_id
            if ai_result.get("context_processing") is not None:
                error_body["context_processing"] = ai_result.get("context_processing")
            return JSONResponse(error_body, status_code=error_status)

        requested_hub = interaction.get("hubRequested", "auto")
        selected_hub = interaction.get("hub", "general")
        if requested_hub == "auto" and selected_hub != "auto":
            route_tag = f"[Auto → {HUB_LABELS.get(selected_hub, selected_hub.title())}]"
            if not assistant_text.startswith("[Auto →"):
                assistant_text = route_tag + "\n\n" + assistant_text

        session["messages"].append({"role": "assistant", "content": assistant_text})
        if memory_user_oid is not None:
            _persist_turn(
                memory_user_oid,
                session_id,
                str(interaction.get("hub") or ai_result.get("domain") or intent or "general"),
                message,
                assistant_text,
            )
        save_session(session_id, session)

        wants_json = any(
            keyword in lowered for keyword in ("respond in json", "return json", "output json")
        )
        data = extract_json(assistant_text) if wants_json else {"content": assistant_text}
        if not isinstance(data, dict):
            data = {"content": assistant_text}
        if expert_payload:
            data["expert_module"] = expert_payload

        orchestrator_data = ai_result.get("orchestrator")
        if not isinstance(orchestrator_data, dict):
            orchestrator_data = {}
        online_data = orchestrator_data.get("online")
        if not isinstance(online_data, dict):
            online_data = {}
        sources = online_data.get("sources", [])
        if not isinstance(sources, list):
            sources = []

        core_mesh_raw = orchestrator_data.get("core_mesh", {})
        if not isinstance(core_mesh_raw, dict):
            core_mesh = {}
        else:
            raw_safety = core_mesh_raw.get("safety")
            if not isinstance(raw_safety, dict):
                raw_safety = {}
            core_mesh = {
                "mode": str(core_mesh_raw.get("mode") or "advisory_only")[:40],
                "target_core": str(core_mesh_raw.get("target_core") or "")[:40],
                "operation_kind": str(core_mesh_raw.get("operation_kind") or "")[:80],
                "execution_status": str(core_mesh_raw.get("execution_status") or "not_run")[:40],
                "failure_reason": str(core_mesh_raw.get("failure_reason") or "")[:100] or None,
                "selected_core": str(core_mesh_raw.get("selected_core") or "orchestrator")[:40],
                "route_reason": str(core_mesh_raw.get("route_reason") or "")[:280],
                "domain": str(core_mesh_raw.get("domain") or "general")[:80],
                "intent": str(core_mesh_raw.get("intent") or "general")[:80],
                "mesh_status": str(core_mesh_raw.get("mesh_status") or "not_probed")[:40],
                "cores": {
                    str(name)[:16]: {
                        "id": str(info.get("id") or "")[:40],
                        "status": str(info.get("status") or "unknown")[:40],
                        "reachable": info.get("reachable") if info.get("reachable") in (True, False, None) else None,
                        "version": str(info.get("version") or "")[:40],
                        "failure_reason": str(info.get("failure_reason") or "")[:100] or None,
                    }
                    for name, info in core_mesh_raw.get("cores", {}).items()
                    if isinstance(name, str) and isinstance(info, dict)
                } if isinstance(core_mesh_raw.get("cores"), dict) else {},
                "safety": {
                    "operation_executed": raw_safety.get("operation_executed") is True,
                    "target_mutation_performed": raw_safety.get("target_mutation_performed") is True,
                    "candidate_source_execution": raw_safety.get("candidate_source_execution") is True,
                    "human_approval_required": raw_safety.get("human_approval_required", True) is True,
                    "automatic_merge": raw_safety.get("automatic_merge") is True,
                    "automatic_execution": raw_safety.get("automatic_execution") is True,
                },
            }

        unknown = orchestrator_data.get("unknown_learning", {})
        if not isinstance(unknown, dict):
            unknown = {}
        unknown_public = {
            "is_unknown": bool(unknown.get("is_unknown", False)),
            "topic": str(unknown.get("topic") or "")[:120],
            "wisdom_score": unknown.get("wisdom_score"),
            "threshold": unknown.get("threshold", 0.5),
            "next_action": str(unknown.get("next_action") or "use_existing_knowledge")[:40],
            "automatic_retries": False,
            "known_matches": unknown.get("known_matches", [])[:3] if isinstance(unknown.get("known_matches"), list) else [],
        }

        meta = {
            "unknown_learning": unknown_public,
            "ai_model": ai_result.get("model"),
            "provider": ai_result.get("provider", get_active_text_provider()),
            "fallback": bool(ai_result.get("fallback_used") or ai_result.get("text_only_fallback")),
            "text_only_fallback": bool(ai_result.get("text_only_fallback")),
            "model_tier": ai_result.get("model_tier", "full"),
            "tool_execution": ai_result.get("tool_execution"),
            "memory": {
                "enabled": bool(memory_user_oid),
                "type": "conversation",
                "source": memory_source,
                "context_messages": len(previous_context),
                "session_id": session_id,
                "server_session": "bounded_in_memory",
                "browser_restore_supported": True,
            },
            "intent": ai_result.get("intent", intent),
            "domain": interaction.get("hub") or ai_result.get("domain", "general"),
            "hub": interaction.get("hub", "general"),
            "hub_used": interaction.get("hub", "general"),
            "hub_requested": interaction.get("hubRequested", "auto"),
            "hub_detected": interaction.get("hubDetected", "general"),
            "domains": ai_result.get("domains", []),
            "emotion": ai_result.get("emotion", "unknown"),
            "interaction_tone": interaction.get("interactionTone", "neutral"),
            "capabilities": interaction.get("capabilities", []),
            "confidence": ai_result.get("confidence", "medium"),
            "context_processing": ai_result.get("context_processing"),
            "online": online_data,
            "biashara": orchestrator_data.get("biashara", {}),
            "agriculture": orchestrator_data.get("agriculture", {}),
            "ecosystem": orchestrator_data.get("ecosystem", {}),
            "multimodal": attachment_metadata or orchestrator_data.get("multimodal", {}),
            "usect_zero_tool": _safe_tool_metadata(ai_result),
            "operator_tool": (
                {
                    "tool": str(ai_result["operator_tool"].get("tool") or "")[:60],
                    "operation": str(ai_result["operator_tool"].get("operation") or "")[:80],
                    "status": str(ai_result["operator_tool"].get("status") or "")[:40],
                    "invoked": ai_result["operator_tool"].get("invoked") is True,
                    "executed": ai_result["operator_tool"].get("executed") is True,
                    "proposal_created": ai_result["operator_tool"].get("proposal_created") is True,
                    "http_status": ai_result["operator_tool"].get("http_status"),
                    "code": str(ai_result["operator_tool"].get("code") or "")[:80] or None,
                    "safety": ai_result["operator_tool"].get("safety", {}),
                }
                if isinstance(ai_result.get("operator_tool"), dict) else None
            ),
            "core_mesh": core_mesh,
            "build_id": REVELAAI_BUILD_ID,
        }
        response_body = enforce_base_schema(
            query=message,
            mode=intent,
            data=data,
            sources=sources,
            meta=meta,
        )
        return JSONResponse(response_body, status_code=200)
    except Exception:
        logger.exception("Native /ai request failed | request_id=%s", request_id)
        return _error("SERVER_ERROR", "RevelaAI encountered an unexpected server error.", 500, request_id)


async def _parse_body(request: Request):
    content_length = request.headers.get("content-length")
    if content_length:
        try:
            if int(content_length) > MAX_BODY_BYTES:
                return None, None, None, _error(
                    "REQUEST_TOO_LARGE",
                    "The uploaded file or request exceeds the allowed size.",
                    413,
                    getattr(request.state, "request_id", None),
                )
        except ValueError:
            return None, None, None, _error(
                "INVALID_CONTENT_LENGTH", "Invalid Content-Length header.", 400,
                getattr(request.state, "request_id", None),
            )

    content_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if content_type == "multipart/form-data":
        try:
            form = await request.form()
        except Exception:
            return None, None, None, _error(
                "INVALID_MULTIPART",
                "Unable to parse the uploaded form.",
                400,
                getattr(request.state, "request_id", None),
            )
        payload: dict[str, Any] = {str(k): v for k, v in form.multi_items() if isinstance(v, str)}
        uploaded = form.get("file") or form.get("attachment")
        if uploaded is None or not hasattr(uploaded, "read") or not getattr(uploaded, "filename", ""):
            return payload, None, None, None
        data = await uploaded.read()
        filename = str(uploaded.filename or "")
        mime = str(getattr(uploaded, "content_type", "") or "")
        try:
            await uploaded.close()
        except Exception:
            pass
        if len(data) > MAX_BODY_BYTES:
            return None, None, None, _error(
                "REQUEST_TOO_LARGE", "The uploaded file or request exceeds the allowed size.",
                413, getattr(request.state, "request_id", None),
            )
        return payload, (filename, mime), data, None

    try:
        body = await request.json()
    except Exception:
        body = {}
    return (body if isinstance(body, dict) else {}), None, None, None


@router.get("/ai/images/{filename}", include_in_schema=False)
async def generated_image_asset(filename: str):
    """Serve only generated media files from the dedicated temporary image directory."""
    if not filename or os.path.basename(filename) != filename or not re.fullmatch(r"revelaai_[a-f0-9]{32}\.(png|jpg|pdf|svg)", filename):
        return _error("IMAGE_NOT_FOUND", "This generated file is not available.", 404)
    root = Path(IMAGE_DIR).resolve()
    path = (root / filename).resolve()
    if path.parent != root or not path.is_file():
        return _error("IMAGE_NOT_FOUND", "This generated file has expired or does not exist.", 404)
    media_types = {".png": "image/png", ".jpg": "image/jpeg", ".pdf": "application/pdf", ".svg": "image/svg+xml"}
    return FileResponse(path, media_type=media_types.get(path.suffix.lower(), "application/octet-stream"), filename=filename, content_disposition_type="inline")


@router.options("/ai", include_in_schema=False)
async def ai_options():
    """Answer explicit OPTIONS probes for the main AI endpoint."""
    return Response(status_code=204, headers={"Allow": "POST, OPTIONS"})


@router.post("/ai")
async def ai_assistant(request: Request):
    payload, upload_meta, upload_bytes, error = await _parse_body(request)
    if error:
        return error
    if payload is None:
        payload = {}
    request_id = getattr(request.state, "request_id", None) or uuid.uuid4().hex
    upload_name, upload_mime = upload_meta if upload_meta else (None, None)
    return await run_in_threadpool(
        _ai_sync,
        payload,
        upload_name,
        upload_mime,
        upload_bytes,
        dict(request.headers),
        dict(request.cookies),
        request_id,
        str(request.base_url),
    )
