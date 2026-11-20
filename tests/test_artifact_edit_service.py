import json
import pytest

from services import artifact_edit_service, artifact_service, productivity_service


def _store(monkeypatch, tmp_path):
    monkeypatch.setattr(productivity_service, "storage_root", lambda: tmp_path)
    monkeypatch.setattr(artifact_service, "storage_root", lambda: tmp_path)
    monkeypatch.setattr(productivity_service, "_signing_key", lambda: b"x" * 48)
    monkeypatch.setattr(artifact_service, "_signing_key", lambda: b"x" * 48)


def _document_artifact(owner="edit-user"):
    stored = productivity_service._write_artifact(
        owner, b"%PDF-1.7 original", "original.pdf", "application/pdf",
    )
    source = {
        "kind": "document",
        "payload": {
            "title": "Editable report",
            "sections": [{"heading": "Introduction", "paragraphs": ["Original paragraph"]}],
            "document_style": "standard",
            "official_metadata": {},
        },
    }
    return artifact_service.register_artifact(
        owner, [stored], artifact_type="document", title="Editable report",
        preview={"type": "document", "images_embedded": 0, "editable_source": source, "source_complete": True},
        primary_file_id=stored["file_id"],
    )


def test_canva_editing_blocks_ai_and_return_sets_review_prompt(tmp_path, monkeypatch):
    _store(monkeypatch, tmp_path)
    artifact = _document_artifact()
    opened = artifact_edit_service.transition_artifact_editor("edit-user", artifact["id"], "user_opened")
    assert opened["edit_state"] == "user_editing"

    with pytest.raises(artifact_edit_service.ArtifactEditError) as error:
        artifact_edit_service.propose_artifact_edit(
            "edit-user", artifact["id"], "Change the introduction paragraph",
        )
    assert error.value.code == "USER_EDITING_ACTIVE"

    returned = artifact_edit_service.transition_artifact_editor("edit-user", artifact["id"], "returned")
    assert returned["edit_state"] == "idle"
    assert returned["review_due"] is True


def test_proposal_requires_exact_before_value_and_explicit_confirm(tmp_path, monkeypatch):
    _store(monkeypatch, tmp_path)
    artifact = _document_artifact()
    monkeypatch.setattr(artifact_edit_service, "ask_hf", lambda *args, **kwargs: {
        "success": True,
        "response": json.dumps({
            "field_path": "sections[0].paragraphs[0]",
            "before": "Original paragraph",
            "after": "Improved paragraph",
            "rationale": "Clarifies the opening sentence.",
            "guide": "Select the introduction paragraph and replace it with the revised sentence.",
        }),
    })

    proposed = artifact_edit_service.propose_artifact_edit(
        "edit-user", artifact["id"], "Improve the introduction paragraph", mode="guide_me",
    )
    assert proposed["requires_confirmation"] is True
    assert proposed["artifact"]["edit_state"] == "ai_editing"
    assert proposed["proposal"]["before"] == "Original paragraph"
    assert proposed["proposal"]["after"] == "Improved paragraph"
    assert proposed["proposal"]["guide"]

    current = artifact_service.get_artifact("edit-user", artifact["id"])
    with pytest.raises(artifact_edit_service.ArtifactEditError):
        artifact_edit_service.confirm_artifact_edit(
            "edit-user", artifact["id"], proposed["proposal"]["proposal_id"],
            expected_version=current["version"] + 1,
        )

    confirmed = artifact_edit_service.confirm_artifact_edit(
        "edit-user", artifact["id"], proposed["proposal"]["proposal_id"],
        expected_version=current["version"],
    )
    assert confirmed["version"] == 2
    assert confirmed["edit_state"] == "idle"
    assert "DOCX" in confirmed["formats"]
    manifest = artifact_service._load_manifest("edit-user", artifact["id"])
    new_source = manifest["preview"]["editable_source"]["payload"]
    assert new_source["sections"][0]["paragraphs"][0] == "Improved paragraph"
    old_snapshot = manifest["history"][0]
    assert old_snapshot["version"] == 1
    assert old_snapshot["format_files"]["PDF"] != manifest["format_files"]["PDF"]


