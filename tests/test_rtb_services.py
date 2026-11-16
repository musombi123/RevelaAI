"""Security and contract tests for first-party RTB service adapters."""
from types import SimpleNamespace
from unittest.mock import patch

from revelai.core import rtb_services


def test_backend_adapter_reports_missing_configuration_without_network(monkeypatch):
    monkeypatch.delenv("REVELACODE_BACKEND_URL", raising=False)
    result = rtb_services._probe_backend()
    assert result["id"] == "revelacode_backend"
    assert result["status"] == "not_configured"
    assert result["evidence"] == "not_configured"


def test_backend_adapter_rejects_non_https_and_paths(monkeypatch):
    monkeypatch.setenv("REVELACODE_BACKEND_URL", "http://example.com")
    assert rtb_services._validated_backend_health_url() == (None, "invalid_origin")
    monkeypatch.setenv("REVELACODE_BACKEND_URL", "https://example.com/admin")
    assert rtb_services._validated_backend_health_url() == (None, "invalid_origin")


def test_backend_adapter_rejects_private_dns(monkeypatch):
    monkeypatch.setenv("REVELACODE_BACKEND_URL", "https://internal.example")
    monkeypatch.setattr(
        rtb_services.socket,
        "getaddrinfo",
        lambda *args, **kwargs: [(None, None, None, None, ("10.0.0.8", 443))],
    )
    assert rtb_services._validated_backend_health_url() == (None, "non_public_address")


def test_backend_probe_reports_only_health_metadata(monkeypatch):
    monkeypatch.setenv("REVELACODE_BACKEND_URL", "https://backend.example")
    monkeypatch.setattr(
        rtb_services.socket,
        "getaddrinfo",
        lambda *args, **kwargs: [(None, None, None, None, ("8.8.8.8", 443))],
    )

    class Response:
        status = 200
        def __enter__(self): return self
        def __exit__(self, *args): return False
        def read(self, size): return b'{"status":"ok","secret":"never-return-this"}'

    monkeypatch.setattr(
        rtb_services,
        "build_opener",
        lambda *args: SimpleNamespace(open=lambda request, timeout: Response()),
    )
    result = rtb_services._probe_backend()
    assert result["status"] == "ok"
    assert result["evidence"] == "health_endpoint_confirmed"
    assert "secret" not in str(result)
    assert "backend.example" not in str(result)


def test_hubs_are_not_claimed_healthy_from_shared_backend(monkeypatch):
    monkeypatch.setattr(rtb_services, "_probe_backend", lambda: {
        "id": "revelacode_backend", "name": "RevelaCode Backend",
        "status": "ok", "evidence": "health_endpoint_confirmed",
    })
    monkeypatch.setattr(
        "services.runtime_config.get_active_text_provider", lambda: "gemini"
    )
    monkeypatch.setattr(
        "services.runtime_config.get_active_text_model", lambda: "gemini-test"
    )
    snapshot = rtb_services.ecosystem_health_snapshot()
    assert snapshot["status"] == "partial"
    assert all(
        hub["status"] == "not_independently_probed"
        for hub in snapshot["hub_coverage"]
    )
    assert snapshot["source_mutations"] is False
    assert snapshot["automatic_recovery"] is False
