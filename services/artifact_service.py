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

    # Recover abandoned Studio locks after browser/app shutdown. Native saves
    # renew the lease, and explicit return-to-chat clears it immediately.
    if manifest.get("edit_state") == "user_editing":
        now = int(time.time())
        try:
            expires_at = int(manifest.get("edit_expires_at") or 0)
        except (TypeError, ValueError):
            expires_at = 0
        if not expires_at:
            manifest["edit_expires_at"] = now + 4 * 60 * 60
            _atomic_json(path, manifest)
        elif now >= expires_at:
            manifest["edit_state"] = "idle"
            manifest["edit_expires_at"] = None
            manifest["pending_edit"] = None
            manifest["review_due"] = True
            manifest["updated_at"] = datetime.now(timezone.utc).isoformat()
            _atomic_json(path, manifest)
    return manifest


def _serialize(owner_id: str, manifest: dict[str, Any]) -> dict[str, Any]:
    links: dict[str, str] = {}
    formats: list[str] = []
    file_details: dict[str, dict[str, Any]] = {}
    for format_name, file_id in (manifest.get("format_files") or {}).items():
        try:
            _path, metadata = _file_metadata(owner_id, str(file_id))
        except (FileNotFoundError, ValueError, json.JSONDecodeError):
            continue
        normalized = str(format_name).upper()[:12]
        if normalized not in formats:
            formats.append(normalized)
        links[normalized] = _signed_url(str(file_id), metadata)
        file_details[normalized] = {
            "filename": str(metadata.get("filename") or ""),
            "mime_type": str(metadata.get("mime_type") or ""),
            "size_bytes": int(metadata.get("size_bytes") or 0),
        }

    preferred = str(manifest.get("primary_format") or "").upper()
    if preferred not in links and formats:
        preferred = formats[0]
    preview_format = next((name for name in ("PNG", "JPG", "SVG", "PDF") if name in links), preferred)
    preview_url = links.get(preview_format)
    if preview_url:
        preview_url += "&inline=true"

    # Keep the first immutable source separately addressable after edits/exports.
    original_links: dict[str, str] = {}
    original_details: dict[str, dict[str, Any]] = {}
    history = list(manifest.get("history") or [])
    original_snapshot = history[0] if history and isinstance(history[0], dict) else {}
    for format_name, file_id in (original_snapshot.get("format_files") or {}).items():
        try:
            _path, metadata = _file_metadata(owner_id, str(file_id))
        except (FileNotFoundError, ValueError, json.JSONDecodeError):
            continue
        normalized = str(format_name).upper()[:12]
        original_links[normalized] = _signed_url(str(file_id), metadata)
        original_details[normalized] = {
            "filename": str(metadata.get("filename") or ""),
            "mime_type": str(metadata.get("mime_type") or ""),
            "size_bytes": int(metadata.get("size_bytes") or 0),
        }
    original_preferred = str(original_snapshot.get("primary_format") or "").upper()
    if original_preferred not in original_links and original_links:
        original_preferred = next(iter(original_links))
    original_preview_format = next(
        (name for name in ("PNG", "JPG", "SVG", "PDF") if name in original_links),
        original_preferred,
    )
    original_preview_url = original_links.get(original_preview_format)
    if original_preview_url:
        original_preview_url += "&inline=true"

    return {
        "id": str(manifest["artifact_id"]),
        "type": str(manifest.get("type") or "other"),
        "title": str(manifest.get("title") or "RevelaAI artifact"),
        "formats": formats,
        "download_url": links.get(preferred),
        "preview_url": preview_url,
        "original_download_url": original_links.get(original_preferred),
        "original_preview_url": original_preview_url,
        "original_filename": original_details.get(original_preferred, {}).get("filename"),
        "original_mime_type": original_details.get(original_preferred, {}).get("mime_type"),
        "original_size_bytes": original_details.get(original_preferred, {}).get("size_bytes", 0),
        "format_downloads": links,
        "files": file_details,
        "filename": file_details.get(preferred, {}).get("filename"),
        "mime_type": file_details.get(preferred, {}).get("mime_type"),
        "size_bytes": file_details.get(preferred, {}).get("size_bytes", 0),
        "source": str(manifest.get("source") or "generated"),
        "folder": str(manifest.get("folder") or ""),
        "tags": list(manifest.get("tags") or []),
        "trashed_at": manifest.get("trashed_at"),
        "editable_source": (manifest.get("preview") or {}).get("editable_source") if isinstance(manifest.get("preview"), dict) else None,
        "compatibility": (manifest.get("preview") or {}).get("compatibility") if isinstance(manifest.get("preview"), dict) else None,
        "canva_design_id": manifest.get("canva_design_id"),
        "canva_edit_url": manifest.get("canva_edit_url"),
        "canva_status": str(manifest.get("canva_status") or "not_connected"),
        "version": int(manifest.get("version") or 1),
        "edit_state": str(manifest.get("edit_state") or "idle"),
        "edit_mode": str(manifest.get("edit_mode") or "do_it_for_me"),
        "review_due": bool(manifest.get("review_due", False)),
        "pending_edit": manifest.get("pending_edit"),
        "version_history": [
            {
                "version": int(item.get("version") or index + 1),
                "created_at": item.get("created_at"),
                "formats": [str(key).upper() for key in (item.get("format_files") or {}).keys()],
                "active": index == int(manifest.get("history_index", 0)),
            }
            for index, item in enumerate(manifest.get("history") or [])
        ],
        "can_undo": int(manifest.get("history_index", 0)) > 0,
        "can_redo": int(manifest.get("history_index", 0)) < len(manifest.get("history") or []) - 1,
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
    source: str = "generated",
) -> dict[str, Any]:
    """Group one or more existing stored output files into one user-owned artifact."""
    if artifact_type not in {"image", "banner", "logo", "document", "slide_deck", "spreadsheet", "code", "other"}:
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
    initial_snapshot = {
        "version": 1,
        "format_files": dict(format_files),
        "primary_format": primary_format,
        "preview": preview,
        "created_at": now,
    }
    manifest = {
        "artifact_id": artifact_id,
        "owner_hash": owner_hash,
        "type": artifact_type,
        "title": str(title or "RevelaAI artifact")[:180],
        "source": "uploaded" if source == "uploaded" else "generated",
        "folder": "",
        "tags": [],
        "trashed_at": None,
        "format_files": format_files,
        "primary_format": primary_format,
        "canva_design_id": None,
        "canva_edit_url": None,
        "canva_job_id": None,
        "canva_status": "not_connected",
        "canva_error": None,
        "version": 1,
        "next_version": 2,
        "history": [initial_snapshot],
        "history_index": 0,
        "edit_state": "idle",
        "edit_expires_at": None,
        "edit_mode": "do_it_for_me",
        "review_due": False,
        "pending_edit": None,
        "preview": preview,
        "created_at": now,
        "updated_at": now,
        "download_expires_at": int(time.time()) + 86400,
    }
    _atomic_json(folder / (artifact_id + ".artifact.json"), manifest)
    # User imports stay in the native Files Library. External Canva import is not automatic.
    if source != "uploaded":
        try:
            from services.canva_service import auto_import_artifact
            auto_import_artifact(owner_id, artifact_id)
        except Exception:
            pass
    return _serialize(owner_id, _load_manifest(owner_id, artifact_id))


