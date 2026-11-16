"""Per-user Canva Connect OAuth PKCE, encrypted credentials and asynchronous imports.

Canva import accepts supported office/PDF formats and returns an async job.
Canva edit URLs from Connect APIs are temporary 30-day return-navigation URLs.
Canva exports are PDF, PNG, JPG, GIF, MP4 and PPTX—not a proprietary Canva file.
"""
from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import secrets
import threading
from datetime import timedelta, timezone
from typing import Any
from urllib.parse import urlencode

import requests
from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import delete

from revela_platform.database import CanvaConnectionRecord, CanvaOAuthStateRecord, SessionLocal, utcnow

LOG = logging.getLogger("revelaai.canva")
AUTHORIZE_URL = "https://www.canva.com/api/oauth/authorize"
TOKEN_URL = "https://api.canva.com/rest/v1/oauth/token"
API_URL = "https://api.canva.com/rest/v1"
DEFAULT_SCOPES = "design:content:write design:content:read design:meta:read"
_LOCKS_GUARD = threading.RLock()
_USER_LOCKS: dict[str, threading.Lock] = {}


class CanvaIntegrationError(RuntimeError):
    def __init__(self, code: str, message: str, status_code: int = 502):
        super().__init__(message)
        self.code = code
        self.status_code = status_code


def _config() -> dict[str, str]:
    cfg = {
        "client_id": os.getenv("CANVA_CLIENT_ID", "").strip(),
        "client_secret": os.getenv("CANVA_CLIENT_SECRET", "").strip(),
        "redirect_uri": os.getenv("CANVA_REDIRECT_URI", "").strip(),
        "encryption_secret": os.getenv("CANVA_TOKEN_ENCRYPTION_KEY", "").strip(),
        "scopes": os.getenv("CANVA_SCOPES", DEFAULT_SCOPES).strip(),
    }
    if not all(cfg.values()) or len(cfg["encryption_secret"].encode()) < 32:
        raise CanvaIntegrationError("CANVA_NOT_CONFIGURED", "Canva Connect is not fully configured on this RevelaAI deployment.", 503)
    if not cfg["redirect_uri"].startswith("https://"):
        raise CanvaIntegrationError("CANVA_REDIRECT_URI_INVALID", "The Canva OAuth redirect URI must use HTTPS.", 503)
    return cfg


def _cipher() -> Fernet:
    secret = _config()["encryption_secret"].encode("utf-8")
    return Fernet(base64.urlsafe_b64encode(hashlib.sha256(secret).digest()))


def _encrypt(value: str) -> bytes:
    return _cipher().encrypt(str(value).encode("utf-8"))


def _decrypt(value: bytes) -> str:
    try:
        return _cipher().decrypt(bytes(value)).decode("utf-8")
    except (InvalidToken, ValueError, UnicodeDecodeError) as exc:
        raise CanvaIntegrationError("CANVA_TOKEN_DECRYPT_FAILED", "Stored Canva credentials could not be decrypted. Reconnect Canva.", 503) from exc


def _utc(value):
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def canva_connection_status(user_id: str) -> dict[str, Any]:
    with SessionLocal() as session:
        row = session.get(CanvaConnectionRecord, str(user_id))
        if row is None:
            return {"connected": False, "status": "not_connected"}
        return {
            "connected": True,
            "status": "connected",
            "connected_at": _utc(row.connected_at).isoformat(),
            "access_token_expires_at": _utc(row.expires_at).isoformat(),
            "scopes": list(row.scopes or []),
        }


def create_oauth_authorization(user_id: str) -> str:
    cfg = _config()
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).decode("ascii").rstrip("=")
    state = secrets.token_urlsafe(32)
    state_hash = hashlib.sha256(state.encode("ascii")).hexdigest()
    with SessionLocal() as session:
        session.execute(delete(CanvaOAuthStateRecord).where(CanvaOAuthStateRecord.expires_at < utcnow()))
        session.add(CanvaOAuthStateRecord(
            state_hash=state_hash,
            user_id=str(user_id),
            code_verifier_encrypted=_encrypt(verifier),
            expires_at=utcnow() + timedelta(minutes=10),
        ))
        session.commit()
    params = {
        "response_type": "code", "client_id": cfg["client_id"],
        "redirect_uri": cfg["redirect_uri"], "scope": cfg["scopes"],
        "state": state, "code_challenge": challenge,
        "code_challenge_method": "S256",
    }
    return AUTHORIZE_URL + "?" + urlencode(params)


