from __future__ import annotations

from starlette.requests import Request

from fastapi_routes import workspace
from fastapi_routes.workspace import WorkspaceExecuteInput, _register_workspace_output
from services.artifact_service import register_artifact
from services.productivity_service import _write_artifact, create_csv, create_powerpoint, create_spreadsheet


def _setup(monkeypatch, tmp_path):
    monkeypatch.setenv("REVELAAI_PRODUCTIVITY_DIR", str(tmp_path / "files"))
    monkeypatch.setenv("REVELAAI_FILE_SIGNING_SECRET", "test-secret-with-at-least-32-characters")
    original_register = workspace.register_artifact

    def register_for_test(owner_id, records, *, artifact_type, title, preview=None, primary_file_id=None):
        return original_register(
            owner_id, records, artifact_type=artifact_type, title=title,
            preview=preview, primary_file_id=primary_file_id, source="uploaded",
        )

    monkeypatch.setattr(workspace, "register_artifact", register_for_test)
    request = Request({
        "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
        "method": "POST", "scheme": "https", "path": "/api/workspace/execute",
        "raw_path": b"/api/workspace/execute", "query_string": b"", "headers": [],
        "server": ("api.revelaai.test", 443), "client": ("127.0.0.1", 12345),
        "root_path": "",
    })
    return request


def test_generated_powerpoint_is_registered_as_editable_slide_deck(monkeypatch, tmp_path):
    request = _setup(monkeypatch, tmp_path)
    owner = "workspace-pptx-user"
    generated = create_powerpoint(owner, {
        "title": "Quarterly review",
        "slides": [{"title": "Overview", "subtitle": "Q4", "bullets": ["Revenue grew"]}],
    })
    result = {
        "format": "powerpoint",
        "artifact": generated["primary"],
        "preview_file": generated["preview_file"],
        "preview": generated["preview"],
    }
    output = _register_workspace_output(
        "document", result, owner, request,
        WorkspaceExecuteInput(task="document", format="powerpoint", prompt="Create slides"),
    )

    assert output["artifact"]["type"] == "slide_deck"
    assert output["artifact"]["editable_source"]["kind"] == "slide_deck"
    assert output["artifact"]["formats"] == ["PPTX", "PDF"]


def test_generated_workbook_is_registered_with_spreadsheet_source(monkeypatch, tmp_path):
    request = _setup(monkeypatch, tmp_path)
    owner = "workspace-xlsx-user"
    generated = create_spreadsheet(owner, {
        "title": "Sales",
        "sheets": [{"name": "Sales", "headers": ["Item", "Units"], "rows": [["Tea", 5]]}],
    })
    result = {"format": "spreadsheet", "artifact": generated}
    output = _register_workspace_output(
        "document", result, owner, request,
        WorkspaceExecuteInput(task="document", format="spreadsheet", prompt="Create workbook"),
    )

    assert output["artifact"]["type"] == "spreadsheet"
    assert output["artifact"]["editable_source"]["kind"] == "spreadsheet"
    assert output["artifact"]["formats"] == ["XLSX"]


def test_generated_csv_is_normalized_to_spreadsheet_editor_source(monkeypatch, tmp_path):
    request = _setup(monkeypatch, tmp_path)
    owner = "workspace-csv-user"
    generated = create_csv(owner, {"title": "Sales", "headers": ["Item", "Units"], "rows": [["Tea", 5]]})
    result = {"format": "csv", "artifact": generated}
    output = _register_workspace_output(
        "document", result, owner, request,
        WorkspaceExecuteInput(task="document", format="csv", prompt="Create CSV"),
    )

    source = output["artifact"]["editable_source"]
    assert output["artifact"]["type"] == "spreadsheet"
    assert source["kind"] == "spreadsheet"
    assert source["payload"]["sheets"][0]["headers"] == ["Item", "Units"]
    assert output["artifact"]["formats"] == ["CSV"]


def test_generated_markdown_is_registered_as_editable_document(monkeypatch, tmp_path):
    request = _setup(monkeypatch, tmp_path)
    owner = "workspace-markdown-user"
    generated = _write_artifact(
        owner, b"# Overview\nA generated document.\n",
        "overview.md", "text/markdown", preview={"type": "markdown"},
    )
    result = {
        "format": "markdown", "artifact": generated,
        "content": "# Overview\nA generated document.\n",
    }
    output = _register_workspace_output(
        "document", result, owner, request,
        WorkspaceExecuteInput(task="document", format="markdown", prompt="Create notes"),
    )

    source = output["artifact"]["editable_source"]
    assert output["artifact"]["type"] == "document"
    assert source["kind"] == "document"
    assert source["payload"]["sections"][0]["heading"] == "Overview"


def test_generated_image_edit_is_registered_with_image_studio_source(monkeypatch, tmp_path):
    request = _setup(monkeypatch, tmp_path)
    owner = "workspace-image-user"
    generated = _write_artifact(
        owner, b"png-bytes", "edited.png", "image/png",
        preview={"type": "image", "width": 64, "height": 48},
    )
    result = {"artifact": generated}
    output = _register_workspace_output(
        "image_edit", result, owner, request,
        WorkspaceExecuteInput(task="image_edit", prompt="Adjust image"),
    )

    source = output["artifact"]["editable_source"]
    assert output["artifact"]["type"] == "image"
    assert source["kind"] == "image"
    assert source["payload"]["base_file_id"] == generated["file_id"]


def test_generated_code_is_registered_with_editable_source_for_the_code_ide(monkeypatch, tmp_path):
    request = _setup(monkeypatch, tmp_path)
    owner = "workspace-code-user"
    source = "def hello():\\n    return 'hello'\\n"
    generated = _write_artifact(
        owner, source.encode("utf-8"), "hello.py", "text/x-python",
        preview={"type": "code", "language": "python", "characters": len(source)},
    )
    result = {"artifact": generated, "source_preview": source}
    output = _register_workspace_output(
        "code", result, owner, request,
        WorkspaceExecuteInput(task="code", language="python", prompt="Create a hello function"),
    )

    assert output["artifact"]["type"] == "code"
    assert output["artifact"]["editable_source"]["kind"] == "code"
    assert output["artifact"]["editable_source"]["payload"]["source"] == source
    assert output["artifact"]["editable_source"]["payload"]["extension"] == ".py"
