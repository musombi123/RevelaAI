import pytest
from fastapi import HTTPException

from fastapi_routes import workspace


def test_workspace_guardian_runs_all_segments_before_synthesis(monkeypatch):
    calls = []

    def fake_model_text(prompt, *, system_prompt=workspace._TEXT_SYSTEM):
        calls.append(prompt)
        return "intermediate result", {
            "provider": "test-provider", "model": "test-model", "fallback_used": False,
        }

    monkeypatch.setattr(workspace, "_model_text", fake_model_text)
    source = "A" * 13000
    generated, provider = workspace._guardian_model_text(
        "Create a complete document from this material.",
        source_id="test-document", source_content=source,
        source_kind="document", filename="test.txt",
    )

    assert generated == "intermediate result"
    assert len(calls) == 4  # three source segments plus final synthesis
    assert provider["context_processing"]["service"] == "context_guardian"
    assert provider["context_processing"]["completed_units"] == 3
    assert provider["context_processing"]["synthesis_completed"] is True
    assert len(provider["context_processing"]["completed_unit_ids"]) == 3


def test_workspace_guardian_does_not_synthesize_after_segment_failure(monkeypatch):
    calls = []

    def fake_model_text(prompt, *, system_prompt=workspace._TEXT_SYSTEM):
        calls.append(prompt)
        if len(calls) == 2:
            raise HTTPException(status_code=503, detail="provider unavailable")
        return "intermediate result", {"provider": "test-provider", "fallback_used": False}

    monkeypatch.setattr(workspace, "_model_text", fake_model_text)
    with pytest.raises(HTTPException) as error:
        workspace._guardian_model_text(
            "Implement this complete source.",
            source_id="test-code", source_content="B" * 13000,
            source_kind="programming", filename="module.py",
        )
    assert error.value.status_code == 503
    assert error.value.detail["code"] == "context_unit_failed"
    assert error.value.detail["completed_units"][0]["index"] == 1
    assert error.value.detail["failed_unit"]["index"] == 2
    assert len(calls) == 2  # no final synthesis call



def test_uploaded_document_planner_covers_full_extracted_source():
    from services.document_service import _document_context_processing

    source = "evidence " * 12000  # exceeds the old 90k direct-model cutoff
    telemetry = _document_context_processing(source, "large-report.pdf", "pdf")

    assert telemetry["service"] == "context_guardian"
    assert telemetry["kind"] == "document"
    assert telemetry["source_preserved"] is True
    assert telemetry["unit_count"] > 1
    assert not any("truncat" in warning.lower() for warning in telemetry["warnings"])



def test_tool_gateway_prepares_context_without_changing_executor(monkeypatch):
    from ai import gemini_tool_gateway as gateway

    dispatched = []
    monkeypatch.setattr(
        gateway, "_dispatch_gemini_tool_impl",
        lambda name, arguments, **kwargs: dispatched.append(name) or {
            "tool": name, "status": "success", "executed": True, "result": {},
        },
    )
    monkeypatch.setattr(gateway, "_record_usage_and_audit", lambda *args, **kwargs: None)

    result = gateway.dispatch_gemini_tool(
        "registered_read_tool", {"record_id": "abc"}, user_id="test-user",
    )

    assert dispatched == ["registered_read_tool"]
    assert result["context_processing"]["service"] == "context_guardian"
    assert result["context_processing"]["may_execute_tools"] is False
    assert result["context_processing"]["side_effects_allowed"] is False
    assert result["status"] == "success"
