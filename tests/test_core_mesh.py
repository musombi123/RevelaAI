import pytest

import ai.core_mesh as core_mesh


def _online_dashboard():
    return {
        "status": "online",
        "cores": {
            "zero": {"id": "USECT-ZERO", "status": "online", "reachable": True, "version": "test"},
            "one": {"id": "USECT-ONE", "status": "online", "reachable": True, "version": "test"},
            "two": {"id": "USECT-TWO", "status": "online", "reachable": True, "version": "test"},
        },
    }


def test_core_mesh_status_timeout_is_ten_seconds():
    assert core_mesh._TIMEOUT_SECONDS == 75.0


def test_normal_chat_does_not_trigger_core_health_fanout(monkeypatch):
    monkeypatch.setattr(core_mesh, "_cache_value", None)

    def fail_if_probed(*args, **kwargs):
        raise AssertionError("ordinary chat must not run live core probes")

    monkeypatch.setattr(core_mesh, "get_core_mesh_dashboard", fail_if_probed)
    result = core_mesh.orchestrator_core_context("Explain photosynthesis in simple terms.")

    assert result["selected_core"] == "orchestrator"
    assert result["mode"] == "not_applicable"
    assert result["mesh_status"] == "not_probed"
    assert result["cores"]["two"]["reachable"] is None
    assert result["safety"]["operation_executed"] is False
    assert result["safety"]["automatic_merge"] is False


def test_invention_request_routes_advisorially_to_genesis(monkeypatch):
    monkeypatch.setattr(core_mesh, "get_core_mesh_dashboard", lambda: _online_dashboard())

    result = core_mesh.orchestrator_core_context(
        "Create a tool that summarizes school documents.",
        domain="general",
        intent="engineering",
    )

    assert result["selected_core"] == "core-one"
    assert result["cores"]["one"]["reachable"] is True
    assert result["safety"]["operation_executed"] is False
    assert result["safety"]["human_approval_required"] is True


def test_improvement_request_routes_advisorially_to_infinite_mind(monkeypatch):
    monkeypatch.setattr(core_mesh, "get_core_mesh_dashboard", lambda: _online_dashboard())

    result = core_mesh.orchestrator_core_context(
        "Improve core performance by reducing repeated scans.",
        domain="general",
        intent="engineering",
    )

    assert result["selected_core"] == "core-two"
    assert result["cores"]["two"]["reachable"] is True
    assert result["safety"]["operation_executed"] is False
    assert result["safety"]["automatic_merge"] is False


def test_render_private_hostport_is_normalized_and_allowed(monkeypatch):
    monkeypatch.setenv("USECT_ZERO_BASE_URL", "usect-zero-core:10000")
    base = core_mesh._base_url("USECT_ZERO_BASE_URL", "")
    assert base == "http://usect-zero-core:10000"
    core_mesh._validate_base(base)


def test_render_external_https_url_is_used_without_manual_hostport(monkeypatch):
    monkeypatch.setenv("USECT_ZERO_URL", "https://usect-zero-core-free.onrender.com")
    base = core_mesh._base_url("USECT_ZERO_BASE_URL", "")
    assert base == "https://usect-zero-core-free.onrender.com"
    core_mesh._validate_base(base)


def test_invalid_hostport_is_not_normalized(monkeypatch):
    monkeypatch.setenv("USECT_ZERO_BASE_URL", "usect-zero-core/path")
    base = core_mesh._base_url("USECT_ZERO_BASE_URL", "")
    assert base == "usect-zero-core/path"
    with pytest.raises(core_mesh.CoreMeshError):
        core_mesh._validate_base(base)


def test_off_host_http_core_url_is_rejected():
    with pytest.raises(core_mesh.CoreMeshError) as error:
        core_mesh._validate_base("http://core-service.example.com")
    assert error.value.code == "core_service_tls_required"


def test_only_allowlisted_proposal_fields_are_returned():
    proposal = core_mesh._public_proposal({
        "id": "proposal-123",
        "tool_name": "school_doc_summary",
        "status": "await_merge",
        "source_code": "DO NOT FORWARD THIS",
        "admin_token": "never-return-this",
    })

    assert proposal["id"] == "proposal-123"
    assert proposal["human_approval_required"] is True
    assert proposal["automatic_execution"] is False
    assert proposal["automatic_merge"] is False
    assert "source_code" not in proposal
    assert "admin_token" not in proposal


