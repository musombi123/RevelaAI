"""First-class artifact manifests backed by RevelaAI's existing signed-file store.

This module deliberately reuses productivity_service storage and signing. It does
not introduce a second database, file root, or public object-storage credential.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import mimetypes
import os
import re
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from services.productivity_service import _signing_key, _write_artifact, storage_root

_ARTIFACT_ID = re.compile(r"^[a-f0-9]{32}$")
_FILE_ID = re.compile(r"^[a-f0-9]{32}$")
_FORMAT_LABELS = {
    "jpeg": "JPG",
    "jpg": "JPG",
    "png": "PNG",
    "svg": "SVG",
    "gif": "GIF",
    "pdf": "PDF",
    "docx": "DOCX",
    "doc": "DOC",
    "pptx": "PPTX",
    "ppt": "PPT",
    "xlsx": "XLSX",
    "xls": "XLS",
    "csv": "CSV",
    "md": "MD",
    "txt": "TXT",
}


def _owner_hash(owner_id: str) -> str:
    value = str(owner_id or "").strip()
    if not value or len(value) > 160:
        raise ValueError("Authenticated user identity is required.")
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:24]


def _folder(owner_id: str) -> Path:
    return storage_root() / _owner_hash(owner_id)


def _atomic_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, default=str), encoding="utf-8")
    os.replace(temporary, path)


def _manifest_path(owner_id: str, artifact_id: str) -> Path:
    if not _ARTIFACT_ID.fullmatch(str(artifact_id or "")):
        raise FileNotFoundError("Artifact not found.")
    return _folder(owner_id) / (artifact_id + ".artifact.json")


def _file_metadata(owner_id: str, file_id: str) -> tuple[Path, dict[str, Any]]:
    if not _FILE_ID.fullmatch(str(file_id or "")):
        raise FileNotFoundError("Artifact file not found.")
    folder = _folder(owner_id)
    meta_path = folder / (file_id + ".json")
    file_path = folder / file_id
    if not meta_path.is_file() or not file_path.is_file():
        raise FileNotFoundError("Artifact file not found.")
    metadata = json.loads(meta_path.read_text(encoding="utf-8"))
    if not isinstance(metadata, dict) or metadata.get("owner_hash") != _owner_hash(owner_id):
        raise FileNotFoundError("Artifact file not found.")
    return meta_path, metadata


def _format_for(filename: str) -> str:
    extension = Path(str(filename or "")).suffix.lower().lstrip(".")
    if not extension:
        return "FILE"
    return _FORMAT_LABELS.get(extension, extension.upper()[:12])


def _signed_url(file_id: str, metadata: dict[str, Any]) -> str:
    expires = int(metadata.get("expires_at") or 0)
    signature = hmac.new(
        _signing_key(),
        f"{file_id}:{expires}".encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    return f"/api/productivity/files/{file_id}?expires={expires}&sig={signature}"


def _load_manifest(owner_id: str, artifact_id: str) -> dict[str, Any]:
    path = _manifest_path(owner_id, artifact_id)
    if not path.is_file():
        raise FileNotFoundError("Artifact not found.")
    manifest = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(manifest, dict) or manifest.get("owner_hash") != _owner_hash(owner_id):
        raise FileNotFoundError("Artifact not found.")
    return manifest


def _serialize(owner_id: str, manifest: dict[str, Any]) -> dict[str, Any]:
    links: dict[str, str] = {}
    formats: list[str] = []
    for format_name, file_id in (manifest.get("format_files") or {}).items():
        try:
            _path, metadata = _file_metadata(owner_id, str(file_id))
        except (FileNotFoundError, ValueError, json.JSONDecodeError):
            continue
        normalized = str(format_name).upper()[:12]
        if normalized not in formats:
            formats.append(normalized)
        links[normalized] = _signed_url(str(file_id), metadata)

    preferred = str(manifest.get("primary_format") or "").upper()
    if preferred not in links and formats:
        preferred = formats[0]
    preview_format = next((name for name in ("PNG", "JPG", "SVG") if name in links), preferred)
    preview_url = links.get(preview_format)
    if preview_url:
        preview_url += "&inline=true"
    return {
        "id": str(manifest["artifact_id"]),
        "type": str(manifest.get("type") or "other"),
        "title": str(manifest.get("title") or "RevelaAI artifact"),
        "formats": formats,
        "download_url": links.get(preferred),
        "preview_url": preview_url,
        "format_downloads": links,
        "canva_design_id": manifest.get("canva_design_id"),
        "canva_edit_url": manifest.get("canva_edit_url"),
        "canva_status": str(manifest.get("canva_status") or "not_connected"),
        "version": int(manifest.get("version") or 1),
        "edit_state": str(manifest.get("edit_state") or "idle"),
        "preview": manifest.get("preview"),
        "created_at": manifest.get("created_at"),
        "updated_at": manifest.get("updated_at"),
        "download_expires_at": manifest.get("download_expires_at"),
    }


def register_artifact(
    owner_id: str,
    file_records: list[dict[str, Any]],
    *,
    artifact_type: str,
    title: str,
    preview: Any = None,
    primary_file_id: str | None = None,
) -> dict[str, Any]:
    """Group one or more existing stored output files into one user-owned artifact."""
    if artifact_type not in {"image", "banner", "logo", "document", "slide_deck", "spreadsheet", "other"}:
        raise ValueError("Unsupported artifact type.")
    if not isinstance(file_records, list) or not file_records or len(file_records) > 12:
        raise ValueError("An artifact must contain between 1 and 12 stored files.")

    owner_hash = _owner_hash(owner_id)
    folder = _folder(owner_id)
    folder.mkdir(parents=True, exist_ok=True)
    artifact_id = uuid.uuid4().hex
    format_files: dict[str, str] = {}
    primary_format = ""

    for item in file_records:
        if not isinstance(item, dict):
            continue
        file_id = str(item.get("file_id") or item.get("id") or "")
        meta_path, metadata = _file_metadata(owner_id, file_id)
        filename = str(metadata.get("filename") or item.get("filename") or "export.bin")
        fmt = _format_for(filename)
        if fmt in format_files:
            raise ValueError("An artifact cannot contain duplicate export formats.")
        metadata.update({
            "artifact_id": artifact_id,
            "artifact_type": artifact_type,
            "artifact_title": str(title or filename)[:180],
            "artifact_format": fmt,
            "artifact_version": 1,
        })
        _atomic_json(meta_path, metadata)
        format_files[fmt] = file_id
        if primary_file_id and file_id == primary_file_id:
            primary_format = fmt
        elif not primary_format and (fmt in {"PNG", "PDF", "DOCX", "PPTX", "XLSX", "SVG"}):
            primary_format = fmt

    if not format_files:
        raise ValueError("No valid stored files were available for this artifact.")
    if not primary_format:
        primary_format = next(iter(format_files))
    now = datetime.now(timezone.utc).isoformat()
    manifest = {
        "artifact_id": artifact_id,
        "owner_hash": owner_hash,
        "type": artifact_type,
        "title": str(title or "RevelaAI artifact")[:180],
        "format_files": format_files,
        "primary_format": primary_format,
        "canva_design_id": None,
        "canva_edit_url": None,
        "canva_job_id": None,
        "canva_status": "not_connected",
        "canva_error": None,
        "version": 1,
        "edit_state": "idle",
        "preview": preview,
        "created_at": now,
        "updated_at": now,
        "download_expires_at": int(time.time()) + 86400,
    }
    _atomic_json(folder / (artifact_id + ".artifact.json"), manifest)
    # When Canva is already connected, every new artifact is queued for import.
    # The local signed file remains authoritative if Canva is unavailable.
    try:
        from services.canva_service import auto_import_artifact
        auto_import_artifact(owner_id, artifact_id)
    except Exception:
        pass
    return get_artifact(owner_id, artifact_id)


def create_artifact_file(
    owner_id: str,
    content: bytes,
    filename: str,
    mime_type: str,
    *,
    artifact_type: str,
    title: str,
    preview: Any = None,
) -> dict[str, Any]:
    """Store a new file in the existing signed-file store and register its manifest."""
    stored = _write_artifact(
        owner_id, content, filename, mime_type,
        preview=preview, retention_seconds=86400,
    )
    return register_artifact(
        owner_id, [stored], artifact_type=artifact_type, title=title,
        preview=preview, primary_file_id=str(stored.get("file_id") or ""),
    )


def register_image_asset(owner_id: str, asset: dict[str, Any], title: str) -> dict[str, Any]:
    """Copy image-service outputs into the signed artifact store and group all formats."""
    from services.runtime_config import IMAGE_DIR

    downloads = asset.get("downloads") if isinstance(asset.get("downloads"), dict) else {}
    if not downloads and asset.get("filename"):
        downloads = {"svg": f"/ai/images/{asset['filename']}"}
    stored_files: list[dict[str, Any]] = []
    for format_name, raw_url in downloads.items():
        parsed_name = Path(urlsplit(str(raw_url or "")).path).name
        if not re.fullmatch(r"revelaai_[a-f0-9]{32}\.(?:png|jpg|pdf|svg)", parsed_name):
            continue
        path = Path(IMAGE_DIR).resolve() / parsed_name
        if not path.is_file():
            continue
        extension = path.suffix.lower()
        mime = mimetypes.guess_type(parsed_name)[0] or "application/octet-stream"
        preview = {
            "type": "image" if extension != ".pdf" else "pdf",
            "width": asset.get("width"),
            "height": asset.get("height"),
            "aspect_ratio": asset.get("aspect_ratio"),
        }
        stored_files.append(_write_artifact(
            owner_id, path.read_bytes(), parsed_name, mime,
            preview=preview, retention_seconds=86400,
        ))
    if not stored_files:
        raise FileNotFoundError("The generated image files were not available for artifact storage.")

    plan = asset.get("image_plan") if isinstance(asset.get("image_plan"), dict) else {}
    brief = asset.get("design_brief") if isinstance(asset.get("design_brief"), dict) else {}
    request_text = str(title or "").lower()
    template = str(brief.get("template") or "").lower()
    kind = str(plan.get("kind") or "").lower()
    artifact_type = "logo" if "logo" in request_text or template == "logo_sheet" else (
        "banner" if "banner" in request_text or kind == "banner" else "image"
    )
    primary = next(
        (x.get("file_id") for x in stored_files if str(x.get("filename", "")).lower().endswith(".png")),
        stored_files[0].get("file_id"),
    )
    return register_artifact(
        owner_id, stored_files, artifact_type=artifact_type,
        title=title or "RevelaAI image", preview={
            "type": "image",
            "width": asset.get("width"),
            "height": asset.get("height"),
            "aspect_ratio": asset.get("aspect_ratio"),
            "design_brief": brief,
        },
        primary_file_id=str(primary or ""),
    )


def get_artifact(owner_id: str, artifact_id: str) -> dict[str, Any]:
    return _serialize(owner_id, _load_manifest(owner_id, artifact_id))


def list_artifacts(owner_id: str, limit: int = 50) -> list[dict[str, Any]]:
    folder = _folder(owner_id)
    if not folder.is_dir():
        return []
    manifests = sorted(
        folder.glob("*.artifact.json"),
        key=lambda path: path.stat().st_mtime,
        reverse=True,
    )
    results = []
    for path in manifests[:max(1, min(int(limit), 100))]:
        try:
            manifest = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(manifest, dict) and manifest.get("owner_hash") == _owner_hash(owner_id):
                results.append(_serialize(owner_id, manifest))
        except (OSError, ValueError, TypeError):
            continue
    return results


def refresh_artifact_downloads(
    owner_id: str,
    artifact_id: str,
    requested_format: str | None = None,
) -> tuple[dict[str, Any], str]:
    """Renew signed download links for 24 hours, only for the authenticated owner."""
    manifest = _load_manifest(owner_id, artifact_id)
    format_files = manifest.get("format_files") or {}
    if not format_files:
        raise FileNotFoundError("Artifact exports are unavailable.")
    selected = str(requested_format or manifest.get("primary_format") or "").upper()
    if selected not in format_files:
        raise ValueError("That export format is not available for this artifact.")

    expires = int(time.time()) + 86400
    for file_id in format_files.values():
        meta_path, metadata = _file_metadata(owner_id, str(file_id))
        if not ( _folder(owner_id) / str(file_id) ).is_file():
            raise FileNotFoundError("Artifact file not found.")
        metadata["expires_at"] = expires
        _atomic_json(meta_path, metadata)

    manifest["download_expires_at"] = expires
    manifest["updated_at"] = datetime.now(timezone.utc).isoformat()
    _atomic_json(_manifest_path(owner_id, artifact_id), manifest)
    artifact = _serialize(owner_id, manifest)
    return artifact, str(artifact["format_downloads"].get(selected) or "")


def update_artifact_canva(owner_id: str, artifact_id: str, **changes: Any) -> dict[str, Any]:
    """Persist the safe Canva import fields for this artifact's authenticated owner."""
    allowed = {
        "canva_design_id", "canva_edit_url", "canva_job_id",
        "canva_status", "canva_error",
    }
    if any(key not in allowed for key in changes):
        raise ValueError("Unsupported Canva artifact field.")
    manifest = _load_manifest(owner_id, artifact_id)
    for key, value in changes.items():
        if key in {"canva_design_id", "canva_job_id"} and value is not None:
            value = str(value)[:180]
        elif key in {"canva_edit_url"} and value is not None:
            value = str(value)[:2048]
            if not value.startswith("https://www.canva.com/"):
                raise ValueError("Invalid Canva edit URL.")
        elif key in {"canva_status"}:
            value = str(value)[:40]
            if value not in {"not_connected", "in_progress", "success", "failed", "unsupported_format"}:
                raise ValueError("Invalid Canva import state.")
        elif key == "canva_error" and value is not None:
            value = str(value)[:100]
        manifest[key] = value
    manifest["updated_at"] = datetime.now(timezone.utc).isoformat()
    _atomic_json(_manifest_path(owner_id, artifact_id), manifest)
    return _serialize(owner_id, manifest)
