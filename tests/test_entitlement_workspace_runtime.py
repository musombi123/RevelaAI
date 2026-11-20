from __future__ import annotations

import json
import time
from unittest.mock import Mock

import requests
import pytest
from fastapi.responses import JSONResponse

from services import revenue_entitlements


class FakeResponse:
    def __init__(self, status_code: int, payload: dict, headers: dict | None = None):
        self.status_code = status_code
        self._payload = payload
        self.headers = headers or {}

    def json(self):
        return self._payload


def test_entitlement_retries_transient_gateway_response_and_then_allows(monkeypatch):
    monkeypatch.delenv("REVELACODE_BACKEND_URL", raising=False)
    monkeypatch.setattr(revenue_entitlements, "REVELACODE_BACKEND_URL", "https://backend.example")
    monkeypatch.setenv("REVELAAI_ENTITLEMENT_MAX_RETRIES", "2")
    monkeypatch.setattr(revenue_entitlements.time, "sleep", lambda _delay: None)
    responses = iter([
        FakeResponse(503, {"success": False}),
        FakeResponse(200, {"success": True, "allowed": True, "tier": "trial"}),
    ])
    calls = []

    def request(*_args, **_kwargs):
        calls.append(True)
        return next(responses)

    monkeypatch.setattr(revenue_entitlements.requests, "get", request)
    value, error = revenue_entitlements.check_entitlement(
        "Bearer signed-token", hub="smart_ai", feature="advanced_ai"
    )

    assert error is None
    assert value["allowed"] is True
    assert len(calls) == 2


def test_entitlement_denial_is_distinct_and_never_retried(monkeypatch):
    monkeypatch.setattr(revenue_entitlements, "REVELACODE_BACKEND_URL", "https://backend.example")
    monkeypatch.setenv("REVELAAI_ENTITLEMENT_MAX_RETRIES", "3")
    calls = []
    monkeypatch.setattr(
        revenue_entitlements.requests,
        "get",
        lambda *_args, **_kwargs: (calls.append(True) or FakeResponse(
            200, {"success": True, "allowed": False, "tier": "free", "trial_status": "expired"}
        )),
    )

    value, error = revenue_entitlements.check_entitlement(
        "Bearer signed-token", hub="smart_ai", feature="image_generation"
    )

    assert value is None
    assert isinstance(error, JSONResponse)
    assert error.status_code == 402
    assert b'"error_code":"ENTITLEMENT_DENIED"' in error.body
    assert len(calls) == 1


def test_entitlement_outage_retries_with_bounded_attempts_and_fails_closed(monkeypatch):
    monkeypatch.setattr(revenue_entitlements, "REVELACODE_BACKEND_URL", "https://backend.example")
    monkeypatch.setenv("REVELAAI_ENTITLEMENT_MAX_RETRIES", "2")
    monkeypatch.setattr(revenue_entitlements.time, "sleep", lambda _delay: None)
    calls = []

    def unavailable(*_args, **_kwargs):
        calls.append(True)
        raise requests.Timeout("simulated timeout")

    monkeypatch.setattr(revenue_entitlements.requests, "get", unavailable)
    value, error = revenue_entitlements.check_entitlement(
        "Bearer signed-token", hub="smart_ai", feature="advanced_ai", request_id="outage-123"
    )

    assert value is None
    assert isinstance(error, JSONResponse)
    body = json.loads(error.body)
    assert error.status_code == 503
    assert body["error_code"] == "ENTITLEMENT_VERIFICATION_UNAVAILABLE"
    assert body["stage"] == "entitlement_verification"
    assert body["retryable"] is True
    assert body["attempts"] == 3
    assert body["request_id"] == "outage-123"
    assert len(calls) == 3


