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
    assert pdf.format == "pdf"



@pytest.mark.parametrize(
    ("prompt", "expected_task", "expected_format", "expected_language", "expected_image_format"),
    [
        ("Create a Word document as .docx", "document", "word", "", ""),
        ("Export this report as .pdf", "document", "pdf", "", ""),
        ("Generate presentation slides as .pptx", "document", "powerpoint", "", ""),
        ("Create an Excel workbook as .xlsx", "document", "spreadsheet", "", ""),
        ("Export this table as .csv", "document", "csv", "", ""),
        ("Create a Markdown guide as .md", "document", "markdown", "", ""),
        ("Create a plain text file as .txt", "document", "text", "", ""),
        ("Generate source code as .json", "code", "word", "json", ""),
        ("Generate a poster as .svg", "image", "word", "", "svg"),
        ("Generate an image as .jpg", "image", "word", "", "jpg"),
        ("Create a promotional poster as .pdf", "image", "pdf", "", "pdf"),
        ("Generate an XML source file as .xml", "code", "word", "xml", ""),
        ("Generate a YAML config file as .yaml", "code", "word", "yaml", ""),
        ("Generate a YML config file as .yml", "code", "word", "yml", ""),
        ("Generate a TOML config file as .toml", "code", "word", "toml", ""),
        ("Generate an INI config file as .ini", "code", "word", "ini", ""),
        ("Convert this DOCX report to PDF", "document", "pdf", "", ""),
    ],
)
def test_workspace_infers_requested_export_extension(
    prompt, expected_task, expected_format, expected_language, expected_image_format
):
    body = workspace.WorkspaceExecuteInput(task="auto", prompt=prompt)
    assert workspace._task_for(body) == expected_task
    assert body.format == expected_format
    assert body.language == expected_language
    assert body.image_options.get("output_format", "") == expected_image_format


def test_explicit_code_task_is_not_overridden_by_default_word_format():
    body = workspace.WorkspaceExecuteInput(task="code", prompt="Generate Python source.")
    assert workspace._task_for(body) == "code"


def test_unsupported_legacy_export_extension_is_rejected_without_substitution():
    from fastapi import HTTPException

    body = workspace.WorkspaceExecuteInput(
        task="auto",
        prompt="Export this official report as .doc",
    )
    with pytest.raises(HTTPException) as exc:
        workspace._task_for(body)
    assert exc.value.status_code == 415
    assert exc.value.detail["code"] == "EXPORT_FORMAT_NOT_SUPPORTED"
    assert exc.value.detail["extension"] == ".doc"


def test_plain_text_export_creates_a_real_txt_file_without_markdown(monkeypatch):
    from types import SimpleNamespace

    body = workspace.WorkspaceExecuteInput(
        task="document",
        format="text",
        title="RevelaAI quick guide",
        prompt="Create a plain text guide explaining RevelaAI.",
    )
    captured = {}

    def generate(prompt, **kwargs):
        captured["prompt"] = prompt
        return "RevelaAI Guide\\nUse the right tool.", {"provider": "fixture"}

    def write_artifact(owner_id, content, filename, mime_type, **kwargs):
        captured["content"] = content.decode("utf-8")
        return {
            "filename": filename,
            "mime_type": mime_type,
            "download_url": "/api/files/guide",
            "file_id": "a" * 32,
        }

    monkeypatch.setattr(workspace, "_guardian_model_text", generate)
    monkeypatch.setattr(workspace, "_write_artifact", write_artifact)
    result = workspace._document_task(
        body,
        "user-1",
        SimpleNamespace(base_url="https://revelaai.example.test/"),
    )

    assert result["format"] == "text"
    assert result["artifact"]["filename"] == "RevelaAI-quick-guide.txt"
    assert result["artifact"]["mime_type"] == "text/plain"
    assert result["verification"]["file_created"] is True
    assert "Do not use Markdown" in captured["prompt"]
    assert captured["content"].startswith("RevelaAI Guide")



@pytest.mark.parametrize(
    ("output_format", "expected_extension", "expected_mime"),
    [
        ("png", ".png", "image/png"),
        ("jpg", ".jpg", "image/jpeg"),
        ("pdf", ".pdf", "application/pdf"),
        ("svg", ".svg", "image/svg+xml"),
    ],
)
def test_image_edit_creates_the_requested_export_and_png_preview(
    monkeypatch, output_format, expected_extension, expected_mime
):
    from io import BytesIO
    from types import SimpleNamespace
    from PIL import Image

    png = BytesIO()
    Image.new("RGBA", (24, 12), (40, 100, 180, 255)).save(png, format="PNG")
    created = []

    monkeypatch.setattr(workspace, "_image_entitlement", lambda _request: None)
    # The route's entitlement lookup is an external boundary; keep this unit
    # test focused on deterministic image rendering rather than auth headers.
    monkeypatch.setattr(workspace, "_entitlement", lambda _request: {})
    monkeypatch.setattr(workspace, "_plan_tier", lambda _entitlement: "free")
    monkeypatch.setattr(workspace, "_request_timezone", lambda _request: "Africa/Nairobi")
    monkeypatch.setattr(workspace, "_enforce_limit", lambda *args, **kwargs: None)
    monkeypatch.setattr(workspace, "_record", lambda *args, **kwargs: None)
    monkeypatch.setattr(
        workspace,
        "edit_image",
        lambda *_args: (png.getvalue(), 24, 12),
    )

    def write_artifact(_owner, data, filename, mime_type, **_kwargs):
        record = {
            "filename": filename,
            "mime_type": mime_type,
            "download_url": "/api/productivity/files/" + str(len(created) + 1),
            "file_id": (str(len(created) + 1) * 32)[:32],
            "bytes": data,
        }
        created.append(record)
        return record

    monkeypatch.setattr(workspace, "_write_artifact", write_artifact)
    body = workspace.WorkspaceExecuteInput(
        task="image_edit",
        prompt="Edit the attached image and export it.",
        image_base64="unused-test-payload",
        operations=[{"type": "rotate", "degrees": 90}],
        image_options={"output_format": output_format},
    )
    request = SimpleNamespace(
        base_url="https://revelaai.example.test/",
        headers={"X-Country": "KE"},
    )
    result = workspace._image_edit_task(body, "image-user", request)

    assert result["artifact"]["filename"].endswith(expected_extension)
    assert result["artifact"]["mime_type"] == expected_mime
    assert result["image"]["format"] == output_format
    assert result["verification"]["file_created"] is True
    if output_format == "png":
        assert result["additional_files"] == []
    else:
        assert result["additional_files"][0]["filename"].endswith(".png")
        assert result["additional_files"][0]["mime_type"] == "image/png"



def test_named_webp_export_is_rejected_instead_of_falling_back_to_png():
    from fastapi import HTTPException

    body = workspace.WorkspaceExecuteInput(
        task="auto",
        prompt="Generate a WEBP image for the website.",
    )
    with pytest.raises(HTTPException) as exc:
        workspace._task_for(body)
    assert exc.value.status_code == 415
    assert exc.value.detail["code"] == "EXPORT_FORMAT_NOT_SUPPORTED"
    assert exc.value.detail["extension"] == ".webp"
