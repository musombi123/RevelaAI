from __future__ import annotations

from services.artifact_service import register_artifact, register_artifact_version
from services.productivity_service import _write_artifact


def test_original_file_link_remains_available_after_new_version(tmp_path, monkeypatch):
    monkeypatch.setenv("REVELAAI_PRODUCTIVITY_DIR", str(tmp_path / "files"))
    monkeypatch.setenv("REVELAAI_FILE_SIGNING_SECRET", "test-secret-with-at-least-32-characters")
    owner_id = "studio-library-test-user"

    original = _write_artifact(
        owner_id, b"original", "proposal-original.docx",
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        preview={"type": "document"},
    )
    artifact = register_artifact(
        owner_id, [original], artifact_type="document",
        title="Proposal", preview={"type": "document"},
        primary_file_id=original["file_id"], source="uploaded",
    )
    assert artifact["original_filename"] == "proposal-original.docx"
    assert artifact["original_download_url"]

    edited = _write_artifact(
        owner_id, b"edited", "proposal-edited.docx",
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        preview={"type": "document"},
    )
    updated = register_artifact_version(
        owner_id, artifact["id"], [edited],
        preview={"type": "document"},
        primary_file_id=edited["file_id"],
    )

    assert updated["filename"] == "proposal-edited.docx"
    assert updated["download_url"]
    assert updated["original_filename"] == "proposal-original.docx"
    assert updated["original_download_url"]
    assert updated["original_download_url"] != updated["download_url"]
    assert updated["version"] == 2
