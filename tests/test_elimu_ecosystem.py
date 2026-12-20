from __future__ import annotations

from ai.ecosystem.client import EcosystemClient
from ai.ecosystem.elimu import ElimuProvider


def test_elimu_client_routes_operations_to_internal_gateway():
    client = EcosystemClient(backend_url="http://backend.internal", service_key="test-key")
    captured = {}

    def fake_post(path, payload):
        captured["path"] = path
        captured["payload"] = payload
        return {"status": "success", "data": {"items": [], "read_only": True}}

    client._post = fake_post
    result = client.run_operation(
        domain="elimu",
        operation="search_students",
        user_id="user-1",
        payload={"school_id": "school-1"},
    )

    assert captured["path"] == "/api/ai/elimu/intelligence"
    assert captured["payload"]["user_id"] == "user-1"
    assert captured["payload"]["payload"]["school_id"] == "school-1"
    assert result["read_only"] is True


def test_elimu_provider_forwards_student_search_to_client(monkeypatch):
    captured = {}
    def fake_run_operation(**kwargs):
        captured.update(kwargs)
        return {"items": [], "read_only": True}

    monkeypatch.setattr("ai.ecosystem.client.run_operation", fake_run_operation)
    result = ElimuProvider().search_students(
        user_id="user-1",
        school_id="school-1",
        query="Amina",
        class_id="class-2",
        page=2,
        page_size=20,
    )

    assert captured["domain"] == "elimu"
    assert captured["operation"] == "search_students"
    assert captured["user_id"] == "user-1"
    assert captured["payload"]["school_id"] == "school-1"
    assert captured["payload"]["q"] == "Amina"
    assert captured["payload"]["class_id"] == "class-2"
    assert captured["payload"]["page"] == 2
    assert captured["payload"]["page_size"] == 20
    assert result["read_only"] is True
