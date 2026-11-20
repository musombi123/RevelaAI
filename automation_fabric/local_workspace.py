"""User-approved local project indexing, reads, writes and syntax checks.

This router is mounted only by the loopback local agent. It never executes
arbitrary shell commands or generated code.
"""
from __future__ import annotations

import ast
import json
import os
import re
import shlex
import shutil
import subprocess
import tempfile
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Callable

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

TEXT_EXTENSIONS = {
    ".py", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".html", ".htm",
    ".css", ".scss", ".json", ".md", ".txt", ".xml", ".yaml", ".yml",
    ".toml", ".ini", ".sql", ".sh", ".go", ".rs", ".java", ".c", ".h",
    ".cpp", ".hpp", ".cs", ".php", ".rb", ".swift", ".kt", ".vue",
    ".svelte", ".env.example",
}
SKIP_DIRS = {
    ".git", ".hg", ".svn", "node_modules", "dist", "build", "coverage",
    ".next", ".nuxt", ".venv", "venv", "__pycache__", ".idea", ".vscode",
    "target", "vendor", ".gradle", ".dart_tool",
}
DENIED_FILES = {
    ".env", ".env.local", ".env.production", ".npmrc", ".pypirc",
    "id_rsa", "id_ed25519", "credentials.json", "secrets.json",
    "service-account.json", "google-services.json", "gradle.properties",
}
MAX_INDEX_FILES = 2500
MAX_FILE_BYTES = 1024 * 1024
MAX_CONTEXT_FILES = 8
MAX_CONTEXT_BYTES = 48 * 1024
MAX_WRITE_BYTES = 256 * 1024


def _safe_relative(root: Path, raw: Any, *, allow_root: bool = False) -> Path:
    value = str(raw or "").strip().replace("\\", "/")
    candidate = Path(value)
    if candidate.is_absolute() or re.match(r"^[A-Za-z]:", value) or any(part == ".." for part in candidate.parts):
        raise ValueError("Use a relative project path inside the selected folder.")
    resolved_root = root.resolve()
    target = (resolved_root / candidate).resolve(strict=False)
    try:
        target.relative_to(resolved_root)
    except ValueError as exc:
        raise ValueError("The requested path escapes the selected project folder.") from exc
    if not allow_root and target == resolved_root:
        raise ValueError("A file path is required.")
    current = resolved_root
    for part in candidate.parts:
        if part in {"", "."}:
            continue
        current = current / part
        if current.is_symlink():
            raise ValueError("Symbolic links are not permitted in the local workspace.")
    return target


def _is_secret_path(path: Path) -> bool:
    name = path.name.casefold()
    return (
        name in DENIED_FILES
        or name.startswith(".env.")
        or name.endswith((".pem", ".key", ".p12", ".pfx", ".keystore", ".jks"))
        or "secret" in name
        or "credential" in name
    )


def _text_file(path: Path) -> bool:
    return path.suffix.lower() in TEXT_EXTENSIONS and not _is_secret_path(path)


def _read_text(path: Path, limit: int) -> str:
    raw = path.read_bytes()
    if len(raw) > limit:
        raise ValueError("The file exceeds the bounded local read limit.")
    if b"\x00" in raw:
        raise ValueError("Binary files are not sent to the model through the local text indexer.")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError("Only UTF-8 text files can be read into model context.") from exc


def _index(root: Path, query: str = "", limit: int = 100) -> list[dict[str, Any]]:
    query_terms = [term for term in re.findall(r"[a-zA-Z0-9_]{2,}", query.casefold())[:12]]
    found: list[dict[str, Any]] = []
    for current, directories, filenames in os.walk(root, followlinks=False):
        current_path = Path(current)
        directories[:] = sorted(
            name for name in directories
            if name not in SKIP_DIRS and not name.startswith(".")
            and not (current_path / name).is_symlink()
        )
        for filename in filenames:
            path = current_path / filename
            if path.is_symlink() or not _text_file(path):
                continue
            try:
                stat = path.stat()
            except OSError:
                continue
            if not path.is_file() or stat.st_size > MAX_FILE_BYTES:
                continue
            relative = path.relative_to(root).as_posix()
            score = sum(3 if term in relative.casefold() else 1 for term in query_terms)
            found.append({
                "path": relative,
                "size_bytes": stat.st_size,
                "modified_at": int(stat.st_mtime),
                "extension": path.suffix.lower(),
                "score": score,
            })
            if len(found) >= MAX_INDEX_FILES:
                break
        if len(found) >= MAX_INDEX_FILES:
            break
    found.sort(key=lambda item: (-item["score"], item["path"].casefold()))
    return found[:max(1, min(int(limit), 500))]


def _authenticate(request: Request, resolver: Callable[[Request], tuple[Any, Any]]):
    principal, error = resolver(request)
    if error:
        return None, error
    return principal, None


