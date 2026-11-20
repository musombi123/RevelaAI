"""Filesystem-backed, owner-scoped web projects and ZIP exports.

Project source, manifests and archives stay on the local host filesystem. MongoDB
is not used for generated project bytes or source files.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import tempfile
import time
import uuid
import zipfile
from io import BytesIO
from pathlib import Path, PurePosixPath
from typing import Any

from services.artifact_service import create_artifact_file
from services.productivity_service import _signing_key, storage_root

MAX_PROJECT_FILES = 40
MAX_PROJECT_FILE_BYTES = 256 * 1024
MAX_PROJECT_BYTES = 2 * 1024 * 1024
PROJECT_TOKEN_TTL = 7 * 24 * 60 * 60
PROJECT_ID_RE = re.compile(r"^[a-f0-9]{32}$")
DENIED_NAMES = {
    ".env", ".env.local", ".env.production", "id_rsa", "id_ed25519",
    "credentials.json", "secrets.json", "service-account.json",
}
ALLOWED_TEXT_EXTENSIONS = {
    ".html", ".htm", ".css", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx",
    ".json", ".md", ".txt", ".svg", ".xml", ".yaml", ".yml", ".toml",
    ".py", ".sql", ".sh", ".go", ".rs", ".java", ".c", ".cpp", ".cs",
    ".php", ".rb", ".swift", ".kt", ".vue", ".svelte",
}


def _owner_hash(owner_id: str) -> str:
    value = str(owner_id or "").strip()
    if not value or len(value) > 160:
        raise ValueError("Authenticated user identity is required.")
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:24]


def _project_root(owner_id: str, project_id: str) -> Path:
    if not PROJECT_ID_RE.fullmatch(str(project_id or "")):
        raise FileNotFoundError("Project not found.")
    return (storage_root() / "workspace-projects" / _owner_hash(owner_id) / project_id).resolve()


def _safe_project_path(raw: Any) -> PurePosixPath:
    value = str(raw or "").replace("\\", "/").strip()
    path = PurePosixPath(value)
    if not value or path.is_absolute() or any(part in {"", ".", ".."} for part in path.parts):
        raise ValueError("Project file paths must be relative and cannot escape the project root.")
    if any(part.startswith(".") for part in path.parts):
        raise ValueError("Hidden and secret files are not allowed in generated projects.")
    name = path.name.casefold()
    if name in DENIED_NAMES or name.startswith(".env.") or name.endswith((".pem", ".key", ".p12", ".pfx")):
        raise ValueError("Credential and private-key files cannot be placed in a generated project.")
    if Path(name).suffix not in ALLOWED_TEXT_EXTENSIONS:
        raise ValueError("Only supported text-based web/source files can be included in a project.")
    return path


def _write_text_atomic(target: Path, content: str) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    resolved_parent = target.parent.resolve()
    fd, temp_name = tempfile.mkstemp(prefix=".revela-project-", dir=str(resolved_parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_name, target)
    finally:
        try:
            os.unlink(temp_name)
        except FileNotFoundError:
            pass


def _preview_signature(owner_hash: str, project_id: str, expires: int) -> str:
    message = f"{owner_hash}:{project_id}:{int(expires)}".encode("utf-8")
    return hmac.new(_signing_key(), message, hashlib.sha256).hexdigest()


def create_workspace_zip(
    owner_id: str,
    *,
    title: str,
    files: list[dict[str, Any]],
    artifact_type: str = "other",
) -> dict[str, Any]:
    if not isinstance(files, list) or not files or len(files) > MAX_PROJECT_FILES:
        raise ValueError(f"Provide between 1 and {MAX_PROJECT_FILES} text files.")
    stream = BytesIO()
    seen: set[str] = set()
    total = 0
    with zipfile.ZipFile(stream, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
        for item in files:
            if not isinstance(item, dict):
                raise ValueError("Each ZIP entry must contain a path and text content.")
            relative = _safe_project_path(item.get("path"))
            key = relative.as_posix().casefold()
            if key in seen:
                raise ValueError("ZIP entries cannot contain duplicate paths.")
            seen.add(key)
            content = item.get("content")
            if not isinstance(content, str):
                raise ValueError("ZIP entries must be UTF-8 text.")
            raw = content.encode("utf-8")
            if len(raw) > MAX_PROJECT_FILE_BYTES:
                raise ValueError(f"{relative.as_posix()} exceeds the per-file size limit.")
            total += len(raw)
            if total > MAX_PROJECT_BYTES:
                raise ValueError("The generated project exceeds the 2 MiB source limit.")
            archive.writestr(relative.as_posix(), raw)
    filename = re.sub(r"[^A-Za-z0-9._-]+", "-", str(title or "RevelaAI-project")).strip(".-_")[:60] or "RevelaAI-project"
    artifact = create_artifact_file(
        owner_id,
        stream.getvalue(),
        filename + ".zip",
        "application/zip",
        artifact_type=artifact_type if artifact_type in {"other", "code"} else "other",
        title=str(title or "RevelaAI project")[:180],
        preview={"type": "zip", "file_count": len(seen), "source_bytes": total},
    )
    return {
        "filename": filename + ".zip",
        "download_url": artifact.get("download_url"),
        "artifact": artifact,
        "file_count": len(seen),
        "source_bytes": total,
    }


def _create_web_project_once(owner_id: str, payload: dict[str, Any], *, public_base_url: str = "") -> dict[str, Any]:
    title = str(payload.get("title") or "RevelaAI Web Project").strip()[:160]
    entrypoint = str(payload.get("entrypoint") or "index.html").strip()
    files = payload.get("files")
    if not isinstance(files, list) or not files or len(files) > MAX_PROJECT_FILES:
        raise ValueError(f"Provide between 1 and {MAX_PROJECT_FILES} project files.")
    normalized: list[dict[str, str]] = []
    seen: set[str] = set()
    total = 0
    for item in files:
        if not isinstance(item, dict):
            raise ValueError("Each project file must be an object.")
        relative = _safe_project_path(item.get("path"))
        name = relative.as_posix()
        key = name.casefold()
        if key in seen:
            raise ValueError("Project files cannot contain duplicate paths.")
        seen.add(key)
        source = item.get("content")
        if not isinstance(source, str):
            raise ValueError("Project file contents must be UTF-8 text.")
        raw_size = len(source.encode("utf-8"))
        if raw_size > MAX_PROJECT_FILE_BYTES:
            raise ValueError(f"{name} exceeds the per-file size limit.")
        total += raw_size
        if total > MAX_PROJECT_BYTES:
            raise ValueError("The project exceeds the 2 MiB source limit.")
        normalized.append({"path": name, "content": source})
    entry_path = _safe_project_path(entrypoint).as_posix()
    if entry_path not in seen:
        raise ValueError("The project entrypoint must be included in the file list.")
    if Path(entry_path).suffix.lower() not in {".html", ".htm"}:
        raise ValueError("The project entrypoint must be an HTML file.")

    project_id = uuid.uuid4().hex
    owner_hash = _owner_hash(owner_id)
    root = _project_root(owner_id, project_id)
    root.mkdir(parents=True, exist_ok=False, mode=0o700)
    try:
        for item in normalized:
            _write_text_atomic(root / item["path"], item["content"])
        manifest = {
            "project_id": project_id,
            "owner_hash": owner_hash,
            "title": title,
            "entrypoint": entry_path,
            "files": [{"path": item["path"], "size_bytes": len(item["content"].encode("utf-8"))} for item in normalized],
            "created_at": int(time.time()),
        }
        manifest_path = root / ".revela-project.json"
        manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        expires = int(time.time()) + PROJECT_TOKEN_TTL
        token = _preview_signature(owner_hash, project_id, expires)
        zip_result = create_workspace_zip(owner_id, title=title, files=normalized)
        preview_path = f"/api/workspace/projects/{project_id}/preview/{owner_hash}/{token}/{entry_path}?expires={expires}"
        base = str(public_base_url or os.getenv("REVELAAI_PUBLIC_BASE_URL", "")).strip().rstrip("/")
        preview_url = base + preview_path if base else preview_path
        zip_url = str(zip_result.get("download_url") or "")
        if zip_url.startswith("/") and base:
            zip_url = base + zip_url
        return {
            "project_id": project_id,
            "title": title,
            "entrypoint": entry_path,
            "files": manifest["files"],
            "file_count": len(normalized),
            "source_bytes": total,
            "preview_url": preview_url,
            "zip_download_url": zip_url,
            "zip_filename": zip_result["filename"],
            "expires_at": expires,
            "storage": "local_filesystem",
            "database_binary_storage": False,
        }
    except Exception:
        # Do not leave a partially-created project tree behind.
        import shutil
        shutil.rmtree(root, ignore_errors=True)
        raise


class WorkspaceProjectInProgress(RuntimeError):
    """An idempotent project request is already being created."""


def _idempotency_record_path(owner_id: str, idempotency_key: str) -> Path:
    owner_hash = _owner_hash(owner_id)
    key_hash = hashlib.sha256(idempotency_key.encode("utf-8")).hexdigest()
    return storage_root() / "workspace-projects" / owner_hash / ".idempotency" / f"{key_hash}.json"


def _idempotent_project_is_complete(owner_id: str, result: Any) -> bool:
    if not isinstance(result, dict):
        return False
    project_id = str(result.get("project_id") or "")
    try:
        root = _project_root(owner_id, project_id)
        manifest_path = root / ".revela-project.json"
        if not manifest_path.is_file() or manifest_path.is_symlink():
            return False
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if manifest.get("owner_hash") != _owner_hash(owner_id):
            return False
        files = manifest.get("files")
        if not isinstance(files, list) or not files:
            return False
        for item in files:
            if not isinstance(item, dict):
                return False
            relative = _safe_project_path(item.get("path"))
            target = (root / Path(*relative.parts)).resolve()
            target.relative_to(root)
            if not target.is_file() or target.is_symlink():
                return False
        return bool(result.get("preview_url") and result.get("zip_download_url"))
    except (OSError, ValueError, TypeError, KeyError, json.JSONDecodeError):
        return False


def create_web_project(
    owner_id: str,
    payload: dict[str, Any],
    *,
    public_base_url: str = "",
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    """Create a web project once per owner/idempotency key and verify its files.

    A same-key/same-payload replay returns the original project. A concurrent
    duplicate receives an in-progress outcome rather than creating a second
    project. The key is never used as a path directly; only its SHA-256 digest is.
    """
    key = str(idempotency_key or "").strip()
    if not key:
        result = _create_web_project_once(owner_id, payload, public_base_url=public_base_url)
        if not _idempotent_project_is_complete(owner_id, result):
            raise RuntimeError("Project generation returned before all project files and delivery links were verified.")
        return result
    if len(key) > 200 or any(ord(character) < 33 for character in key):
        raise ValueError("The project idempotency key must contain 1–200 visible characters.")

    canonical_payload = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
    payload_hash = hashlib.sha256(canonical_payload.encode("utf-8")).hexdigest()
    record_path = _idempotency_record_path(owner_id, key)
    record_path.parent.mkdir(parents=True, exist_ok=True)
    reservation = {
        "status": "pending",
        "payload_sha256": payload_hash,
        "created_at": int(time.time()),
    }

    try:
        descriptor = os.open(str(record_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        try:
            existing = json.loads(record_path.read_text(encoding="utf-8"))
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            raise WorkspaceProjectInProgress("A matching project request is already reserved. Retry with the same idempotency key.") from exc
        if existing.get("payload_sha256") != payload_hash:
            raise ValueError("This idempotency key has already been used for a different project payload.")
        if existing.get("status") in {"completed", "pending"} and isinstance(existing.get("result"), dict):
            result = existing.get("result")
            if _idempotent_project_is_complete(owner_id, result):
                if existing.get("status") != "completed":
                    _write_text_atomic(
                        record_path,
                        json.dumps(
                            {**reservation, "status": "completed", "completed_at": int(time.time()), "result": result},
                            ensure_ascii=False,
                            separators=(",", ":"),
                        ),
                    )
                return result
            if existing.get("status") == "completed":
                raise RuntimeError("The previously generated project is incomplete on disk; no duplicate project was created.")
        if existing.get("status") == "completed":
            raise RuntimeError("The previously generated project receipt is incomplete; no duplicate project was created.")
        created_at = int(existing.get("created_at") or 0)
        if existing.get("status") == "pending" and int(time.time()) - created_at > 30 * 60:
            # A stale reservation is recoverable after a crashed generator. A live
            # generator only performs bounded local writes and ZIP creation.
            try:
                record_path.unlink()
            except FileNotFoundError:
                pass
            return create_web_project(
                owner_id, payload, public_base_url=public_base_url, idempotency_key=key
            )
        raise WorkspaceProjectInProgress("This project request is already being processed. Retry with the same idempotency key.")

    generated = False
    result: dict[str, Any] | None = None
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(reservation, handle, ensure_ascii=False, separators=(",", ":"))
            handle.flush()
            os.fsync(handle.fileno())
        result = _create_web_project_once(owner_id, payload, public_base_url=public_base_url)
        generated = True
        if not _idempotent_project_is_complete(owner_id, result):
            raise RuntimeError("Project generation did not pass filesystem verification.")

        # Persist the verified project result while the reservation is still
        # pending first. If the final status write fails or the process crashes,
        # a retry can recover these exact project files without creating a
        # second project.
        recoverable = {**reservation, "status": "pending", "result": result}
        _write_text_atomic(
            record_path,
            json.dumps(recoverable, ensure_ascii=False, separators=(",", ":")),
        )
        completed = {
            **reservation,
            "status": "completed",
            "completed_at": int(time.time()),
            "result": result,
        }
        _write_text_atomic(
            record_path,
            json.dumps(completed, ensure_ascii=False, separators=(",", ":")),
        )
        return result
    except Exception:
        # Only release a reservation when generation did not complete. Once files
        # exist, keep a recoverable result where possible to prevent duplicate runs.
        if generated and result and _idempotent_project_is_complete(owner_id, result):
            try:
                recoverable = {**reservation, "status": "pending", "result": result}
                _write_text_atomic(
                    record_path,
                    json.dumps(recoverable, ensure_ascii=False, separators=(",", ":")),
                )
            except OSError:
                pass
        elif not generated:
            try:
                record_path.unlink()
            except FileNotFoundError:
                pass
        raise


def resolve_project_file(owner_id: str, project_id: str, token: str, expires: int, relative_path: str) -> tuple[Path, str]:
    if int(expires) < int(time.time()):
        raise PermissionError("Project preview link has expired.")
    root = _project_root(owner_id, project_id)
    manifest_path = root / ".revela-project.json"
    if not manifest_path.is_file():
        raise FileNotFoundError("Project not found.")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    owner_hash = _owner_hash(owner_id)
    if manifest.get("owner_hash") != owner_hash:
        raise FileNotFoundError("Project not found.")
    expected = _preview_signature(owner_hash, project_id, int(expires))
    if not hmac.compare_digest(expected, str(token or "")):
        raise PermissionError("Project preview link is invalid.")
    relative = _safe_project_path(relative_path or manifest.get("entrypoint"))
    target = (root / Path(*relative.parts)).resolve()
    try:
        target.relative_to(root)
    except ValueError as exc:
        raise FileNotFoundError("Project file not found.") from exc
    if not target.is_file() or target.is_symlink():
        raise FileNotFoundError("Project file not found.")
    allowed = {str(item.get("path")) for item in manifest.get("files", []) if isinstance(item, dict)}
    if relative.as_posix() not in allowed:
        raise FileNotFoundError("Project file not found.")
    import mimetypes
    mime_type = mimetypes.guess_type(target.name)[0] or "text/plain"
    if mime_type in {"text/html", "application/xhtml+xml"}:
        mime_type = "text/html; charset=utf-8"
    return target, mime_type



def resolve_project_preview(project_id: str, owner_hash: str, token: str, expires: int, relative_path: str) -> tuple[Path, str]:
    """Resolve a public-but-unpredictable signed preview URL without browser cookies."""
    if not PROJECT_ID_RE.fullmatch(str(project_id or "")) or not re.fullmatch(r"[a-f0-9]{24}", str(owner_hash or "")):
        raise FileNotFoundError("Project not found.")
    if int(expires) < int(time.time()):
        raise PermissionError("Project preview link has expired.")
    root = (storage_root() / "workspace-projects" / owner_hash / project_id).resolve()
    try:
        root.relative_to(storage_root().resolve())
    except ValueError as exc:
        raise FileNotFoundError("Project not found.") from exc
    manifest_path = root / ".revela-project.json"
    if not manifest_path.is_file():
        raise FileNotFoundError("Project not found.")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("owner_hash") != owner_hash:
        raise FileNotFoundError("Project not found.")
    expected = _preview_signature(owner_hash, project_id, int(expires))
    if not hmac.compare_digest(expected, str(token or "")):
        raise PermissionError("Project preview link is invalid.")
    raw_path = relative_path or str(manifest.get("entrypoint") or "index.html")
    relative = _safe_project_path(raw_path)
    target = (root / Path(*relative.parts)).resolve()
    try:
        target.relative_to(root)
    except ValueError as exc:
        raise FileNotFoundError("Project file not found.") from exc
    if not target.is_file() or target.is_symlink():
        raise FileNotFoundError("Project file not found.")
    allowed = {str(item.get("path")) for item in manifest.get("files", []) if isinstance(item, dict)}
    if relative.as_posix() not in allowed:
        raise FileNotFoundError("Project file not found.")
    import mimetypes
    mime_type = mimetypes.guess_type(target.name)[0] or "text/plain"
    if mime_type in {"text/html", "application/xhtml+xml"}:
        mime_type = "text/html; charset=utf-8"
    return target, mime_type
