"""Research-grade lifecycle ledger for bounded living-software experiments.

This is a control-plane experiment ledger, not an autonomous self-modifying runtime.
It records births, defensive observations, reviewed memory and retirement events.
Only allowlisted defensive control identifiers and hashes may be inherited; no
attacker payloads, executable code, secrets, IP addresses or user files are copied.
"""
from __future__ import annotations

import hashlib
import re
from datetime import datetime, timedelta, timezone
from threading import Lock
from typing import Any
from uuid import uuid4


class LifecycleError(ValueError):
    """A lifecycle transition or evidence record violates the research contract."""


class LifecycleStoreUnavailable(RuntimeError):
    """The canonical durable MongoDB store is not available."""


_ATTACK_CLASSES = {
    "auth_bruteforce",
    "sql_injection",
    "cross_site_scripting",
    "path_traversal",
    "request_rate_abuse",
    "unsafe_deserialization",
    "dependency_vulnerability",
    "malformed_input",
    "other",
}
_OUTCOMES = {"blocked", "detected", "missed", "false_positive"}
_SOURCES = {"synthetic_fixture", "controlled_lab", "production_telemetry"}
_CONTROL_IDS = {
    "auth_rate_limit",
    "parameterized_queries",
    "output_encoding",
    "path_allowlist",
    "request_body_limit",
    "dependency_patch",
    "mfa_requirement",
    "manual_triage",
}
_SYSTEM_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,119}$")
_INSTANCE_ID = re.compile(r"^[a-f0-9]{32}$")
_SHA256 = re.compile(r"^[a-f0-9]{64}$")
_BENCHMARK_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{2,79}$")
_INDEX_LOCK = Lock()
_INDEXES_READY = False
_MAX_EVENTS_PER_REPORT = 5000


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _sha256(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _store():
    """Use the existing RevelaAI Mongo database; never accept its local cache."""
    try:
        from revelai.sci_core.storage import database

        db = database()
        if db is None:
            raise LifecycleStoreUnavailable("MONGO_URI is not configured.")
        db.command("ping")
    except LifecycleStoreUnavailable:
        raise
    except Exception as exc:
        raise LifecycleStoreUnavailable("The durable RevelaAI research store is unavailable.") from exc

    global _INDEXES_READY
    if not _INDEXES_READY:
        with _INDEX_LOCK:
            if not _INDEXES_READY:
                try:
                    db["living_instances"].create_index(
                        [("instance_id", 1)], unique=True, name="living_instance_id"
                    )
                    db["living_instances"].create_index(
                        [("system_id", 1), ("born_at", -1)], name="living_system_lineage"
                    )
                    db["living_instances"].create_index(
                        [("status", 1), ("expires_at", 1)], name="living_instance_expiry"
                    )
                    db["living_events"].create_index(
                        [("instance_id", 1), ("created_at", -1)], name="living_instance_events"
                    )
                    db["living_events"].create_index(
                        [("event_id", 1)], unique=True, name="living_event_id"
                    )
                except Exception as exc:
                    raise LifecycleStoreUnavailable("Living Systems MongoDB indexes could not be initialized.") from exc
                _INDEXES_READY = True
    return db


def _event(
    db,
    *,
    instance_id: str,
    system_id: str,
    generation: int,
    event_type: str,
    actor_id: str,
    details: dict[str, Any] | None = None,
) -> dict[str, Any]:
    record = {
        "event_id": uuid4().hex,
        "schema_version": "revela.living-event.v1",
        "instance_id": instance_id,
        "system_id": system_id,
        "generation": generation,
        "event_type": event_type,
        "actor_id": str(actor_id or "unknown")[:128],
        "details": details or {},
        "created_at": utcnow(),
    }
    try:
        db["living_events"].insert_one(record)
    except Exception as exc:
        raise LifecycleStoreUnavailable("The lifecycle event could not be committed to MongoDB.") from exc
    return record


def _instance(db, instance_id: str) -> dict[str, Any]:
    if not isinstance(instance_id, str) or not _INSTANCE_ID.fullmatch(instance_id):
        raise LifecycleError("Invalid lifecycle instance identifier.")
    row = db["living_instances"].find_one({"instance_id": instance_id})
    if not row:
        raise KeyError(instance_id)
    return row


def _expire_due(db, system_id: str | None = None) -> int:
    now = utcnow()
    query: dict[str, Any] = {"status": "alive", "expires_at": {"$lte": now}}
    if system_id:
        query["system_id"] = system_id
    rows = list(db["living_instances"].find(query).limit(500))
    expired = 0
    for row in rows:
        result = db["living_instances"].update_one(
            {"instance_id": row["instance_id"], "status": "alive"},
            {"$set": {"status": "expired", "expired_at": now}},
        )
        if getattr(result, "modified_count", 0):
            _event(
                db,
                instance_id=row["instance_id"],
                system_id=row["system_id"],
                generation=int(row["generation"]),
                event_type="expired",
                actor_id="lifecycle-clock",
                details={"lease_expired_at": row.get("expires_at").isoformat()},
            )
            expired += 1
    return expired


def create_birth(
    *,
    system_id: str,
    artifact_sha256: str,
    lease_days: int,
    actor_id: str,
    parent_instance_id: str | None = None,
    consent_to_inherit: bool = False,
) -> dict[str, Any]:
    if not isinstance(system_id, str) or not _SYSTEM_ID.fullmatch(system_id):
        raise LifecycleError("system_id must be a valid 1–120 character identifier.")
    if not isinstance(artifact_sha256, str) or not _SHA256.fullmatch(artifact_sha256):
        raise LifecycleError("artifact_sha256 must be a lowercase SHA-256 digest.")
    if type(lease_days) is not int or not 1 <= lease_days <= 30:
        raise LifecycleError("lease_days must be an integer from 1 to 30.")
    actor = str(actor_id or "").strip()
    if not actor or len(actor) > 128:
        raise LifecycleError("An authenticated owner identity is required.")

    db = _store()
    _expire_due(db, system_id)
    parent = None
    inherited_controls: list[str] = []
    inherited_evidence: list[str] = []
    generation = 1

    if parent_instance_id:
        if consent_to_inherit is not True:
            raise LifecycleError("Explicit consent_to_inherit is required for a child instance.")
        parent = _instance(db, parent_instance_id)
        if parent.get("system_id") != system_id:
            raise LifecycleError("Parent and child must remain in the same system scope.")
        if parent.get("owner_user_id") != actor:
            raise LifecycleError("Only the parent owner may authorize inheritance.")
        if parent.get("status") not in {"retired", "expired"}:
            raise LifecycleError("A parent must be retired or expired before its memory can be inherited.")
        review = parent.get("memory_review") or {}
        if review.get("decision") != "approved":
            raise LifecycleError("The parent has no human-approved defensive memory to inherit.")
        inherited_controls = sorted(set(review.get("control_ids") or []))
        inherited_evidence = sorted(set(review.get("evidence_sha256") or []))
        if not inherited_controls:
            raise LifecycleError("The approved parent memory contains no defensive controls.")
        generation = int(parent.get("generation", 0)) + 1
        if generation > 50:
            raise LifecycleError("Generation limit reached; start a separately reviewed research lineage.")
    elif consent_to_inherit:
        raise LifecycleError("A root instance cannot inherit memory without a parent.")

    now = utcnow()
    instance_id = uuid4().hex
    expires_at = now + timedelta(days=lease_days)
    lineage_id = parent.get("lineage_id") if parent else uuid4().hex
    row = {
        "schema_version": "revela.living-instance.v1",
        "instance_id": instance_id,
        "lineage_id": lineage_id,
        "system_id": system_id,
        "generation": generation,
        "parent_instance_id": parent.get("instance_id") if parent else None,
        "artifact_sha256": artifact_sha256,
        "owner_user_id": actor,
        "status": "alive",
        "born_at": now,
        "expires_at": expires_at,
        "lease_days": lease_days,
        "lease_enforcement": "server_record_only",
        "inherited_memory": {
            "control_ids": inherited_controls,
            "evidence_sha256": inherited_evidence,
            "source_instance_id": parent.get("instance_id") if parent else None,
            "consent_recorded": bool(parent),
        },
        "candidate_control_ids": [],
        "memory_review": None,
        "retired_at": None,
        "expired_at": None,
        "created_at": now,
    }
    try:
        db["living_instances"].insert_one(row)
    except Exception as exc:
        raise LifecycleStoreUnavailable("The new lifecycle instance could not be stored.") from exc

    _event(
        db,
        instance_id=instance_id,
        system_id=system_id,
        generation=generation,
        event_type="birth",
        actor_id=actor,
        details={
            "parent_instance_id": row["parent_instance_id"],
            "artifact_sha256": artifact_sha256,
            "lease_days": lease_days,
            "inherited_control_count": len(inherited_controls),
            "consent_to_inherit": bool(parent),
        },
    )
    return {
        "instance": _public_instance(row),
        "birth_record": {
            "instance_id": instance_id,
            "lineage_id": lineage_id,
            "system_id": system_id,
            "generation": generation,
            "parent_instance_id": row["parent_instance_id"],
            "artifact_sha256": artifact_sha256,
            "issued_at": now.isoformat(),
            "expires_at": expires_at.isoformat(),
            "lease_enforcement": "server_record_only",
            "inherited_control_ids": inherited_controls,
        },
    }


def _public_instance(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "instance_id": row.get("instance_id"),
        "lineage_id": row.get("lineage_id"),
        "system_id": row.get("system_id"),
        "generation": row.get("generation"),
        "parent_instance_id": row.get("parent_instance_id"),
        "artifact_sha256": row.get("artifact_sha256"),
        "status": row.get("status"),
        "born_at": row.get("born_at").isoformat() if isinstance(row.get("born_at"), datetime) else row.get("born_at"),
        "expires_at": row.get("expires_at").isoformat() if isinstance(row.get("expires_at"), datetime) else row.get("expires_at"),
        "lease_days": row.get("lease_days"),
        "lease_enforcement": row.get("lease_enforcement"),
        "inherited_control_ids": list((row.get("inherited_memory") or {}).get("control_ids") or []),
        "candidate_control_ids": list(row.get("candidate_control_ids") or []),
        "memory_review": row.get("memory_review"),
        "retired_at": row.get("retired_at").isoformat() if isinstance(row.get("retired_at"), datetime) else row.get("retired_at"),
        "expired_at": row.get("expired_at").isoformat() if isinstance(row.get("expired_at"), datetime) else row.get("expired_at"),
    }


def record_observation(
    *,
    instance_id: str,
    benchmark_id: str,
    attack_class: str,
    outcome: str,
    source: str,
    evidence_sha256: str,
    actor_id: str,
    control_id: str | None = None,
) -> dict[str, Any]:
    if not isinstance(benchmark_id, str) or not _BENCHMARK_ID.fullmatch(benchmark_id):
        raise LifecycleError("benchmark_id must be a valid traceable test identifier.")
    if attack_class not in _ATTACK_CLASSES:
        raise LifecycleError("attack_class is not in the defensive observation taxonomy.")
    if outcome not in _OUTCOMES:
        raise LifecycleError("outcome must be blocked, detected, missed or false_positive.")
    if source not in _SOURCES:
        raise LifecycleError("source must be synthetic_fixture, controlled_lab or production_telemetry.")
    if not isinstance(evidence_sha256, str) or not _SHA256.fullmatch(evidence_sha256):
        raise LifecycleError("evidence_sha256 must be a lowercase SHA-256 digest.")
    if control_id is not None and control_id not in _CONTROL_IDS:
        raise LifecycleError("control_id is not in the allowlisted defensive control catalog.")
    if outcome in {"blocked", "detected"} and not control_id:
        raise LifecycleError("A blocked or detected observation must identify the defensive control.")
    if outcome in {"missed", "false_positive"} and control_id:
        raise LifecycleError("A missed or false-positive observation cannot nominate an inherited control.")

    db = _store()
    _expire_due(db)
    row = _instance(db, instance_id)
    if row.get("status") != "alive":
        raise LifecycleError("Observations can only be added while the instance is alive.")
    now = utcnow()
    if row.get("expires_at") and row["expires_at"] <= now:
        _expire_due(db, row.get("system_id"))
        raise LifecycleError("The instance lease has expired; retire it or create a new generation.")

    event = _event(
        db,
        instance_id=instance_id,
        system_id=row["system_id"],
        generation=int(row["generation"]),
        event_type="observation",
        actor_id=actor_id,
        details={
            "benchmark_id": benchmark_id,
            "attack_class": attack_class,
            "outcome": outcome,
            "source": source,
            "evidence_sha256": evidence_sha256,
            "control_id": control_id,
        },
    )
    if outcome in {"blocked", "detected"} and control_id:
        try:
            db["living_instances"].update_one(
                {"instance_id": instance_id},
                {"$addToSet": {"candidate_control_ids": control_id}},
            )
        except Exception as exc:
            raise LifecycleStoreUnavailable("The observation was recorded but its candidate control index failed.") from exc
    return {
        "event_id": event["event_id"],
        "instance_id": instance_id,
        "event_type": "observation",
        "created_at": now.isoformat(),
        "evidence_quality": "operator_recorded_not_independently_attested",
    }


def review_memory(
    *,
    instance_id: str,
    decision: str,
    control_ids: list[str],
    rationale: str,
    actor_id: str,
) -> dict[str, Any]:
    if decision not in {"approve", "reject"}:
        raise LifecycleError("decision must be approve or reject.")
    if not isinstance(rationale, str) or not 3 <= len(rationale.strip()) <= 1000:
        raise LifecycleError("A review rationale between 3 and 1,000 characters is required.")
    if not isinstance(control_ids, list) or len(control_ids) > 20 or len(set(control_ids)) != len(control_ids):
        raise LifecycleError("control_ids must be a unique list of at most 20 identifiers.")
    if any(item not in _CONTROL_IDS for item in control_ids):
        raise LifecycleError("The review includes a control outside the defensive control catalog.")
    if decision == "reject" and control_ids:
        raise LifecycleError("A rejected memory review must not approve control identifiers.")
    if decision == "approve" and not control_ids:
        raise LifecycleError("Approve at least one evidence-backed defensive control.")

    db = _store()
    row = _instance(db, instance_id)
    if row.get("status") not in {"alive", "retired", "expired"}:
        raise LifecycleError("The instance is not in a reviewable lifecycle state.")
    candidates = set(row.get("candidate_control_ids") or [])
    if not set(control_ids).issubset(candidates):
        raise LifecycleError("Every approved control must have a recorded blocked/detected observation.")
    evidence_hashes: list[str] = []
    if decision == "approve":
        events = list(
            db["living_events"].find({
                "instance_id": instance_id,
                "event_type": "observation",
                "details.outcome": {"$in": ["blocked", "detected"]},
                "details.control_id": {"$in": control_ids},
            }).limit(_MAX_EVENTS_PER_REPORT)
        )
        evidence_hashes = sorted({
            str((item.get("details") or {}).get("evidence_sha256"))
            for item in events
            if _SHA256.fullmatch(str((item.get("details") or {}).get("evidence_sha256") or ""))
        })
        if not evidence_hashes:
            raise LifecycleError("No durable evidence hashes support the selected controls.")

    now = utcnow()
    review = {
        "decision": "approved" if decision == "approve" else "rejected",
        "control_ids": sorted(set(control_ids)),
        "evidence_sha256": evidence_hashes[:100],
        "rationale": rationale.strip(),
        "reviewed_by": str(actor_id or "unknown")[:128],
        "reviewed_at": now,
    }
    try:
        db["living_instances"].update_one(
            {"instance_id": instance_id},
            {"$set": {"memory_review": review}},
        )
    except Exception as exc:
        raise LifecycleStoreUnavailable("The human memory-review decision could not be stored.") from exc
    event = _event(
        db,
        instance_id=instance_id,
        system_id=row["system_id"],
        generation=int(row["generation"]),
        event_type="memory_review",
        actor_id=actor_id,
        details={
            "decision": review["decision"],
            "control_ids": review["control_ids"],
            "evidence_hash_count": len(evidence_hashes),
            "rationale_sha256": _sha256(rationale.strip()),
        },
    )
    return {
        "decision": review["decision"],
        "control_ids": review["control_ids"],
        "evidence_hash_count": len(evidence_hashes),
        "event_id": event["event_id"],
        "reviewed_at": now.isoformat(),
    }


def retire_instance(*, instance_id: str, reason: str, actor_id: str) -> dict[str, Any]:
    if not isinstance(reason, str) or not 8 <= len(reason.strip()) <= 500:
        raise LifecycleError("A retirement reason between 8 and 500 characters is required.")
    db = _store()
    row = _instance(db, instance_id)
    if row.get("owner_user_id") != str(actor_id):
        raise LifecycleError("Only the owning operator can retire this instance.")
    if row.get("status") != "alive":
        raise LifecycleError("Only a living instance can be explicitly retired.")
    now = utcnow()
    result = db["living_instances"].update_one(
        {"instance_id": instance_id, "status": "alive"},
        {"$set": {
            "status": "retired",
            "retired_at": now,
            "retirement_reason": reason.strip(),
        }},
    )
    if not getattr(result, "modified_count", 0):
        raise LifecycleError("The instance changed state before retirement could be committed.")
    event = _event(
        db,
        instance_id=instance_id,
        system_id=row["system_id"],
        generation=int(row["generation"]),
        event_type="retired",
        actor_id=actor_id,
        details={
            "reason_sha256": _sha256(reason.strip()),
            "user_data_deleted": False,
            "keys_wiped": False,
        },
    )
    return {
        "instance_id": instance_id,
        "status": "retired",
        "retired_at": now.isoformat(),
        "event_id": event["event_id"],
        "user_data_deleted": False,
        "keys_wiped": False,
    }


def instance_report(instance_id: str) -> dict[str, Any]:
    db = _store()
    _expire_due(db)
    row = _instance(db, instance_id)
    events = list(
        db["living_events"].find({
            "instance_id": instance_id,
            "event_type": "observation",
        }).sort("created_at", 1).limit(_MAX_EVENTS_PER_REPORT)
    )
    totals = {key: 0 for key in _OUTCOMES}
    by_source: dict[str, dict[str, int]] = {
        key: {outcome: 0 for outcome in _OUTCOMES}
        for key in sorted(_SOURCES)
    }
    for event in events:
        details = event.get("details") or {}
        outcome = details.get("outcome")
        source = details.get("source")
        if outcome in totals:
            totals[outcome] += 1
            if source in by_source:
                by_source[source][outcome] += 1
    faced = totals["blocked"] + totals["detected"] + totals["missed"]
    observed_defended = totals["blocked"] + totals["detected"]
    return {
        "instance": _public_instance(row),
        "observations": {
            "total_records": len(events),
            "cases_faced": faced,
            "blocked": totals["blocked"],
            "detected_not_blocked": totals["detected"],
            "missed": totals["missed"],
            "false_positives": totals["false_positive"],
            "block_rate": round(totals["blocked"] / faced, 4) if faced else None,
            "detection_rate": round(observed_defended / faced, 4) if faced else None,
            "by_source": by_source,
            "evidence_quality": "operator_recorded_not_independently_attested",
        },
        "inherited_memory": {
            "control_ids": list((row.get("inherited_memory") or {}).get("control_ids") or []),
            "evidence_hash_count": len((row.get("inherited_memory") or {}).get("evidence_sha256") or []),
        },
        "claim_boundary": {
            "offline_survival_verified": False,
            "offline_lease_enforced_on_device": False,
            "production_self_modification": False,
            "attacker_code_copied": False,
            "user_data_deleted_on_retirement": False,
            "keys_wiped_on_retirement": False,
            "performance_multiplier_claimed": False,
        },
    }


def list_instances(system_id: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
    if system_id is not None and (not isinstance(system_id, str) or not _SYSTEM_ID.fullmatch(system_id)):
        raise LifecycleError("system_id is invalid.")
    if type(limit) is not int or not 1 <= limit <= 100:
        raise LifecycleError("limit must be an integer from 1 to 100.")
    db = _store()
    _expire_due(db, system_id)
    query = {"system_id": system_id} if system_id else {}
    rows = db["living_instances"].find(query).sort("born_at", -1).limit(limit)
    return [_public_instance(row) for row in rows]


def dashboard() -> dict[str, Any]:
    db = _store()
    expired_now = _expire_due(db)
    instances = db["living_instances"]
    total = int(instances.count_documents({}))
    alive = int(instances.count_documents({"status": "alive"}))
    retired = int(instances.count_documents({"status": "retired"}))
    expired = int(instances.count_documents({"status": "expired"}))
    generations = int(instances.count_documents({"generation": {"$gte": 2}}))
    return {
        "status": "ready",
        "store": "mongodb",
        "durable": True,
        "total_instances": total,
        "alive": alive,
        "retired": retired,
        "expired": expired,
        "instances_with_inheritance": generations,
        "expired_during_this_read": expired_now,
        "max_lease_days": 30,
        "lease_enforcement": "server_record_only",
        "offline_survival_verified": False,
        "production_self_modification": False,
        "physical_actuation": False,
        "raw_payloads_collected": False,
    }