def test_workspace_tool_does_not_start_project_when_entitlement_is_unavailable(monkeypatch):
    from ai import workspace_tool_adapters as adapter
    from services import workspace_project_service

    unavailable = JSONResponse(
        {
            "status": "error",
            "code": "revenue_entitlement_unavailable",
            "error_code": "ENTITLEMENT_VERIFICATION_UNAVAILABLE",
            "stage": "entitlement_verification",
            "message": "Entitlement verifier unavailable.",
        },
        status_code=503,
    )
    monkeypatch.setattr(
        "services.revenue_entitlements.check_entitlement",
        lambda *_args, **_kwargs: (None, unavailable),
    )
    create_project = Mock()
    monkeypatch.setattr(workspace_project_service, "create_web_project", create_project)

    result = adapter._dispatch_workspace_tool(
        "revelaai_create_web_project",
        {"title": "Test site", "files": [{"path": "index.html", "content": "<h1>Test</h1>"}]},
        user_id="user-1",
        authorization="Bearer signed-token",
        request_id="request-123",
    )

    assert result["status"] == "unavailable"
    assert result["executed"] is False
    assert result["stage"] == "entitlement_verification"
    assert result["error_code"] == "ENTITLEMENT_VERIFICATION_UNAVAILABLE"
    create_project.assert_not_called()


def test_workspace_project_uses_metered_free_tier_after_explicit_advanced_ai_denial(monkeypatch):
    from ai import workspace_tool_adapters as adapter
    from services import workspace_project_service
    from fastapi_routes import productivity

    denied = JSONResponse(
        {
            "status": "error",
            "code": "premium_entitlement_required",
            "error_code": "ENTITLEMENT_DENIED",
            "stage": "entitlement_verification",
            "message": "Advanced workspace plan not active.",
        },
        status_code=402,
    )
    monkeypatch.setattr(
        "services.revenue_entitlements.check_entitlement",
        lambda *_args, **_kwargs: (None, denied),
    )
    enforced = []
    monkeypatch.setattr(
        productivity, "_enforce_limit",
        lambda user_id, tool_id, tier, timezone_name: enforced.append((user_id, tool_id, tier, timezone_name)),
    )
    monkeypatch.setattr(productivity, "_record", lambda *_args, **_kwargs: None)
    project = {
        "project_id": "a" * 32,
        "preview_url": "/preview",
        "zip_download_url": "/download",
        "file_count": 1,
    }
    create_project = Mock(return_value=project)
    monkeypatch.setattr(workspace_project_service, "create_web_project", create_project)

    result = adapter._dispatch_workspace_tool(
        "revelaai_create_web_project",
        {"title": "Test site", "files": [{"path": "index.html", "content": "<h1>Test</h1>"}]},
        user_id="user-1",
        authorization="Bearer signed-token",
        request_id="request-123",
    )

    assert result["status"] == "executed"
    assert result["stage"] == "website_project_generation"
    assert result["error_code"] is None
    assert enforced == [("user-1", "workspace_execute", "free", "UTC")]
    assert create_project.call_args.kwargs["idempotency_key"] == "request-123"


def test_image_workspace_tool_still_requires_its_specific_entitlement(monkeypatch):
    from ai import workspace_tool_adapters as adapter
    from fastapi_routes import productivity

    denied = JSONResponse(
        {"error_code": "ENTITLEMENT_DENIED", "message": "Image access denied."},
        status_code=402,
    )
    def check(_auth, *, hub, feature, **_kwargs):
        if feature == "advanced_ai":
            return {"success": True, "allowed": True, "tier": "trial"}, None
        return None, denied

    monkeypatch.setattr("services.revenue_entitlements.check_entitlement", check)
    enforce = Mock()
    monkeypatch.setattr(productivity, "_enforce_limit", enforce)
    result = adapter._dispatch_workspace_tool(
        "revelaai_generate_image",
        {"prompt": "test image"},
        user_id="user-1",
        authorization="Bearer signed-token",
    )

    assert result["status"] == "blocked"
    assert result["error_code"] == "ENTITLEMENT_DENIED"
    enforce.assert_not_called()


