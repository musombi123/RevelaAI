"""Regression tests for the bounded Revela RTB control plane."""
from unittest.mock import patch

import pytest

from revelai.core import rtb


def test_policy_never_enables_unattended_mutation_or_deployment(monkeypatch):
    monkeypatch.setenv("REVELAAI_RTB_AUTONOMY_LEVEL", "5")
    policy = rtb.autonomy_policy()
    assert policy["current_level"] == 5
    assert policy["automatic_execution_enabled"] is False
    assert policy["automatic_deployment_enabled"] is False
    assert policy["automatic_source_mutation_enabled"] is False
    assert "security_policy_changes" in policy["human_approval_required_for"]


def test_diagnostics_are_read_only_and_do_not_expose_secret_values(monkeypatch):
    monkeypatch.setenv("MONGO_URI", "mongodb://secret-value")
    monkeypatch.setenv("GEMINI_API_KEY", "secret-api-key")
    result = rtb.run_diagnostics()
    assert result["side_effects"] is False
    assert result["source_mutations"] is False
    assert result["external_network_calls"] is False
    assert "secret-value" not in str(result)
    assert "secret-api-key" not in str(result)
    config = next(item for item in result["checks"] if item["id"] == "configuration_presence")
    assert config["present"]["MONGO_URI"] is True


def test_cycle_audit_is_minimized(monkeypatch):
    fake = type("FakeCollection", (), {"insert_one": lambda self, row: setattr(self, "row", row)})()
    monkeypatch.setattr(rtb, "collection", lambda name: fake)
    cycle = {"cycle_id": "RTB-123", "status": "ok", "findings": [], "prompt": "private"}
    result = rtb.record_cycle(cycle, "operator-1")
    assert result["recorded"] is True
    assert fake.row["cycle_id"] == "RTB-123"
    assert "prompt" not in fake.row
    assert "operator-1" in fake.row["actor"]


def test_upgrade_proposals_are_non_executable_and_validated(monkeypatch):
    fake = type("FakeCollection", (), {"insert_one": lambda self, row: setattr(self, "row", row)})()
    monkeypatch.setattr(rtb, "collection", lambda name: fake)
    result = rtb.create_upgrade_proposal("Improve cache", "Measure cache hit rate and propose safe tuning.", "operator-1")
    assert result["status"] == "awaiting_human_review"
    assert result["automatic_execution"] is False
    assert result["automatic_merge"] is False
    assert result["automatic_deployment"] is False
    assert "operator-1" not in result
    with pytest.raises(ValueError):
        rtb.create_upgrade_proposal("", "description", "operator-1")

def test_autonomy_level_is_clamped_to_supported_range(monkeypatch):
    monkeypatch.setenv("REVELAAI_RTB_AUTONOMY_LEVEL", "999")
    assert rtb.autonomy_policy()["current_level"] == 5
    monkeypatch.setenv("REVELAAI_RTB_AUTONOMY_LEVEL", "-3")
    assert rtb.autonomy_policy()["current_level"] == 0


def test_scheduler_interval_is_bounded(monkeypatch):
    from revelai.core.rtb_scheduler import _interval_seconds
    monkeypatch.setenv("REVELAAI_RTB_INTERVAL_SECONDS", "1")
    assert _interval_seconds() == 60
    monkeypatch.setenv("REVELAAI_RTB_INTERVAL_SECONDS", "99999")
    assert _interval_seconds() == 3600


def test_service_health_snapshot_uses_existing_core_mesh_adapter(monkeypatch):
    from revelai.core import rtb
    monkeypatch.setattr("ai.core_mesh.get_core_mesh_configuration_health", lambda: {
        "checked_at": "2026-11-16T12:00:00+00:00", "secrets_returned": False,
        "core_probes": {
            "zero": {"configured": True, "reachable": True, "message": "ZERO answered."},
            "genesis": {"configured": True, "reachable": False, "reason": "upstream_http_401", "message": "Genesis rejected credential."},
            "mind": {"configured": False, "reachable": False, "reason": "core_service_not_configured", "message": "Mind URL missing."},
        },
    })
    snapshot = rtb.service_health_snapshot()
    assert snapshot["summary"] == {"online": 1, "total": 3}
    assert snapshot["status"] == "degraded"
    assert snapshot["services"][0]["status"] == "online"
    assert snapshot["services"][1]["reason"] == "upstream_http_401"
    assert snapshot["services"][2]["configured"] is False
    assert snapshot["secrets_returned"] is True
    assert snapshot["automatic_actions"] is False


def test_service_health_snapshot_never_returns_credentials(monkeypatch):
    from revelai.core import rtb
    monkeypatch.setattr("ai.core_mesh.get_core_mesh_configuration_health", lambda: {
        "core_probes": {"zero": {"reachable": False, "message": "Unavailable."}},
    })
    snapshot = rtb.service_health_snapshot()
    assert "token" not in str(snapshot).lower()
    assert snapshot["network_probe"] is True
    assert snapshot["automatic_actions"] is False
def test_service_health_snapshot_uses_existing_core_mesh_adapter(monkeypatch):
    from revelai.core import rtb
    monkeypatch.setattr("ai.core_mesh.get_core_mesh_configuration_health", lambda: {
        "checked_at": "2026-11-16T12:00:00+00:00", "secrets_returned": False,
        "core_probes": {
            "zero": {"configured": True, "reachable": True, "message": "ZERO answered."},
            "genesis": {"configured": True, "reachable": False, "reason": "upstream_http_401", "message": "Genesis rejected credential."},
            "mind": {"configured": False, "reachable": False, "reason": "core_service_not_configured", "message": "Mind URL missing."},
        },
    })
    snapshot = rtb.service_health_snapshot()
    assert snapshot["summary"] == {"online": 1, "total": 3}
    assert snapshot["status"] == "degraded"
    assert snapshot["services"][0]["status"] == "online"
    assert snapshot["services"][1]["reason"] == "upstream_http_401"
    assert snapshot["services"][2]["configured"] is False
    assert snapshot["secrets_returned"] is True
    assert snapshot["automatic_actions"] is False


def test_service_health_snapshot_never_returns_credentials(monkeypatch):
    from revelai.core import rtb
    monkeypatch.setattr("ai.core_mesh.get_core_mesh_configuration_health", lambda: {
        "core_probes": {"zero": {"reachable": False, "message": "Unavailable."}},
    })
    snapshot = rtb.service_health_snapshot()
    assert "token" not in str(snapshot).lower()
    assert snapshot["network_probe"] is True
    assert snapshot["automatic_actions"] is False