"""Bounded research lifecycle. Legal & Research only; never autonomous production execution."""
from __future__ import annotations

import hashlib
import json
import threading
import os
import re
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import Boolean, DateTime, Integer, JSON, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from revela_platform.database import Base, DATABASE_URL, SessionLocal



RESEARCH_MODE = True
PRODUCTION_MODE = False
LIFETIME_DAYS = 30
WARNINGS = {25: "5 days to sync", 27: "3 days left", 29: "1 day left, sync now or keys will be wiped"}
HUB_TOOLS = {
    "shamba": {"shamba"},
    "elimu": {"elimu"},
    "biashara": {"biashara"},
    "free": set(),
}
SENSITIVE_KEYS = {"private_key", "password", "chat", "message", "ip", "email", "phone", "identity", "user_data", "private", "personal", "citizen", "conversation", "raw"}


class LifecycleError(ValueError):
    def __init__(self, code: str, message: str, status_code: int = 422):
        super().__init__(message)
        self.code, self.status_code = code, status_code


class Daughter(Base):
    __tablename__ = "revela_core_lifecycle_daughters"
    daughter_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    owner_id: Mapped[str] = mapped_column(String(160), index=True)
    mother_id: Mapped[str] = mapped_column(String(64), default="")
    hub_plan: Mapped[str] = mapped_column(String(32))
    device_id_hash: Mapped[str] = mapped_column(String(64))
    public_key: Mapped[str] = mapped_column(Text)
    birth_time: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expiry: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    generation: Mapped[int] = mapped_column(Integer, default=1)
    status: Mapped[str] = mapped_column(String(24), default="pending_review", index=True)
    core_versions: Mapped[dict[str, str]] = mapped_column(JSON, default=dict)
    inherited_memory: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_warning_day: Mapped[int] = mapped_column(Integer, default=0)
    review_required: Mapped[bool] = mapped_column(Boolean, default=True)
    inheritance_consent: Mapped[bool] = mapped_column(Boolean, default=False)
    transfer_state: Mapped[str] = mapped_column(String(24), default="active")


class Observation(Base):
    __tablename__ = "revela_core_lifecycle_observations"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    daughter_id: Mapped[str] = mapped_column(String(64), index=True)
    benchmark_id: Mapped[str] = mapped_column(String(120))
    attack_type: Mapped[str] = mapped_column(String(80))
    outcome: Mapped[str] = mapped_column(String(24))
    block_method: Mapped[str] = mapped_column(String(80), default="")
    tool_born: Mapped[str] = mapped_column(String(120), default="")
    evidence_sha256: Mapped[str] = mapped_column(String(64))
    generation: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class LifecycleEvidence(Base):
    __tablename__ = "revela_core_lifecycle_evidence"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    actor_user_id: Mapped[str] = mapped_column(String(160), index=True)
    action: Mapped[str] = mapped_column(String(100))
    object_id: Mapped[str] = mapped_column(String(160), index=True)
    detail: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    previous_hash: Mapped[str] = mapped_column(String(64))
    record_hash: Mapped[str] = mapped_column(String(64), unique=True)


class Transfer(Base):
    __tablename__ = "revela_core_lifecycle_transfers"
    transfer_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    daughter_id: Mapped[str] = mapped_column(String(64), index=True)
    owner_id: Mapped[str] = mapped_column(String(160), index=True)
    source_device_hash: Mapped[str] = mapped_column(String(64))
    target_device_hash: Mapped[str] = mapped_column(String(64))
    pin_hash: Mapped[str] = mapped_column(String(64))
    source_approved: Mapped[bool] = mapped_column(Boolean, default=False)
    target_approved: Mapped[bool] = mapped_column(Boolean, default=False)
    completed: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _persistent_store_required() -> None:
    # Render's free filesystem is ephemeral. Do not quietly fall back to SQLite.
    if not DATABASE_URL.startswith(("postgresql://", "postgresql+")):
        raise LifecycleError("durable_store_required", "Core lifecycle is disabled until REVELA_DATABASE_URL points to durable PostgreSQL.", 503)


