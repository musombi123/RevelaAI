"""Workspace-facing Gemini tools backed by RevelaAI's existing filesystem services.

The declarations are sent as native Gemini function schemas, not appended to
the permanent system prompt. All file bytes and project source are stored on
the host filesystem by the existing artifact/project services.
"""
from __future__ import annotations

import os
import json
import logging
import re
import time
import uuid
import hashlib
from pathlib import Path, PurePosixPath
from typing import Any

from fastapi import HTTPException

logger = logging.getLogger("revelaai.workspace_tools")

WORKSPACE_TOOL_DECLARATIONS: list[dict[str, Any]] = [
    {
        "name": "revelaai_export_artifact",
        "description": "Create a real, downloadable file in the user's private RevelaAI Files workspace. Supports PPTX, DOCX, PDF, XLSX, CSV, Markdown, plain text, and source-code files. Use when the user asks to create, export, convert, save, or download a file. Supply structured slides/sections/sheets/rows for Office formats, or content for text/code formats. This writes files to the local artifact filesystem; it does not store binary content in MongoDB.",
        "parameters": {
            "type": "object",
            "properties": {
                "format": {"type": "string", "enum": ["pptx", "docx", "pdf", "xlsx", "csv", "md", "txt", "html", "css", "js", "jsx", "ts", "tsx", "py", "json", "sql", "xml", "yaml", "yml", "toml", "sh", "go", "rs", "java", "c", "cpp", "cs", "php", "rb", "swift", "kt"]},
                "title": {"type": "string", "description": "Human-readable file or document title."},
                "content": {"type": "string", "description": "Complete source text for Markdown, plain text, HTML, or code exports."},
                "language": {"type": "string", "description": "Optional source language for code files."},
                "sections": {
                    "type": "array",
                    "description": "Document sections for DOCX/PDF. Each section can contain a heading, paragraphs and tables.",
                    "items": {
                        "type": "object",
                        "properties": {
                            "heading": {"type": "string"},
                            "paragraphs": {"type": "array", "items": {"type": "string"}},
                            "tables": {"type": "array", "items": {"type": "object", "properties": {"headers": {"type": "array", "items": {"type": "string"}}, "rows": {"type": "array", "items": {"type": "array", "items": {"type": "string"}}}}}},
                        },
                    },
                },
                "slides": {
                    "type": "array",
                    "description": "PowerPoint slides; each item has title, optional subtitle, bullets and speaker notes.",
                    "items": {
                        "type": "object",
                        "properties": {
                            "title": {"type": "string"},
                            "subtitle": {"type": "string"},
                            "bullets": {"type": "array", "items": {"type": "string"}},
                            "notes": {"type": "string"},
                        },
                        "required": ["title"],
                    },
                },
                "sheets": {
                    "type": "array",
                    "description": "XLSX worksheets with headers and row arrays.",
                    "items": {
                        "type": "object",
                        "properties": {
                            "name": {"type": "string"},
                            "headers": {"type": "array", "items": {"type": "string"}},
                            "rows": {"type": "array", "items": {"type": "array", "items": {"type": "string"}}},
                        },
                    },
                },
                "headers": {"type": "array", "items": {"type": "string"}},
                "rows": {"type": "array", "items": {"type": "array", "items": {"type": "string"}}},
            },
            "required": ["format", "title"],
        },
    },
    {
        "name": "revelaai_generate_image",
        "description": "Generate an actual image asset through the Pollinations-backed Black Forest Labs Flux image pipeline (Flux by default), then register its downloadable formats in the user's private filesystem-backed Files workspace. Use for explicit create, draw, generate, or design image requests. Returns real image URLs and format downloads, not a textual image description.",
        "parameters": {
            "type": "object",
            "properties": {
                "prompt": {"type": "string", "description": "Visual brief describing subject, composition, style, aspect ratio and any exact text."},
                "title": {"type": "string"},
                "output_format": {"type": "string", "enum": ["png", "jpg", "pdf", "svg"]},
                "model": {
                    "type": "string",
                    "enum": [
                        "flux",
                        "black-forest-labs/flux.1-schnell",
                        "black-forest-labs/flux.1.1-pro",
                        "black-forest-labs/flux.2-pro",
                        "black-forest-labs/flux.2-flex",
                        "black-forest-labs/flux.2-max",
                        "black-forest-labs/flux.1-kontext-pro",
                    ],
                    "description": "Flux image model. Defaults to flux. Use Kontext Pro when the user requests a visual edit or reference-guided transformation.",
                },
                "use_ai_background": {"type": "boolean", "description": "Generate a Flux background behind designed text layouts. Defaults to true."},
                "aspect_ratio": {"type": "string", "enum": ["1:1", "4:5", "9:16", "16:9", "a4"]},
                "width": {"type": "integer"},
                "height": {"type": "integer"},
            },
            "required": ["prompt"],
        },
    },
    {
        "name": "revelaai_create_web_project",
        "description": "Build a complete multi-file HTML/CSS/JavaScript web project. Supply every project file and its relative path, including index.html. The server writes source files to an isolated owner-scoped local filesystem workspace, hosts a signed expiring live preview, and creates a real ZIP download. Do not claim a project was hosted unless this tool succeeds.",
        "parameters": {
            "type": "object",
            "properties": {
                "title": {"type": "string"},
                "description": {"type": "string"},
                "entrypoint": {"type": "string"},
                "files": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "path": {"type": "string"},
                            "content": {"type": "string"},
                        },
                        "required": ["path", "content"],
                    },
                },
            },
            "required": ["title", "files"],
        },
    },
    {
        "name": "revelaai_create_zip",
        "description": "Package supplied text files into a real downloadable ZIP archive in the user's local filesystem-backed artifact workspace. Use when a ZIP/archive is explicitly requested. This tool does not store archive bytes in MongoDB.",
        "parameters": {
            "type": "object",
            "properties": {
                "title": {"type": "string"},
                "files": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {"path": {"type": "string"}, "content": {"type": "string"}},
                        "required": ["path", "content"],
                    },
                },
            },
            "required": ["title", "files"],
        },
    },
    {
        "name": "revelaai_propose_local_project_changes",
        "description": "Prepare proposed source-file changes for the user's explicitly connected local project. Use only when the current turn includes LOCAL PROJECT CONTEXT from the opt-in local device agent and the user asks to edit, fix, debug, refactor or implement code in that project. Return complete replacement text for each changed/new file plus a concise rationale. This is only a proposal: it does not write to the user's device. RevelaCode displays the changes and requires the user to press Apply before the loopback local agent writes anything.",
        "parameters": {
            "type": "object",
            "properties": {
                "title": {"type": "string"},
                "summary": {"type": "string"},
                "files": {
                    "type": "array",
                    "description": "Up to 20 changed/new UTF-8 text files. Each item contains a relative path and the complete new file content.",
                    "items": {
                        "type": "object",
                        "properties": {
                            "path": {"type": "string"},
                            "content": {"type": "string"},
                            "reason": {"type": "string"},
                        },
                        "required": ["path", "content"],
                    },
                },
            },
            "required": ["title", "summary", "files"],
        },
    },
]