def test_mind_diagnostic_reads_forward_the_server_side_service_token(monkeypatch):
    monkeypatch.setenv("USECT_ZERO_BASE_URL", "http://127.0.0.1:8780")
    monkeypatch.setenv("GENESIS_BASE_URL", "http://127.0.0.1:8781")
    monkeypatch.setenv("MIND_BASE_URL", "http://127.0.0.1:8782")
    monkeypatch.setenv("REVELAAI_CORE_SERVICE_TOKEN", "internal-mind-test")
    observed = {}

    def fake_safe_fetch(base, path, *, headers=None):
        observed[path] = dict(headers or {})
        if path == "/v1/genesis/registry/tools":
            return {"tools": []}
        return {"status": "ok"}

    monkeypatch.setattr(core_mesh, "_safe_fetch", fake_safe_fetch)
    core_mesh._dashboard_snapshot()

    assert observed["/v1/mind/health"] == {}
    assert observed["/v1/zero/status"] == {"X-RevelaAI-Service-Token": "internal-mind-test"}
    assert observed["/v1/mind/metrics"] == {"X-RevelaAI-Service-Token": "internal-mind-test"}
    assert observed["/v1/mind/evolutions"] == {"X-RevelaAI-Service-Token": "internal-mind-test"}
    assert observed["/v1/mind/learning"] == {"X-RevelaAI-Service-Token": "internal-mind-test"}


def test_mind_unavailable_is_explicit_and_normal_chat_stays_available(monkeypatch):
    monkeypatch.setattr(core_mesh, "_cache_value", None)

    def fake_safe_fetch(base, path, *, headers=None):
        if path == "/v1/mind/health":
            return {"status": "unavailable", "reachable": False, "reason": "connect_error"}
        return {"status": "ok", "reachable": True, "version": "test", "count": 0}

    monkeypatch.setattr(core_mesh, "_safe_fetch", fake_safe_fetch)
    snapshot = core_mesh._dashboard_snapshot()
    mind = snapshot["cores"]["two"]

    assert mind["status"] == "unavailable"
    assert mind["availability"] == "mind_unavailable"
    assert mind["reason"] == "mind_unavailable"
    assert "chat and the other cores remain available" in mind["availability_message"]
    assert snapshot["status"] == "degraded"

    # An ordinary chat prompt must not depend on the live Mind daemon.
    result = core_mesh.orchestrator_core_context("What is photosynthesis?")
    assert result["selected_core"] == "orchestrator"
    assert result["safety"]["operation_executed"] is False

def test_core_one_upgrade_routes_to_mind_with_explicit_core_one_target(monkeypatch):
    monkeypatch.setattr(core_mesh, "get_core_mesh_dashboard", lambda: _online_dashboard())

    result = core_mesh.orchestrator_core_context(
        "Upgrade Core-One to improve its tool reliability.",
        domain="programming",
        intent="engineering",
    )

    assert result["selected_core"] == "core-two"
    assert result["target_core"] == "core-one"
    assert result["operation_kind"] == "core_one_improvement_proposal"
    assert result["safety"]["operation_executed"] is False
    assert result["safety"]["target_mutation_performed"] is False
    assert result["safety"]["candidate_source_execution"] is False
    assert result["safety"]["human_approval_required"] is True
    assert result["safety"]["automatic_merge"] is False


def _valid_mind_foundry_candidate():
    return {
        "candidate_id": "candidate_school_summary_v2",
        "source_core": "core-one-foundry",
        "tool_name": "school_doc_summary",
        "objective": "Reduce false positives while preserving the output contract.",
        "baseline_version_hash": "a" * 64,
        "candidate_version_hash": "b" * 64,
        "source_sha256": "c" * 64,
        "risk_tier": 1,
        "sandbox_tested": True,
        "sandbox_evidence_ref": "evidence/core-one/candidate-school-summary-v2.json",
    }


def test_mind_foundry_candidate_bridge_forwards_metadata_only(monkeypatch):
    monkeypatch.setenv("MIND_BASE_URL", "http://127.0.0.1:8782")
    monkeypatch.setattr(core_mesh, "_upstream_headers", lambda **kwargs: {"X-RevelaAI-Service-Token": "internal-test"})
    seen = {}

    def fake_request(base, path, **kwargs):
        seen.update({"base": base, "path": path, **kwargs})
        return {
            "status": "hold",
            "candidate_id": "candidate_school_summary_v2",
            "tool_name": "school_doc_summary",
            "candidate_version_hash": "b" * 64,
            "source_sha256": "c" * 64,
            "guardian_passed": True,
            "core_one_guardian_passed": True,
            "scored": False,
            "score": 0.0,
            "canary": {"decision": "hold"},
            "production_verified": False,
            "automatic_merge": False,
            "promotion_executed": False,
            "rollback_executed": False,
        }

    monkeypatch.setattr(core_mesh, "_request_json", fake_request)
    result = core_mesh.score_mind_foundry_candidate(_valid_mind_foundry_candidate())

    assert seen["path"] == "/v1/mind/candidates"
    assert seen["method"] == "POST"
    assert seen["payload"]["source_core"] == "core-one-foundry"
    assert "source_code" not in seen["payload"]
    assert "candidate_source" not in seen["payload"]
    assert result["target_core"] == "core-one"
    assert result["assessment_only"] is True
    assert result["human_approval_required"] is True
    assert result["automatic_merge"] is False
    assert result["promotion_executed"] is False
    assert result["rollback_executed"] is False
    assert result["status"] == "hold"


