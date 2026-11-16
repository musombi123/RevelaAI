from __future__ import annotations

from unittest.mock import patch

import pytest

from ai import ai_client


def _candidate(text: str = "", finish_reason: str = "STOP", *, function_call=None):
    parts = []
    if text:
        parts.append({"text": text})
    if function_call is not None:
        parts.append({"functionCall": function_call})
    return {
        "candidates": [
            {
                "content": {"parts": parts},
                "finishReason": finish_reason,
            }
        ],
        "usageMetadata": {"totalTokenCount": 12},
    }


def _configure_gemini(monkeypatch):
    monkeypatch.setattr(ai_client, "GEMINI_ENABLED", True)
    monkeypatch.setattr(ai_client, "GEMINI_API_KEY", "test-key")
    monkeypatch.setattr(ai_client, "GEMINI_MODEL", "gemini-test")
    monkeypatch.setattr(ai_client, "GEMINI_FALLBACK_MODEL", "")


def test_context_guard_analyses_sections_then_synthesises_with_tools_once(monkeypatch):
    monkeypatch.setattr(ai_client, "GEMINI_LONG_INPUT_CHUNK_CHARS", 300)
    monkeypatch.setattr(ai_client, "GEMINI_LONG_INPUT_MAX_CHUNKS", 12)
    monkeypatch.setattr(ai_client, "GEMINI_CONTEXT_TOKEN_BUDGET", 24000)
    source = ("Evidence item with figures and dates. " * 60)
    declaration = [{"name": "revelaai_research", "parameters": {"type": "object"}}]
    calls = []

    def fake_ask(**kwargs):
        calls.append(kwargs)
        prompt = kwargs["text"]
        if prompt.startswith("LONG INPUT SECTION"):
            return {"success": True, "response": "Verified section evidence note."}
        return {
            "success": True,
            "response": "Combined answer based on all sections.",
            "provider": "gemini",
            "model": "gemini-test",
        }

    monkeypatch.setattr(ai_client, "_ask_gemini_text", fake_ask)

    result = ai_client._process_gemini_long_input(
        text="Document content:\n" + source,
        system_prompt="Follow policy.",
        session_id="ctx-test",
        context=[],
        function_declarations=declaration,
    )

    section_calls = [call for call in calls if call["text"].startswith("LONG INPUT SECTION")]
    synthesis_calls = [call for call in calls if not call["text"].startswith("LONG INPUT SECTION")]
    assert len(section_calls) > 1
    assert all(call["function_declarations"] is None for call in section_calls)
    assert len(synthesis_calls) == 1
    assert synthesis_calls[0]["function_declarations"] == declaration
    assert result["context_processing"]["status"] == "completed"
    assert result["context_processing"]["completed_sections"] == len(section_calls)


def test_context_guard_does_not_synthesise_after_section_server_failure(monkeypatch):
    monkeypatch.setattr(ai_client, "GEMINI_LONG_INPUT_CHUNK_CHARS", 300)
    monkeypatch.setattr(ai_client, "GEMINI_LONG_INPUT_MAX_CHUNKS", 12)
    synthesis_attempted = False
    section_number = 0

    def fake_ask(**kwargs):
        nonlocal section_number, synthesis_attempted
        prompt = kwargs["text"]
        if prompt.startswith("LONG INPUT SECTION"):
            section_number += 1
            if section_number == 2:
                raise ai_client.AIClientError(
                    "Gemini service unavailable.",
                    provider="gemini",
                    status_code=503,
                    error_code="gemini_service_unavailable",
                )
            return {"success": True, "response": "First section note."}
        synthesis_attempted = True
        return {"success": True, "response": "Should not be reached."}

    monkeypatch.setattr(ai_client, "_ask_gemini_text", fake_ask)

    with pytest.raises(ai_client.AIClientError) as captured:
        ai_client._process_gemini_long_input(
            text="Document content:\n" + ("A meaningful paragraph. " * 100),
            system_prompt="Policy",
            session_id="ctx-failure",
            context=[],
            function_declarations=None,
        )

    assert captured.value.error_code == "gemini_chunk_processing_failed"
    assert "processed 1 of" in str(captured.value)
    assert "HTTP 503" in str(captured.value)
    assert synthesis_attempted is False


def test_max_tokens_text_answer_is_continued_before_success(monkeypatch):
    _configure_gemini(monkeypatch)
    monkeypatch.setattr(ai_client, "GEMINI_MAX_OUTPUT_CONTINUATIONS", 2)
    responses = [
        _candidate("The first part.", "MAX_TOKENS"),
        _candidate("The remaining part.", "STOP"),
    ]

    with patch.object(ai_client, "_request_gemini", side_effect=responses) as request:
        result = ai_client._ask_gemini_text(
            text="Explain the topic.",
            system_prompt="Be accurate.",
            session_id="continue-test",
            context=[],
        )

    assert result["success"] is True
    assert result["response"] == "The first part.\nThe remaining part."
    assert result["finish_reason"] == "STOP"
    assert request.call_count == 2