_EXPORT_FORMAT_PATTERNS = (
    (r"\b(?:pptx|power\s*point|presentation|slide\s*deck|slides?)\b", "pptx"),
    (r"\b(?:docx|word\s+document|word\s+file)\b", "docx"),
    (r"\bpdf\b", "pdf"),
    (r"\b(?:xlsx|excel\s+spreadsheet|spreadsheet|workbook)\b", "xlsx"),
    (r"\bcsv\b", "csv"),
    (r"\b(?:markdown|\.md)\b", "md"),
    (r"\b(?:plain\s+text|\.txt|text\s+file)\b", "txt"),
    (r"\b(?:\.html|html\s+file|web\s+page)\b", "html"),
    (r"\b(?:python\s+file|\.py)\b", "py"),
    (r"\b(?:javascript\s+file|\.js)\b", "js"),
    (r"\b(?:typescript\s+file|\.ts)\b", "ts"),
    (r"\b(?:json\s+file|\.json)\b", "json"),
)


def required_tool_names(message: str, intent: str = "general", local_workspace_available: bool = False) -> list[str]:
    """Deterministically force only the capability clearly requested by the user."""
    text = str(message or "").strip().lower()
    if not text:
        return []
    if str(intent or "").lower() in {"image_generation", "image", "visual_generation", "design_generation"}:
        return ["revelaai_generate_image"]
    explicit_export = bool(re.search(r"\b(?:pptx|power\s*point|presentation|docx|pdf|xlsx|spreadsheet|csv|markdown|\.md|\.txt|zip|archive)\b", text))
    website_build = bool(re.search(r"\b(?:create|make|generate|build)\b.{0,50}\b(?:website|web\s+app|web\s+project|landing\s+page)\b", text))
    local_code_action = bool(re.search(r"\b(?:fix|debug|refactor|modify|update|change|edit|implement|patch|add|remove)\b", text))
    local_code_subject = bool(re.search(r"\b(?:code|file|function|component|page|bug|error|login|route|api|frontend|backend|project|application|repository|repo|source)\b", text))
    if local_workspace_available and local_code_action and local_code_subject and not explicit_export and not website_build:
        return ["revelaai_propose_local_project_changes"]
    action = bool(re.search(r"\b(?:create|make|generate|build|export|convert|save|download|prepare|produce|write|draft|design|package|zip)\b", text))
    if not action:
        return []
    if re.search(r"\b(?:website|web\s+app|web\s+project|multi[- ]file\s+site|landing\s+page)\b", text):
        return ["revelaai_create_web_project"]
    if re.search(r"\b(?:zip|archive)\b", text):
        return ["revelaai_create_zip"]
    for pattern, file_format in _EXPORT_FORMAT_PATTERNS:
        if re.search(pattern, text):
            return ["revelaai_export_artifact"]
    # Generic document-generation intent is an export request even without an
    # extension; normal informational questions about documents do not qualify.
    if re.search(r"\b(?:create|write|prepare|generate|draft)\b.{0,40}\b(?:document|proposal|report|letter|essay|policy)\b", text):
        return ["revelaai_export_artifact"]
    return []