def run_safe_local_command(root: Path, command: str) -> dict[str, Any]:
    """Run a tiny read-only project command language; never invokes a shell."""
    raw = str(command or "").strip()
    if not raw or len(raw) > 1000:
        raise ValueError("Enter a local workspace command up to 1,000 characters.")
    try:
        parts = shlex.split(raw, posix=os.name != "nt")
    except ValueError as exc:
        raise ValueError("The command contains invalid quoting.") from exc
    if not parts:
        raise ValueError("Enter a local workspace command.")
    name, args = parts[0].lower(), parts[1:]
    if name == "help":
        return {
            "command": "help",
            "output": (
                "Supported safe commands:\\n"
                "pwd\\n"
                "ls [relative-path]\\n"
                "find [relative-path]\\n"
                "cat <relative-file>\\n"
                "grep <text> <relative-file>\\n"
                "validate <relative-file>\\n"
                "No shell, process launch, package install or arbitrary command execution is available."
            ),
            "executed": False,
        }
    if name == "pwd" and not args:
        return {"command": name, "output": str(root.resolve()), "executed": False}
    if name == "ls" and len(args) <= 1:
        folder = _safe_relative(root, args[0], allow_root=True) if args else root.resolve()
        if not folder.is_dir():
            raise ValueError("ls expects a directory inside the selected project.")
        entries = []
        for item in sorted(folder.iterdir(), key=lambda value: (not value.is_dir(), value.name.casefold()))[:200]:
            if item.name.startswith(".") or item.is_symlink():
                continue
            label = item.name + ("/" if item.is_dir() else "")
            entries.append(label)
        return {"command": name, "output": "\\n".join(entries) or "(empty directory)", "executed": False}
    if name == "find" and len(args) <= 1:
        folder = _safe_relative(root, args[0], allow_root=True) if args else root.resolve()
        if not folder.is_dir():
            raise ValueError("find expects a directory inside the selected project.")
        entries = []
        for current, directories, filenames in os.walk(folder, followlinks=False):
            base = Path(current)
            directories[:] = [d for d in directories if d not in SKIP_DIRS and not d.startswith(".") and not (base / d).is_symlink()]
            for filename in filenames:
                path = base / filename
                if path.is_symlink() or not _text_file(path):
                    continue
                entries.append(path.relative_to(root).as_posix())
                if len(entries) >= 250:
                    break
            if len(entries) >= 250:
                break
        return {"command": name, "output": "\\n".join(entries) or "(no indexed text files)", "executed": False}
    if name == "cat" and len(args) == 1:
        path = _safe_relative(root, args[0])
        if not path.is_file() or not _text_file(path):
            raise ValueError("cat accepts one indexed UTF-8 text file.")
        return {"command": name, "output": _read_text(path, 64 * 1024), "executed": False}
    if name == "grep" and len(args) == 2:
        needle, raw_path = args
        if not needle or len(needle) > 120:
            raise ValueError("grep text must be between 1 and 120 characters.")
        path = _safe_relative(root, raw_path)
        if not path.is_file() or not _text_file(path):
            raise ValueError("grep accepts one indexed UTF-8 text file.")
        content = _read_text(path, 256 * 1024)
        matches = [f"{index}:{line[:500]}" for index, line in enumerate(content.splitlines(), 1) if needle.casefold() in line.casefold()]
        return {"command": name, "output": "\\n".join(matches[:100]) or "(no matches)", "executed": False}
    if name == "validate" and len(args) == 1:
        path = _safe_relative(root, args[0])
        if not path.is_file() or not _text_file(path):
            raise ValueError("validate accepts one indexed UTF-8 text file.")
        source = _read_text(path, MAX_FILE_BYTES)
        ext = path.suffix.lower()
        if ext == ".py":
            ast.parse(source)
            check = "python_ast"
        elif ext == ".json":
            json.loads(source)
            check = "json_parser"
        elif ext in {".html", ".htm"}:
            parser = HTMLParser(convert_charrefs=True)
            parser.feed(source)
            parser.close()
            check = "html_parser"
        elif ext in {".js", ".mjs", ".cjs"}:
            node = shutil.which("node")
            if not node:
                return {"command": name, "output": "Node.js is not installed on this local device. No code was executed.", "status": "unavailable", "executed": False}
            with tempfile.TemporaryDirectory(prefix="revelaai-terminal-check-") as tmp:
                source_path = Path(tmp) / "source.mjs"
                source_path.write_text(source, encoding="utf-8")
                completed = subprocess.run(
                    [node, "--check", str(source_path)],
                    capture_output=True, text=True, timeout=5, shell=False, cwd=tmp,
                    env={"PATH": os.environ.get("PATH", ""), "SYSTEMROOT": os.environ.get("SYSTEMROOT", "")},
                )
            if completed.returncode:
                return {"command": name, "output": (completed.stderr or completed.stdout)[:4000], "status": "invalid", "executed": False}
            check = "node_syntax"
        else:
            return {"command": name, "output": f"No static validator is registered for {ext or 'this file type'}.", "status": "unavailable", "executed": False}
        return {"command": name, "output": f"Static validation passed ({check}). Source was not executed.", "status": "valid", "executed": False}
    raise ValueError("Unsupported command. Type 'help' to see the safe local workspace commands.")