def test_max_tokens_native_tool_call_fails_closed(monkeypatch):
    _configure_gemini(monkeypatch)
    monkeypatch.setattr(ai_client, "GEMINI_MAX_OUTPUT_CONTINUATIONS", 1)
    tool_response = _candidate(
        finish_reason="MAX_TOKENS",
        function_call={"name": "revelaai_research", "args": {"query": "x"}},
    )

    with patch.object(ai_client, "_request_gemini", return_value=tool_response):
        with pytest.raises(ai_client.AIClientError) as captured:
            ai_client._ask_gemini_text(
                text="Research this.",
                system_prompt="Use tools only when needed.",
                session_id="tool-truncate-test",
                context=[],
                function_declarations=[{"name": "revelaai_research", "parameters": {"type": "object"}}],
            )

    assert captured.value.error_code in {
        "gemini_tool_call_truncated",
        "gemini_function_call_not_completed",
    }
    assert "not executed" in str(captured.value).lower() or "did not finish safely" in str(captured.value).lower()


def test_gemini_retries_transient_http_status_with_bounded_retry_after(monkeypatch):
    class FakeResponse:
        def __init__(self, status_code, data=None, retry_after=None):
            self.status_code = status_code
            self.ok = 200 <= status_code < 300
            self._data = data or {}
            self.headers = {"Retry-After": str(retry_after)} if retry_after is not None else {}

        def json(self):
            return self._data

    responses = [
        FakeResponse(503, {"error": {"message": "temporarily unavailable"}}, retry_after=0),
        FakeResponse(200, _candidate("Online again.")),
    ]
    sleeps = []

    monkeypatch.setattr(ai_client, "GEMINI_ENABLED", True)
    monkeypatch.setattr(ai_client, "GEMINI_API_KEY", "test-key")
    monkeypatch.setattr(ai_client, "GEMINI_TRANSIENT_RETRIES", 2)
    monkeypatch.setattr(ai_client, "GEMINI_RETRY_MAX_DELAY_SECONDS", 0.4)
    monkeypatch.setattr(ai_client, "get_gemini_headers", lambda: {"x-test": "1"})
    monkeypatch.setattr(ai_client.requests, "post", lambda *args, **kwargs: responses.pop(0))
    monkeypatch.setattr(ai_client.time, "sleep", sleeps.append)

    result = ai_client._request_gemini(
        model="gemini-test",
        messages=[{"role": "user", "content": "Hello"}],
    )

    assert ai_client._extract_gemini_response(result) == "Online again."
    assert sleeps == [0.1]


def test_output_truncation_is_never_marked_as_complete_after_retry_budget(monkeypatch):
    _configure_gemini(monkeypatch)
    monkeypatch.setattr(ai_client, "GEMINI_MAX_OUTPUT_CONTINUATIONS", 1)
    repeated_truncation = [
        _candidate("Partial start.", "MAX_TOKENS"),
        _candidate("Still incomplete.", "MAX_TOKENS"),
    ]

    with patch.object(ai_client, "_request_gemini", side_effect=repeated_truncation):
        with pytest.raises(ai_client.AIClientError) as captured:
            ai_client._ask_gemini_text(
                text="Write a large report.",
                system_prompt="Be exact.",
                session_id="output-limit-test",
                context=[],
            )

    assert captured.value.error_code == "gemini_output_incomplete"


def test_provider_token_rejection_triggers_adaptive_chunking_below_normal_threshold(monkeypatch):
    _configure_gemini(monkeypatch)
    monkeypatch.setattr(ai_client, "GEMINI_LONG_INPUT_CHUNK_CHARS", 24_000)
    monkeypatch.setattr(ai_client, "GEMINI_LONG_INPUT_MAX_CHUNKS", 12)
    monkeypatch.setattr(ai_client, "GEMINI_CONTEXT_TOKEN_BUDGET", 24_000)
    calls = {"count": 0}

    def fake_request(**kwargs):
        calls["count"] += 1
        messages = kwargs["messages"]
        latest_user = next(
            (item.get("content", "") for item in reversed(messages) if item.get("role") == "user"),
            "",
        )
        if calls["count"] == 1:
            raise ai_client.AIClientError(
                "Input token count exceeds the model limit.",
                provider="gemini",
                status_code=400,
                error_code="gemini_input_too_large",
            )
        if latest_user.startswith("LONG INPUT SECTION"):
            return _candidate("Evidence notes for this section.")
        return _candidate("Final answer after all sections.")

    monkeypatch.setattr(ai_client, "_request_gemini", fake_request)
    source = "Important source evidence with dates and figures. " * 100
    result = ai_client._ask_gemini_text(
        text="Document content:\n" + source,
        system_prompt="Preserve evidence and do not invent details.",
        session_id="adaptive-overflow-test",
        context=[],
    )

    assert result["success"] is True
    assert result["response"] == "Final answer after all sections."
    assert result["context_processing"]["strategy"] == "context_guard_map_reduce"
    assert result["context_processing"]["total_sections"] >= 2
    assert result["context_processing"]["completed_sections"] == result["context_processing"]["total_sections"]