def _artifact_summary(manifest: dict[str, Any]) -> dict[str, Any]:
    preview = manifest.get("preview") if isinstance(manifest.get("preview"), dict) else {}
    preview = dict(preview)
    if isinstance(preview.get("slides"), list):
        preview["slides"] = preview["slides"][:8]
    if isinstance(preview.get("sections"), list):
        preview["sections"] = preview["sections"][:8]
    if isinstance(preview.get("sheets"), list):
        preview["sheets"] = preview["sheets"][:4]
    preview.pop("editable_source", None)
    return {
        "id": manifest.get("id") or manifest.get("artifact_id"),
        "artifact_id": manifest.get("artifact_id") or manifest.get("id"),
        "title": manifest.get("title"),
        "type": manifest.get("type"),
        "filename": manifest.get("filename"),
        "mime_type": manifest.get("mime_type"),
        "formats": manifest.get("formats") or [],
        "format_downloads": manifest.get("format_downloads") or {},
        "download_url": manifest.get("download_url"),
        "preview_url": manifest.get("preview_url"),
        "preview": preview,
        "version": manifest.get("version") or 1,
    }


def _create_export(owner_id: str, args: dict[str, Any]) -> dict[str, Any]:
    from services.artifact_service import create_artifact_file, register_artifact
    from services.productivity_service import (
        create_csv, create_pdf_document, create_powerpoint, create_spreadsheet,
        create_word_document,
    )

    fmt = str(args.get("format") or "").lower().strip().lstrip(".")
    title = str(args.get("title") or "RevelaAI export").strip()[:160]
    if fmt in {"pptx", "docx", "pdf", "xlsx", "csv"}:
        if fmt == "pptx":
            slides = args.get("slides")
            if not isinstance(slides, list) or not slides or len(slides) > 80:
                raise ValueError("A PowerPoint export requires 1–80 structured slides.")
            result = create_powerpoint(owner_id, {"title": title, "slides": slides})
            records = result.get("files") or [result.get("primary")]
            primary = result.get("primary")
            preview = result.get("preview")
            kind = "slide_deck"
        elif fmt in {"docx", "pdf"}:
            sections = args.get("sections")
            if not isinstance(sections, list) or not sections or len(sections) > 80:
                raise ValueError("A Word/PDF export requires 1–80 structured sections.")
            payload = {"title": title, "sections": sections}
            if fmt == "docx":
                result = create_word_document(owner_id, payload)
                records = result.get("files") or [result.get("primary")]
                primary = result.get("primary")
                preview = result.get("preview")
            else:
                primary = create_pdf_document(owner_id, payload)
                records = [primary]
                preview = primary.get("preview")
            kind = "document"
        elif fmt == "xlsx":
            sheets = args.get("sheets")
            if not isinstance(sheets, list) or not sheets or len(sheets) > 20:
                raise ValueError("An XLSX export requires 1–20 worksheet definitions.")
            primary = create_spreadsheet(owner_id, {"title": title, "sheets": sheets})
            records, preview, kind = [primary], primary.get("preview"), "spreadsheet"
        else:
            headers, rows = args.get("headers") or [], args.get("rows")
            if not isinstance(headers, list) or not isinstance(rows, list) or len(rows) > 10000:
                raise ValueError("A CSV export requires headers and up to 10,000 rows.")
            primary = create_csv(owner_id, {"title": title, "headers": headers, "rows": rows})
            records, preview, kind = [primary], primary.get("preview"), "spreadsheet"
        manifest = register_artifact(
            owner_id, [item for item in records if isinstance(item, dict)],
            artifact_type=kind, title=title,
            preview=preview if isinstance(preview, dict) else None,
            primary_file_id=str((primary or {}).get("file_id") or ""),
        )
    else:
        content = args.get("content")
        if not isinstance(content, str) or not content.strip() or len(content.encode("utf-8")) > 400_000:
            raise ValueError("The text/code export requires non-empty content up to 400 KiB.")
        extensions = {
            "md": (".md", "text/markdown"), "txt": (".txt", "text/plain"),
            "html": (".html", "text/html"), "css": (".css", "text/css"),
            "js": (".js", "text/javascript"), "jsx": (".jsx", "text/jsx"),
            "ts": (".ts", "text/typescript"), "tsx": (".tsx", "text/tsx"),
            "py": (".py", "text/x-python"), "json": (".json", "application/json"),
            "sql": (".sql", "application/sql"), "xml": (".xml", "application/xml"),
            "yaml": (".yaml", "text/yaml"), "yml": (".yml", "text/yaml"),
            "toml": (".toml", "application/toml"), "sh": (".sh", "text/x-shellscript"),
            "go": (".go", "text/x-go"), "rs": (".rs", "text/x-rust"),
            "java": (".java", "text/x-java-source"), "c": (".c", "text/x-c"),
            "cpp": (".cpp", "text/x-c++"), "cs": (".cs", "text/x-csharp"),
            "php": (".php", "application/x-httpd-php"), "rb": (".rb", "text/x-ruby"),
            "swift": (".swift", "text/x-swift"), "kt": (".kt", "text/x-kotlin"),
        }
        if fmt not in extensions:
            raise ValueError("The requested file format is not registered.")
        extension, mime = extensions[fmt]
        safe_title = re.sub(r"[^A-Za-z0-9._-]+", "-", title).strip(".-_")[:60] or "RevelaAI-export"
        manifest = create_artifact_file(
            owner_id, content.encode("utf-8"), safe_title + extension, mime,
            artifact_type="code" if fmt not in {"md", "txt"} else "document",
            title=title,
            preview={"type": "code" if fmt not in {"md", "txt"} else "document",
                     "language": str(args.get("language") or fmt), "characters": len(content),
                     **({"source": content[:12000]} if fmt in {"md", "txt"} else {})},
        )
    return _artifact_summary(manifest)



