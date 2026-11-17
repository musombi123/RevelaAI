from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timedelta, timezone

import pytest

from core_evolve import lifecycle


class FakeResult:
    def __init__(self, modified_count=0):
        self.modified_count = modified_count


def _value(document, path):
    value = document
    for part in path.split("."):
        if not isinstance(value, dict):
            return None
        value = value.get(part)
    return value


def _matches(document, query):
    for key, expected in (query or {}).items():
        actual = _value(document, key)
        if isinstance(expected, dict):
            if "$in" in expected and actual not in expected["$in"]:
                return False
            if "$lte" in expected and not (actual is not None and actual <= expected["$lte"]):
                return False
            if "$gte" in expected and not (actual is not None and actual >= expected["$gte"]):
                return False
        elif actual != expected:
            return False
    return True


class FakeCursor:
    def __init__(self, rows):
        self.rows = list(rows)

    def sort(self, key, direction=-1):
        self.rows.sort(key=lambda item: _value(item, key) or datetime.min.replace(tzinfo=timezone.utc),
                       reverse=direction < 0)
        return self

    def limit(self, count):
        self.rows = self.rows[:max(0, int(count))]
        return self

    def __iter__(self):
        return iter(self.rows)


class FakeCollection:
    def __init__(self):
        self.rows = []

    def create_index(self, *args, **kwargs):
        return "ok"

    def insert_one(self, document):
        self.rows.append(deepcopy(document))
        return type("Insert", (), {"inserted_id": document.get("event_id") or document.get("instance_id")})()

    def find_one(self, query):
        return next((deepcopy(row) for row in self.rows if _matches(row, query)), None)

    def find(self, query=None):
        return FakeCursor([deepcopy(row) for row in self.rows if _matches(row, query or {})])

    def update_one(self, query, update):
        for row in self.rows:
            if _matches(row, query):
                for key, value in update.get("$set", {}).items():
                    row[key] = deepcopy(value)
                for key, value in update.get("$addToSet", {}).items():
                    row.setdefault(key, [])
                    if value not in row[key]:
                        row[key].append(deepcopy(value))
                return FakeResult(1)
        return FakeResult(0)

    def count_documents(self, query=None):
        return sum(1 for row in self.rows if _matches(row, query or {}))


class FakeDatabase:
    def __init__(self):
        self.collections = {}

    def __getitem__(self, name):
        return self.collections.setdefault(name, FakeCollection())


@pytest.fixture
def fake_store(monkeypatch):
    db = FakeDatabase()
    monkeypatch.setattr(lifecycle, "_store", lambda: db)
    monkeypatch.setattr(lifecycle, "_INDEXES_READY", False)
    return db


def test_birth_observation_review_retirement_and_inheritance(fake_store):
    owner = "operator-123"
    evidence = "a" * 64
    artifact = "b" * 64

    first = lifecycle.create_birth(
        system_id="revelaai-defensive-runtime",
        artifact_sha256=artifact,
        lease_days=30,
        actor_id=owner,
    )
    parent_id = first["instance"]["instance_id"]
    assert first["instance"]["generation"] == 1
    assert first["birth_record"]["lease_enforcement"] == "server_record_only"

    observation = lifecycle.record_observation(
        instance_id=parent_id,
        benchmark_id="lab-run-001",
        attack_class="auth_bruteforce",
        outcome="blocked",
        source="controlled_lab",
        evidence_sha256=evidence,
        control_id="auth_rate_limit",
        actor_id=owner,
    )
    assert observation["evidence_quality"] == "operator_recorded_not_independently_attested"

    review = lifecycle.review_memory(
        instance_id=parent_id,
        decision="approve",
        control_ids=["auth_rate_limit"],
        rationale="The controlled run contains a reproducible test result.",
        actor_id=owner,
    )
    assert review["decision"] == "approved"
    assert review["evidence_hash_count"] == 1

    retired = lifecycle.retire_instance(
        instance_id=parent_id,
        reason="End of the controlled generation window.",
        actor_id=owner,
    )
    assert retired["status"] == "retired"
    assert retired["user_data_deleted"] is False
    assert retired["keys_wiped"] is False

    child = lifecycle.create_birth(
        system_id="revelaai-defensive-runtime",
        artifact_sha256="c" * 64,
        lease_days=30,
        actor_id=owner,
        parent_instance_id=parent_id,
        consent_to_inherit=True,
    )
    assert child["instance"]["generation"] == 2
    assert child["instance"]["parent_instance_id"] == parent_id
    assert child["birth_record"]["inherited_control_ids"] == ["auth_rate_limit"]

    report = lifecycle.instance_report(child["instance"]["instance_id"])
    assert report["inherited_memory"]["control_ids"] == ["auth_rate_limit"]
    assert report["observations"]["cases_faced"] == 0
    assert report["claim_boundary"]["offline_survival_verified"] is False
    assert report["claim_boundary"]["performance_multiplier_claimed"] is False