def _consume_state(state: str) -> tuple[str, str]:
    value = str(state or "").strip()
    if len(value) < 32 or len(value) > 256:
        raise CanvaIntegrationError("CANVA_OAUTH_STATE_INVALID", "Canva authorization state is invalid.", 400)
    state_hash = hashlib.sha256(value.encode("ascii", "ignore")).hexdigest()
    with SessionLocal() as session:
        row = session.get(CanvaOAuthStateRecord, state_hash)
        if row is None:
            raise CanvaIntegrationError("CANVA_OAUTH_STATE_INVALID", "Canva authorization state is missing or already used.", 400)
        if _utc(row.expires_at) <= utcnow():
            session.delete(row)
            session.commit()
            raise CanvaIntegrationError("CANVA_OAUTH_STATE_EXPIRED", "Canva authorization expired. Start the connection again.", 400)
        user_id, verifier = str(row.user_id), _decrypt(row.code_verifier_encrypted)
        session.delete(row)
        session.commit()
    return user_id, verifier


def complete_oauth(code: str, state: str) -> str:
    cfg = _config()
    authorization_code = str(code or "").strip()
    if not authorization_code or len(authorization_code) > 4096:
        raise CanvaIntegrationError("CANVA_OAUTH_CODE_INVALID", "Canva did not return a valid authorization code.", 400)
    user_id, verifier = _consume_state(state)
    try:
        response = requests.post(
            TOKEN_URL,
            auth=(cfg["client_id"], cfg["client_secret"]),
            data={"grant_type": "authorization_code", "code": authorization_code,
                  "code_verifier": verifier, "redirect_uri": cfg["redirect_uri"]},
            headers={"Accept": "application/json"}, timeout=20,
        )
    except requests.RequestException as exc:
        raise CanvaIntegrationError("CANVA_TOKEN_EXCHANGE_UNAVAILABLE", "Canva could not finish the connection. Try again.", 503) from exc
    if response.status_code != 200:
        LOG.warning("Canva token exchange rejected | status=%s", response.status_code)
        raise CanvaIntegrationError("CANVA_TOKEN_EXCHANGE_FAILED", "Canva rejected the authorization. Reconnect and approve the requested permissions.")
    try:
        payload = response.json()
        access = str(payload.get("access_token") or "")
        refresh = str(payload.get("refresh_token") or "")
        expires_in = int(payload.get("expires_in") or 14400)
    except (ValueError, TypeError) as exc:
        raise CanvaIntegrationError("CANVA_TOKEN_RESPONSE_INVALID", "Canva returned an invalid token response.") from exc
    if not access or not refresh:
        raise CanvaIntegrationError("CANVA_TOKEN_RESPONSE_INCOMPLETE", "Canva did not return both required tokens.")
    scopes = str(payload.get("scope") or cfg["scopes"]).split()
    with SessionLocal() as session:
        row = session.get(CanvaConnectionRecord, user_id)
        if row is None:
            row = CanvaConnectionRecord(user_id=user_id, connected_at=utcnow())
            session.add(row)
        row.access_token_encrypted = _encrypt(access)
        row.refresh_token_encrypted = _encrypt(refresh)
        row.expires_at = utcnow() + timedelta(seconds=max(300, min(expires_in, 86400)))
        row.scopes = scopes
        row.updated_at = utcnow()
        session.commit()
    return user_id


def _user_lock(user_id: str) -> threading.Lock:
    with _LOCKS_GUARD:
        return _USER_LOCKS.setdefault(str(user_id), threading.Lock())


