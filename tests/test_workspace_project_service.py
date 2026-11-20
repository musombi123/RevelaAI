from urllib.parse import urlparse

import pytest

import services.workspace_project_service as project_service


def test_create_web_project_writes_local_files_and_returns_signed_preview_and_zip(tmp_path, monkeypatch):
    monkeypatch.setattr(project_service, "storage_root", lambda: tmp_path)
    monkeypatch.setattr(project_service, "_signing_key", lambda: b"test-signing-key-32-bytes-long!!")

    def fake_create_artifact_file(owner_id, content, filename, mime_type, **kwargs):
        assert owner_id == "user-123"
        assert content[:2] == b"PK"
        assert filename.endswith(".zip")
        assert mime_type == "application/zip"
        return {"download_url": "/api/productivity/files/zip-1", "filename": filename, "mime_type": mime_type}

    monkeypatch.setattr(project_service, "create_artifact_file", fake_create_artifact_file)
    result = project_service.create_web_project(
        "user-123",
        {
            "title": "Demo site",
            "entrypoint": "index.html",
            "files": [
                {"path": "index.html", "content": "<h1>Hello</h1>"},
                {"path": "assets/site.css", "content": "body { color: navy; }"},
            ],
        },
    )

    assert result["storage"] == "local_filesystem"
    assert result["database_binary_storage"] is False
    assert result["file_count"] == 2
    assert result["zip_download_url"] == "/api/productivity/files/zip-1"

    parsed = urlparse(result["preview_url"])
    parts = parsed.path.split("/")
    owner_hash = parts[6]
    token = parts[7]
    path, mime = project_service.resolve_project_preview(
        result["project_id"], owner_hash, token, result["expires_at"], "index.html"
    )
    assert path.read_text(encoding="utf-8") == "<h1>Hello</h1>"
    assert mime.startswith("text/html")


def test_project_paths_cannot_escape_or_include_secrets():
    with pytest.raises(ValueError):
        project_service._safe_project_path("../outside.js")
    with pytest.raises(ValueError):
        project_service._safe_project_path(".env")
    with pytest.raises(ValueError):
        project_service._safe_project_path("config/service-account.json")


def test_project_preview_rejects_invalid_signature_and_expired_tokens(tmp_path, monkeypatch):
    monkeypatch.setattr(project_service, "storage_root", lambda: tmp_path)
    monkeypatch.setattr(project_service, "_signing_key", lambda: b"test-signing-key-32-bytes-long!!")

    def fake_create_artifact_file(owner_id, content, filename, mime_type, **kwargs):
        return {"download_url": "/zip", "filename": filename}

    monkeypatch.setattr(project_service, "create_artifact_file", fake_create_artifact_file)
    result = project_service.create_web_project(
        "user-456",
        {"title": "Site", "files": [{"path": "index.html", "content": "hi"}]},
    )
    parsed = urlparse(result["preview_url"])
    parts = parsed.path.split("/")
    owner_hash, token = parts[6], parts[7]
    with pytest.raises(PermissionError):
        project_service.resolve_project_preview(result["project_id"], owner_hash, "bad-token", result["expires_at"], "index.html")
    with pytest.raises(PermissionError):
        project_service.resolve_project_preview(result["project_id"], owner_hash, token, 1, "index.html")
