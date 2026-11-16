"""Security and contract tests for first-party RTB service adapters."""
from types import SimpleNamespace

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
        rtb_services.socket, "getaddrinfo",
        lambda *args, **kwargs: [(None, None, None, None, ("10.0.0.8", 443))],
    )
    assert rtb_services._validated_backend_health_url() == (None, "non_public_address")


def test_root_backend_probe_accepts_actual_ok_contract_and_hides_payload(monkeypatch):
    monkeypatch.setenv("REVELACODE_BACKEND_URL", "https://backend.example")
    monkeypatch.setattr(
        rtb_services.socket, "getaddrinfo",
        lambda *args, **kwargs: [(None, None, None, None, ("8.8.8.8", 443))],
    )

    class Response:
        status = 200
        def __enter__(self): return self
        def __exit__(self, *args): return False
        def read(self, size): return b'{"ok":true,"mongo_connected":true,"secret":"never-return-this"}'

    monkeypatch.setattr(
        rtb_services, "build_opener",
        lambda *args: SimpleNamespace(open=lambda request, timeout: Response()),
    )
    result = rtb_services._probe_backend()
    assert result["status"] == "ok"
    assert result["evidence"] == "health_endpoint_confirmed"
    assert "secret" not in str(result)
    assert "backend.example" not in str(result)



def test_root_backend_probe_flags_disconnected_mongo(monkeypatch):
    monkeypatch.setenv("REVELACODE_BACKEND_URL", "https://backend.example")
    monkeypatch.setattr(
        rtb_services.socket, "getaddrinfo",
        lambda *args, **kwargs: [(None, None, None, None, ("8.8.8.8", 443))],
    )

    class Response:
        status = 200
        def __enter__(self): return self
        def __exit__(self, *args): return False
        def read(self, size): return b'{"ok":true,"mongo_connected":false}'

    monkeypatch.setattr(
        rtb_services, "build_opener",
        lambda *args: SimpleNamespace(open=lambda request, timeout: Response()),
    )
    result = rtb_services._probe_backend()
    assert result["status"] == "degraded"
    assert result["evidence"] == "backend_database_unavailable"



def test_hub_probe_requires_expected_hub_identity(monkeypatch):
    class Response:
        status = 200
        def __enter__(self): return self
        def __exit__(self, *args): return False
        def read(self, size):
            return b'{"success":true,"data":{"hub":"elimu","status":"online","version":"4.0"}}'

    monkeypatch.setattr(
        rtb_services, "build_opener",
        lambda *args: SimpleNamespace(open=lambda request, timeout: Response()),
    )
    spec = rtb_services.HUB_ENDPOINTS[0]
    result = rtb_services._probe_hub(spec, "https://backend.example", None)
    assert result["status"] == "ok"
    assert result["evidence"] == "health_endpoint_confirmed"
    assert result["version"] == "4.0"

    wrong = ("elimu", "Elimu Hub", "/api/jumuiya/elimu/health", "shamba", None)
    mismatch = rtb_services._probe_hub(wrong, "https://backend.example", None)
    assert mismatch["status"] == "degraded"
    assert mismatch["evidence"] == "health_identity_mismatch"


def test_registered_hub_health_paths_are_explicit_and_distinct():
    paths = [item[2] for item in rtb_services.HUB_ENDPOINTS]
    assert paths == [
        "/api/jumuiya/elimu/health",
        "/api/jumuiya/shamba/health",
        "/api/jumuiya/biashara/health",
        "/api/jumuiya/community/health",
        "/api/jumuiya/faith/missionpulse/health",
    ]
    assert len(paths) == len(set(paths))


def test_ecosystem_snapshot_reports_each_hub_independently(monkeypatch):
    monkeypatch.setattr(rtb_services, "_validated_backend_origin", lambda: ("https://backend.example", None))
    monkeypatch.setattr(
        rtb_services, "_probe_backend",
        lambda *args: {"id": "revelacode_backend", "name": "RevelaCode Backend",
                       "status": "ok", "evidence": "health_endpoint_confirmed", "probe": "GET /health"},
    )
    monkeypatch.setattr(
        rtb_services, "_probe_hub",
        lambda spec, origin, reason: {
            "id": spec[0], "name": spec[1],
            "status": "ok" if spec[0] != "faith" else "degraded",
            "evidence": "health_endpoint_confirmed" if spec[0] != "faith" else "http_error",
            "probe": "GET " + spec[2],
        },
    )
    monkeypatch.setattr("services.runtime_config.get_active_text_provider", lambda: "gemini")
    monkeypatch.setattr("services.runtime_config.get_active_text_model", lambda: "gemini-test")
    snapshot = rtb_services.ecosystem_health_snapshot()
    assert snapshot["status"] == "degraded"
    assert snapshot["summary"]["hubs_online"] == 4
    assert snapshot["summary"]["hubs_total"] == 5
    assert {hub["id"] for hub in snapshot["hub_coverage"]} == {
        "elimu", "shamba", "biashara", "jumuiya", "faith"
    }
    assert snapshot["source_mutations"] is False
    assert snapshot["automatic_recovery"] is False
