import json

import pytest

from fastapi_routes import workspace


def test_official_document_detection_recognizes_official_documents_and_institutional_proposals():
    body = workspace.WorkspaceExecuteInput(
        prompt="Make these official documents for an institutional introduction and collaboration proposal.",
        task="document",
    )
    assert workspace._is_official_document(body) is True


def test_multiple_document_payload_requires_exact_requested_count(monkeypatch):
    body = workspace.WorkspaceExecuteInput(
        task="document",
        format="pdf",
        document_count=2,
        document_style="official",
        title="RevelaCode Institutional Documents",
        prompt="Prepare an institutional introduction and a separate collaboration proposal.",
        official_metadata={"organization": "RevelaCode Software Solutions", "date": "12 November 2026"},
    )
    payload = {
        "documents": [
            {
                "title": "Institutional Introduction",
                "official_metadata": {"subject": "Institutional introduction"},
                "sections": [{"heading": "Overview", "level": 1, "paragraphs": ["Introduction text."]}],
            },
            {
                "title": "Collaboration Proposal",
                "official_metadata": {"subject": "Collaboration proposal"},
                "sections": [{"heading": "Proposal", "level": 1, "paragraphs": ["Proposal text."]}],
            },
        ]
    }
    monkeypatch.setattr(
        workspace,
        "_model_text",
        lambda *args, **kwargs: (json.dumps(payload), {"provider": "test", "model": "fixture"}),
    )
    documents, provider = workspace._multiple_document_payload(body, "RevelaCode", 2)
    assert [item["title"] for item in documents] == ["Institutional Introduction", "Collaboration Proposal"]
    assert all(item["official_metadata"]["organization"] == "RevelaCode Software Solutions" for item in documents)
    assert all(item["official_metadata"]["date"] == "12 November 2026" for item in documents)
    assert provider["provider"] == "test"


def test_multiple_document_payload_rejects_partial_model_response(monkeypatch):
    body = workspace.WorkspaceExecuteInput(
        task="document", format="pdf", document_count=2,
        prompt="Make two separate PDF documents.",
    )
    payload = {"documents": [{
        "title": "Only one",
        "sections": [{"heading": "Body", "paragraphs": ["Content"]}],
    }]}
    monkeypatch.setattr(workspace, "_model_text", lambda *args, **kwargs: (json.dumps(payload), {}))
    with pytest.raises(Exception, match="exactly 2 separate documents"):
        workspace._multiple_document_payload(body, "Document", 2)


def test_workspace_document_count_is_bounded():
    with pytest.raises(ValueError):
        workspace.WorkspaceExecuteInput(task="document", prompt="Create documents", document_count=5)



def test_natural_powerpoint_request_infers_pptx_when_format_was_not_selected():
    body = workspace.WorkspaceExecuteInput(
        task="auto",
        prompt="Generate power point slides explaining how RevelaAI works.",
    )
    assert "format" not in body.model_fields_set
    assert workspace._task_for(body) == "document"
    assert body.format == "powerpoint"


def test_explicit_word_format_is_not_overridden_by_presentation_words():
    body = workspace.WorkspaceExecuteInput(
        task="auto",
        format="word",
        prompt="Write a Word document explaining how to prepare a presentation.",
    )
    assert workspace._task_for(body) == "document"
    assert body.format == "word"


def test_presentation_payload_requires_structured_slide_json(monkeypatch):
    body = workspace.WorkspaceExecuteInput(
        task="document",
        format="powerpoint",
        title="RevelaAI capabilities",
        prompt="Generate a PowerPoint about RevelaAI.",
    )
    payload = {
        "title": "RevelaAI capabilities",
        "slides": [
            {"title": "Welcome", "subtitle": "Practical intelligence", "bullets": ["One", "Two"]},
            {"title": "Capabilities", "bullets": ["Research", "Documents"]},
        ],
    }
    monkeypatch.setattr(
        workspace,
        "_guardian_model_text",
        lambda *args, **kwargs: (json.dumps(payload), {"provider": "test", "model": "fixture"}),
    )
    slides, provider, title = workspace._presentation_payload(body, "Fallback")
    assert title == "RevelaAI capabilities"
    assert len(slides) == 2
    assert slides[0]["subtitle"] == "Practical intelligence"
    assert slides[1]["bullets"] == ["Research", "Documents"]
    assert provider["provider"] == "test"


def test_presentation_payload_rejects_markdown_only_outline(monkeypatch):
    from fastapi import HTTPException

    body = workspace.WorkspaceExecuteInput(
        task="document",
        format="powerpoint",
        prompt="Generate a PowerPoint presentation.",
    )
    monkeypatch.setattr(
        workspace,
        "_guardian_model_text",
        lambda *args, **kwargs: ("# Slide 1\\n- Just an outline", {"provider": "test"}),
    )
    with pytest.raises(HTTPException) as exc:
        workspace._presentation_payload(body, "Fallback")
    assert exc.value.status_code == 502
    assert exc.value.detail["code"] == "POWERPOINT_SLIDE_SCHEMA_INVALID"


def test_document_task_creates_and_verifies_real_pptx_artifact(monkeypatch):
    from types import SimpleNamespace

    body = workspace.WorkspaceExecuteInput(
        task="document",
        format="powerpoint",
        title="RevelaAI capabilities",
        prompt="Generate a PowerPoint presentation.",
    )
    payload = {
        "title": "RevelaAI capabilities",
        "slides": [
            {"title": "Welcome", "subtitle": "Practical intelligence", "bullets": ["One", "Two"]},
            {"title": "Capabilities", "bullets": ["Research", "Documents"]},
        ],
    }
    captured = {}
    monkeypatch.setattr(
        workspace,
        "_guardian_model_text",
        lambda *args, **kwargs: (json.dumps(payload), {"provider": "test"}),
    )

    def create_powerpoint(owner_id, presentation):
        captured["owner_id"] = owner_id
        captured["presentation"] = presentation
        return {
            "primary": {
                "filename": "RevelaAI-capabilities.pptx",
                "download_url": "https://files.example.test/revelaai.pptx",
                "file_id": "a" * 32,
            },
            "preview_file": {
                "filename": "RevelaAI-capabilities.pdf",
                "download_url": "https://files.example.test/revelaai.pdf",
                "file_id": "b" * 32,
            },
            "preview": {"type": "slides"},
        }

    monkeypatch.setattr(workspace, "create_powerpoint", create_powerpoint)
    result = workspace._document_task(
        body,
        "user-1",
        SimpleNamespace(base_url="https://revelaai.example.test/"),
    )
    assert captured["owner_id"] == "user-1"
    assert captured["presentation"]["title"] == "RevelaAI capabilities"
    assert len(captured["presentation"]["slides"]) == 2
    assert result["artifact"]["filename"].endswith(".pptx")
    assert result["verification"]["file_created"] is True
    assert result["verification"]["artifact_format"] == "pptx"
    assert result["verification"]["slide_count"] == 2



def test_word_and_pdf_deliverables_are_not_inferred_as_powerpoint():
    word = workspace.WorkspaceExecuteInput(
        task="auto",
        prompt="Create a Word document explaining how to prepare a presentation.",
    )
    pdf = workspace.WorkspaceExecuteInput(
        task="auto",
        prompt="Generate a PDF report about good slide design.",
    )
    assert workspace._task_for(word) == "document"
    assert word.format == "word"
    assert workspace._task_for(pdf) == "document"
    assert pdf.format == "word"
