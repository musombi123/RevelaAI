"""Revela Real-Time Brain: bounded operational intelligence and autonomy policy.

This module observes the RevelaAI process and registered local capabilities. It
never runs shell commands, edits source code, deploys releases, or probes arbitrary
network targets. Durable event storage is delegated to the existing Sci-Core store.
"""
from __future__ import annotations

import importlib.util
import os
import platform
import shutil
import threading
import tempfile
from datetime import datetime, timezone
from typing import Any

from revelai.sci_core.storage import collection

_POLICY_VERSION = "rtb-autonomy-v1"
_LOCK = threading.Lock()
_MAX_EVENTS = 100


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def autonomy_policy() -> dict[str, Any]:
    """Return the enforced action boundary; sensitive changes always need approval."""
    try:
        configured_level = int(os.getenv("REVELAAI_RTB_AUTONOMY_LEVEL", "1"))
    except (TypeError, ValueError):
        configured_level = 1
    current_level = max(0, min(configured_level, 5))
    return {
        "policy_version": _POLICY_VERSION,
        "levels": {
            "0": "observe",
            "1": "diagnose_and_recommend",
            "2": "reversible_maintenance_proposals",
            "3": "execute_explicitly_approved_operations",
            "4": "build_and_test_in_isolated_workspace",
            "5": "deploy_only_after_explicit_release_approval",
        },
        "current_level": current_level,
        "automatic_execution_enabled": False,
        "automatic_deployment_enabled": False,
        "automatic_source_mutation_enabled": False,
        "human_approval_required_for": [
            "identity_or_permission_changes",
            "security_policy_changes",
            "production_data_deletion_or_migration",
            "secret_or_encryption_key_rotation",
            "source_changes",
            "dependency_changes",
            "production_deployment",
            "financial_transactions",
            "protective_control_changes",
        ],
        "emergency_shutdown": "REVELAAI_RTB_ENABLED=false",
    }


def capability_inventory() -> dict[str, Any]:
    """Inspect known local capabilities without claiming remote services are healthy."""
    modules = {
        "context_guardian": "ai.context_guardian",
        "core_mesh": "ai.core_mesh",
        "automation_fabric": "automation_fabric.engine",
        "sci_core": "revelai.sci_core.monitor_runner",
        "brain_os": "revelai.core.brain_os",
    }
    capabilities = {}
    for name, module in modules.items():
        try:
            present = importlib.util.find_spec(module) is not None
        except (ImportError, ModuleNotFoundError, ValueError):
            present = False
        capabilities[name] = {
            "source_available": present,
            "runtime_health": "not_probed",
            "scope": "local_capability_inventory",
        }
    return {
        "checked_at": _utc_now(),
        "capabilities": capabilities,
        "interpretation": (
            "Source availability is not proof of remote service reachability, "
            "credentials, persistence, or end-to-end health."
        ),
    }


def run_diagnostics() -> dict[str, Any]:
    """Run bounded, read-only host/process diagnostics."""
    checks: list[dict[str, Any]] = []
    enabled = os.getenv("REVELAAI_RTB_ENABLED", "true").strip().lower() in {
        "1", "true", "yes", "on"
    }
    checks.append({
        "id": "rtb_enabled",
        "status": "ok" if enabled else "disabled",
        "detail": "RTB operational switch.",
    })
    disk = shutil.disk_usage(tempfile.gettempdir())
    free_ratio = disk.free / max(1, disk.total)
    checks.append({
        "id": "temporary_storage",
        "status": "ok" if free_ratio >= 0.10 else "warning",
        "free_bytes": disk.free,
        "free_ratio": round(free_ratio, 4),
        "detail": "Read-only capacity check; no files are deleted.",
    })
    checks.append({
        "id": "runtime",
        "status": "ok",
        "python": platform.python_version(),
        "platform": platform.system().lower(),
    })
    required = ("MONGO_URI", "GEMINI_API_KEY", "REVELACODE_BACKEND_URL")
    checks.append({
        "id": "configuration_presence",
        "status": "ok" if all(os.getenv(key, "").strip() for key in required) else "warning",
        "present": {key: bool(os.getenv(key, "").strip()) for key in required},
        "detail": "Presence only; values are never returned or validated here.",
    })
    inventory = capability_inventory()
    missing = [
        name for name, item in inventory["capabilities"].items()
        if not item["source_available"]
    ]
    checks.append({
        "id": "local_capabilities",
        "status": "ok" if not missing else "warning",
        "missing": missing,
        "detail": "Local source inventory only; remote cores require their own authenticated health checks.",
    })
    findings = [
        {
            "check_id": item["id"],
            "severity": "warning",
            "summary": (
                "Temporary storage is below the 10% free-space threshold."
                if item["id"] == "temporary_storage"
                else "One or more required runtime configuration values are absent."
                if item["id"] == "configuration_presence"
                else "One or more registered local capability modules are unavailable."
            ),
        }
        for item in checks if item["status"] == "warning"
    ]
    return {
        "cycle_id": datetime.now(timezone.utc).strftime("RTB-%Y%m%dT%H%M%S-") + os.urandom(3).hex(),
        "checked_at": _utc_now(),
        "status": "warning" if findings else ("ok" if enabled else "disabled"),
        "checks": checks,
        "findings": findings,
        "recommendations": [
            {
                "id": "review_storage",
                "action": "Review temporary-file retention and storage capacity.",
                "execution": "recommendation_only",
                "approval_required": True,
            }
            for finding in findings if finding["check_id"] == "temporary_storage"
        ],
        "side_effects": False,
        "source_mutations": False,
        "external_network_calls": False,
    }


