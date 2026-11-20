"""Authenticated artifact registry and upload/export-link endpoints."""
from __future__ import annotations

import hashlib
import io
import logging
import os
import threading
import time
from collections import defaultdict, deque
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field
from zipfile import BadZipFile, ZipFile

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import RedirectResponse

from services.artifact_service import (
    create_artifact_file, get_artifact, list_artifacts,
    refresh_artifact_downloads, update_artifact_canva, update_artifact_metadata,
)
from services.artifact_edit_service import (
    ArtifactEditError, export_artifact_format, save_native_artifact_source,
)
from services.artifact_import_service import build_import_preview
from fastapi_routes.productivity import (
    _enforce_limit, _entitlement, _identity, _plan_tier, _record,
    _request_timezone, _safety,
)

router = APIRouter(prefix="/api/artifacts", tags=["Artifacts"])


def _canva_http_error(exc):
    from services.canva_service import CanvaIntegrationError
    if isinstance(exc, CanvaIntegrationError):
        raise HTTPException(
            status_code=exc.status_code,
            detail={"code": exc.code, "message": str(exc)},
        ) from exc
    raise exc


@router.get("/canva/status")
def get_canva_connection(request: Request):
    from services.canva_service import canva_connection_status
    _object_id, user_id = _identity(request)
    _rate_limit("canva-status:" + hashlib.sha256(user_id.encode()).hexdigest(), 60)
    safety = _safety("artifact_canva", {"operation": "connection_status"})
    try:
        status = canva_connection_status(user_id)
    except Exception as exc:
        _canva_http_error(exc)
    return {"status": "success", "canva": status, "safety": safety}


@router.get("/canva/connect")
def connect_canva(request: Request):
    from services.canva_service import create_oauth_authorization
    _object_id, user_id = _identity(request)
    _rate_limit("canva-connect:" + hashlib.sha256(user_id.encode()).hexdigest(), 10)
    safety = _safety("artifact_canva", {"operation": "oauth_start"})
    try:
        authorization_url = create_oauth_authorization(user_id)
    except Exception as exc:
        _canva_http_error(exc)
    return {
        "status": "success",
        "authorization_url": authorization_url,
        "safety": safety,
    }


@router.get("/canva/callback")
def canva_oauth_callback(request: Request, code: str = "", state: str = "", error: str = ""):
    from services.canva_service import complete_oauth, CanvaIntegrationError
    _rate_limit("canva-callback:" + hashlib.sha256(str(state).encode()).hexdigest(), 12)
    _safety("artifact_canva", {"operation": "oauth_callback", "code_present": bool(code), "error_present": bool(error)})
    return_url = (
        os.getenv("CANVA_FRONTEND_RETURN_URL", "").strip()
        or os.getenv("REVELAAI_FRONTEND_URL", "").strip()
        or os.getenv("FRONTEND_URL", "").strip()
        or "https://revelacode.co.ke"
    )
    try:
        if error:
            raise CanvaIntegrationError("CANVA_USER_DENIED", "Canva authorization was cancelled or denied.", 400)
        complete_oauth(code, state)
        destination = "connected"
    except CanvaIntegrationError as exc:
        destination = "error"
        code_value = exc.code[:80]
    from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
    parsed = urlsplit(return_url)
    query = dict(parse_qsl(parsed.query, keep_blank_values=True))
    query["canva_connection"] = destination
    if destination == "error":
        query["canva_error"] = code_value
    return RedirectResponse(urlunsplit((parsed.scheme, parsed.netloc, parsed.path, urlencode(query), parsed.fragment)), status_code=303)


