from __future__ import annotations

from services import memory_store


class CaptureCollection:
    def __init__(self):
        self.update = None

    def update_one(self, query, update, upsert=False):
        self.update = update


def test_explicit_profession_education_institution_and_project_are_remembered(monkeypatch):
    collection = CaptureCollection()
    monkeypatch.setattr(memory_store, "memories", lambda: collection)

    count = memory_store._remember_best_things(
        "user-123",
        "I work as a full-stack developer. I am studying BBIT. "
        "I study at Technical University of Mombasa. "
        "I am currently building RevelaCode Software Solutions.",
    )

    assert count >= 4
    stored = collection.update["$set"]
    assert stored["bestThings.profession"] == "full-stack developer"
    assert stored["bestThings.education"] == "BBIT"
    assert stored["bestThings.institution"] == "Technical University of Mombasa"
    assert stored["bestThings.projects"] == "RevelaCode Software Solutions"


def test_memory_does_not_mistake_study_institution_for_course(monkeypatch):
    collection = CaptureCollection()
    monkeypatch.setattr(memory_store, "memories", lambda: collection)

    memory_store._remember_best_things(
        "user-123",
        "I study at Technical University of Mombasa.",
    )

    stored = collection.update["$set"]
    assert "bestThings.institution" in stored
    assert "bestThings.education" not in stored