def get_access_token(user_id: str) -> str:
    cfg = _config()
    with _user_lock(user_id):
        with SessionLocal() as session:
            row = session.get(CanvaConnectionRecord, str(user_id))
            if row is None:
                raise CanvaIntegrationError("CANVA_NOT_CONNECTED", "Connect Canva to edit this artifact.", 409)
            if _utc(row.expires_at) > utcnow() + timedelta(seconds=90):
                return _decrypt(row.access_token_encrypted)
            refresh = _decrypt(row.refresh_token_encrypted)
        try:
            response = requests.post(
                TOKEN_URL, auth=(cfg["client_id"], cfg["client_secret"]),
                data={"grant_type": "refresh_token", "refresh_token": refresh},
                headers={"Accept": "application/json"}, timeout=20,
            )
        except requests.RequestException as exc:
            raise CanvaIntegrationError("CANVA_REFRESH_UNAVAILABLE", "Canva could not refresh the connection. Reconnect Canva.", 503) from exc
        if response.status_code != 200:
            LOG.warning("Canva token refresh rejected | status=%s", response.status_code)
            raise CanvaIntegrationError("CANVA_REFRESH_REJECTED", "Canva needs you to reconnect your account.", 409)
        try:
            payload = response.json()
            access = str(payload.get("access_token") or "")
            next_refresh = str(payload.get("refresh_token") or "")
            expires_in = int(payload.get("expires_in") or 14400)
        except (ValueError, TypeError) as exc:
            raise CanvaIntegrationError("CANVA_REFRESH_RESPONSE_INVALID", "Canva returned an invalid refresh response.") from exc
        if not access or not next_refresh:
            raise CanvaIntegrationError("CANVA_REFRESH_RESPONSE_INCOMPLETE", "Canva did not return rotated credentials.")
        with SessionLocal() as session:
            row = session.get(CanvaConnectionRecord, str(user_id))
            if row is None:
                raise CanvaIntegrationError("CANVA_NOT_CONNECTED", "Connect Canva to edit this artifact.", 409)
            row.access_token_encrypted = _encrypt(access)
            row.refresh_token_encrypted = _encrypt(next_refresh)
            row.expires_at = utcnow() + timedelta(seconds=max(300, min(expires_in, 86400)))
            row.updated_at = utcnow()
            session.commit()
        return access


def _api_error(response: requests.Response, code: str) -> CanvaIntegrationError:
    try:
        body = response.json()
    except ValueError:
        body = {}
    safe_code = str(body.get("code") or code)[:80]
    return CanvaIntegrationError(safe_code, "Canva could not complete the design operation. Try again or reconnect Canva.")


def _choose_import_file(owner_id: str, manifest: dict[str, Any]):
    from services.artifact_service import _file_metadata
    formats = manifest.get("format_files") or {}
    for fmt in ("PPTX", "DOCX", "XLSX", "PDF", "PPT", "DOC", "XLS"):
        file_id = formats.get(fmt)
        if not file_id:
            continue
        path, metadata = _file_metadata(owner_id, str(file_id))
        if path.is_file():
            return path, metadata
    raise CanvaIntegrationError("CANVA_FORMAT_UNSUPPORTED", "Canva can import this artifact after it has a PDF, DOCX, PPTX or XLSX export.", 422)


def start_import(owner_id: str, artifact_id: str) -> dict[str, Any]:
    from services.artifact_service import _load_manifest, update_artifact_canva
    manifest = _load_manifest(owner_id, artifact_id)
    file_path, metadata = _choose_import_file(owner_id, manifest)
    token = get_access_token(owner_id)
    title = str(manifest.get("title") or metadata.get("filename") or "RevelaAI design")[:50]
    import_metadata = {
        "title_base64": base64.b64encode(title.encode("utf-8")).decode("ascii"),
        "mime_type": str(metadata.get("mime_type") or "application/pdf"),
    }
    try:
        response = requests.post(
            API_URL + "/imports",
            headers={"Authorization": "Bearer " + token,
                     "Content-Type": "application/octet-stream",
                     "Import-Metadata": json.dumps(import_metadata, ensure_ascii=False)},
            data=file_path.read_bytes(), timeout=45,
        )
    except requests.RequestException as exc:
        raise CanvaIntegrationError("CANVA_IMPORT_UNAVAILABLE", "Canva import could not be reached. Your standard download is still available.", 503) from exc
    if response.status_code not in {200, 201, 202}:
        raise _api_error(response, "CANVA_IMPORT_REJECTED")
    try:
        payload = response.json()
    except ValueError as exc:
        raise CanvaIntegrationError("CANVA_IMPORT_RESPONSE_INVALID", "Canva returned an invalid import-job response.") from exc
    job = payload.get("job") if isinstance(payload.get("job"), dict) else payload
    job_id = str(job.get("id") or "")
    status = str(job.get("status") or "in_progress")
    if not job_id:
        raise CanvaIntegrationError("CANVA_IMPORT_JOB_MISSING", "Canva did not return an import job identifier.")
    update_artifact_canva(owner_id, artifact_id, canva_job_id=job_id, canva_status=status, canva_error=None)
    return {"job_id": job_id, "status": status}


