from __future__ import annotations

import json

from ai import tool_registry


def _manifest(*, risk_tier: int = 0, network: bool = False, hardware: bool = False) -> dict:
    return {
        "schema_version": "genesis.tool-manifest.v1",
        "name": "safe_tool",
        "version": "1.0.0",
        "language": "go",
        "entrypoint": "code.go",
        "input_schema": tool_registry._RUNTIME_INPUT_SCHEMA,
        "output_schema": tool_registry._RUNTIME_OUTPUT_SCHEMA,
        "risk_tier": risk_tier,
        "permissions": {
            "network": network,
            "filesystem": False,
            "secrets": False,
            "hardware": hardware,
        },
        "timeout_ms": 10000,
        "memory_bytes": 134217728,
    }


def _active_item(manifest: dict) -> dict:
    return {
        "name": manifest["name"],
        "version": manifest["version"],
        "artifact_hash": "a" * 64,
        "active": True,
        "manifest": manifest,
    }


def test_gemini_declarations_include_only_valid_active_tool_contracts():
    valid = _active_item(_manifest())
    invalid = _active_item(_manifest(risk_tier=0, network=True))
    declarations = tool_registry.gemini_function_declarations([valid, invalid])
    assert len(declarations) == 1
    assert declarations[0]["name"] == "genesis_safe_tool"
    assert declarations[0]["parameters"]["type"] == "object"


def test_prompt_catalog_is_provider_neutral_and_not_executable():
    catalog = json.loads(tool_registry.prompt_based_tool_catalog([_active_item(_manifest())]))
    assert catalog[0]["function"] == "genesis_safe_tool"
    assert "never claim execution" in catalog[0]["description"]


def test_registry_uses_shared_local_core_default_without_a_tool_url_setting(monkeypatch):
    for name in (
        "GENESIS_BASE_URL",
        "RENDER",
        "ENVIRONMENT",
        "RENDER_SERVICE_ID",
        "RENDER_EXTERNAL_URL",
        "K_SERVICE",
        "DYNO",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("REVELAAI_CORE_SERVICE_TOKEN", "test-token")

    base, headers = tool_registry._configuration()

    assert base == "http://127.0.0.1:8781"
    assert headers["X-RevelaAI-Service-Token"] == "test-token"


def test_registry_unavailable_does_not_return_empty_success(monkeypatch):
    monkeypatch.setenv("RENDER", "true")
    monkeypatch.delenv("GENESIS_BASE_URL", raising=False)
    monkeypatch.setenv("REVELAAI_CORE_SERVICE_TOKEN", "test-token")
    try:
        tool_registry.list_active_tools()
    except tool_registry.GenesisToolRegistryError as exc:
        assert exc.code == "genesis_unavailable"
        assert exc.status_code == 503
    else:
        raise AssertionError("missing production Genesis service binding must be explicit")


def test_execution_is_delegated_to_genesis_and_bounds_arguments(monkeypatch):
    monkeypatch.setenv("GENESIS_BASE_URL", "https://genesis.example.invalid")
    monkeypatch.setenv("REVELAAI_CORE_SERVICE_TOKEN", "test-token")
    seen = {}

    def fake_request(path, *, method="GET", payload=None):
        seen.update(path=path, method=method, payload=payload)
        return {"status": "success", "result": {"status": "proposal_only"}}

    monkeypatch.setattr(tool_registry, "_request", fake_request)
    result = tool_registry.execute_active_tool(
        "safe_tool", "1.0.0", "a" * 64, {"action": "plan"}
    )
    assert result["status"] == "success"
    assert seen["method"] == "POST"
    assert seen["path"].endswith("/invoke")
    assert seen["payload"]["arguments"] == {"action": "plan"}


def test_execution_rejects_oversized_arguments_before_network(monkeypatch):
    monkeypatch.setenv("GENESIS_BASE_URL", "https://genesis.example.invalid")
    monkeypatch.setenv("REVELAAI_CORE_SERVICE_TOKEN", "test-token")
    monkeypatch.setattr(
        tool_registry,
        "_request",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("network must not be called")),
    )
    try:
        tool_registry.execute_active_tool(
            "safe_tool", "1.0.0", "a" * 64, {"action": "x", "data": "x" * 70000}
        )
    except tool_registry.GenesisToolRegistryError as exc:
        assert exc.code == "tool_arguments_too_large"
    else:
        raise AssertionError("oversized arguments must be rejected")


def test_provider_context_selects_native_gemini_or_prompt_based_fallback():
    active = _active_item(_manifest())
    gemini = tool_registry.provider_tool_context("gemini", [active])
    assert gemini["mode"] == "native_function_declarations"
    assert gemini["provider"] == "gemini"
    assert gemini["function_declarations"][0]["name"] == "genesis_safe_tool"

    for provider in ("hf", "mvi"):
        result = tool_registry.provider_tool_context(provider, [active])
        assert result["mode"] == "prompt_based"
        assert result["provider"] == provider
        assert "genesis_safe_tool" in result["tool_catalog"]