@router.post("/{artifact_id}/canva")
def start_or_continue_canva_import(artifact_id: str, request: Request):
    from services.canva_service import (
        CanvaIntegrationError, canva_connection_status, poll_import, start_import,
    )
    _object_id, user_id = _identity(request)
    user_key = hashlib.sha256(user_id.encode()).hexdigest()
    _rate_limit("canva-import:" + user_key, 20)
    safety = _safety("artifact_canva", {"operation": "import", "artifact_id": artifact_id})
    try:
        artifact = get_artifact(user_id, artifact_id)
        if not canva_connection_status(user_id).get("connected"):
            return {
                "status": "success",
                "canva": {"connected": False, "status": "not_connected"},
                "artifact": artifact,
                "safety": safety,
            }
        current = str(artifact.get("canva_status") or "not_connected")
        if current == "success" and artifact.get("canva_design_id"):
            return {"status": "success", "artifact": artifact, "canva": {"status": "success"}, "safety": safety}
        try:
            job = poll_import(user_id, artifact_id) if artifact.get("canva_job_id") else start_import(user_id, artifact_id)
        except CanvaIntegrationError as exc:
            if exc.code != "CANVA_IMPORT_NOT_STARTED":
                raise
            job = start_import(user_id, artifact_id)
        updated = get_artifact(user_id, artifact_id)
        return {"status": "success", "artifact": updated, "canva": job, "safety": safety}
    except (FileNotFoundError, ValueError):
        raise HTTPException(status_code=404, detail="Artifact not found.") from None
    except CanvaIntegrationError as exc:
        raise HTTPException(status_code=exc.status_code, detail={"code": exc.code, "message": str(exc)}) from exc


@router.get("/{artifact_id}/canva")
def get_canva_import_status(artifact_id: str, request: Request):
    from services.canva_service import CanvaIntegrationError, poll_import, refresh_edit_url
    _object_id, user_id = _identity(request)
    user_key = hashlib.sha256(user_id.encode()).hexdigest()
    _rate_limit("canva-poll:" + user_key, 60)
    safety = _safety("artifact_canva", {"operation": "poll_import", "artifact_id": artifact_id})
    try:
        artifact = get_artifact(user_id, artifact_id)
        if not artifact.get("canva_job_id"):
            return {"status": "success", "artifact": artifact, "canva": {"status": artifact.get("canva_status")}, "safety": safety}
        canva = poll_import(user_id, artifact_id)
        if canva.get("status") == "success" and canva.get("canva_design_id"):
            canva = refresh_edit_url(user_id, artifact_id)
        return {"status": "success", "artifact": get_artifact(user_id, artifact_id), "canva": canva, "safety": safety}
    except (FileNotFoundError, ValueError):
        raise HTTPException(status_code=404, detail="Artifact not found.") from None
    except CanvaIntegrationError as exc:
        raise HTTPException(status_code=exc.status_code, detail={"code": exc.code, "message": str(exc)}) from exc


@router.post("/{artifact_id}/canva/refresh")
def refresh_canva_edit_link(artifact_id: str, request: Request):
    from services.canva_service import CanvaIntegrationError, refresh_edit_url
    _object_id, user_id = _identity(request)
    _rate_limit("canva-refresh:" + hashlib.sha256(user_id.encode()).hexdigest(), 30)
    safety = _safety("artifact_canva", {"operation": "refresh_edit_url", "artifact_id": artifact_id})
    try:
        artifact = refresh_edit_url(user_id, artifact_id)
        return {"status": "success", "canva": artifact, "artifact": get_artifact(user_id, artifact_id), "safety": safety}
    except (FileNotFoundError, ValueError):
        raise HTTPException(status_code=404, detail="Artifact not found.") from None
    except CanvaIntegrationError as exc:
        raise HTTPException(status_code=exc.status_code, detail={"code": exc.code, "message": str(exc)}) from exc
LOG = logging.getLogger("revelaai.artifacts")
_MAX_UPLOAD_BYTES = 15 * 1024 * 1024
_RATE_LOCK = threading.Lock()
_RATE_BUCKETS: dict[str, deque[float]] = defaultdict(deque)

_ALLOWED = {
    ".pdf": "application/pdf",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".svg": "image/svg+xml",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".csv": "text/csv",
    ".txt": "text/plain",
    ".md": "text/markdown",
    ".js": "text/javascript",
    ".jsx": "text/javascript",
    ".ts": "text/typescript",
    ".tsx": "text/typescript",
    ".py": "text/x-python",
    ".html": "text/html",
    ".css": "text/css",
    ".json": "application/json",
    ".sql": "application/sql",
}
_OFFICE_MARKERS = {
    ".docx": "word/document.xml",
    ".pptx": "ppt/presentation.xml",
    ".xlsx": "xl/workbook.xml",
}