def create_artifact_file(
    owner_id: str,
    content: bytes,
    filename: str,
    mime_type: str,
    *,
    artifact_type: str,
    title: str,
    preview: Any = None,
    source: str = "generated",
) -> dict[str, Any]:
    """Store a new file in the existing signed-file store and register its manifest."""
    stored = _write_artifact(
        owner_id, content, filename, mime_type,
        preview=preview, retention_seconds=7 * 86400,
    )
    if isinstance(preview, dict) and isinstance(preview.get("editable_source"), dict):
        editable = preview["editable_source"]
        payload = editable.get("payload")
        if editable.get("kind") == "image" and isinstance(payload, dict):
            payload["base_file_id"] = str(stored.get("file_id") or "")
    return register_artifact(
        owner_id, [stored], artifact_type=artifact_type, title=title,
        preview=preview, primary_file_id=str(stored.get("file_id") or ""),
        source=source,
    )


def register_image_asset(
    owner_id: str, asset: dict[str, Any], title: str, *,
    preferred_format: str | None = None,
) -> dict[str, Any]:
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
            "format_metadata": asset.get("format_metadata") if isinstance(asset.get("format_metadata"), dict) else {},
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
    preferred_extension = "." + str(preferred_format or "").strip().lower().removeprefix(".")
    if preferred_extension == ".jpeg":
        preferred_extension = ".jpg"
    primary_record = next(
        (
            item for item in stored_files
            if Path(str(item.get("filename") or "")).suffix.lower() == preferred_extension
        ),
        None,
    ) if preferred_extension else None
    if primary_record is None:
        primary_record = next(
            (
                item for item in stored_files
                if Path(str(item.get("filename") or "")).suffix.lower() in {".png", ".jpg", ".jpeg"}
            ),
            None,
        )
    if primary_record is None:
        primary_record = next(
            (item for item in stored_files if str(item.get("filename", "")).lower().endswith(".png")),
            stored_files[0],
        )
    primary = str(primary_record.get("file_id") or "")
    primary_extension = Path(str(primary_record.get("filename") or "")).suffix.lower()
    preview = {
        "type": "image",
        "width": asset.get("width"),
        "height": asset.get("height"),
        "aspect_ratio": asset.get("aspect_ratio"),
        "format_metadata": asset.get("format_metadata") if isinstance(asset.get("format_metadata"), dict) else {},
        "size_label": (asset.get("format_metadata") or {}).get("size_label") if isinstance(asset.get("format_metadata"), dict) else None,
        "design_brief": brief,
    }
    if primary and primary_extension in {".png", ".jpg", ".jpeg"}:
        preview["editable_source"] = {
            "kind": "image",
            "payload": {
                "base_file_id": primary,
                "extension": primary_extension,
                "width": asset.get("width"),
                "height": asset.get("height"),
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
    return register_artifact(
        owner_id, stored_files, artifact_type=artifact_type,
        title=title or "RevelaAI image", preview=preview,
        primary_file_id=primary,
    )


def get_artifact(owner_id: str, artifact_id: str) -> dict[str, Any]:
    manifest = _load_manifest(owner_id, artifact_id)
    try:
        refreshed, _url = refresh_artifact_downloads(owner_id, artifact_id)
        return refreshed
    except (FileNotFoundError, ValueError):
        return _serialize(owner_id, manifest)


def list_artifacts(
    owner_id: str,
    limit: int = 50,
    *,
    query: str = "",
    artifact_type: str = "",
    folder: str | None = None,
    include_trash: bool = False,
    trashed_only: bool = False,
) -> list[dict[str, Any]]:
    """List only the authenticated owner's artifacts with bounded Library filters."""
    root = _folder(owner_id)
    if not root.is_dir():
        return []
    manifests = sorted(root.glob("*.artifact.json"), key=lambda path: path.stat().st_mtime, reverse=True)
    term = str(query or "").strip().casefold()[:120]
    wanted_type = str(artifact_type or "").strip().casefold()[:32]
    wanted_folder = None if folder is None else str(folder or "").strip()[:100]
    results = []
    for path in manifests:
        try:
            manifest = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(manifest, dict) or manifest.get("owner_hash") != _owner_hash(owner_id):
                continue
            trashed = bool(manifest.get("trashed_at"))
            if trashed_only and not trashed:
                continue
            if trashed and not include_trash:
                continue
            if wanted_type and str(manifest.get("type") or "").casefold() != wanted_type:
                continue
            if wanted_folder is not None and str(manifest.get("folder") or "") != wanted_folder:
                continue
            if term:
                haystack = " ".join([
                    str(manifest.get("title") or ""),
                    str(manifest.get("type") or ""),
                    str(manifest.get("source") or ""),
                    " ".join(str(tag) for tag in (manifest.get("tags") or [])),
                ]).casefold()
                if term not in haystack:
                    continue
            try:
                artifact, _url = refresh_artifact_downloads(owner_id, str(manifest.get("artifact_id") or ""))
            except (FileNotFoundError, ValueError):
                artifact = _serialize(owner_id, manifest)
            results.append(artifact)
            if len(results) >= max(1, min(int(limit), 100)):
                break
        except (OSError, ValueError, TypeError):
            continue
    return results


def update_artifact_metadata(
    owner_id: str,
    artifact_id: str,
    *,
    title: str | None = None,
    folder: str | None = None,
    tags: list[str] | None = None,
    trashed: bool | None = None,
) -> dict[str, Any]:
    """Update safe Library metadata; file content and ownership cannot be changed here."""
    manifest = _load_manifest(owner_id, artifact_id)
    if title is not None:
        normalized = str(title).strip()
        if not normalized or len(normalized) > 180:
            raise ValueError("File names must contain 1 to 180 characters.")
        manifest["title"] = normalized
    if folder is not None:
        normalized_folder = str(folder).strip().strip("/")[:100]
        if normalized_folder and any(part in {".", ".."} for part in normalized_folder.split("/")):
            raise ValueError("Invalid Library folder name.")
        manifest["folder"] = normalized_folder
    if tags is not None:
        if not isinstance(tags, list) or len(tags) > 20:
            raise ValueError("A file may have up to 20 tags.")
        clean_tags = []
        for tag in tags:
            value = str(tag).strip()[:32]
            if value and value not in clean_tags:
                clean_tags.append(value)
        manifest["tags"] = clean_tags
    if trashed is True:
        manifest["trashed_at"] = datetime.now(timezone.utc).isoformat()
    elif trashed is False:
        manifest["trashed_at"] = None
    manifest["updated_at"] = datetime.now(timezone.utc).isoformat()
    _atomic_json(_manifest_path(owner_id, artifact_id), manifest)
    return _serialize(owner_id, manifest)


def attach_artifact_export(
    owner_id: str,
    artifact_id: str,
    file_record: dict[str, Any],
    *,
    expected_version: int,
) -> dict[str, Any]:
    """Attach a requested export to the current immutable version without changing its source."""
    manifest = _load_manifest(owner_id, artifact_id)
    if int(manifest.get("version") or 1) != int(expected_version):
        raise RuntimeError("The artifact changed during export. Refresh it and export again.")
    file_id = str(file_record.get("file_id") or file_record.get("id") or "")
    _meta_path, metadata = _file_metadata(owner_id, file_id)
    fmt = _format_for(str(metadata.get("filename") or file_record.get("filename") or ""))
    manifest.setdefault("format_files", {})[fmt] = file_id
    history = list(manifest.get("history") or [])
    index = int(manifest.get("history_index", len(history) - 1))
    if 0 <= index < len(history):
        history[index] = {**history[index], "format_files": dict(manifest["format_files"])}
        manifest["history"] = history
    manifest["updated_at"] = datetime.now(timezone.utc).isoformat()
    manifest["download_expires_at"] = int(time.time()) + 86400
    _atomic_json(_manifest_path(owner_id, artifact_id), manifest)
    return _serialize(owner_id, manifest)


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
    required_ids = {str(value) for value in format_files.values()}
    for snapshot in (manifest.get("history") or []):
        if isinstance(snapshot, dict):
            required_ids.update(str(value) for value in (snapshot.get("format_files") or {}).values())
    for file_id in required_ids:
        try:
            meta_path, metadata = _file_metadata(owner_id, file_id)
        except FileNotFoundError:
            if file_id in {str(value) for value in format_files.values()}:
                raise
            continue
        metadata["expires_at"] = expires
        _atomic_json(meta_path, metadata)

    # Signed links are derived from each file's refreshed metadata. Do not
    # rewrite the manifest here; link refresh is not a content modification.
    artifact = _serialize(owner_id, manifest)
    return artifact, str(artifact["format_downloads"].get(selected) or "")


def update_artifact_canva(owner_id: str, artifact_id: str, **changes: Any) -> dict[str, Any]:
    """Persist only whitelisted Canva import metadata for the authenticated owner."""
    allowed = {"canva_design_id", "canva_edit_url", "canva_job_id", "canva_status", "canva_error"}
    if any(key not in allowed for key in changes):
        raise ValueError("Unsupported Canva artifact field.")
    manifest = _load_manifest(owner_id, artifact_id)
    for key, value in changes.items():
        if key in {"canva_design_id", "canva_job_id"} and value is not None:
            value = str(value)[:180]
        elif key == "canva_edit_url" and value is not None:
            value = str(value)[:2048]
            if not value.startswith("https://www.canva.com/"):
                raise ValueError("Invalid Canva edit URL.")
        elif key == "canva_status":
            value = str(value or "not_connected")[:40]
            if value not in {"not_connected", "in_progress", "success", "failed", "unsupported_format"}:
                raise ValueError("Invalid Canva import state.")
        elif key == "canva_error" and value is not None:
            value = str(value)[:100]
        manifest[key] = value
    manifest["updated_at"] = datetime.now(timezone.utc).isoformat()
    _atomic_json(_manifest_path(owner_id, artifact_id), manifest)
    return _serialize(owner_id, manifest)



def _stored_format_files(owner_id: str, file_records: list[dict[str, Any]]) -> tuple[dict[str, str], str]:
    if not isinstance(file_records, list) or not file_records or len(file_records) > 12:
        raise ValueError("A version must contain between 1 and 12 stored files.")
    format_files: dict[str, str] = {}
    for item in file_records:
        if not isinstance(item, dict):
            continue
        file_id = str(item.get("file_id") or item.get("id") or "")
        meta_path, metadata = _file_metadata(owner_id, file_id)
        filename = str(metadata.get("filename") or item.get("filename") or "export.bin")
        fmt = _format_for(filename)
        if fmt in format_files:
            raise ValueError("A version cannot contain duplicate export formats.")
        format_files[fmt] = file_id
    if not format_files:
        raise ValueError("No valid stored files were available for this version.")
    preferred = next((key for key in ("PNG", "PPTX", "DOCX", "XLSX", "PDF", "SVG", "JPG", "CSV", "MD", "TXT") if key in format_files), next(iter(format_files)))
    return format_files, preferred


def register_artifact_version(
    owner_id: str,
    artifact_id: str,
    file_records: list[dict[str, Any]],
    *,
    preview: Any,
    primary_file_id: str | None = None,
    allow_user_editing: bool = False,
) -> dict[str, Any]:
    """Append a new immutable file set to an artifact; never overwrite an earlier export."""
    manifest = _load_manifest(owner_id, artifact_id)
    if manifest.get("edit_state") == "user_editing" and not allow_user_editing:
        raise PermissionError("The artifact is currently being edited by the user. AI changes are paused.")
    if allow_user_editing and manifest.get("edit_state") != "user_editing":
        raise PermissionError("Open the artifact in Studio before saving editor changes.")
    format_files, primary_format = _stored_format_files(owner_id, file_records)
    for format_name, file_id in format_files.items():
        meta_path, metadata = _file_metadata(owner_id, file_id)
        metadata.update({
            "artifact_id": artifact_id,
            "artifact_type": manifest.get("type", "other"),
            "artifact_title": manifest.get("title", "RevelaAI artifact"),
            "artifact_format": format_name,
            "artifact_version": int(manifest.get("next_version") or int(manifest.get("version") or 1) + 1),
        })
        _atomic_json(meta_path, metadata)
    if primary_file_id:
        primary = next((key for key, value in format_files.items() if value == primary_file_id), None)
        if primary:
            primary_format = primary

    history = list(manifest.get("history") or [])
    history_index = max(0, min(int(manifest.get("history_index", len(history) - 1)), len(history) - 1))
    history = history[:history_index + 1]
    version = int(manifest.get("next_version") or max([int(item.get("version") or 0) for item in history] + [0]) + 1)
    now = datetime.now(timezone.utc).isoformat()
    snapshot = {
        "version": version,
        "format_files": dict(format_files),
        "primary_format": primary_format,
        "preview": preview,
        "created_at": now,
    }
    history.append(snapshot)
    manifest.update({
        "format_files": format_files,
        "primary_format": primary_format,
        "preview": preview,
        "history": history,
        "history_index": len(history) - 1,
        "version": version,
        "next_version": version + 1,
        "edit_state": "user_editing" if allow_user_editing else "idle",
        "edit_expires_at": int(time.time()) + 4 * 60 * 60 if allow_user_editing else None,
        "pending_edit": None,
        "review_due": False,
        "canva_design_id": None,
        "canva_edit_url": None,
        "canva_job_id": None,
        "canva_status": "not_connected",
        "canva_error": None,
        "updated_at": now,
        "download_expires_at": int(time.time()) + 86400,
    })
    _atomic_json(_manifest_path(owner_id, artifact_id), manifest)
    if not allow_user_editing and manifest.get("source") != "uploaded":
        try:
            from services.canva_service import auto_import_artifact
            auto_import_artifact(owner_id, artifact_id)
        except Exception:
            pass
    return _serialize(owner_id, _load_manifest(owner_id, artifact_id))


def set_artifact_edit_state(
    owner_id: str,
    artifact_id: str,
    state: str,
    *,
    mode: str | None = None,
    review_due: bool | None = None,
) -> dict[str, Any]:
    """Apply guarded edit-state transitions for Canva and in-app editing."""
    allowed_states = {"idle", "user_editing", "ai_editing"}
    if state not in allowed_states:
        raise ValueError("Invalid edit state.")
    if mode is not None and mode not in {"guide_me", "do_it_for_me"}:
        raise ValueError("Choose guide_me or do_it_for_me.")
    manifest = _load_manifest(owner_id, artifact_id)
    current = str(manifest.get("edit_state") or "idle")
    if current == "user_editing" and state == "ai_editing":
        raise PermissionError("The user is editing this artifact. AI editing is paused until the user returns to chat.")
    if current == "ai_editing" and state == "user_editing":
        # A user can always take over; the pending AI proposal is cancelled without changing the file.
        manifest["pending_edit"] = None
    manifest["edit_state"] = state
    manifest["edit_expires_at"] = int(time.time()) + 4 * 60 * 60 if state == "user_editing" else None
    if mode is not None:
        manifest["edit_mode"] = mode
    if review_due is not None:
        manifest["review_due"] = bool(review_due)
    manifest["updated_at"] = datetime.now(timezone.utc).isoformat()
    _atomic_json(_manifest_path(owner_id, artifact_id), manifest)
    return _serialize(owner_id, manifest)


def store_artifact_edit_proposal(
    owner_id: str,
    artifact_id: str,
    proposal: dict[str, Any],
    *,
    mode: str,
) -> dict[str, Any]:
    if mode not in {"guide_me", "do_it_for_me"}:
        raise ValueError("Choose guide_me or do_it_for_me.")
    manifest = _load_manifest(owner_id, artifact_id)
    if manifest.get("edit_state") == "user_editing":
        raise PermissionError("The user is editing this artifact. AI editing is paused.")
    if int(proposal.get("base_version") or -1) != int(manifest.get("version") or 1):
        raise RuntimeError("The artifact changed while the AI proposal was being prepared. Refresh and try again.")
    manifest["edit_state"] = "ai_editing"
    manifest["edit_expires_at"] = None
    manifest["edit_mode"] = mode
    manifest["review_due"] = False
    manifest["pending_edit"] = {
        "proposal_id": uuid.uuid4().hex,
        "base_version": int(manifest.get("version") or 1),
        "field_path": str(proposal.get("field_path") or "")[:180],
        "before": proposal.get("before"),
        "after": proposal.get("after"),
        "rationale": str(proposal.get("rationale") or "")[:500],
        "guide": str(proposal.get("guide") or "")[:1200] if mode == "guide_me" else None,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    manifest["updated_at"] = datetime.now(timezone.utc).isoformat()
    _atomic_json(_manifest_path(owner_id, artifact_id), manifest)
    return _serialize(owner_id, manifest)


def clear_artifact_edit_proposal(owner_id: str, artifact_id: str) -> dict[str, Any]:
    manifest = _load_manifest(owner_id, artifact_id)
    manifest["pending_edit"] = None
    manifest["edit_expires_at"] = None
    if manifest.get("edit_state") == "ai_editing":
        manifest["edit_state"] = "idle"
    manifest["updated_at"] = datetime.now(timezone.utc).isoformat()
    _atomic_json(_manifest_path(owner_id, artifact_id), manifest)
    return _serialize(owner_id, manifest)


def move_artifact_history(
    owner_id: str,
    artifact_id: str,
    direction: str,
    *,
    allow_user_editing: bool = False,
) -> dict[str, Any]:
    if direction not in {"undo", "redo"}:
        raise ValueError("Choose undo or redo.")
    manifest = _load_manifest(owner_id, artifact_id)
    if manifest.get("edit_state") == "user_editing" and not allow_user_editing:
        raise PermissionError("Return from the user editor before using AI version history.")
    if allow_user_editing and manifest.get("edit_state") != "user_editing":
        raise PermissionError("Open the artifact in Studio before restoring a version.")
    if manifest.get("edit_state") == "ai_editing" and manifest.get("pending_edit"):
        raise PermissionError("Confirm or cancel the pending AI proposal before changing versions.")
    history = list(manifest.get("history") or [])
    index = int(manifest.get("history_index", len(history) - 1))
    next_index = index - 1 if direction == "undo" else index + 1
    if next_index < 0 or next_index >= len(history):
        raise ValueError("There is no version to " + direction + ".")
    snapshot = history[next_index]
    renewed_expiry = int(time.time()) + 86400
    for file_id in (snapshot.get("format_files") or {}).values():
        meta_path, metadata = _file_metadata(owner_id, str(file_id))
        metadata["expires_at"] = renewed_expiry
        _atomic_json(meta_path, metadata)
    manifest.update({
        "history_index": next_index,
        "version": int(snapshot.get("version") or next_index + 1),
        "format_files": dict(snapshot.get("format_files") or {}),
        "primary_format": str(snapshot.get("primary_format") or ""),
        "preview": snapshot.get("preview"),
        "edit_state": "user_editing" if allow_user_editing else "idle",
        "edit_expires_at": int(time.time()) + 4 * 60 * 60 if allow_user_editing else None,
        "pending_edit": None,
        "review_due": False,
        "canva_design_id": None,
        "canva_edit_url": None,
        "canva_job_id": None,
        "canva_status": "not_connected",
        "canva_error": None,
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "download_expires_at": renewed_expiry,
    })
    _atomic_json(_manifest_path(owner_id, artifact_id), manifest)
    if not allow_user_editing and manifest.get("source") != "uploaded":
        try:
            from services.canva_service import auto_import_artifact
            auto_import_artifact(owner_id, artifact_id)
        except Exception:
            pass
    return _serialize(owner_id, manifest)