def test_mind_foundry_candidate_bridge_rejects_source_code_and_bad_hash(monkeypatch):
    candidate = _valid_mind_foundry_candidate()
    candidate["source_code"] = "package main"

    with pytest.raises(core_mesh.CoreMeshError) as error:
        core_mesh.score_mind_foundry_candidate(candidate)
    assert error.value.code == "invalid_mind_candidate"

    candidate = _valid_mind_foundry_candidate()
    candidate["source_sha256"] = "not-a-hash"
    with pytest.raises(core_mesh.CoreMeshError) as error:
        core_mesh.score_mind_foundry_candidate(candidate)
    assert error.value.code == "invalid_mind_candidate"

def test_mind_evolution_proposal_is_explicitly_targeted_at_core_one(monkeypatch):
    monkeypatch.setenv("MIND_BASE_URL", "http://127.0.0.1:8782")
    monkeypatch.setattr(core_mesh, "_upstream_headers", lambda **kwargs: {"X-RevelaAI-Service-Token": "internal-test"})
    monkeypatch.setattr(
        core_mesh,
        "_request_json",
        lambda *args, **kwargs: {
            "status": "await_merge",
            "version": "v1-test",
            "tool_name": "school_doc_summary",
            "selected_mutation": "bounded-input-guard",
            "await_merge_path": "core-two/evolutions/v1-test/AWAIT_MERGE.md",
        },
    )

    result = core_mesh.propose_mind_evolution(
        "Improve Core-One tool reliability using reviewed evidence.",
        "school_doc_summary",
    )

    assert result["target_core"] == "core-one"
    assert result["operation_kind"] == "core_one_improvement_proposal"
    assert result["target_modified"] is False
    assert result["human_approval_required"] is True
    assert result["automatic_merge"] is False
    assert result["automatic_execution"] is False

def test_live_brain_prompt_receives_mind_to_core_one_target_and_safety_rules():
    from services.ai_service import build_grounded_system_prompt

    prompt = build_grounded_system_prompt(
        "BASE PROMPT",
        {
            "core_mesh": {
                "selected_core": "core-two",
                "target_core": "core-one",
                "operation_kind": "core_one_improvement_proposal",
                "route_reason": "Infinite Mind stages Core-One improvements for review.",
                "mesh_status": "online",
                "cores": {},
            }
        },
    )

    assert "- Selected core: core-two" in prompt
    assert "- Target core: core-one" in prompt
    assert "- Operation kind: core_one_improvement_proposal" in prompt
    assert "must not edit Core-One" in prompt
    assert "never forward candidate source code or secrets" in prompt
    assert "Never claim an invention, mutation, repair, deployment, or merge occurred" in prompt


def test_core_mesh_operator_allowlist_uses_exact_user_ids(monkeypatch):
    monkeypatch.setenv("CORE_MESH_ADMIN_USER_IDS", "operator-1, operator-2")
    monkeypatch.delenv("META_ENGINEER_ADMIN_USER_IDS", raising=False)

    assert core_mesh.core_mesh_operator_allowed("operator-1") is True
    assert core_mesh.core_mesh_operator_allowed("operator-2") is True
    assert core_mesh.core_mesh_operator_allowed("operator-2x") is False
    assert core_mesh.core_mesh_operator_allowed("") is False



def _mesh_probe_payloads(registry):
    def fake_safe_fetch(_base, path, *, headers=None):
        if path == "/v1/genesis/health":
            return {"status": "ok", "signing_key_configured": True}
        if path == "/v1/genesis/status":
            return {"status": "ok", "guardian": {"ready": True}}
        if path == "/v1/genesis/tools":
            return {"status": "ok", "count": 0, "tools": []}
        if path == "/v1/genesis/registry/tools":
            return registry
        if path in {"/v1/health", "/v1/mind/health"}:
            return {"status": "ok", "reachable": True}
        if path in {"/v1/zero/status", "/v1/mind/metrics", "/v1/mind/evolutions", "/v1/mind/learning"}:
            return {"status": "ok", "reachable": True}
        raise AssertionError(f"Unexpected Core Mesh probe: {path}")

    return fake_safe_fetch


