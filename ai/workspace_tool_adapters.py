"""Workspace-facing Gemini tools backed by RevelaAI's existing filesystem services.

The declarations are sent as native Gemini function schemas, not appended to
the permanent system prompt. All file bytes and project source are stored on
the host filesystem by the existing artifact/project services.
"""
from __future__ import annotations

import os
import re
import time
from pathlib import Path
from typing import Any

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


def required_tool_names(message: str, intent: str = "general") -> list[str]:
    """Deterministically force only the capability clearly requested by the user."""
    text = str(message or "").strip().lower()
    if not text:
        return []
    if str(intent or "").lower() in {"image_generation", "image", "visual_generation", "design_generation"}:
        return ["revelaai_generate_image"]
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


def _dispatch_workspace_tool(name: str, args: dict[str, Any], user_id: str | None, authorization: str) -> dict[str, Any]:
    """Execute workspace tools with the same daily quotas as the productivity endpoints."""
    if not user_id:
        return {"tool": name, "status": "blocked", "executed": False, "reason": "authentication_required"}
    from fastapi_routes.productivity import _enforce_limit, _plan_tier, _record
    from services.revenue_entitlements import check_entitlement

    entitlement, entitlement_error = check_entitlement(
        authorization, hub="smart_ai", feature="advanced_ai", timeout_seconds=1.5
    )
    if entitlement_error is not None and getattr(entitlement_error, "status_code", 503) not in {402}:
        return {"tool": name, "status": "unavailable", "executed": False, "reason": "entitlement_verification_unavailable"}
    tier = _plan_tier(entitlement or {})
    if name == "revelaai_generate_image":
        _image_entitlement, image_error = check_entitlement(
            authorization, hub="smart_ai", feature="image_generation", timeout_seconds=2.5
        )
        if image_error is not None:
            return {"tool": name, "status": "blocked", "executed": False,
                    "reason": "image_entitlement_required", "message": getattr(image_error, "body", b"").decode("utf-8", "ignore")[:500]}
        tool_id = "image_generation"
    elif name == "revelaai_export_artifact":
        fmt = str(args.get("format") or "").lower()
        tool_id = "powerpoint" if fmt == "pptx" else "word" if fmt in {"docx", "pdf"} else "spreadsheet" if fmt in {"xlsx", "csv"} else "workspace_execute"
    else:
        tool_id = "workspace_execute"

    started = time.monotonic()
    success = False
    try:
        _enforce_limit(user_id, tool_id, tier, "UTC")
        if name == "revelaai_export_artifact":
            artifact = _create_export(user_id, args)
            result = {"artifact": artifact}
        elif name == "revelaai_generate_image":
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
                prompt,
                image_options=options,
                request_base_url=base_url or None,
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
            from services.workspace_project_service import create_web_project
            project = create_web_project(
                user_id, args,
                public_base_url=str(os.getenv("REVELAAI_PUBLIC_BASE_URL") or "").strip(),
            )
            result = {"project": project}
        elif name == "revelaai_create_zip":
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
        else:
            return {"tool": name, "status": "blocked", "executed": False, "reason": "unknown_workspace_tool"}
        success = True
        return {"tool": name, "status": "executed", "executed": True, "result": result,
                "safety": {"stored_in_local_filesystem": True, "binary_mongo_storage": False,
                           "source_execution": False, "human_review_recommended": True}}
    except Exception as exc:
        return {"tool": name, "status": "failed", "executed": False,
                "reason": "workspace_tool_failed", "message": str(exc)[:500], "error_type": type(exc).__name__}
    finally:
        try:
            _record(user_id, tool_id, "GLOBAL", started, success)
        except Exception:
            pass
