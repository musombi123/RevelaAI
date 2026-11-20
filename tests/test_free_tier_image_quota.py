from __future__ import annotations

import json

from fastapi import HTTPException
from fastapi.responses import JSONResponse

from fastapi_routes import ai as ai_routes
from fastapi_routes import productivity as productivity_routes
from fastapi_routes import workspace as workspace_routes


def test_free_plan_has_seven_daily_image_generations():
    assert productivity_routes._caps("free")["image_generation"] == 7


def test_workspace_image_jobs_use_the_dedicated_image_quota(monkeypatch):
    calls = []
    monkeypatch.setattr(
        workspace_routes,
        "_enforce_limit",
        lambda *args: calls.append(args),
    )

    workspace_routes._enforce_workspace_task_quota(
        "user-1", "free", "Africa/Nairobi", "image"
    )
    workspace_routes._enforce_workspace_task_quota(
        "user-1", "free", "Africa/Nairobi", "image_edit"
    )
    assert calls == []

    workspace_routes._enforce_workspace_task_quota(
        "user-1", "free", "Africa/Nairobi", "analytics"
    )
    assert calls == [("user-1", "workspace_execute", "free", "Africa/Nairobi")]


def test_chat_image_generation_uses_the_shared_free_daily_allowance(monkeypatch):
    enforced = []
    recorded = []
    monkeypatch.setattr(productivity_routes, "_plan_tier", lambda entitlement: "free")
    monkeypatch.setattr(productivity_routes, "_request_timezone", lambda request: "Africa/Nairobi")
    monkeypatch.setattr(
        productivity_routes,
        "_enforce_limit",
        lambda *args: enforced.append(args),
    )
    monkeypatch.setattr(
        productivity_routes,
        "_record",
        lambda *args: recorded.append(args),
    )
    monkeypatch.setattr(
        ai_routes,
        "_image_response",
        lambda *args: JSONResponse({"success": True}, status_code=200),
    )

    response = ai_routes._metered_image_response(
        "Create a RevelaAI campaign image",
        {},
        "session-1",
        {"messages": []},
        "request-1",
        "https://revelaai.example",
        user_id="user-1",
        headers={"X-Country": "KE"},
        entitlement={"tier": "free", "free_allowance": True},
    )

    assert response.status_code == 200
    assert enforced == [("user-1", "image_generation", "free", "Africa/Nairobi")]
    assert len(recorded) == 1
    assert recorded[0][0:3] == ("user-1", "image_generation", "KE")
    assert recorded[0][4] is True


def test_chat_image_generation_stops_when_the_daily_allowance_is_exhausted(monkeypatch):
    monkeypatch.setattr(productivity_routes, "_plan_tier", lambda entitlement: "free")
    monkeypatch.setattr(productivity_routes, "_request_timezone", lambda request: "UTC")

    def deny(*args):
        raise HTTPException(
            status_code=429,
            detail={
                "code": "DAILY_TOOL_QUOTA_REACHED",
                "message": "Your Free daily image allowance has been used.",
            },
        )

    monkeypatch.setattr(productivity_routes, "_enforce_limit", deny)
    monkeypatch.setattr(
        ai_routes,
        "_image_response",
        lambda *args: (_ for _ in ()).throw(AssertionError("Image provider must not run")),
    )

    response = ai_routes._metered_image_response(
        "Create an image",
        {},
        "session-1",
        {"messages": []},
        "request-1",
        "https://revelaai.example",
        user_id="user-1",
        headers={},
        entitlement={"tier": "free", "free_allowance": True},
    )

    payload = json.loads(response.body)
    assert response.status_code == 429
    assert payload["error"]["code"] == "DAILY_TOOL_QUOTA_REACHED"