def _rate_limit(key: str, limit: int = 60) -> None:
    now = time.monotonic()
    with _RATE_LOCK:
        bucket = _RATE_BUCKETS[key]
        while bucket and now - bucket[0] > 60:
            bucket.popleft()
        if len(bucket) >= limit:
            raise HTTPException(
                status_code=429,
                detail={"code": "ARTIFACT_RATE_LIMITED", "message": "Too many artifact requests. Try again shortly."},
            )
        bucket.append(now)


def _validated_upload(upload: UploadFile, content: bytes) -> tuple[str, str]:
    filename = str(upload.filename or "").replace(chr(92), "/").split("/")[-1].strip()
    filename = "".join(char for char in filename if ord(char) >= 32 and ord(char) != 127)
    extension = Path(filename).suffix.lower()
    if not filename or extension not in _ALLOWED:
        raise HTTPException(status_code=415, detail="Supported uploads: PDF, PNG, JPG, GIF, safe SVG, DOCX, PPTX, XLSX, CSV, TXT, Markdown, JavaScript, TypeScript, Python, HTML, CSS, JSON and SQL.")
    declared = str(upload.content_type or "").split(";", 1)[0].strip().lower()
    expected = _ALLOWED[extension]
    accepted_mime_types = {expected, "application/octet-stream", "text/plain"}
    if extension in {".js", ".jsx"}:
        accepted_mime_types.update({"application/javascript", "text/javascript"})
    if extension in {".ts", ".tsx"}:
        accepted_mime_types.update({"application/typescript", "text/typescript"})
    if extension == ".json":
        accepted_mime_types.add("text/json")
    if declared and declared not in accepted_mime_types:
        raise HTTPException(status_code=415, detail="The file extension and declared media type do not match.")
    if not content:
        raise HTTPException(status_code=422, detail="The uploaded file is empty.")

    if extension == ".pdf" and not content.startswith(b"%PDF-"):
        raise HTTPException(status_code=422, detail="The uploaded PDF signature is invalid.")
    if extension == ".png" and not content.startswith(b"\x89PNG\r\n\x1a\n"):
        raise HTTPException(status_code=422, detail="The uploaded PNG signature is invalid.")
    if extension in {".jpg", ".jpeg"} and not content.startswith(b"\xff\xd8\xff"):
        raise HTTPException(status_code=422, detail="The uploaded JPEG signature is invalid.")
    if extension == ".gif" and not content.startswith((b"GIF87a", b"GIF89a")):
        raise HTTPException(status_code=422, detail="The uploaded GIF signature is invalid.")
    if extension == ".svg":
        try:
            text = content.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise HTTPException(status_code=422, detail="The SVG must be UTF-8 text.") from exc
        lowered = text.lower()
        if "<svg" not in lowered or any(token in lowered for token in ("<script", "javascript:", "onload=", "foreignobject")):
            raise HTTPException(status_code=422, detail="The SVG contains unsupported or active content.")
    if extension in _OFFICE_MARKERS:
        try:
            with ZipFile(io.BytesIO(content)) as archive:
                members = archive.infolist()
                if len(members) > 4000:
                    raise HTTPException(status_code=422, detail="The Office document contains too many package entries.")
                expanded_bytes = sum(max(0, int(item.file_size)) for item in members)
                if expanded_bytes > 50 * 1024 * 1024:
                    raise HTTPException(status_code=413, detail="The expanded Office document exceeds the 50 MB import limit.")
                for item in members:
                    if item.file_size > 0 and item.compress_size == 0:
                        raise HTTPException(status_code=422, detail="The Office document package contains an invalid compressed entry.")
                    if item.compress_size > 0 and item.file_size / item.compress_size > 200:
                        raise HTTPException(status_code=422, detail="The Office document compression ratio is too high for safe import.")
                    normalized_name = item.filename.replace(chr(92), "/")
                    if normalized_name.startswith("/") or any(part == ".." for part in normalized_name.split("/")):
                        raise HTTPException(status_code=422, detail="The Office document package contains an unsafe path.")
                names = {item.filename for item in members}
                if "[Content_Types].xml" not in names or _OFFICE_MARKERS[extension] not in names:
                    raise HTTPException(status_code=422, detail="The Office document package is invalid.")
        except BadZipFile as exc:
            raise HTTPException(status_code=422, detail="The Office document package is invalid.") from exc
    if extension in {".csv", ".txt", ".md", ".js", ".jsx", ".ts", ".tsx", ".py", ".html", ".css", ".json", ".sql"}:
        try:
            content.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise HTTPException(status_code=422, detail="Text and source-code uploads must use UTF-8 encoding.") from exc
    return filename[:180], expected