def poll_import(owner_id: str, artifact_id: str) -> dict[str, Any]:
    from services.artifact_service import _load_manifest, update_artifact_canva
    manifest = _load_manifest(owner_id, artifact_id)
    job_id = str(manifest.get("canva_job_id") or "")
    if not job_id:
        raise CanvaIntegrationError("CANVA_IMPORT_NOT_STARTED", "No Canva import job has been started.", 404)
    token = get_access_token(owner_id)
    try:
        response = requests.get(API_URL + "/imports/" + job_id, headers={"Authorization": "Bearer " + token}, timeout=20)
    except requests.RequestException as exc:
        raise CanvaIntegrationError("CANVA_IMPORT_STATUS_UNAVAILABLE", "Canva import status could not be checked.", 503) from exc
    if response.status_code != 200:
        raise _api_error(response, "CANVA_IMPORT_STATUS_FAILED")
    try:
        payload = response.json()
    except ValueError as exc:
        raise CanvaIntegrationError("CANVA_IMPORT_STATUS_INVALID", "Canva returned an invalid import status.") from exc
    job = payload.get("job") if isinstance(payload.get("job"), dict) else payload
    status = str(job.get("status") or "in_progress")
    patch: dict[str, Any] = {"canva_status": status}
    if status == "success":
        result = job.get("result") if isinstance(job.get("result"), dict) else {}
        designs = result.get("designs") if isinstance(result.get("designs"), list) else []
        design = designs[0] if designs and isinstance(designs[0], dict) else {}
        urls = design.get("urls") if isinstance(design.get("urls"), dict) else {}
        design_id = str(design.get("id") or "")
        if design_id:
            patch["canva_design_id"] = design_id
            patch["canva_edit_url"] = str(urls.get("edit_url") or "https://www.canva.com/design/" + design_id + "/edit")
            patch["canva_error"] = None
    elif status == "failed":
        error = job.get("error") if isinstance(job.get("error"), dict) else {}
        patch["canva_error"] = str(error.get("code") or "CANVA_IMPORT_FAILED")[:100]
    update_artifact_canva(owner_id, artifact_id, **patch)
    return {
        "status": status,
        "canva_design_id": patch.get("canva_design_id") or manifest.get("canva_design_id"),
        "canva_edit_url": patch.get("canva_edit_url") or manifest.get("canva_edit_url"),
        "canva_error": patch.get("canva_error"),
    }


def refresh_edit_url(owner_id: str, artifact_id: str) -> dict[str, Any]:
    from services.artifact_service import _load_manifest, update_artifact_canva
    manifest = _load_manifest(owner_id, artifact_id)
    design_id = str(manifest.get("canva_design_id") or "")
    if not design_id:
        raise CanvaIntegrationError("CANVA_DESIGN_MISSING", "The Canva design is not ready yet.", 409)
    token = get_access_token(owner_id)
    try:
        response = requests.get(API_URL + "/designs/" + design_id, headers={"Authorization": "Bearer " + token}, timeout=20)
    except requests.RequestException as exc:
        raise CanvaIntegrationError("CANVA_DESIGN_REFRESH_UNAVAILABLE", "Canva edit link could not be refreshed.", 503) from exc
    if response.status_code != 200:
        raise _api_error(response, "CANVA_DESIGN_REFRESH_FAILED")
    try:
        payload = response.json()
    except ValueError as exc:
        raise CanvaIntegrationError("CANVA_DESIGN_REFRESH_INVALID", "Canva returned an invalid design response.") from exc
    design = payload.get("design") if isinstance(payload.get("design"), dict) else {}
    urls = design.get("urls") if isinstance(design.get("urls"), dict) else {}
    edit_url = str(urls.get("edit_url") or "")
    if not edit_url:
        raise CanvaIntegrationError("CANVA_EDIT_URL_MISSING", "Canva did not return a fresh editing URL.")
    update_artifact_canva(owner_id, artifact_id, canva_edit_url=edit_url, canva_status="success")
    return {"canva_design_id": design_id, "canva_edit_url": edit_url, "status": "success"}


def auto_import_artifact(owner_id: str, artifact_id: str) -> None:
    """Start the Canva import job automatically for connected owners; never lose the local file on import failure."""
    from services.artifact_service import update_artifact_canva
    try:
        if canva_connection_status(owner_id).get("connected"):
            start_import(owner_id, artifact_id)
    except CanvaIntegrationError as exc:
        try:
            update_artifact_canva(
                owner_id, artifact_id,
                canva_status="unsupported_format" if exc.code == "CANVA_FORMAT_UNSUPPORTED" else "failed",
                canva_error=exc.code,
            )
        except Exception:
            pass
        LOG.info("Canva auto-import deferred | code=%s", exc.code)
    except Exception as exc:
        LOG.warning("Canva auto-import failed | type=%s", type(exc).__name__)