def _validate_local_change_proposal(args: dict[str, Any]) -> dict[str, Any]:
    title = str(args.get("title") or "Local project changes").strip()[:160]
    summary = str(args.get("summary") or "").strip()[:2000]
    files = args.get("files")
    if not summary or not isinstance(files, list) or not files or len(files) > 20:
        raise ValueError("A local change proposal requires a summary and 1–20 files.")
    allowed_extensions = {
        ".py", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".html", ".htm",
        ".css", ".scss", ".json", ".md", ".txt", ".xml", ".yaml", ".yml",
        ".toml", ".ini", ".sql", ".sh", ".go", ".rs", ".java", ".c", ".h",
        ".cpp", ".hpp", ".cs", ".php", ".rb", ".swift", ".kt", ".vue", ".svelte",
    }
    denied_names = {
        ".env", ".env.local", ".env.production", ".npmrc", ".pypirc",
        "credentials.json", "secrets.json", "service-account.json",
        "google-services.json", "id_rsa", "id_ed25519", "gradle.properties",
    }
    normalized = []
    seen = set()
    total = 0
    for item in files:
        if not isinstance(item, dict):
            raise ValueError("Each proposed file must include a relative path and complete text content.")
        raw_path = str(item.get("path") or "").replace("\\", "/").strip()
        relative = PurePosixPath(raw_path)
        if (
            not raw_path or relative.is_absolute()
            or re.match(r"^[A-Za-z]:", raw_path)
            or any(part in {"", ".", ".."} for part in relative.parts)
            or any(part.startswith(".") for part in relative.parts)
            or any("secret" in part.casefold() or "credential" in part.casefold() for part in relative.parts)
        ):
            raise ValueError("Proposed file paths must be safe, relative and non-hidden.")
        filename = relative.name.casefold()
        if (
            filename in denied_names or filename.startswith(".env.")
            or filename.endswith((".pem", ".key", ".p12", ".pfx", ".keystore", ".jks"))
            or "secret" in filename or "credential" in filename
            or Path(filename).suffix not in allowed_extensions
        ):
            raise ValueError("Credential, private-key and unsupported file types cannot be proposed.")
        key = relative.as_posix().casefold()
        if key in seen:
            raise ValueError("A local change proposal cannot contain duplicate paths.")
        seen.add(key)
        source = item.get("content")
        if (
            not isinstance(source, str)
            or "\x00" in source
            or len(source.encode("utf-8")) > 256 * 1024
        ):
            raise ValueError("Each proposed file must contain UTF-8 text up to 256 KiB without binary null bytes.")
        total += len(source.encode("utf-8"))
        if total > 2 * 1024 * 1024:
            raise ValueError("The local change proposal exceeds the 2 MiB total limit.")
        normalized.append({
            "path": relative.as_posix(),
            "content": source,
            "reason": str(item.get("reason") or "")[:500],
            "bytes": len(source.encode("utf-8")),
            "sha256": hashlib.sha256(source.encode("utf-8")).hexdigest(),
        })
    return {
        "proposal_id": uuid.uuid4().hex,
        "title": title,
        "summary": summary,
        "files": normalized,
        "file_count": len(normalized),
        "total_bytes": total,
        "requires_user_approval": True,
        "applied": False,
    }