def test_undo_redo_restore_immutable_export_sets(tmp_path, monkeypatch):
    _store(monkeypatch, tmp_path)
    artifact = _document_artifact()
    first_manifest = artifact_service._load_manifest("edit-user", artifact["id"])
    first_files = dict(first_manifest["format_files"])

    generated = productivity_service.create_word_document("edit-user", {
        "title": "Editable report",
        "sections": [{"heading": "Introduction", "paragraphs": ["Version two paragraph"]}],
    })
    second = artifact_service.register_artifact_version(
        "edit-user", artifact["id"], generated["files"],
        preview=generated["preview"], primary_file_id=generated["primary"]["file_id"],
    )
    assert second["version"] == 2

    undone = artifact_edit_service.transition_artifact_editor("edit-user", artifact["id"], "undo")
    assert undone["version"] == 1
    assert artifact_service._load_manifest("edit-user", artifact["id"])["format_files"] == first_files

    redone = artifact_edit_service.transition_artifact_editor("edit-user", artifact["id"], "redo")
    assert redone["version"] == 2
    assert redone["can_undo"] is True


def test_user_takeover_cancels_pending_ai_proposal(tmp_path, monkeypatch):
    _store(monkeypatch, tmp_path)
    artifact = _document_artifact()
    proposed = artifact_edit_service.store_artifact_edit_proposal(
        "edit-user", artifact["id"],
        {
            "base_version": 1,
            "field_path": "sections[0].paragraphs[0]",
            "before": "Original paragraph",
            "after": "AI proposal",
        },
        mode="do_it_for_me",
    )
    assert proposed["edit_state"] == "ai_editing"

    opened = artifact_edit_service.transition_artifact_editor("edit-user", artifact["id"], "user_opened")
    assert opened["edit_state"] == "user_editing"
    assert opened["pending_edit"] is None


def test_artifact_without_source_fails_safely(tmp_path, monkeypatch):
    _store(monkeypatch, tmp_path)
    stored = productivity_service._write_artifact("edit-user", b"hello", "code.py", "text/x-python")
    artifact = artifact_service.register_artifact(
        "edit-user", [stored], artifact_type="other", title="Code file",
        preview={"type": "code", "characters": 5},
    )
    with pytest.raises(artifact_edit_service.ArtifactEditError) as error:
        artifact_edit_service.propose_artifact_edit("edit-user", artifact["id"], "Rename the function")
    assert error.value.code == "ARTIFACT_SOURCE_NOT_EDITABLE"


def test_plain_text_and_markdown_renderers_preserve_document_sections_and_tables():
    payload = {
        "title": "Project brief",
        "sections": [{
            "heading": "Overview",
            "level": 2,
            "paragraphs": ["A clear introduction."],
            "tables": [{"headers": ["Item", "Value"], "rows": [["Users", "120"]]}],
        }],
    }

    markdown = artifact_edit_service._document_text_payload(payload, markdown=True)
    plain_text = artifact_edit_service._document_text_payload(payload, markdown=False)

    assert "# Project brief" in markdown
    assert "## Overview" in markdown
    assert "| Item | Value |" in markdown
    assert "| Users | 120 |" in markdown
    assert "Project brief" in plain_text
    assert "Overview" in plain_text
    assert "Item\tValue" in plain_text
    assert "Users\t120" in plain_text


def test_image_editor_cannot_switch_the_artifact_original_source(tmp_path, monkeypatch):
    _store(monkeypatch, tmp_path)
    original = productivity_service._write_artifact(
        "image-user", b"original-image", "banner.png", "image/png",
    )
    source = {
        "kind": "image",
        "payload": {
            "base_file_id": original["file_id"],
            "extension": ".png",
            "width": 20,
            "height": 20,
            "transform": {
                "rotation": 0,
                "brightness": 100,
                "contrast": 100,
                "saturation": 100,
                "grayscale": 0,
                "flip_x": False,
                "flip_y": False,
            },
        },
    }
    artifact = artifact_service.register_artifact(
        "image-user", [original], artifact_type="image", title="Banner",
        preview={"type": "image", "editable_source": source},
        primary_file_id=original["file_id"],
        source="uploaded",
    )
    artifact_service.set_artifact_edit_state("image-user", artifact["id"], "user_editing")

    tampered = {
        **source,
        "payload": {**source["payload"], "base_file_id": "0" * 32},
    }
    with pytest.raises(artifact_edit_service.ArtifactEditError) as error:
        artifact_edit_service.save_native_artifact_source(
            "image-user", artifact["id"], tampered, expected_version=1,
        )

    assert error.value.code == "IMAGE_SOURCE_MISMATCH"
    assert artifact_service.get_artifact("image-user", artifact["id"])["version"] == 1


