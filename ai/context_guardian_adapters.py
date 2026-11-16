"""Workload-specific adapters for the shared Context Guardian.

Adapters normalize existing application payloads into source-preserving Guardian plans.
They do not retrieve documents, execute code/tools, or call model providers.
"""
from __future__ import annotations

import json
from typing import Any, Mapping, Sequence

from ai.context_guardian import (
    SourceUnit, WorkloadKind, WorkloadPlan, WorkloadRequest, prepare_workload,
)


def prepare_document_workload(
    task: str, *, filename: str, content: str = "", document_type: str = "document",
    source_id: str | None = None,
    page_ranges: Sequence[Mapping[str, Any]] = (), token_budget: int = 24000,
    max_chunk_chars: int = 18000, max_chunks: int = 64,
) -> WorkloadPlan:
    """Plan extracted document text without pre-truncating it.

    Optional page_ranges are preserved as source metadata for PDF/OCR extractors
    that can provide page-level text. Each range is an independent source unit.
    """
    if not str(filename or "").strip():
        raise ValueError("Document filename is required.")
    sources = []
    if page_ranges:
        for index, item in enumerate(page_ranges, start=1):
            if not isinstance(item, Mapping):
                raise ValueError("Each document page range must be a mapping.")
            text = str(item.get("content") or "")
            sources.append(SourceUnit(
                source_id=str(item.get("source_id") or f"{source_id or filename}:page:{index}"),
                kind="document_page",
                content=text,
                metadata={"filename": filename, "document_type": document_type,
                          "page": item.get("page", index),
                          "section": item.get("section")},
            ))
    else:
        sources.append(SourceUnit(
            source_id=str(source_id or f"document:{filename}"), kind="document",
            content=str(content or ""),
            metadata={"filename": filename, "document_type": document_type},
        ))
    if not any(source.content for source in sources):
        raise ValueError("Document contains no extractable text.")
    return prepare_workload(WorkloadRequest(
        task=task, kind=WorkloadKind.DOCUMENT, sources=sources,
        token_budget=token_budget, max_chunk_chars=max_chunk_chars,
        max_chunks=max_chunks,
    ))


def prepare_programming_workload(
    task: str, files: Sequence[Mapping[str, Any]], *,
    token_budget: int = 24000, max_chunk_chars: int = 12000,
    max_chunks: int = 96,
) -> WorkloadPlan:
    """Create code windows while retaining path, language and line provenance."""
    sources = []
    for item in files:
        if not isinstance(item, Mapping):
            raise ValueError("Each programming file must be a mapping.")
        path = str(item.get("path") or "").strip()
        if not path or ".." in path.replace("\\", "/").split("/"):
            raise ValueError("Programming file paths must be non-empty and traversal-free.")
        content = str(item.get("content") or "")
        if not content:
            continue
        sources.append(SourceUnit(
            source_id=f"code:{path}", kind="source_code", content=content,
            metadata={"path": path, "language": str(item.get("language") or ""),
                      "line_numbering": "1-based"},
        ))
    if not sources:
        raise ValueError("At least one non-empty programming source file is required.")
    plan = prepare_workload(WorkloadRequest(
        task=task, kind=WorkloadKind.PROGRAMMING, sources=sources,
        token_budget=token_budget, max_chunk_chars=max_chunk_chars,
        max_chunks=max_chunks,
    ))
    # Guardian offsets are character offsets; enrich each code window with
    # human-usable 1-based line bounds without changing source coordinates.
    source_by_id = {source.source_id: source.content for source in sources}
    source_by_path = {str(source.metadata.get("path") or ""): source.content for source in sources}
    units = []
    for unit in plan.units:
        item = dict(unit)
        metadata = dict(item.get("metadata") or {})
        source_text = source_by_id.get(str(item.get("source_id") or ""))
        if source_text is None:
            source_text = source_by_path.get(str(metadata.get("path") or ""), "")
        start, end = int(item.get("start", 0)), int(item.get("end", 0))
        metadata["line_start"] = source_text.count("\n", 0, start) + 1
        metadata["line_end"] = source_text.count("\n", 0, end) + (0 if end > start and source_text[end - 1:end] == "\n" else 1)
        item["metadata"] = metadata
        units.append(item)
    from dataclasses import replace
    return replace(plan, units=tuple(units))


def prepare_research_workload(
    task: str, evidence: Sequence[Mapping[str, Any]], *,
    token_budget: int = 24000, max_chunk_chars: int = 16000,
    max_chunks: int = 64,
) -> WorkloadPlan:
    """Package retrieved evidence with immutable citation/source identity metadata."""
    sources = []
    for index, item in enumerate(evidence, start=1):
        if not isinstance(item, Mapping):
            raise ValueError("Each research evidence item must be a mapping.")
        source_id = str(item.get("source_id") or item.get("url") or f"evidence:{index}")
        content = str(item.get("content") or item.get("snippet") or "")
        if not content:
            continue
        sources.append(SourceUnit(
            source_id=source_id, kind="research_evidence", content=content,
            metadata={"url": item.get("url"), "title": item.get("title"),
                      "publisher": item.get("publisher"), "published_at": item.get("published_at"),
                      "citation_id": item.get("citation_id")},
        ))
    if not sources:
        raise ValueError("No usable research evidence was supplied.")
    return prepare_workload(WorkloadRequest(
        task=task, kind=WorkloadKind.RESEARCH, sources=sources,
        token_budget=token_budget, max_chunk_chars=max_chunk_chars,
        max_chunks=max_chunks,
    ))


def prepare_tool_workload(
    task: str, arguments: Mapping[str, Any], *,
    tool_names: Sequence[str], require_approval: bool = True,
    token_budget: int = 12000,
) -> WorkloadPlan:
    """Prepare tool context only; the existing gateway remains the sole executor."""
    if not isinstance(arguments, Mapping):
        raise ValueError("Tool arguments must be an object.")
    serialized = json.dumps(dict(arguments), ensure_ascii=False, sort_keys=True, default=str)
    return prepare_workload(WorkloadRequest(
        task=task, kind=WorkloadKind.TOOL_EXECUTION,
        sources=[SourceUnit(source_id="tool:arguments", kind="tool_arguments",
                            content=serialized, metadata={"tool_names": list(tool_names)})],
        tool_names=tool_names, require_approval=require_approval,
        token_budget=token_budget, max_chunk_chars=12000, max_chunks=16,
    ))


__all__ = [
    "prepare_document_workload", "prepare_programming_workload",
    "prepare_research_workload", "prepare_tool_workload",
]