def _entitlement_payload(error: Any) -> dict[str, Any]:
    try:
        return json.loads(error.body.decode("utf-8")) if getattr(error, "body", None) else {}
    except (ValueError, TypeError, UnicodeDecodeError, AttributeError):
        return {}


def _dispatch_workspace_tool(
    name: str,
    args: dict[str, Any],
    user_id: str | None,
    authorization: str,
    *,
    request_id: str = "",
) -> dict[str, Any]:
    """Execute a registered workspace tool with central entitlement and quota gates."""
    started = time.monotonic()
    trace_id = str(request_id or "").strip()[:160]
    if not user_id:
        return {
            "tool": name, "status": "blocked", "executed": False,
            "stage": "authentication", "error_code": "AUTHENTICATION_REQUIRED",
            "reason": "authentication_required",
        }

    from fastapi_routes.productivity import _enforce_limit, _plan_tier, _record
    from services.revenue_entitlements import check_entitlement

    entitlement, entitlement_error = check_entitlement(
        authorization, hub="smart_ai", feature="advanced_ai", request_id=trace_id
    )
    tier = _plan_tier(entitlement or {})
    if entitlement_error is not None:
        denial = _entitlement_payload(entitlement_error)
        http_status = int(getattr(entitlement_error, "status_code", 503))
        error_code = str(denial.get("error_code") or "")
        if http_status == 402:
            # Workspace execution has a documented, separately metered Free
            # allowance. This is a product tier, not a fabricated premium grant.
            tier = "free"
            logger.info(
                "Workspace tool using metered free allowance | tool=%s feature=advanced_ai request_id=%s",
                name, trace_id or "none",
            )
        elif http_status in {401, 403}:
            return {
                "tool": name, "status": "blocked", "executed": False,
                "stage": "entitlement_verification",
                "error_code": error_code or "ENTITLEMENT_AUTHENTICATION_FAILED",
                "reason": "entitlement_authentication_failed",
                "message": str(denial.get("message") or "RevelaCode authentication could not be verified."),
            }
        else:
            logger.error(
                "Workspace tool blocked by unavailable entitlement service | tool=%s error_code=%s request_id=%s",
                name, error_code or "ENTITLEMENT_VERIFICATION_UNAVAILABLE", trace_id or "none",
            )
            return {
                "tool": name, "status": "unavailable", "executed": False,
                "stage": "entitlement_verification",
                "error_code": error_code or "ENTITLEMENT_VERIFICATION_UNAVAILABLE",
                "reason": "entitlement_verification_unavailable",
                "message": str(denial.get("message") or "Access could not be verified. No project or artifact was generated."),
                "retryable": True,
            }

    if name == "revelaai_generate_image":
        _image_entitlement, image_error = check_entitlement(
            authorization, hub="smart_ai", feature="image_generation", request_id=trace_id
        )
        if image_error is not None:
            denial = _entitlement_payload(image_error)
            http_status = int(getattr(image_error, "status_code", 503))
            error_code = str(denial.get("error_code") or (
                "ENTITLEMENT_DENIED" if http_status == 402 else
                "ENTITLEMENT_AUTHENTICATION_FAILED" if http_status in {401, 403} else
                "ENTITLEMENT_VERIFICATION_UNAVAILABLE"
            ))
            return {
                "tool": name,
                "status": "blocked" if http_status in {401, 402, 403} else "unavailable",
                "executed": False,
                "stage": "entitlement_verification",
                "error_code": error_code,
                "reason": "image_entitlement_required" if http_status == 402 else "image_entitlement_verification_failed",
                "message": str(denial.get("message") or "Image generation entitlement could not be verified."),
                "retryable": http_status >= 500,
            }
        tool_id = "image_generation"
    elif name == "revelaai_export_artifact":
        fmt = str(args.get("format") or "").lower()
        tool_id = "powerpoint" if fmt == "pptx" else "word" if fmt in {"docx", "pdf"} else "spreadsheet" if fmt in {"xlsx", "csv"} else "workspace_execute"
    else:
        tool_id = "workspace_execute"

    success = False
    stage = "quota_enforcement"
    try:
        _enforce_limit(user_id, tool_id, tier, "UTC")
        if name == "revelaai_export_artifact":
            stage = "artifact_generation"
            artifact = _create_export(user_id, args)
            result = {"artifact": artifact}
        elif name == "revelaai_generate_image":
            stage = "image_generation"
            from services.artifact_service import register_image_asset
            from services.image_service import generate_image_asset
            prompt = str(args.get("prompt") or "").strip()
            if not prompt or len(prompt) > 4000:
                raise ValueError("Image prompt must be between 1 and 4,000 characters.")
            allowed_flux_models = {
                "flux",
                "black-forest-labs/flux.1-schnell",
                "black-forest-labs/flux.1.1-pro",
                "black-forest-labs/flux.2-pro",
                "black-forest-labs/flux.2-flex",
                "black-forest-labs/flux.2-max",
                "black-forest-labs/flux.1-kontext-pro",
            }
            requested_model = str(args.get("model") or "flux").strip().lower()
            if requested_model not in allowed_flux_models:
                raise ValueError("Choose a registered Flux image model.")
            options = {
                "output_format": str(args.get("output_format") or "png").lower(),
                "aspect_ratio": str(args.get("aspect_ratio") or "1:1"),
                "model": requested_model,
                "use_ai_background": args.get("use_ai_background") is not False,
            }
            for key in ("width", "height"):
                if args.get(key) is not None:
                    options[key] = args[key]
            base_url = str(os.getenv("REVELAAI_PUBLIC_BASE_URL") or "").strip().rstrip("/")
            asset = generate_image_asset(
                prompt, image_options=options, request_base_url=base_url or None,
            )
            manifest = register_image_asset(
                user_id, asset, str(args.get("title") or prompt[:100]),
                preferred_format=options["output_format"],
            )
            result = {
                "artifact": _artifact_summary(manifest),
                "image_url": manifest.get("preview_url") or asset.get("image_url"),
                "image_plan": {**(asset.get("image_plan") or {}), "model": requested_model},
            }
        elif name == "revelaai_create_web_project":
            stage = "website_project_generation"
            from services.workspace_project_service import create_web_project
            project = create_web_project(
                user_id,
                args,
                public_base_url=str(os.getenv("REVELAAI_PUBLIC_BASE_URL") or "").strip(),
                idempotency_key=trace_id or None,
            )
            required_fields = ("project_id", "preview_url", "zip_download_url")
            if any(not project.get(key) for key in required_fields) or int(project.get("file_count") or 0) < 1:
                raise RuntimeError("The project generator returned without verified project files and delivery links.")
            result = {"project": project}
            result["execution"] = {
                "stage": stage,
                "status": "executed",
                "error_code": None,
                "request_id": trace_id or None,
            }
        elif name == "revelaai_create_zip":
            stage = "archive_generation"
            from services.workspace_project_service import create_workspace_zip
            archive = create_workspace_zip(
                user_id,
                title=str(args.get("title") or "RevelaAI project"),
                files=args.get("files"),
            )
            result = {"archive": {
                "filename": archive.get("filename"),
                "download_url": archive.get("download_url"),
                "file_count": archive.get("file_count"),
                "artifact": _artifact_summary(archive.get("artifact") or {}),
            }}
            if not result["archive"]["download_url"] or not result["archive"]["filename"]:
                raise RuntimeError("The archive service did not return a verified downloadable ZIP.")
        elif name == "revelaai_propose_local_project_changes":
            stage = "proposal_validation"
            result = {"proposal": _validate_local_change_proposal(args)}
            success = True
            elapsed_ms = int((time.monotonic() - started) * 1000)
            logger.info(
                "Workspace tool completed | tool=%s stage=%s status=proposed elapsed_ms=%s request_id=%s",
                name, stage, elapsed_ms, trace_id or "none",
            )
            return {
                "tool": name,
                "status": "proposed",
                "executed": False,
                "stage": stage,
                "error_code": None,
                "result": result,
                "safety": {
                    "stored_in_local_filesystem": False,
                    "binary_mongo_storage": False,
                    "local_write_requires_user_approval": True,
                    "source_execution": False,
                },
            }
        else:
            return {
                "tool": name, "status": "blocked", "executed": False,
                "stage": "tool_resolution", "error_code": "UNKNOWN_WORKSPACE_TOOL",
                "reason": "unknown_workspace_tool",
            }
        success = True
        elapsed_ms = int((time.monotonic() - started) * 1000)
        logger.info(
            "Workspace tool completed | tool=%s stage=%s status=executed elapsed_ms=%s request_id=%s",
            name, stage, elapsed_ms, trace_id or "none",
        )
        return {
            "tool": name,
            "status": "executed",
            "executed": True,
            "stage": stage,
            "error_code": None,
            "request_id": trace_id or None,
            "result": result,
            "safety": {
                "stored_in_local_filesystem": True,
                "binary_mongo_storage": False,
                "source_execution": False,
                "human_review_recommended": True,
            },
        }
    except HTTPException as exc:
        elapsed_ms = int((time.monotonic() - started) * 1000)
        detail = exc.detail if isinstance(exc.detail, dict) else {}
        code = str(detail.get("code") or (
            "WORKSPACE_QUOTA_UNAVAILABLE" if exc.status_code >= 500 else
            "WORKSPACE_QUOTA_LIMIT_REACHED" if exc.status_code == 429 else
            "WORKSPACE_PLAN_NOT_ENABLED"
        ))
        logger.warning(
            "Workspace tool rejected by quota/control gate | tool=%s status=%s code=%s elapsed_ms=%s request_id=%s",
            name, exc.status_code, code, elapsed_ms, trace_id or "none",
        )
        return {
            "tool": name,
            "status": "unavailable" if exc.status_code >= 500 else "blocked",
            "executed": False,
            "stage": stage,
            "error_code": code,
            "reason": "workspace_quota_or_control_gate",
            "message": str(detail.get("message") or (detail if isinstance(exc.detail, str) else "The workspace allowance or platform control did not permit this operation.")),
            "retryable": exc.status_code == 429 or exc.status_code >= 500,
            "request_id": trace_id or None,
        }
    except Exception as exc:
        elapsed_ms = int((time.monotonic() - started) * 1000)
        logger.exception(
            "Workspace tool failed | tool=%s stage=%s error_type=%s elapsed_ms=%s request_id=%s",
            name, stage, type(exc).__name__, elapsed_ms, trace_id or "none",
        )
        from services.workspace_project_service import WorkspaceProjectInProgress
        if isinstance(exc, WorkspaceProjectInProgress):
            return {
                "tool": name,
                "status": "unavailable",
                "executed": False,
                "stage": stage,
                "error_code": "PROJECT_CREATION_IN_PROGRESS",
                "reason": "idempotent_project_request_in_progress",
                "message": "This project request is already being processed. Retry using the same request.",
                "retryable": True,
                "request_id": trace_id or None,
            }
        return {
            "tool": name,
            "status": "failed",
            "executed": False,
            "stage": stage,
            "error_code": "WORKSPACE_TOOL_EXECUTION_FAILED",
            "reason": "workspace_tool_failed",
            "message": "The workspace tool did not complete successfully. No success is being reported.",
            "error_type": type(exc).__name__,
            "request_id": trace_id or None,
        }
    finally:
        try:
            _record(user_id, tool_id, "GLOBAL", started, success)
        except Exception:
            logger.exception(
                "Workspace usage metering failed | tool=%s request_id=%s",
                name, trace_id or "none",
            )
