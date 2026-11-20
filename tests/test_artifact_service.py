import json
import time

import pytest

from services import artifact_service, productivity_service


def _store(monkeypatch, tmp_path):
    monkeypatch.setattr(productivity_service, "storage_root", lambda: tmp_path)
    monkeypatch.setattr(artifact_service, "storage_root", lambda: tmp_path)
    monkeypatch.setattr(productivity_service, "_signing_key", lambda: b"x" * 48)
    monkeypatch.setattr(artifact_service, "_signing_key", lambda: b"x" * 48)


def test_register_artifact_returns_24_hour_signed_exports_and_preview(tmp_path, monkeypatch):
    _store(monkeypatch, tmp_path)
    stored = productivity_service._write_artifact(
        "user-1", b"%PDF-1.7 test", "brief.pdf", "application/pdf",
        preview={"type": "pdf"}, retention_seconds=86400,
    )
    artifact = artifact_service.register_artifact(
        "user-1", [stored], artifact_type="document", title="A brief",
        preview={"type": "pdf"}, primary_file_id=stored["file_id"],
    )

    assert artifact["id"]
    assert artifact["type"] == "document"
    assert artifact["title"] == "A brief"
    assert artifact["formats"] == ["PDF"]
    assert artifact["download_url"].startswith("/api/productivity/files/")
    assert artifact["preview_url"].endswith("&inline=true")
    assert artifact["version"] == 1
    assert artifact["edit_state"] == "idle"
    assert artifact["canva_design_id"] is None


def test_artifact_is_owner_scoped(tmp_path, monkeypatch):
    _store(monkeypatch, tmp_path)
    stored = productivity_service._write_artifact(
        "owner-a", b"hello", "notes.txt", "text/plain",
    )
    artifact = artifact_service.register_artifact(
        "owner-a", [stored], artifact_type="document", title="Notes",
    )

    with pytest.raises(FileNotFoundError):
        artifact_service.get_artifact("owner-b", artifact["id"])


def test_refresh_renews_all_export_links_for_24_hours(tmp_path, monkeypatch):
    _store(monkeypatch, tmp_path)
    pdf = productivity_service._write_artifact(
        "user-2", b"%PDF-1.7 test", "deck.pdf", "application/pdf",
    )
    pptx = productivity_service._write_artifact(
        "user-2", b"PK fake office", "deck.pptx",
        "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    )
    artifact = artifact_service.register_artifact(
        "user-2", [pptx, pdf], artifact_type="slide_deck", title="Deck",
        primary_file_id=pptx["file_id"],
    )
    before = artifact["download_expires_at"]
    refreshed, link = artifact_service.refresh_artifact_downloads(
        "user-2", artifact["id"], "PPTX",
    )

    assert refreshed["download_expires_at"] >= before
    assert refreshed["formats"] == ["PPTX", "PDF"]
    assert link in refreshed["format_downloads"].values()
    assert "sig=" in link


def test_refresh_rejects_unavailable_format(tmp_path, monkeypatch):
    _store(monkeypatch, tmp_path)
    stored = productivity_service._write_artifact(
        "user-3", b"hello", "notes.txt", "text/plain",
    )
    artifact = artifact_service.register_artifact(
        "user-3", [stored], artifact_type="document", title="Notes",
    )
    with pytest.raises(ValueError, match="format is not available"):
        artifact_service.refresh_artifact_downloads("user-3", artifact["id"], "PPTX")


def test_listing_is_limited_and_only_returns_owners_artifacts(tmp_path, monkeypatch):
    _store(monkeypatch, tmp_path)
    for index in range(3):
        stored = productivity_service._write_artifact(
            "user-4", f"file-{index}".encode(), f"file-{index}.txt", "text/plain",
        )
        artifact_service.register_artifact(
            "user-4", [stored], artifact_type="document", title=f"Doc {index}",
        )
    assert len(artifact_service.list_artifacts("user-4", 2)) == 2
    assert artifact_service.list_artifacts("user-other") == []


def test_abandoned_studio_edit_lease_expires_and_releases_artifact(tmp_path, monkeypatch):
    _store(monkeypatch, tmp_path)
    stored = productivity_service._write_artifact(
        "studio-user", b"hello", "notes.txt", "text/plain",
    )
    artifact = artifact_service.register_artifact(
        "studio-user", [stored], artifact_type="document", title="Notes",
    )

    opened = artifact_service.set_artifact_edit_state(
        "studio-user", artifact["id"], "user_editing",
    )
    assert opened["edit_state"] == "user_editing"
    manifest = artifact_service._load_manifest("studio-user", artifact["id"])
    assert manifest["edit_expires_at"] > int(time.time())

    manifest["edit_expires_at"] = int(time.time()) - 1
    artifact_service._atomic_json(
        artifact_service._manifest_path("studio-user", artifact["id"]),
        manifest,
    )

    recovered = artifact_service.get_artifact("studio-user", artifact["id"])
    assert recovered["edit_state"] == "idle"
    assert recovered["review_due"] is True
    assert artifact_service._load_manifest("studio-user", artifact["id"])["edit_expires_at"] is None
