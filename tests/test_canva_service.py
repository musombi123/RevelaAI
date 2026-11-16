import base64
import hashlib
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from revela_platform.database import (
    Base,
    CanvaConnectionRecord,
    CanvaOAuthStateRecord,
)
from services import canva_service


def _db(monkeypatch):
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)
    monkeypatch.setattr(canva_service, "SessionLocal", factory)
    return factory


def _config(monkeypatch):
    monkeypatch.setenv("CANVA_CLIENT_ID", "client-id")
    monkeypatch.setenv("CANVA_CLIENT_SECRET", "client-secret")
    monkeypatch.setenv("CANVA_REDIRECT_URI", "https://revelaai.example/api/artifacts/canva/callback")
    monkeypatch.setenv("CANVA_TOKEN_ENCRYPTION_KEY", "test-encryption-secret-long-enough-32-bytes")


def test_oauth_start_persists_single_use_encrypted_pkce_state(monkeypatch):
    factory = _db(monkeypatch)
    _config(monkeypatch)

    authorization_url = canva_service.create_oauth_authorization("revelacode-user-1")
    params = parse_qs(urlsplit(authorization_url).query)
    state = params["state"][0]
    state_hash = hashlib.sha256(state.encode("ascii")).hexdigest()

    assert urlsplit(authorization_url).hostname == "www.canva.com"
    assert params["code_challenge_method"] == ["S256"]
    assert len(params["code_challenge"][0]) == 43

    with factory() as session:
        row = session.get(CanvaOAuthStateRecord, state_hash)
        assert row is not None
        assert row.user_id == "revelacode-user-1"
        assert row.code_verifier_encrypted != b""
        assert state not in row.code_verifier_encrypted.decode("latin1", errors="ignore")


def test_oauth_callback_encrypts_tokens_and_consumes_state(monkeypatch):
    factory = _db(monkeypatch)
    _config(monkeypatch)
    authorization_url = canva_service.create_oauth_authorization("user-2")
    state = parse_qs(urlsplit(authorization_url).query)["state"][0]

    class Response:
        status_code = 200

        @staticmethod
        def json():
            return {
                "access_token": "access-secret-value",
                "refresh_token": "refresh-secret-value",
                "expires_in": 3600,
                "scope": "design:content:write design:content:read",
            }

    monkeypatch.setattr(canva_service.requests, "post", lambda *args, **kwargs: Response())
    connected_user = canva_service.complete_oauth("authorization-code", state)
    assert connected_user == "user-2"
    status = canva_service.canva_connection_status("user-2")
    assert status["connected"] is True
    assert "access_token" not in status

    with factory() as session:
        row = session.get(CanvaConnectionRecord, "user-2")
        assert row is not None
        assert row.access_token_encrypted != b"access-secret-value"
        assert row.refresh_token_encrypted != b"refresh-secret-value"
        assert canva_service._decrypt(row.access_token_encrypted) == "access-secret-value"
        state_hash = hashlib.sha256(state.encode("ascii")).hexdigest()
        assert session.get(CanvaOAuthStateRecord, state_hash) is None

    assert canva_service.get_access_token("user-2") == "access-secret-value"


def test_import_starts_an_async_canva_job(monkeypatch, tmp_path):
    _config(monkeypatch)
    from services import artifact_service

    source_file = tmp_path / "report.pdf"
    source_file.write_bytes(b"%PDF-1.7 test")
    monkeypatch.setattr(artifact_service, "_load_manifest", lambda owner, artifact_id: {
        "title": "RevelaCode report",
        "format_files": {"PDF": "a" * 32},
    })
    monkeypatch.setattr(artifact_service, "_file_metadata", lambda owner, file_id: (
        source_file, {"filename": "report.pdf", "mime_type": "application/pdf"}
    ))
    monkeypatch.setattr(canva_service, "get_access_token", lambda user: "user-access-token")
    calls = {}

    class Response:
        status_code = 202

        @staticmethod
        def json():
            return {"job": {"id": "import-job-1", "status": "in_progress"}}

    def fake_post(url, **kwargs):
        calls["url"] = url
        calls["headers"] = kwargs["headers"]
        calls["data"] = kwargs["data"]
        return Response()

    monkeypatch.setattr(canva_service.requests, "post", fake_post)
    monkeypatch.setattr(artifact_service, "update_artifact_canva", lambda owner, artifact_id, **kw: calls.update(kw))

    result = canva_service.start_import("user-3", "b" * 32)
    assert result == {"job_id": "import-job-1", "status": "in_progress"}
    assert calls["url"].endswith("/imports")
    assert calls["data"] == b"%PDF-1.7 test"
    assert calls["headers"]["Authorization"] == "Bearer user-access-token"
    assert calls["canva_job_id"] == "import-job-1"


def test_import_poll_stores_design_id_and_edit_url(monkeypatch):
    from services import artifact_service

    monkeypatch.setattr(artifact_service, "_load_manifest", lambda owner, artifact_id: {"canva_job_id": "job-2"})
    monkeypatch.setattr(canva_service, "get_access_token", lambda user: "user-access-token")
    updated = {}

    class Response:
        status_code = 200

        @staticmethod
        def json():
            return {
                "job": {
                    "id": "job-2",
                    "status": "success",
                    "result": {
                        "designs": [{
                            "id": "design-2",
                            "urls": {"edit_url": "https://www.canva.com/design/design-2/edit"},
                        }]
                    },
                }
            }

    monkeypatch.setattr(canva_service.requests, "get", lambda *args, **kwargs: Response())
    monkeypatch.setattr(artifact_service, "update_artifact_canva", lambda owner, artifact_id, **kw: updated.update(kw))

    result = canva_service.poll_import("user-4", "c" * 32)
    assert result["status"] == "success"
    assert result["canva_design_id"] == "design-2"
    assert updated["canva_edit_url"] == "https://www.canva.com/design/design-2/edit"


def test_canva_configuration_fails_closed_without_secrets(monkeypatch):
    for key in ("CANVA_CLIENT_ID", "CANVA_CLIENT_SECRET", "CANVA_REDIRECT_URI", "CANVA_TOKEN_ENCRYPTION_KEY"):
        monkeypatch.delenv(key, raising=False)
    with pytest.raises(canva_service.CanvaIntegrationError) as error:
        canva_service.create_oauth_authorization("user-5")
    assert error.value.code == "CANVA_NOT_CONFIGURED"