def test_child_cannot_inherit_without_consent_or_approved_memory(fake_store):
    owner = "operator-123"
    parent = lifecycle.create_birth(
        system_id="revelaai",
        artifact_sha256="d" * 64,
        lease_days=30,
        actor_id=owner,
    )
    parent_id = parent["instance"]["instance_id"]
    lifecycle.retire_instance(
        instance_id=parent_id,
        reason="Retired before inheritance check.",
        actor_id=owner,
    )

    with pytest.raises(lifecycle.LifecycleError, match="consent"):
        lifecycle.create_birth(
            system_id="revelaai",
            artifact_sha256="e" * 64,
            lease_days=30,
            actor_id=owner,
            parent_instance_id=parent_id,
            consent_to_inherit=False,
        )

    with pytest.raises(lifecycle.LifecycleError, match="approved defensive memory"):
        lifecycle.create_birth(
            system_id="revelaai",
            artifact_sha256="e" * 64,
            lease_days=30,
            actor_id=owner,
            parent_instance_id=parent_id,
            consent_to_inherit=True,
        )


def test_only_evidence_backed_allowlisted_controls_can_be_approved(fake_store):
    owner = "operator-123"
    parent = lifecycle.create_birth(
        system_id="revelaai",
        artifact_sha256="f" * 64,
        lease_days=30,
        actor_id=owner,
    )
    parent_id = parent["instance"]["instance_id"]
    lifecycle.record_observation(
        instance_id=parent_id,
        benchmark_id="fixture-004",
        attack_class="sql_injection",
        outcome="missed",
        source="synthetic_fixture",
        evidence_sha256="1" * 64,
        actor_id=owner,
    )
    with pytest.raises(lifecycle.LifecycleError, match="recorded blocked/detected"):
        lifecycle.review_memory(
            instance_id=parent_id,
            decision="approve",
            control_ids=["parameterized_queries"],
            rationale="This is not supported by a positive observation.",
            actor_id=owner,
        )


def test_lease_expiry_is_recorded_without_deleting_the_instance(fake_store, monkeypatch):
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    monkeypatch.setattr(lifecycle, "utcnow", lambda: now)
    result = lifecycle.create_birth(
        system_id="revelaai",
        artifact_sha256="2" * 64,
        lease_days=1,
        actor_id="operator-123",
    )
    instance_id = result["instance"]["instance_id"]

    monkeypatch.setattr(lifecycle, "utcnow", lambda: now + timedelta(days=2))
    rows = lifecycle.list_instances("revelaai")
    assert rows[0]["status"] == "expired"
    assert any(row["event_type"] == "expired" for row in fake_store["living_events"].rows)
    assert fake_store["living_instances"].count_documents({"instance_id": instance_id}) == 1


def test_retirement_is_owner_scoped(fake_store):
    result = lifecycle.create_birth(
        system_id="revelaai",
        artifact_sha256="3" * 64,
        lease_days=30,
        actor_id="owner-a",
    )
    with pytest.raises(lifecycle.LifecycleError, match="owning operator"):
        lifecycle.retire_instance(
            instance_id=result["instance"]["instance_id"],
            reason="Attempt by a different operator.",
            actor_id="owner-b",
        )