_EVIDENCE_LOCK = threading.RLock()
_ZERO_HASH = "0" * 64


def _ledger(owner_id: str, action: str, daughter_id: str, detail: dict[str, Any]) -> None:
    """Append a hash-chained event to the same durable PostgreSQL store as lifecycle state."""
    _persistent_store_required()
    with _EVIDENCE_LOCK, SessionLocal() as db:
        prior = db.query(LifecycleEvidence).order_by(LifecycleEvidence.id.desc()).first()
        previous_hash = prior.record_hash if prior else _ZERO_HASH
        body = {
            "timestamp": _now().isoformat(),
            "actor_user_id": owner_id[:160],
            "action": ("lifecycle." + action)[:100],
            "object_id": daughter_id[:160],
            "detail": detail,
            "previous_hash": previous_hash,
        }
        canonical = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        record_hash = hashlib.sha256(canonical).hexdigest()
        db.add(LifecycleEvidence(
            timestamp=_now(), actor_user_id=owner_id[:160],
            action=("lifecycle." + action)[:100], object_id=daughter_id[:160],
            detail=detail, previous_hash=previous_hash, record_hash=record_hash,
        ))
        db.commit()


def verify_evidence_chain() -> dict[str, Any]:
    _persistent_store_required()
    prior, count = _ZERO_HASH, 0
    with SessionLocal() as db:
        rows = db.query(LifecycleEvidence).order_by(LifecycleEvidence.id.asc()).all()
        for row in rows:
            body = {
                "timestamp": row.timestamp.isoformat(),
                "actor_user_id": row.actor_user_id,
                "action": row.action,
                "object_id": row.object_id,
                "detail": row.detail or {},
                "previous_hash": row.previous_hash,
            }
            canonical = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
            expected = hashlib.sha256(canonical).hexdigest()
            if row.previous_hash != prior or row.record_hash != expected:
                raise LifecycleError("evidence_chain_invalid", "Lifecycle evidence chain integrity check failed.", 503)
            prior, count = row.record_hash, count + 1
    return {"ok": True, "records": count, "head_hash": prior}


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _safe_memory(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    safe = []
    for item in items:
        if not isinstance(item, dict):
            continue
        keys = {str(k).lower() for k in item}
        if any(any(marker in key for marker in SENSITIVE_KEYS) for key in keys):
            continue
        row = {
            "pattern_id": str(item.get("pattern_id", ""))[:100],
            "attack_type": str(item.get("attack_type", ""))[:80],
            "block_method": str(item.get("block_method", ""))[:80],
            "tool_born": str(item.get("tool_born", ""))[:120],
            "generation": int(item.get("generation", 0)),
        }
        if all(row[k] for k in ("pattern_id", "attack_type", "block_method")):
            safe.append(row)
    return safe[:500]


def required_core_health() -> dict[str, bool]:
    """Read actual ZERO/ONE/TWO probes; other subsystems require explicit health flags."""
    from ai.core_mesh import get_core_mesh_dashboard
    try:
        snapshot = get_core_mesh_dashboard(force_refresh=True)
        cores = snapshot.get("cores", {}) if isinstance(snapshot, dict) else {}
    except Exception:
        cores = {}
    health = {
        "usect_zero": cores.get("zero", {}).get("reachable") is True,
        "usect_one": cores.get("one", {}).get("reachable") is True,
        "usect_two": cores.get("two", {}).get("reachable") is True,
    }
    # These components currently expose no independent readiness contract.
    # Treat absent readiness as unhealthy rather than infer health from imports.
    for name, env in (
        ("living_brain", "REVELA_LIFECYCLE_LIVING_BRAIN_HEALTHY"),
        ("global_brain", "REVELA_LIFECYCLE_GLOBAL_BRAIN_HEALTHY"),
        ("evolve", "REVELA_LIFECYCLE_EVOLVE_HEALTHY"),
        ("foundary", "REVELA_LIFECYCLE_FOUNDRY_HEALTHY"),
    ):
        health[name] = os.getenv(env, "").strip().lower() in {"1", "true", "yes"}
    return health


def birth_daughter(*, owner_id: str, mother_id: str, hub_plan: str, device_id: str,
                   public_key: str, consent_to_inherit: bool = False) -> dict[str, Any]:
    _persistent_store_required()
    plan = str(hub_plan or "").strip().lower()
    if plan not in HUB_TOOLS:
        raise LifecycleError("hub_plan_invalid", "Unknown hub plan.")
    if not device_id or len(device_id) > 200:
        raise LifecycleError("device_id_invalid", "A bounded device identifier is required.")
    if not isinstance(public_key, str) or not public_key.startswith("-----BEGIN PUBLIC KEY-----"):
        raise LifecycleError("device_public_key_required", "Generate the key pair on the device and submit only its public key.")
    health = required_core_health()
    if not all(health.values()):
        _ledger(owner_id, "birth_refused_unhealthy_cores", mother_id or "root", {"health": health})
        raise LifecycleError("cores_unhealthy", "Birth refused: one or more required cores are not healthy.", 503)
    now = _now()
    inherited: list[dict[str, Any]] = []
    generation = 1
    if mother_id:
        with SessionLocal() as db:
            parent = db.get(Daughter, mother_id)
            if not parent or parent.owner_id != owner_id or parent.status not in {"retired", "expired"}:
                raise LifecycleError("parent_not_eligible", "Parent must belong to this account and be retired or expired.", 403)
            if not consent_to_inherit:
                raise LifecycleError("inheritance_consent_required", "Explicit consent is required to inherit memory.", 403)
            inherited = _safe_memory(parent.inherited_memory)
            generation = parent.generation + 1
    daughter_id = "daughter_" + uuid.uuid4().hex
    expiry = now + timedelta(days=LIFETIME_DAYS)
    with SessionLocal() as db:
        count = db.scalar(select(Daughter).where(Daughter.owner_id == owner_id).count()) if False else db.query(Daughter).filter_by(owner_id=owner_id).count()
        review_required = count < 5
        row = Daughter(
            daughter_id=daughter_id, owner_id=owner_id, mother_id=mother_id or "",
            hub_plan=plan, device_id_hash=_digest(device_id), public_key=public_key,
            birth_time=now, expiry=expiry, generation=generation,
            status="pending_review" if review_required else "research_active",
            core_versions={k: "reachable" if v else "unavailable" for k, v in health.items()},
            inherited_memory=inherited, review_required=review_required,
            inheritance_consent=bool(consent_to_inherit),
        )
        db.add(row)
        db.commit()
    _ledger(owner_id, "birth", daughter_id, {
        "mother_id": mother_id or None, "generation": generation, "hub_plan": plan,
        "birth_time": now.isoformat(), "expiry": expiry.isoformat(),
        "core_health": health, "inherited_patterns": len(inherited),
        "review_required": review_required, "research_mode": True, "production_mode": False,
    })
    return {
        "daughter_id": daughter_id, "mother_id": mother_id or None, "hub_plan": plan,
        "birth_time": now.isoformat(), "expiry": expiry.isoformat(),
        "core_versions": row.core_versions, "generation": generation,
        "status": row.status, "review_required": review_required,
        "private_key_generated_on_server": False,
        "tool_policy": {"allowed_hubs": sorted(HUB_TOOLS[plan]), "free_text_only": plan == "free"},
        "research_mode": True, "production_mode": False,
    }


def review_birth(*, owner_id: str, daughter_id: str, approved: bool) -> dict[str, Any]:
    _persistent_store_required()
    with SessionLocal() as db:
        row = db.get(Daughter, daughter_id)
        if not row or row.owner_id != owner_id:
            raise LifecycleError("daughter_not_found", "Daughter not found.", 404)
        if not row.review_required or row.status != "pending_review":
            raise LifecycleError("review_not_pending", "No birth review is pending.", 409)
        row.status = "research_active" if approved else "rejected"
        row.review_required = False
        db.commit()
    _ledger(owner_id, "birth_review", daughter_id, {"approved": bool(approved)})
    return {"daughter_id": daughter_id, "status": row.status}


def sync_daughter(*, owner_id: str, daughter_id: str, learned_memory_summary: list[dict[str, Any]],
                  health_report: dict[str, Any]) -> dict[str, Any]:
    _persistent_store_required()
    health = required_core_health()
    if not all(health.values()) or not isinstance(health_report, dict) or not all(
        health_report.get(k) is True for k in health
    ):
        raise LifecycleError("cores_unhealthy", "Sync refused: Mother and submitted health report must show every core healthy.", 503)
    with SessionLocal() as db:
        row = db.get(Daughter, daughter_id)
        if not row or row.owner_id != owner_id:
            raise LifecycleError("daughter_not_found", "Daughter not found.", 404)
        if row.status not in {"research_active", "pending_review"}:
            raise LifecycleError("daughter_not_syncable", "This daughter cannot be synced.", 409)
        row.synced_at = _now()
        row.expiry = row.synced_at + timedelta(days=LIFETIME_DAYS)
        row.core_versions = {k: "reachable" for k in health}
        row.inherited_memory = _safe_memory(learned_memory_summary)
        db.commit()
    _ledger(owner_id, "sync", daughter_id, {"new_expiry": row.expiry.isoformat(), "health": health})
    return {"daughter_id": daughter_id, "new_expiry": row.expiry.isoformat(), "new_core_versions": row.core_versions}


def check_expiry(*, now: datetime | None = None) -> dict[str, Any]:
    _persistent_store_required()
    current = now or _now()
    warnings, expired = [], []
    with SessionLocal() as db:
        rows = db.query(Daughter).filter(Daughter.status.in_(["research_active", "pending_review"])).all()
        for row in rows:
            anchor = row.synced_at or row.birth_time
            day = max(0, (current - anchor).days)
            if current >= row.expiry:
                row.status = "expired"
                expired.append(row.daughter_id)
                _ledger(row.owner_id, "expiry", row.daughter_id, {"reason": "expiry_no_sync", "timestamp": current.isoformat()})
            elif day in WARNINGS and day > row.last_warning_day:
                warnings.append({"daughter_id": row.daughter_id, "warning": WARNINGS[day], "day": day})
                row.last_warning_day = day
                _ledger(row.owner_id, "warning", row.daughter_id, {"day": day, "message": WARNINGS[day]})
        db.commit()
    return {"checked_at": current.isoformat(), "warnings": warnings, "expired": expired}


def retire_daughter(*, owner_id: str, daughter_id: str, reason: str = "owner_retired") -> dict[str, Any]:
    _persistent_store_required()
    with SessionLocal() as db:
        row = db.get(Daughter, daughter_id)
        if not row or row.owner_id != owner_id:
            raise LifecycleError("daughter_not_found", "Daughter not found.", 404)
        if row.status not in {"research_active", "pending_review", "expired"}:
            raise LifecycleError("daughter_not_retirable", "Daughter is not active.", 409)
        row.status = "retired"
        row.transfer_state = "locked"
        db.commit()
    _ledger(owner_id, "death", daughter_id, {"reason": reason[:120], "timestamp": _now().isoformat(), "keys_wiped": False, "user_data_preserved": True})
    return {"daughter_id": daughter_id, "status": "retired", "local_key_wipe_required": True, "user_data_deleted": False}


def inherit_memory(*, owner_id: str, dead_daughter_id: str, new_daughter_id: str) -> dict[str, Any]:
    _persistent_store_required()
    with SessionLocal() as db:
        old, new = db.get(Daughter, dead_daughter_id), db.get(Daughter, new_daughter_id)
        if not old or not new or old.owner_id != owner_id or new.owner_id != owner_id:
            raise LifecycleError("daughter_not_found", "Both daughters must belong to this account.", 404)
        if old.status not in {"retired", "expired"} or new.mother_id != old.daughter_id or new.inheritance_consent is not True:
            raise LifecycleError("lineage_invalid", "Only a child of a retired/expired parent may inherit.", 409)
        memory = _safe_memory(old.inherited_memory)
        # Inherit only measured defensive observations; no raw payloads or identity.
        observations = db.query(Observation).filter_by(daughter_id=old.daughter_id, outcome="blocked").all()
        seen = {m["pattern_id"] for m in memory}
        for item in observations:
            pattern = "sha256:" + item.evidence_sha256[:32]
            if pattern not in seen:
                memory.append({"pattern_id": pattern, "attack_type": item.attack_type,
                               "block_method": item.block_method, "tool_born": item.tool_born,
                               "generation": item.generation})
                seen.add(pattern)
        new.inherited_memory = _safe_memory(memory)
        db.commit()
    _ledger(owner_id, "inheritance", new_daughter_id, {"parent": old.daughter_id, "generation": new.generation, "patterns": len(new.inherited_memory), "metrics_are_observations": True})
    return {"parent": old.daughter_id, "child": new.daughter_id, "generation": new.generation, "inherited_patterns": len(new.inherited_memory), "automatic_deployment": False}


def record_observation(*, owner_id: str, daughter_id: str, benchmark_id: str, attack_type: str,
                       outcome: str, block_method: str, tool_born: str, evidence_sha256: str) -> dict[str, Any]:
    _persistent_store_required()
    if outcome not in {"blocked", "detected", "missed", "false_positive"}:
        raise LifecycleError("outcome_invalid", "Unsupported research outcome.")
    if not re.fullmatch(r"[a-f0-9]{64}", evidence_sha256 or ""):
        raise LifecycleError("evidence_hash_invalid", "A real evidence artifact SHA-256 is required.")
    with SessionLocal() as db:
        row = db.get(Daughter, daughter_id)
        if not row or row.owner_id != owner_id or row.status != "research_active":
            raise LifecycleError("daughter_not_active", "Only an approved active daughter can record observations.", 403)
        observation = Observation(id=uuid.uuid4().hex, daughter_id=daughter_id, benchmark_id=benchmark_id[:120],
            attack_type=attack_type[:80], outcome=outcome, block_method=block_method[:80],
            tool_born=tool_born[:120], evidence_sha256=evidence_sha256, generation=row.generation, created_at=_now())
        db.add(observation)
        db.commit()
    _ledger(owner_id, "observation", daughter_id, {"benchmark_id": benchmark_id[:120], "attack_type": attack_type[:80], "outcome": outcome, "evidence_sha256": evidence_sha256})
    return {"recorded": True, "observation_id": observation.id}


def research_metrics(*, owner_id: str, generation: str | None = None) -> dict[str, Any]:
    _persistent_store_required()
    with SessionLocal() as db:
        daughters = db.query(Daughter).filter_by(owner_id=owner_id).all()
        result = []
        for row in daughters:
            if generation and f"G{row.generation}" != generation:
                continue
            observations = db.query(Observation).filter_by(daughter_id=row.daughter_id).all()
            faced = sum(1 for x in observations if x.outcome in {"blocked", "detected", "missed"})
            blocked = sum(1 for x in observations if x.outcome == "blocked")
            result.append({
                "daughter_id": row.daughter_id, "generation": f"G{row.generation}",
                "status": row.status, "birth_time": row.birth_time.isoformat(),
                "expiry": row.expiry.isoformat(), "attacks_faced": faced,
                "attacks_blocked": blocked, "new_tools_born": len({x.tool_born for x in observations if x.tool_born}),
                "offline_days": None, "offline_days_status": "not_measured",
                "user_data_lost": None, "user_data_loss_status": "not_measured_device_side",
                "evidence_records": len(observations),
            })
    return {"research_mode": True, "production_mode": False, "metrics": result,
            "note": "Server-observed records only. Offline days and local data loss require device-side signed attestations; zero is not asserted."}
