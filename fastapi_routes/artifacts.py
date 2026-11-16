"""Authenticated artifact registry and upload/export-link endpoints."""
from __future__ import annotations

import hashlib
import io
import logging
import threading
import time
from collections import defaultdict, deque
from pathlib import Path
from typing import Any
from zipfile import BadZipFile, ZipFile

from fastapi import APIRouter, File, HTTPException, Request, UploadFile

from services.artifact_service import (
    create_artifact_file, get_artifact, list_artifacts,
    refresh_artifact_downloads,
)
from fastapi_routes.productivity import (
    _enforce_limit, _entitlement, _identity, _plan_tier, _record,
    _request_timezone, _safety,
)

router = APIRouter(prefix="/api/artifacts", tags=["Artifacts"])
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
    filename = Path(str(upload.filename or "")).name
    extension = Path(filename).suffix.lower()
    if not filename or extension not in _ALLOWED:
        raise HTTPException(status_code=415, detail="Supported uploads: PDF, PNG, JPG, GIF, safe SVG, DOCX, PPTX, XLSX, CSV, TXT and Markdown.")
    declared = str(upload.content_type or "").split(";", 1)[0].strip().lower()
    expected = _ALLOWED[extension]
    if declared and declared not in {expected, "application/octet-stream", "text/plain"}:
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
                names = set(archive.namelist())
                if "[Content_Types].xml" not in names or _OFFICE_MARKERS[extension] not in names:
                    raise HTTPException(status_code=422, detail="The Office document package is invalid.")
        except BadZipFile as exc:
            raise HTTPException(status_code=422, detail="The Office document package is invalid.") from exc
    if extension in {".csv", ".txt", ".md"}:
        try:
            content.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise HTTPException(status_code=422, detail="Text uploads must use UTF-8 encoding.") from exc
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
    return "other"


@router.get("")
def get_artifacts(request: Request, limit: int = 50):
    _object_id, user_id = _identity(request)
    _rate_limit("list:" + hashlib.sha256(user_id.encode()).hexdigest(), 120)
    safety = _safety("artifact_delivery", {"operation": "list", "limit": limit})
    return {"status": "success", "artifacts": list_artifacts(user_id, limit), "safety": safety}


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


@router.post("")
async def upload_artifact(request: Request, file: UploadFile = File(...), title: str = ""):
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
        artifact = create_artifact_file(
            user_id, raw, filename, mime_type,
            artifact_type=_artifact_type(Path(filename).suffix.lower()),
            title=str(title or Path(filename).stem)[:180],
            preview={"type": _artifact_type(Path(filename).suffix.lower()), "filename": filename},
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