def _artifact_type(extension: str) -> str:
    if extension in {".png", ".jpg", ".jpeg", ".gif", ".svg"}:
        return "image"
    if extension == ".pptx":
        return "slide_deck"
    if extension == ".xlsx":
        return "spreadsheet"
    if extension in {".pdf", ".docx", ".csv", ".txt", ".md"}:
        return "document"
    if extension in {".js", ".jsx", ".ts", ".tsx", ".py", ".html", ".css", ".json", ".sql"}:
        return "code"
    return "other"





class ArtifactEditInput(BaseModel):
    action: str = Field(pattern="^(user_opened|returned|help|propose|confirm|cancel|undo|redo|mode)$")
    instruction: str = Field(default="", max_length=2400)
    mode: str = Field(default="do_it_for_me", pattern="^(guide_me|do_it_for_me)$")
    proposal_id: str = Field(default="", max_length=64)
    expected_version: int | None = Field(default=None, ge=1)
    studio_session: bool = False


class ArtifactContentSaveInput(BaseModel):
    expected_version: int = Field(ge=1)
    source: dict[str, Any]


class ArtifactExportInput(BaseModel):
    format: str = Field(pattern="^(DOCX|PDF|XLSX|CSV|PPTX|PNG|JPG|JPEG|TXT|JS|JSX|TS|TSX|PY|HTML|CSS|JSON|SQL)$")
    expected_version: int = Field(ge=1)


class ArtifactMetadataInput(BaseModel):
    title: str | None = Field(default=None, max_length=180)
    folder: str | None = Field(default=None, max_length=100)
    tags: list[str] | None = Field(default=None, max_length=20)
    trashed: bool | None = None



@router.post("/{artifact_id}/edit")
def edit_artifact(artifact_id: str, body: ArtifactEditInput, request: Request):
    """Track editor ownership, propose one AI change, confirm, undo or redo."""
    from services.artifact_edit_service import (
        ArtifactEditError, confirm_artifact_edit, propose_artifact_edit,
        transition_artifact_editor,
    )

    _object_id, user_id = _identity(request, body.model_dump())
    user_key = hashlib.sha256(user_id.encode()).hexdigest()
    _rate_limit("edit:" + user_key, 30)
    safety = _safety("artifact_edit", {
        "operation": body.action,
        "artifact_id": artifact_id,
        "instruction": body.instruction[:2400],
        "mode": body.mode,
        "proposal_id_present": bool(body.proposal_id),
        "expected_version": body.expected_version,
    })

    try:
        if body.action == "propose":
            result = propose_artifact_edit(
                user_id, artifact_id, body.instruction, mode=body.mode,
            )
            return {
                "status": "success",
                **result,
                "safety": safety,
            }

        if body.action == "confirm":
            if not body.proposal_id or body.expected_version is None:
                raise HTTPException(status_code=422, detail="Confirming an AI edit requires proposal_id and expected_version.")
            artifact = confirm_artifact_edit(
                user_id, artifact_id, body.proposal_id,
                expected_version=body.expected_version,
            )
            return {
                "status": "success",
                "artifact": artifact,
                "message": "One confirmed change has been applied as a new version. Next?",
                "safety": safety,
            }

        artifact = transition_artifact_editor(
            user_id, artifact_id, body.action, mode=body.mode,
            studio_session=body.studio_session,
        )
        return {
            "status": "success",
            "artifact": artifact,
            "message": (
                "Want me to review what you changed?"
                if body.action == "returned"
                else "Need help? Describe the step you want explained."
                if body.action == "help"
                else "Version restored."
                if body.action in {"undo", "redo"}
                else None
            ),
            "safety": safety,
        }
    except ArtifactEditError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail={"code": exc.code, "message": str(exc)},
        ) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=409, detail={"code": "ARTIFACT_EDIT_LOCKED", "message": str(exc)}) from exc
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="Artifact not found.") from None
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=409, detail={"code": "ARTIFACT_EDIT_CONFLICT", "message": str(exc)}) from exc


