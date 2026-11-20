from __future__ import annotations

from core_lifecycle import service


def test_research_flags_and_lease_policy_are_bounded():
    assert service.RESEARCH_MODE is True
    assert service.PRODUCTION_MODE is False
    assert service.LIFETIME_DAYS == 30
    assert service.WARNINGS == {
        25: "5 days to sync",
        27: "3 days left",
        29: "1 day left, sync now or keys will be wiped",
    }


def test_hub_tool_scope_is_restricted():
    assert service.HUB_TOOLS["shamba"] == {"shamba"}
    assert service.HUB_TOOLS["elimu"] == {"elimu"}
    assert service.HUB_TOOLS["free"] == set()


def test_inheritance_filter_keeps_only_defensive_pattern_fields():
    clean = {
        "pattern_id": "p-001",
        "attack_type": "sql_injection",
        "block_method": "parameterized_queries",
        "tool_born": "sql_guard_v1",
        "generation": 1,
    }
    private = {
        "pattern_id": "p-002",
        "attack_type": "credential_attack",
        "block_method": "mfa",
        "password": "must-not-inherit",
        "generation": 1,
    }
    assert service._safe_memory([clean, private]) == [clean]


def test_memory_filter_rejects_personal_data_key_variants():
    item = {
        "pattern_id": "p-003",
        "attack_type": "auth_bruteforce",
        "block_method": "rate_limit",
        "user_private_data": "private",
        "generation": 1,
    }
    assert service._safe_memory([item]) == []


def test_no_fake_metrics_are_seeded():
    import json
    from pathlib import Path

    payload = json.loads((Path(__file__).parent / "research_metrics.json").read_text(encoding="utf-8"))
    assert payload["status"] == "not_run"
    assert payload["generations"] == []
    assert payload["summary"]["attacks_faced"] is None
    assert payload["summary"]["attacks_blocked"] is None
    assert payload["summary"]["offline_days"] is None