def record_cycle(cycle: dict[str, Any], actor: str) -> dict[str, Any]:
    """Persist a minimized audit record; do not store prompts, secrets, or raw environment."""
    if not isinstance(actor, str) or not actor or len(actor) > 128:
        raise ValueError("A valid authenticated actor is required.")
    safe = {
        "event_type": "diagnostic_cycle",
        "cycle_id": str(cycle.get("cycle_id", ""))[:64],
        "status": str(cycle.get("status", "unknown"))[:20],
        "finding_count": len(cycle.get("findings", [])),
        "actor": actor,
        "created_at": _utc_now(),
        "policy_version": _POLICY_VERSION,
    }
    with _LOCK:
        collection("rtb_events").insert_one(safe)
    return {"recorded": True, "event": safe}


def recent_events(limit: int = 30) -> list[dict[str, Any]]:
    bounded = max(1, min(int(limit), _MAX_EVENTS))
    rows = collection("rtb_events").find({}).sort("created_at", -1).limit(bounded)
    return [
        {
            "cycle_id": str(row.get("cycle_id", row.get("proposal_id", ""))),
            "event_type": str(row.get("event_type", "diagnostic_cycle")),
            "status": str(row.get("status", "recorded")),
            "finding_count": int(row.get("finding_count", 0)),
            "created_at": str(row.get("created_at", "")),
            "policy_version": str(row.get("policy_version", _POLICY_VERSION)),
        }
        for row in rows
    ]


def create_upgrade_proposal(title: str, description: str, actor: str) -> dict[str, Any]:
    """Store a bounded human-review proposal; supplied text is never executed."""
    title = str(title or "").strip()
    description = str(description or "").strip()
    if not title or len(title) > 120:
        raise ValueError("title must contain 1 to 120 characters.")
    if not description or len(description) > 2000:
        raise ValueError("description must contain 1 to 2000 characters.")
    if not actor or len(actor) > 128:
        raise ValueError("A valid authenticated actor is required.")
    proposal = {
        "event_type": "upgrade_proposal",
        "proposal_id": "RTP-" + os.urandom(8).hex(),
        "title": title,
        "description": description,
        "status": "awaiting_human_review",
        "actor": actor,
        "created_at": _utc_now(),
        "automatic_execution": False,
        "automatic_merge": False,
        "automatic_deployment": False,
        "policy_version": _POLICY_VERSION,
    }
    with _LOCK:
        collection("rtb_events").insert_one(proposal)
    return {key: value for key, value in proposal.items() if key != "actor"}


def service_health_snapshot() -> dict[str, Any]:
    """Probe only Blueprint-linked USECT cores through the existing safe adapter.

    This operator-triggered network check is deliberately excluded from the
    periodic local scheduler. The adapter enforces transport and response guards.
    """
    from ai.core_mesh import get_core_mesh_configuration_health

    configuration = get_core_mesh_configuration_health()
    probes = configuration.get("core_probes", {})
    definitions = (
        ("zero", "USECT-ZERO", "Body / defensive runtime"),
        ("genesis", "Genesis / Core-ONE", "Invention and proposal engine"),
        ("mind", "Infinite Mind / Core-TWO", "Long-horizon intelligence"),
    )
    services = []
    for key, name, role in definitions:
        probe = probes.get(key) if isinstance(probes, dict) else None
        probe = probe if isinstance(probe, dict) else {}
        reachable = probe.get("reachable") is True
        services.append({
            "id": key, "name": name, "role": role,
            "status": "online" if reachable else "unavailable",
            "configured": probe.get("configured") is True,
            "reachable": reachable,
            "reason": str(probe.get("reason") or "")[:80] or None,
            "message": str(probe.get("message") or "No health result was returned.")[:400],
        })
    online = sum(1 for item in services if item["reachable"])
    return {
        "checked_at": str(configuration.get("checked_at") or _utc_now()),
        "status": "online" if online == len(services) else ("degraded" if online else "offline"),
        "summary": {"online": online, "total": len(services)},
        "services": services,
        "secrets_returned": configuration.get("secrets_returned") is False,
        "source": "existing_core_mesh_authenticated_health_adapter",
        "network_probe": True,
        "automatic_actions": False,
    }
def service_health_snapshot() -> dict[str, Any]:
    """Probe only Blueprint-linked USECT cores through the existing safe adapter.

    This operator-triggered network check is deliberately excluded from the
    periodic local scheduler. The adapter enforces transport and response guards.
    """
    from ai.core_mesh import get_core_mesh_configuration_health

    configuration = get_core_mesh_configuration_health()
    probes = configuration.get("core_probes", {})
    definitions = (
        ("zero", "USECT-ZERO", "Body / defensive runtime"),
        ("genesis", "Genesis / Core-ONE", "Invention and proposal engine"),
        ("mind", "Infinite Mind / Core-TWO", "Long-horizon intelligence"),
    )
    services = []
    for key, name, role in definitions:
        probe = probes.get(key) if isinstance(probes, dict) else None
        probe = probe if isinstance(probe, dict) else {}
        reachable = probe.get("reachable") is True
        services.append({
            "id": key, "name": name, "role": role,
            "status": "online" if reachable else "unavailable",
            "configured": probe.get("configured") is True,
            "reachable": reachable,
            "reason": str(probe.get("reason") or "")[:80] or None,
            "message": str(probe.get("message") or "No health result was returned.")[:400],
        })
    online = sum(1 for item in services if item["reachable"])
    return {
        "checked_at": str(configuration.get("checked_at") or _utc_now()),
        "status": "online" if online == len(services) else ("degraded" if online else "offline"),
        "summary": {"online": online, "total": len(services)},
        "services": services,
        "secrets_returned": configuration.get("secrets_returned") is False,
        "source": "existing_core_mesh_authenticated_health_adapter",
        "network_probe": True,
        "automatic_actions": False,
    }