def test_tier2_confirmation_is_forwarded_as_owner_approved_one_use_request(monkeypatch):
    monkeypatch.setenv("GENESIS_BASE_URL", "https://genesis.example.invalid")
    monkeypatch.setenv("REVELAAI_CORE_SERVICE_TOKEN", "test-token")
    seen = {}

    def fake_request(path, *, method="GET", payload=None, extra_headers=None, timeout=8.0):
        seen.update(path=path, method=method, payload=payload, headers=extra_headers, timeout=timeout)
        return {
            "status": "confirmed",
            "confirmation_token": "b" * 64,
            "artifact_hash": "a" * 64,
        }

    monkeypatch.setattr(tool_registry, "_request", fake_request)
    result = tool_registry.confirm_tier2_action(
        "safe_tool",
        "1.0.0",
        "a" * 64,
        {"action": "inspect", "consent": True},
        actor_user_id="owner-user-1",
    )
    assert result["status"] == "confirmed"
    assert seen["path"].endswith("/confirm")
    assert seen["method"] == "POST"
    assert seen["payload"] == {"arguments": {"action": "inspect", "consent": True}}
    assert seen["headers"] == {
        "X-RevelaAI-Actor-ID": "owner-user-1",
        "X-RevelaAI-Owner-Approved": "true",
        "X-RevelaAI-Action-Confirmed": "true",
    }


def test_confirmation_rejects_invalid_or_oversized_arguments_before_network(monkeypatch):
    monkeypatch.setenv("GENESIS_BASE_URL", "https://genesis.example.invalid")
    monkeypatch.setenv("REVELAAI_CORE_SERVICE_TOKEN", "test-token")
    monkeypatch.setattr(
        tool_registry,
        "_request",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("network must not be called")),
    )
    try:
        tool_registry.confirm_tier2_action(
            "safe_tool", "1.0.0", "a" * 64,
            {"action": "x", "payload": "x" * 70000},
            actor_user_id="owner-user-1",
        )
    except tool_registry.GenesisToolRegistryError as exc:
        assert exc.code == "invalid_tool_arguments"
    else:
        raise AssertionError("oversized confirmation arguments must be rejected")


def test_render_private_genesis_hostport_is_normalized(monkeypatch):
    monkeypatch.setenv("GENESIS_BASE_URL", "genesis-core-one:10000")
    monkeypatch.setenv("REVELAAI_CORE_SERVICE_TOKEN", "test-token")
    base, headers = tool_registry._configuration()
    assert base == "http://genesis-core-one:10000"
    assert headers["X-RevelaAI-Service-Token"] == "test-token"


def test_public_plain_http_genesis_url_is_rejected(monkeypatch):
    monkeypatch.setenv("GENESIS_BASE_URL", "http://genesis.example.com")
    monkeypatch.setenv("REVELAAI_CORE_SERVICE_TOKEN", "test-token")
    try:
        tool_registry._configuration()
    except tool_registry.GenesisToolRegistryError as exc:
        assert exc.code == "genesis_url_tls_required"
    else:
        raise AssertionError("public Genesis URLs must use HTTPS")


def test_genesis_url_rejects_credentials_and_paths(monkeypatch):
    monkeypatch.setenv("REVELAAI_CORE_SERVICE_TOKEN", "test-token")
    for value in (
        "https://user:pass@genesis.example.com",
        "https://genesis.example.com/api",
        "genesis-core-one/not-a-hostport",
        "genesis-core-one:badport",
    ):
        monkeypatch.setenv("GENESIS_BASE_URL", value)
        try:
            tool_registry._configuration()
        except tool_registry.GenesisToolRegistryError:
            continue
        raise AssertionError(f"unsafe Genesis URL must be rejected: {value}")


def test_public_ipv6_http_genesis_url_is_rejected(monkeypatch):
    monkeypatch.setenv("GENESIS_BASE_URL", "http://[2001:db8::1]:8781")
    monkeypatch.setenv("REVELAAI_CORE_SERVICE_TOKEN", "test-token")
    try:
        tool_registry._configuration()
    except tool_registry.GenesisToolRegistryError as exc:
        assert exc.code == "genesis_url_tls_required"
    else:
        raise AssertionError("public IPv6 Genesis URLs must use HTTPS")


def test_genesis_registry_request_bypasses_environment_proxies(monkeypatch):
    monkeypatch.setenv("GENESIS_BASE_URL", "https://genesis.example.com")
    monkeypatch.setenv("REVELAAI_CORE_SERVICE_TOKEN", "test-token")
    observed = {}

    class FakeResponse:
        content = b'{"tools": []}'
        status_code = 200
        ok = True

        def json(self):
            return {"tools": []}

    def fake_request(method, url, **kwargs):
        observed.update(method=method, url=url, kwargs=kwargs)
        return FakeResponse()

    monkeypatch.setattr(tool_registry.requests, "request", fake_request)
    result = tool_registry._request("/v1/genesis/registry/tools")
    assert result == {"tools": []}
    assert observed["kwargs"]["headers"]["X-RevelaAI-Service-Token"] == "test-token"
    assert observed["kwargs"]["proxies"] == {"http": "", "https": ""}


