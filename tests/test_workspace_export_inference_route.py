from types import SimpleNamespace

from fastapi_routes import workspace


def test_workspace_execute_uses_existing_export_settings_inference(monkeypatch):
    body = workspace.WorkspaceExecuteInput(
        task="auto",
        prompt="Create a PowerPoint presentation about the school management platform.",
    )
    request = SimpleNamespace(headers={})

    monkeypatch.setattr(workspace, "_identity", lambda *args, **kwargs: ("object-id", "user-1"))
    monkeypatch.setattr(workspace, "_entitlement", lambda request: {})
    monkeypatch.setattr(workspace, "_plan_tier", lambda entitlement: "free")
    monkeypatch.setattr(workspace, "_request_timezone", lambda request: "Africa/Nairobi")
    monkeypatch.setattr(workspace, "_enforce_workspace_task_quota", lambda *args, **kwargs: None)
    monkeypatch.setattr(workspace, "_safety", lambda *args, **kwargs: {"allowed": True})
    monkeypatch.setattr(
        workspace, "_document_task",
        lambda body, user_id, request: {
            "artifact": "presentation.pptx",
            "format": body.format,
        },
    )
    monkeypatch.setattr(
        workspace, "_register_workspace_output",
        lambda task, result, user_id, request, body: result,
    )
    monkeypatch.setattr(workspace, "_record", lambda *args, **kwargs: None)

    result = workspace.execute_workspace(body, request)

    assert result["status"] == "success"
    assert result["format"] == "powerpoint"
    assert body.task == "document"