def test_genesis_registry_failure_reports_active_tool_count_as_unknown(monkeypatch):
    monkeypatch.setattr(core_mesh, "_safe_fetch", _mesh_probe_payloads({
        "status": "unavailable",
        "reachable": False,
        "reason": "upstream_http_503",
    }))

    snapshot = core_mesh._dashboard_snapshot()
    genesis = snapshot["cores"]["one"]
    configuration = snapshot["configuration"]

    assert genesis["signed_tool_registry_available"] is False
    assert genesis["signed_tool_registry_ready"] is False
    assert genesis["signed_tool_registry_status"] == "unavailable"
    assert genesis["signed_tool_registry_failure_reason"] == "upstream_http_503"
    assert genesis["active_signed_tools_count"] is None
    assert configuration["active_signed_tools_count"] is None
    assert configuration["genesis_signed_tools_ready_to_dispatch"] is False


def test_reachable_empty_genesis_registry_reports_zero_not_unknown(monkeypatch):
    monkeypatch.setattr(core_mesh, "_safe_fetch", _mesh_probe_payloads({
        "tools": [],
        "count": 0,
    }))

    snapshot = core_mesh._dashboard_snapshot()
    genesis = snapshot["cores"]["one"]

    assert genesis["signed_tool_registry_available"] is True
    assert genesis["signed_tool_registry_ready"] is True
    assert genesis["signed_tool_registry_status"] == "ready"
    assert genesis["active_signed_tools_count"] == 0
    assert snapshot["configuration"]["active_signed_tools_count"] == 0
    assert snapshot["configuration"]["genesis_signed_tools_ready_to_dispatch"] is False


def test_reachable_registry_with_one_active_signed_tool_reports_dispatch_readiness(monkeypatch):
    monkeypatch.setenv("GENESIS_ORCHESTRATOR_TOOLS_ENABLED", "true")
    monkeypatch.setattr(core_mesh, "_safe_fetch", _mesh_probe_payloads({
        "tools": [
            {"name": "sample_tool", "active": True},
            {"name": "inactive_tool", "active": False},
        ],
        "count": 2,
    }))

    snapshot = core_mesh._dashboard_snapshot()
    genesis = snapshot["cores"]["one"]

    assert genesis["signed_tool_registry_ready"] is True
    assert genesis["active_signed_tools_count"] == 1
    assert snapshot["configuration"]["genesis_signed_tools_ready_to_dispatch"] is True


def test_zero_catalogue_is_registered_and_dispatcher_readiness_uses_live_core_and_brain_credential(monkeypatch):
    monkeypatch.setenv("REVELAAI_CORE_SERVICE_TOKEN", "scoped-brain-test-token")
    monkeypatch.setattr(core_mesh, "_safe_fetch", _mesh_probe_payloads({"tools": [], "count": 0}))

    snapshot = core_mesh._dashboard_snapshot()
    configuration = snapshot["configuration"]

    assert configuration["zero_enabled"] is True
    assert configuration["zero_gateway_dispatcher_enabled"] is True
    assert configuration["zero_tool_dispatcher_ready"] is True
    assert configuration["zero_catalogue_tool_count"] == 9
    assert configuration["zero_read_only_tool_count"] == 4
    assert configuration["zero_action_tool_count"] == 5


def test_zero_dispatcher_is_not_reported_ready_when_core_health_is_unavailable(monkeypatch):
    monkeypatch.setenv("REVELAAI_CORE_SERVICE_TOKEN", "scoped-brain-test-token")

    def fake_safe_fetch(_base, path, *, headers=None):
        if path == "/v1/health":
            return {"status": "unavailable", "reachable": False, "reason": "core_service_unreachable"}
        return _mesh_probe_payloads({"tools": [], "count": 0})("ignored", path, headers=headers)

    monkeypatch.setattr(core_mesh, "_safe_fetch", fake_safe_fetch)
    snapshot = core_mesh._dashboard_snapshot()
    configuration = snapshot["configuration"]

    assert configuration["zero_gateway_dispatcher_enabled"] is True
    assert configuration["zero_tool_dispatcher_ready"] is False
    assert snapshot["cores"]["zero"]["reachable"] is False