def _signed_registry_item(manifest: dict, *, signature_valid: bool = True) -> dict:
    item = _active_item(manifest)
    item["risk_tier"] = manifest["risk_tier"]
    item["signature"] = "ed25519:" + ("b" * 128 if signature_valid else "not-a-signature")
    item["sandbox_evidence"] = {"passed": True, "isolation_level": "test-only"}
    return item


def test_manifest_contract_rejects_schemas_and_types_not_supported_by_runtime():
    import copy

    valid = _manifest()
    assert tool_registry._valid_manifest_shape(valid)

    bad_input = copy.deepcopy(valid)
    bad_input["input_schema"] = {
        "type": "object",
        "properties": {"arbitrary": {"type": "string"}},
        "additionalProperties": False,
    }
    assert not tool_registry._valid_manifest_shape(bad_input)

    bad_output = copy.deepcopy(valid)
    bad_output["output_schema"] = {"type": "object", "properties": {}, "additionalProperties": False}
    assert not tool_registry._valid_manifest_shape(bad_output)

    bool_tier = copy.deepcopy(valid)
    bool_tier["risk_tier"] = False
    assert not tool_registry._valid_manifest_shape(bool_tier)

    non_boolean_permission = copy.deepcopy(valid)
    non_boolean_permission["permissions"]["network"] = "false"
    assert not tool_registry._valid_manifest_shape(non_boolean_permission)


def test_active_tool_listing_requires_matching_signed_identity_and_passed_evidence(monkeypatch):
    good_manifest = _manifest()
    good = _signed_registry_item(good_manifest)
    bad_signature = _signed_registry_item(_manifest(), signature_valid=False)
    bad_hash = _signed_registry_item(_manifest())
    bad_hash["artifact_hash"] = "../not-a-hash"
    bad_evidence = _signed_registry_item(_manifest())
    bad_evidence["sandbox_evidence"]["passed"] = False
    wrong_identity = _signed_registry_item(_manifest())
    wrong_identity["version"] = "2.0.0"

    monkeypatch.setattr(
        tool_registry,
        "_request",
        lambda path, **kwargs: {
            "tools": [good, bad_signature, bad_hash, bad_evidence, wrong_identity]
        },
    )
    result = tool_registry.list_active_tools()
    assert result == [good]


def test_tier0_activation_does_not_require_owner_identity(monkeypatch):
    monkeypatch.setenv("GENESIS_OWNER_USER_IDS", "owner-user-1")
    observed = {}

    def fake_request(path, *, method="GET", payload=None, extra_headers=None, timeout=8.0):
        observed.update(path=path, method=method, payload=payload, headers=extra_headers, timeout=timeout)
        return {"status": "activated"}

    monkeypatch.setattr(tool_registry, "_request", fake_request)
    result = tool_registry.activate_signed_tool(
        "safe_tool", "1.0.0", "a" * 64, owner_approval_required=False
    )
    assert result["status"] == "activated"
    assert observed["method"] == "POST"
    assert observed["payload"] == {}
    assert observed["headers"] == {}


def test_invalid_version_is_rejected_before_execution_network_call(monkeypatch):
    monkeypatch.setattr(
        tool_registry,
        "_request",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("network must not be called")),
    )
    try:
        tool_registry.execute_active_tool(
            "safe_tool", "../1.0.0", "a" * 64, {"action": "plan"}
        )
    except tool_registry.GenesisToolRegistryError as exc:
        assert exc.code == "invalid_tool_version"
    else:
        raise AssertionError("malformed tool version must be rejected before networking")


def test_exact_signed_version_accepts_canonical_manifest_risk_tier_when_summary_omitted(monkeypatch):
    manifest = _manifest(risk_tier=1, network=True)
    record = {
        "name": "safe_tool",
        "version": "1.0.0",
        "artifact_hash": "a" * 64,
        "manifest": manifest,
        "signature": "ed25519:" + ("b" * 128),
        "sandbox_evidence": {"passed": True, "isolation_level": "test"},
    }
    monkeypatch.setattr(tool_registry, "_request", lambda *args, **kwargs: {"artifact": record})
    result = tool_registry.get_signed_tool_version("safe_tool", "1.0.0", "a" * 64)
    assert result is record


def test_exact_signed_version_rejects_conflicting_reported_risk_tier(monkeypatch):
    manifest = _manifest(risk_tier=1, network=True)
    record = {
        "name": "safe_tool",
        "version": "1.0.0",
        "artifact_hash": "a" * 64,
        "manifest": manifest,
        "risk_tier": 0,
        "signature": "ed25519:" + ("b" * 128),
        "sandbox_evidence": {"passed": True, "isolation_level": "test"},
    }
    monkeypatch.setattr(tool_registry, "_request", lambda *args, **kwargs: {"artifact": record})
    try:
        tool_registry.get_signed_tool_version("safe_tool", "1.0.0", "a" * 64)
    except tool_registry.GenesisToolRegistryError as exc:
        assert exc.code == "genesis_invalid_payload"
    else:
        raise AssertionError("conflicting summary risk tier must be rejected")