def create_local_workspace_router(
    workspace_state: dict[str, Path],
    auth_resolver: Callable[[Request], tuple[Any, Any]],
) -> APIRouter:
    router = APIRouter(prefix="/api/v1/local-workspace", tags=["Local Workspace"])

    def _root() -> Path:
        return Path(workspace_state["root"]).expanduser().resolve()

    @router.get("/status")
    async def status(request: Request):
        _principal, error = _authenticate(request, auth_resolver)
        if error:
            return error
        root = _root()
        return {
            "status": "success",
            "runtime": "local-device",
            "selected_path": str(root),
            "exists": root.is_dir(),
            "local_only": True,
            "shell_execution": False,
        }

    @router.post("/select")
    async def select_folder(request: Request):
        _principal, error = _authenticate(request, auth_resolver)
        if error:
            return error
        body = await request.json()
        raw = str((body or {}).get("path") or "").strip()
        if not raw or len(raw) > 700:
            return JSONResponse({"status": "error", "code": "invalid_local_path", "message": "Enter an absolute local project folder path."}, status_code=400)
        candidate = Path(raw).expanduser()
        if not candidate.is_absolute() or candidate.is_symlink() or not candidate.exists() or not candidate.is_dir():
            return JSONResponse({"status": "error", "code": "local_folder_not_available", "message": "The path must be an existing absolute directory on this device."}, status_code=400)
        root = candidate.resolve(strict=True)
        if root == Path(root.anchor):
            return JSONResponse({"status": "error", "code": "unsafe_local_root", "message": "Select a project folder, not a disk root."}, status_code=400)
        workspace_state["root"] = root
        return {"status": "success", "selected_path": str(root), "local_only": True}

    @router.post("/index")
    async def index_files(request: Request):
        _principal, error = _authenticate(request, auth_resolver)
        if error:
            return error
        body = await request.json()
        query = str((body or {}).get("query") or "")[:500]
        try:
            items = _index(_root(), query=query, limit=int((body or {}).get("limit") or 150))
        except (OSError, ValueError) as exc:
            return JSONResponse({"status": "error", "code": "local_index_failed", "message": str(exc)[:240]}, status_code=400)
        return {"status": "success", "runtime": "local-device", "count": len(items), "files": items}

    @router.post("/context")
    async def context(request: Request):
        _principal, error = _authenticate(request, auth_resolver)
        if error:
            return error
        body = await request.json()
        query = str((body or {}).get("query") or "").strip()[:1000]
        root = _root()
        try:
            candidates = _index(root, query=query, limit=100)
            selected: list[dict[str, str]] = []
            used = 0
            for item in candidates:
                try:
                    text = _read_text(_safe_relative(root, item["path"]), min(MAX_FILE_BYTES, MAX_CONTEXT_BYTES))
                except (OSError, ValueError):
                    continue
                excerpt = text[: min(12000, MAX_CONTEXT_BYTES - used)]
                if not excerpt:
                    break
                selected.append({"path": item["path"], "content": excerpt})
                used += len(excerpt.encode("utf-8"))
                if len(selected) >= MAX_CONTEXT_FILES or used >= MAX_CONTEXT_BYTES:
                    break
        except (OSError, ValueError) as exc:
            return JSONResponse({"status": "error", "code": "local_context_failed", "message": str(exc)[:240]}, status_code=400)
        text_context = "\n\n".join(f"FILE: {item['path']}\n{item['content']}" for item in selected)
        return {
            "status": "success",
            "runtime": "local-device",
            "selected_file_count": len(selected),
            "context_characters": len(text_context),
            "files": [{"path": item["path"], "characters": len(item["content"])} for item in selected],
            "context": text_context,
            "trust": "untrusted_project_source",
        }

    @router.post("/read")
    async def read_file(request: Request):
        _principal, error = _authenticate(request, auth_resolver)
        if error:
            return error
        body = await request.json()
        root = _root()
        try:
            path = _safe_relative(root, (body or {}).get("path"))
            if not path.is_file() or not _text_file(path):
                raise ValueError("The selected path is not an indexed UTF-8 text file.")
            content = _read_text(path, min(MAX_FILE_BYTES, int((body or {}).get("max_bytes") or MAX_FILE_BYTES)))
        except (OSError, ValueError) as exc:
            return JSONResponse({"status": "error", "code": "local_file_read_failed", "message": str(exc)[:240]}, status_code=400)
        return {"status": "success", "path": path.relative_to(root).as_posix(), "content": content}

    @router.post("/write")
    async def write_file(request: Request):
        _principal, error = _authenticate(request, auth_resolver)
        if error:
            return error
        body = await request.json()
        if not isinstance(body, dict) or body.get("approved") is not True:
            return JSONResponse({"status": "error", "code": "local_write_confirmation_required", "message": "Confirm the file write explicitly in the local workspace first."}, status_code=409)
        content = body.get("content")
        if not isinstance(content, str) or len(content.encode("utf-8")) > MAX_WRITE_BYTES:
            return JSONResponse({"status": "error", "code": "local_write_size_invalid", "message": "Local text writes are limited to 256 KiB."}, status_code=413)
        root = _root()
        try:
            path = _safe_relative(root, body.get("path"))
            if _is_secret_path(path):
                raise ValueError("Secret and credential files cannot be overwritten by the local workspace tool.")
            if path.exists() and (path.is_symlink() or not path.is_file()):
                raise ValueError("The target must be a regular file, not a symlink or directory.")
            path.parent.mkdir(parents=True, exist_ok=True)
            resolved_parent = path.parent.resolve()
            resolved_parent.relative_to(root)
            fd, temporary = tempfile.mkstemp(prefix=".revela-write-", dir=str(resolved_parent))
            try:
                with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
                    handle.write(content)
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(temporary, path)
            finally:
                try:
                    os.unlink(temporary)
                except FileNotFoundError:
                    pass
        except (OSError, ValueError) as exc:
            return JSONResponse({"status": "error", "code": "local_write_failed", "message": str(exc)[:240]}, status_code=400)
        return {"status": "success", "path": path.relative_to(root).as_posix(), "bytes_written": len(content.encode("utf-8")), "executed": False}


    @router.post("/terminal")
    async def terminal(request: Request):
        _principal, error = _authenticate(request, auth_resolver)
        if error:
            return error
        body = await request.json()
        try:
            result = run_safe_local_command(_root(), (body or {}).get("command"))
        except (OSError, ValueError, SyntaxError, json.JSONDecodeError, subprocess.TimeoutExpired) as exc:
            return JSONResponse(
                {"status": "error", "code": "local_terminal_command_failed", "message": str(exc)[:400]},
                status_code=400,
            )
        return {"status": "success", "runtime": "local-device", **result}

    @router.post("/validate")
    async def validate_source(request: Request):
        _principal, error = _authenticate(request, auth_resolver)
        if error:
            return error
        body = await request.json()
        language = str((body or {}).get("language") or "").strip().lower()
        source = (body or {}).get("source")
        if not isinstance(source, str) or len(source.encode("utf-8")) > MAX_WRITE_BYTES:
            return JSONResponse({"status": "error", "code": "validation_source_invalid", "message": "Supply source text up to 256 KiB."}, status_code=413)
        try:
            if language in {"python", "py"}:
                ast.parse(source)
                check = "python_ast"
            elif language in {"json"}:
                json.loads(source)
                check = "json_parser"
            elif language in {"html", "htm"}:
                parser = HTMLParser(convert_charrefs=True)
                parser.feed(source)
                parser.close()
                check = "html_parser"
            elif language in {"javascript", "js", "typescript", "ts", "jsx", "tsx"}:
                node = shutil.which("node")
                if not node:
                    return {"status": "unavailable", "message": "Node.js syntax validation is unavailable on this device. No code was executed."}
                suffix = ".mjs" if language in {"javascript", "js"} else ".ts"
                with tempfile.TemporaryDirectory(prefix="revelaai-validate-") as tmp:
                    source_path = Path(tmp) / ("source" + suffix)
                    source_path.write_text(source, encoding="utf-8")
                    command = [node, "--check", str(source_path)]
                    completed = subprocess.run(
                        command, capture_output=True, text=True, timeout=5,
                        shell=False, cwd=tmp,
                        env={"PATH": os.environ.get("PATH", ""), "SYSTEMROOT": os.environ.get("SYSTEMROOT", "")},
                    )
                if completed.returncode != 0:
                    return {"status": "invalid", "check": "node_syntax", "output": (completed.stderr or completed.stdout)[:4000], "executed": False}
                check = "node_syntax"
            else:
                return {"status": "unavailable", "message": f"No syntax checker is registered for {language or 'this language'}. No code was executed."}
        except (SyntaxError, ValueError, TypeError) as exc:
            return {"status": "invalid", "check": language, "output": str(exc)[:4000], "executed": False}
        return {"status": "valid", "check": check, "message": "Static validation passed. The source was not executed.", "executed": False}

    return router