@router.get("")
def get_artifacts(
    request: Request,
    limit: int = 50,
    q: str = "",
    type: str = "",
    folder: str | None = None,
    include_trash: bool = False,
    trash_only: bool = False,
):
    _object_id, user_id = _identity(request)
    _rate_limit("list:" + hashlib.sha256(user_id.encode()).hexdigest(), 120)
    safety = _safety("artifact_delivery", {
        "operation": "list", "limit": limit, "query": str(q or "")[:120],
        "type": str(type or "")[:32], "folder": str(folder or "")[:100],
        "include_trash": bool(include_trash), "trash_only": bool(trash_only),
    })
    return {
        "status": "success",
        "artifacts": list_artifacts(
            user_id, limit, query=q, artifact_type=type,
            folder=folder, include_trash=include_trash, trashed_only=trash_only,
        ),
        "safety": safety,
    }


@router.get("/{artifact_id}")
def get_artifact_detail(artifact_id: str, request: Request):
    _object_id, user_id = _identity(request)
    _rate_limit("detail:" + hashlib.sha256(user_id.encode()).hexdigest(), 120)
    safety = _safety("artifact_delivery", {"operation": "read", "artifact_id": artifact_id})
    try:
        return {"status": "success", "artifact": get_artifact(user_id, artifact_id), "safety": safety}
    except (FileNotFoundError, ValueError):
        raise HTTPException(status_code=404, detail="Artifact not found.") from None


@router.get("/{artifact_id}/export")
def export_artifact(artifact_id: str, request: Request, format: str | None = None):
    _object_id, user_id = _identity(request)
    user_key = hashlib.sha256(user_id.encode()).hexdigest()
    _rate_limit("export:" + user_key, 60)
    safety = _safety("artifact_delivery", {
        "operation": "refresh_export_link", "artifact_id": artifact_id,
        "format": str(format or "")[:12],
    })
    try:
        artifact, url = refresh_artifact_downloads(user_id, artifact_id, format)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="Artifact not found.") from None
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {
        "status": "success",
        "artifact": artifact,
        "export": {
            "format": str(format or artifact.get("formats", [""])[0]).upper(),
            "download_url": url,
            "expires_in_seconds": 86400,
        },
        "safety": safety,
    }




@router.patch("/{artifact_id}")
def patch_artifact_metadata(artifact_id: str, body: ArtifactMetadataInput, request: Request):
    _object_id, user_id = _identity(request, body.model_dump(exclude_unset=True))
    _rate_limit("metadata:" + hashlib.sha256(user_id.encode()).hexdigest(), 60)
    safety = _safety("artifact_library", {
        "operation": "update_metadata", "artifact_id": artifact_id,
        "title_changed": body.title is not None,
        "folder_changed": body.folder is not None,
        "tags_changed": body.tags is not None,
        "trash_changed": body.trashed is not None,
    })
    try:
        artifact = update_artifact_metadata(
            user_id, artifact_id, title=body.title, folder=body.folder,
            tags=body.tags, trashed=body.trashed,
        )
        return {"status": "success", "artifact": artifact, "safety": safety}
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="Artifact not found.") from None
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.delete("/{artifact_id}")
def trash_artifact(artifact_id: str, request: Request):
    _object_id, user_id = _identity(request)
    _rate_limit("trash:" + hashlib.sha256(user_id.encode()).hexdigest(), 30)
    safety = _safety("artifact_library", {"operation": "move_to_trash", "artifact_id": artifact_id})
    try:
        artifact = update_artifact_metadata(user_id, artifact_id, trashed=True)
        return {"status": "success", "artifact": artifact, "safety": safety}
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="Artifact not found.") from None


