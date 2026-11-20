import pytest

from ai import ai_client


def test_request_gemini_sets_any_and_restricts_allowed_native_function(monkeypatch):
    captured = {}

    class Response:
        ok = True
        status_code = 200
        headers = {}

        @staticmethod
        def json():
            return {"candidates": [{"content": {"parts": [{"functionCall": {"name": "revelaai_export_artifact", "args": {"format": "pptx"}}}]}}]}

    def fake_post(url, **kwargs):
        captured["url"] = url
        captured["payload"] = kwargs["json"]
        return Response()

    monkeypatch.setattr(ai_client, "GEMINI_ENABLED", True)
    monkeypatch.setattr(ai_client, "GEMINI_API_KEY", "test-key")
    monkeypatch.setattr(ai_client, "get_gemini_headers", lambda: {"x-test": "1"})
    monkeypatch.setattr(ai_client, "_messages_to_gemini_contents", lambda messages: (None, [{"role": "user", "parts": [{"text": "Create a deck"}]}]))
    monkeypatch.setattr(ai_client.requests, "post", fake_post)

    declarations = [{
        "name": "revelaai_export_artifact",
        "description": "Create a real file",
        "parameters": {"type": "object", "properties": {"format": {"type": "string"}}},
    }, {
        "name": "revelaai_create_zip",
        "description": "Create a ZIP",
        "parameters": {"type": "object", "properties": {"title": {"type": "string"}}},
    }]
    ai_client._request_gemini(
        model="gemini-test",
        messages=[{"role": "user", "content": "Create a deck"}],
        function_declarations=declarations,
        function_calling_mode="ANY",
        allowed_function_names=["revelaai_export_artifact"],
    )

    config = captured["payload"]["toolConfig"]["functionCallingConfig"]
    assert config["mode"] == "ANY"
    assert config["allowedFunctionNames"] == ["revelaai_export_artifact"]
    assert len(captured["payload"]["tools"][0]["functionDeclarations"]) == 2


def test_required_native_call_never_degrades_to_a_text_disclaimer(monkeypatch):
    monkeypatch.setattr(ai_client, "GEMINI_ENABLED", True)
    monkeypatch.setattr(ai_client, "GEMINI_API_KEY", "test-key")
    monkeypatch.setattr(ai_client, "GEMINI_MODEL", "gemini-test")
    monkeypatch.setattr(ai_client, "GEMINI_FALLBACK_MODEL", "")
    monkeypatch.setattr(ai_client, "GEMINI_LONG_INPUT_CHUNK_CHARS", 100000)
    monkeypatch.setattr(ai_client, "build_messages", lambda **kwargs: [{"role": "user", "content": kwargs["text"]}])
    monkeypatch.setattr(ai_client, "compact_messages", lambda messages, **kwargs: (messages, {"estimated_tokens": 1}))
    monkeypatch.setattr(ai_client, "_request_gemini", lambda **kwargs: {
        "candidates": [{"content": {"parts": [{"text": "I cannot create PowerPoint files."}]}, "finishReason": "STOP"}]
    })

    with pytest.raises(ai_client.AIClientError) as exc:
        ai_client._ask_gemini_text(
            text="Please create a PowerPoint",
            function_declarations=[{
                "name": "revelaai_export_artifact",
                "description": "Create files",
                "parameters": {"type": "object", "properties": {}},
            }],
            function_calling_mode="ANY",
            allowed_function_names=["revelaai_export_artifact"],
        )

    assert exc.value.error_code == "gemini_required_tool_not_called"
