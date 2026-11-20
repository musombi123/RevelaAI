"""API tests for explicit Gemini-only selected-passage generation."""
import json

from fastapi.testclient import TestClient

from asgi import app
from fastapi.responses import JSONResponse
from fastapi_routes import humanizer as humanizer_routes

client = TestClient(app)


def _authenticate_user(_authorization):
    return "humanizer-test-user", None


def test_generate_uses_gemini_and_sends_only_selected_passage(monkeypatch):
    from ai import ai_client

    monkeypatch.setattr(humanizer_routes, "resolve_revelacode_user", _authenticate_user)
    captured = {}

    def fake_gemini(**kwargs):
        captured.update(kwargs)
        return {
            "success": True,
            "response": "A clearer version of the selected sentence.",
            "provider": "gemini",
            "model": "gemini-test",
            "fallback_used": False,
        }

    monkeypatch.setattr(ai_client, "ask_gemini", fake_gemini)
    selected = "This is the exact passage I want to improve."
    response = client.post(
        "/api/humanizer/generate",
        headers={"Authorization": "Bearer test-token"},
        json={"selected_text": selected, "style": "clear"},
    )

    assert response.status_code == 200
    body = response.json()["data"]
    assert body["provider"] == "gemini"
    assert body["model"] == "gemini-test"
    assert body["humanized_text"] == "A clearer version of the selected sentence."
    assert body["applied"] is False
    prompt_payload = json.loads(captured["text"])
    assert prompt_payload["selected_text"] == selected
    assert set(prompt_payload) == {"task", "style", "style_guidance", "selected_text"}
    assert "rewrite only the selected passage" in captured["system_prompt"].lower()


def test_generate_rejects_empty_selection_before_gemini(monkeypatch):
    from ai import ai_client

    monkeypatch.setattr(humanizer_routes, "resolve_revelacode_user", _authenticate_user)
    monkeypatch.setattr(
        ai_client,
        "ask_gemini",
        lambda **_kwargs: (_ for _ in ()).throw(AssertionError("Gemini must not be called")),
    )
    response = client.post(
        "/api/humanizer/generate",
        headers={"Authorization": "Bearer test-token"},
        json={"selected_text": "   "},
    )
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "INVALID_SELECTION"


def test_generate_does_not_fall_back_when_gemini_is_unavailable(monkeypatch):
    from ai import ai_client

    monkeypatch.setattr(humanizer_routes, "resolve_revelacode_user", _authenticate_user)
    monkeypatch.setattr(
        ai_client,
        "ask_gemini",
        lambda **_kwargs: {
            "success": False,
            "provider": "gemini",
            "error_code": "gemini_api_key_missing",
        },
    )
    response = client.post(
        "/api/humanizer/generate",
        headers={"Authorization": "Bearer test-token"},
        json={"selected_text": "Only this sentence.", "style": "natural"},
    )
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "GEMINI_UNAVAILABLE"
    assert "No alternate model was used" in response.json()["error"]["message"]


def test_generate_requires_authentication():
    response = client.post(
        "/api/humanizer/generate",
        json={"selected_text": "Only this sentence."},
    )
    assert response.status_code == 401


def test_generate_retries_when_gemini_returns_the_source_unchanged(monkeypatch):
    from ai import ai_client

    monkeypatch.setattr(humanizer_routes, "resolve_revelacode_user", _authenticate_user)
    selected = (
        "I have taken building things from scratch to an extreme. "
        "When I encounter a technology I do not understand, I want to learn "
        "how it works and whether I can build my own version."
    )
    rewritten = (
        "I tend to take building things from the ground up very seriously. "
        "When I meet an unfamiliar technology, I want to understand its inner "
        "workings and explore whether I can create my own implementation."
    )
    calls = []

    def fake_gemini(**kwargs):
        calls.append(kwargs)
        return {
            "success": True,
            "response": selected if len(calls) == 1 else rewritten,
            "provider": "gemini",
            "model": "gemini-test",
            "fallback_used": False,
        }

    monkeypatch.setattr(ai_client, "ask_gemini", fake_gemini)
    response = client.post(
        "/api/humanizer/generate",
        headers={"Authorization": "Bearer test-token"},
        json={"selected_text": selected, "style": "natural"},
    )

    assert response.status_code == 200
    body = response.json()["data"]
    assert len(calls) == 2
    assert body["humanized_text"] == rewritten
    assert body["rewrite_changed"] is True
    assert body["rewrite_attempts"] == 2
    assert body["rewrite_similarity"] < humanizer_routes.GEMINI_REWRITE_SIMILARITY_LIMIT
    assert body["applied"] is False
    # The same selected passage, not the rest of a document, is sent on retry.
    assert json.loads(calls[0]["text"])["selected_text"] == selected
    assert json.loads(calls[1]["text"])["selected_text"] == selected
    assert "previous attempt was too close" in calls[1]["system_prompt"].lower()


def test_generate_rejects_unchanged_text_after_retry(monkeypatch):
    from ai import ai_client

    monkeypatch.setattr(humanizer_routes, "resolve_revelacode_user", _authenticate_user)
    selected = "The same source passage must not be reported as a rewrite."
    calls = []

    def fake_gemini(**kwargs):
        calls.append(kwargs)
        return {
            "success": True,
            "response": selected,
            "provider": "gemini",
            "model": "gemini-test",
            "fallback_used": False,
        }

    monkeypatch.setattr(ai_client, "ask_gemini", fake_gemini)
    response = client.post(
        "/api/humanizer/generate",
        headers={"Authorization": "Bearer test-token"},
        json={"selected_text": selected, "style": "natural"},
    )

    assert response.status_code == 502
    assert response.json()["error"]["code"] == "NO_MEANINGFUL_REWRITE"
    assert len(calls) == 2
    assert "source text" not in response.json()["error"]["message"].lower() or "unchanged" in response.json()["error"]["message"].lower()
    assert "humanized_text" not in response.json().get("data", {})


def test_rewrite_similarity_ignores_whitespace_and_case_only_changes():
    assert humanizer_routes._rewrite_similarity(
        "A carefully written passage.",
        "  a   CAREFULLY written passage.  ",
    ) == 1.0


def test_rewrite_similarity_accepts_a_substantive_rewrite():
    assert humanizer_routes._rewrite_similarity(
        "I have taken building things from scratch to an extreme.",
        "I take the process of creating things from the ground up very seriously.",
    ) < humanizer_routes.GEMINI_REWRITE_SIMILARITY_LIMIT