def test_same_idempotency_key_returns_original_project_without_duplicate_files(tmp_path, monkeypatch):
    from services import workspace_project_service as projects

    monkeypatch.setattr(projects, "storage_root", lambda: tmp_path)
    monkeypatch.setattr(projects, "_signing_key", lambda: b"test-signing-key-32-bytes-long!!")
    artifact_calls = []

    def create_artifact_file(owner_id, content, filename, mime_type, **kwargs):
        artifact_calls.append(filename)
        return {"download_url": "/api/files/zip-1", "filename": filename, "mime_type": mime_type}

    monkeypatch.setattr(projects, "create_artifact_file", create_artifact_file)
    payload = {
        "title": "Idempotent test",
        "files": [
            {"path": "index.html", "content": "<h1>First</h1>"},
            {"path": "styles.css", "content": "h1 { color: navy; }"},
        ],
    }

    first = projects.create_web_project("user-1", payload, idempotency_key="request-abc")
    record_path = projects._idempotency_record_path("user-1", "request-abc")
    receipt = json.loads(record_path.read_text(encoding="utf-8"))
    receipt["status"] = "pending"
    projects._write_text_atomic(
        record_path,
        json.dumps(receipt, ensure_ascii=False, separators=(",", ":")),
    )
    # Simulate a process interruption after the verified project result was
    # persisted but before the receipt's final completed status was committed.
    replay = projects.create_web_project("user-1", payload, idempotency_key="request-abc")

    assert first["project_id"] == replay["project_id"]
    assert first["preview_url"] == replay["preview_url"]
    assert json.loads(record_path.read_text(encoding="utf-8"))["status"] == "completed"
    assert len(artifact_calls) == 1
    root = projects._project_root("user-1", first["project_id"])
    assert (root / "index.html").read_text(encoding="utf-8") == "<h1>First</h1>"
    assert (root / "styles.css").is_file()


def test_idempotency_key_cannot_be_reused_for_different_payload(tmp_path, monkeypatch):
    from services import workspace_project_service as projects

    monkeypatch.setattr(projects, "storage_root", lambda: tmp_path)
    monkeypatch.setattr(projects, "_signing_key", lambda: b"test-signing-key-32-bytes-long!!")
    monkeypatch.setattr(
        projects, "create_artifact_file",
        lambda owner_id, content, filename, mime_type, **kwargs: {"download_url": "/zip", "filename": filename},
    )
    projects.create_web_project(
        "user-1",
        {"title": "First", "files": [{"path": "index.html", "content": "one"}]},
        idempotency_key="same-key",
    )
    with pytest.raises(ValueError, match="different project payload"):
        projects.create_web_project(
            "user-1",
            {"title": "Second", "files": [{"path": "index.html", "content": "two"}]},
            idempotency_key="same-key",
        )


def test_pending_idempotency_reservation_prevents_concurrent_duplicate(tmp_path, monkeypatch):
    from services import workspace_project_service as projects

    monkeypatch.setattr(projects, "storage_root", lambda: tmp_path)
    payload = {"title": "Pending", "files": [{"path": "index.html", "content": "pending"}]}
    key = "pending-request"
    record_path = projects._idempotency_record_path("user-1", key)
    record_path.parent.mkdir(parents=True, exist_ok=True)
    record_path.write_text(json.dumps({
        "status": "pending",
        "payload_sha256": __import__("hashlib").sha256(
            json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")
        ).hexdigest(),
        "created_at": int(time.time()),
    }), encoding="utf-8")

    with pytest.raises(projects.WorkspaceProjectInProgress):
        projects.create_web_project("user-1", payload, idempotency_key=key)


def test_gemini_gateway_forwards_turn_request_id_to_workspace_dispatch(monkeypatch):
    from ai import gemini_tool_gateway as gateway

    captured = {}
    def workspace_dispatch(name, arguments, *, user_id, authorization, request_id=""):
        captured.update({
            "name": name,
            "arguments": arguments,
            "user_id": user_id,
            "authorization": authorization,
            "request_id": request_id,
        })
        return {"tool": name, "status": "executed", "executed": True}

    monkeypatch.setattr(gateway, "_dispatch_workspace_tool", workspace_dispatch)
    result = gateway._dispatch_gemini_tool_impl(
        "revelaai_create_web_project",
        {"title": "Trace ID test"},
        user_id="user-1",
        authorization="Bearer signed-token",
        request_id="turn-123",
    )

    assert result["status"] == "executed"
    assert captured["request_id"] == "turn-123"
    assert captured["user_id"] == "user-1"