def _code_artifact(owner="code-edit-user", source=None):
    original = source if source is not None else (
        "def total(values):\n"
        "    # Preserve the public function contract.\n"
        "    return sum(values) + missing_adjustment\n"
        "\n"
        "print(total([1, 2, 3]))\n"
    )
    stored = productivity_service._write_artifact(
        owner, original.encode("utf-8"), "calculator.py", "text/x-python",
        preview={"type": "code", "source_preview": original[:20000]},
    )
    editable = {
        "kind": "code",
        "payload": {"source": original, "extension": ".py", "language": "python"},
    }
    artifact = artifact_service.register_artifact(
        owner, [stored], artifact_type="code", title="Calculator",
        preview={"type": "code", "source_preview": original[:20000], "editable_source": editable},
        primary_file_id=stored["file_id"],
    )
    return artifact, original


def test_code_repair_proposal_preserves_full_before_source_and_requires_confirmation(tmp_path, monkeypatch):
    _store(monkeypatch, tmp_path)
    artifact, original = _code_artifact()
    corrected = (
        "def total(values):\n"
        "    return sum(values)\n"
        "\n"
        "print(total([1, 2, 3]))\n"
    )
    captured = {}

    def fake_ask_hf(prompt, **kwargs):
        captured["prompt"] = prompt
        captured["system_prompt"] = kwargs.get("system_prompt")
        return {
            "success": True,
            "response": json.dumps({
                "field_path": "source",
                "after": corrected,
                "rationale": "The function referenced an undefined variable.",
                "guide": "The undefined adjustment was removed.",
            }),
        }

    monkeypatch.setattr(artifact_edit_service, "ask_hf", fake_ask_hf)
    proposal = artifact_edit_service.propose_artifact_edit(
        "code-edit-user",
        artifact["id"],
        "Fix the NameError reported by the code runner.",
    )

    assert proposal["requires_confirmation"] is True
    assert proposal["proposal"]["field_path"] == "source"
    assert proposal["proposal"]["before"] == original
    assert proposal["proposal"]["after"] == corrected
    assert "undefined variable" in proposal["proposal"]["rationale"]
    assert "Current complete source file" in captured["prompt"]
    assert "code repair assistant" in captured["system_prompt"].lower()

    unchanged = artifact_service.get_artifact("code-edit-user", artifact["id"])
    assert unchanged["version"] == 1
    assert artifact_service._load_manifest("code-edit-user", artifact["id"])["preview"]["editable_source"]["payload"]["source"] == original

    confirmed = artifact_edit_service.confirm_artifact_edit(
        "code-edit-user",
        artifact["id"],
        proposal["proposal"]["proposal_id"],
        expected_version=1,
    )
    assert confirmed["version"] == 2
    updated = artifact_service._load_manifest("code-edit-user", artifact["id"])
    assert updated["preview"]["editable_source"]["payload"]["source"] == corrected
    assert updated["history"][0]["version"] == 1


def test_code_repair_rejects_source_over_limit_before_calling_provider(tmp_path, monkeypatch):
    _store(monkeypatch, tmp_path)
    artifact, _original = _code_artifact(source="x = 1\n" + ("# comment\n" * 2500))
    provider = __import__("unittest.mock", fromlist=["Mock"]).Mock()
    monkeypatch.setattr(artifact_edit_service, "ask_hf", provider)

    with pytest.raises(artifact_edit_service.ArtifactEditError) as error:
        artifact_edit_service.propose_artifact_edit(
            "code-edit-user", artifact["id"], "Fix the source.",
        )

    assert error.value.code == "CODE_REPAIR_SOURCE_TOO_LARGE"
    provider.assert_not_called()


def test_native_code_editor_saves_supported_non_browser_language_versions(tmp_path, monkeypatch):
    _store(monkeypatch, tmp_path)
    artifact, original = _code_artifact(source="package main\\n\\nfunc main() {}\\n")
    opened = artifact_edit_service.transition_artifact_editor(
        "code-edit-user", artifact["id"], "user_opened",
    )
    assert opened["edit_state"] == "user_editing"

    updated = artifact_edit_service.save_native_artifact_source(
        "code-edit-user",
        artifact["id"],
        {
            "kind": "code",
            "payload": {
                "source": "package main\\n\\nfunc main() { println(\"hello\") }\\n",
                "extension": ".go",
                "language": "go",
            },
        },
        expected_version=1,
    )

    assert updated["version"] == 2
    assert updated["editable_source"]["payload"]["extension"] == ".go"
    assert updated["editable_source"]["payload"]["source"] == "package main\\n\\nfunc main() { println(\"hello\") }\\n"