@router.put("/{artifact_id}/content")
def save_artifact_content(artifact_id: str, body: ArtifactContentSaveInput, request: Request):
    _object_id, user_id = _identity(request, {"expected_version": body.expected_version})
    user_key = hashlib.sha256(user_id.encode()).hexdigest()
    _rate_limit("content-save:" + user_key, 40)
    safety = _safety("artifact_editor", {
        "operation": "save_native_source", "artifact_id": artifact_id,
        "expected_version": body.expected_version,
    })
    try:
        artifact = save_native_artifact_source(
            user_id, artifact_id, body.source,
            expected_version=body.expected_version,
        )
        return {"status": "success", "artifact": artifact, "safety": safety}
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="Artifact not found.") from None
    except ArtifactEditError as exc:
        raise HTTPException(status_code=exc.status_code, detail={"code": exc.code, "message": str(exc)}) from exc


@router.post("/{artifact_id}/exports")
def create_artifact_export(artifact_id: str, body: ArtifactExportInput, request: Request):
    _object_id, user_id = _identity(request, body.model_dump())
    user_key = hashlib.sha256(user_id.encode()).hexdigest()
    _rate_limit("create-export:" + user_key, 20)
    safety = _safety("artifact_export", {
        "operation": "create_requested_export", "artifact_id": artifact_id,
        "format": body.format, "expected_version": body.expected_version,
    })
    try:
        artifact, download_url = export_artifact_format(
            user_id, artifact_id, body.format,
            expected_version=body.expected_version,
        )
        return {
            "status": "success", "artifact": artifact,
            "export": {"format": body.format, "download_url": download_url, "expires_in_seconds": 86400},
            "safety": safety,
        }
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="Artifact not found.") from None
    except ArtifactEditError as exc:
        raise HTTPException(status_code=exc.status_code, detail={"code": exc.code, "message": str(exc)}) from exc
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("")
async def upload_artifact(request: Request, file: UploadFile = File(...), title: str = Form("")):
    _object_id, user_id = _identity(request)
    user_key = hashlib.sha256(user_id.encode()).hexdigest()
    _rate_limit("upload:" + user_key, 10)
    entitlement = _entitlement(request)
    tier = _plan_tier(entitlement)
    _enforce_limit(user_id, "artifact_upload", tier, _request_timezone(request))
    safety = _safety("artifact_upload", {
        "operation": "upload",
        "filename": Path(str(file.filename or "")).name[:180],
        "content_type": str(file.content_type or "")[:100],
    })
    started = time.monotonic()
    succeeded = False
    try:
        raw = await file.read(_MAX_UPLOAD_BYTES + 1)
        await file.close()
        if len(raw) > _MAX_UPLOAD_BYTES:
            raise HTTPException(status_code=413, detail="Artifact uploads are limited to 15 MB.")
        filename, mime_type = _validated_upload(file, raw)
        try:
            artifact_type, preview = build_import_preview(filename, raw)
        except HTTPException:
            raise
        except Exception as exc:
            LOG.exception("Artifact import parsing failed | extension=%s", Path(filename).suffix.lower())
            raise HTTPException(
                status_code=422,
                detail="This file could not be safely converted for Studio. The upload was not saved; your original file remains unchanged.",
            ) from exc
        if isinstance(preview.get("editable_source"), dict):
            payload = preview["editable_source"].get("payload")
            if isinstance(payload, dict):
                payload["title"] = str(title or Path(filename).stem)[:180]
        preview["filename"] = filename
        artifact = create_artifact_file(
            user_id, raw, filename, mime_type,
            artifact_type=artifact_type,
            title=str(title or Path(filename).stem)[:180],
            preview=preview,
            source="uploaded",
        )
        succeeded = True
        return {"status": "success", "artifact": artifact, "safety": safety, "tier": tier}
    finally:
        try:
            await file.close()
        except Exception:
            pass
        _record(
            user_id, "artifact_upload", request.headers.get("X-Country", "GLOBAL"),
            started, succeeded,
        )