def test_gemini_automation_gate_preserves_denial_and_service_outage_codes(monkeypatch):
    from ai import gemini_tool_gateway as gateway

    denied = JSONResponse(
        {"code": "premium_entitlement_required", "error_code": "ENTITLEMENT_DENIED", "message": "Plan required."},
        status_code=402,
    )
    monkeypatch.setattr(
        "services.revenue_entitlements.check_entitlement",
        lambda *_args, **_kwargs: (None, denied),
    )
    denied_result = gateway._automation_entitlement("Bearer signed-token")
    assert denied_result["status"] == "blocked"
    assert denied_result["error_code"] == "ENTITLEMENT_DENIED"

    unavailable = JSONResponse(
        {"code": "revenue_entitlement_unavailable", "error_code": "ENTITLEMENT_VERIFICATION_UNAVAILABLE"},
        status_code=503,
    )
    monkeypatch.setattr(
        "services.revenue_entitlements.check_entitlement",
        lambda *_args, **_kwargs: (None, unavailable),
    )
    unavailable_result = gateway._automation_entitlement("Bearer signed-token")
    assert unavailable_result["status"] == "unavailable"
    assert unavailable_result["error_code"] == "ENTITLEMENT_VERIFICATION_UNAVAILABLE"
    assert unavailable_result["retryable"] is True


def test_workspace_quota_limit_is_blocked_without_retry_recommendation(monkeypatch):
    from ai import workspace_tool_adapters as adapter
    from fastapi import HTTPException
    from fastapi_routes import productivity

    allowed = {"success": True, "allowed": True, "tier": "trial"}
    monkeypatch.setattr(
        "services.revenue_entitlements.check_entitlement",
        lambda *_args, **_kwargs: (allowed, None),
    )
    monkeypatch.setattr(
        productivity,
        "_enforce_limit",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(HTTPException(
            status_code=429,
            detail={"code": "DAILY_TOOL_QUOTA_REACHED", "message": "Daily quota used."},
        )),
    )
    monkeypatch.setattr(productivity, "_record", lambda *_args, **_kwargs: None)

    result = adapter._dispatch_workspace_tool(
        "revelaai_create_web_project",
        {"title": "Quota test", "files": [{"path": "index.html", "content": "<h1>Quota</h1>"}]},
        user_id="user-1",
        authorization="Bearer signed-token",
        request_id="quota-request",
    )

    assert result["status"] == "blocked"
    assert result["error_code"] == "DAILY_TOOL_QUOTA_REACHED"
    assert result["retryable"] is False
    assert result["stage"] == "quota_enforcement"


def test_registered_general_workspace_and_zero_tools_have_dispatch_routes():
    import inspect
    from ai.gemini_tool_gateway import (
        GENERAL_TOOL_DECLARATIONS,
        WORKSPACE_TOOL_DECLARATIONS,
        ZERO_DECLARATIONS,
        ZERO_BY_NAME,
        _dispatch_gemini_tool_impl,
        is_gateway_tool,
    )
    from ai.workspace_tool_adapters import _dispatch_workspace_tool

    gateway_source = inspect.getsource(_dispatch_gemini_tool_impl)
    workspace_source = inspect.getsource(_dispatch_workspace_tool)

    for declaration in GENERAL_TOOL_DECLARATIONS:
        name = declaration["name"]
        assert is_gateway_tool(name), name
        assert f'tool_name == "{name}"' in gateway_source, name

    for declaration in WORKSPACE_TOOL_DECLARATIONS:
        name = declaration["name"]
        assert is_gateway_tool(name), name
        assert name in workspace_source, name

    for declaration in ZERO_DECLARATIONS:
        name = declaration["name"]
        assert name in ZERO_BY_NAME, name
        assert is_gateway_tool(name), name
