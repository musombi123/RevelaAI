"""Shared Context Guardian workload planning.

Provider-neutral context preparation for chat, documents, programming, research and
tool workloads. This module plans and packages work; it never executes tools,
runs code, accesses files, or silently discards source material.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any, Iterable, Mapping, Sequence

from ai.context_resilience import (
    compact_messages,
    estimate_messages_tokens,
    estimate_tokens,
    split_text_preserving_boundaries,
)


class WorkloadKind(str, Enum):
    CONVERSATION = "conversation"
    DOCUMENT = "document"
    PROGRAMMING = "programming"
    RESEARCH = "research"
    TOOL_EXECUTION = "tool_execution"


class ProcessingStrategy(str, Enum):
    DIRECT = "direct"
    MAP_REDUCE = "map_reduce"
    SECTION_ANALYSIS = "section_analysis"
    CODE_WINDOWING = "code_windowing"
    EVIDENCE_SYNTHESIS = "evidence_synthesis"
    TOOL_PREPARATION = "tool_preparation"


@dataclass(frozen=True)
class SourceUnit:
    source_id: str
    kind: str
    content: str
    metadata: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class WorkloadRequest:
    task: str
    kind: WorkloadKind | str = WorkloadKind.CONVERSATION
    sources: Sequence[SourceUnit] = ()
    messages: Sequence[Mapping[str, Any]] = ()
    token_budget: int = 24000
    max_chunk_chars: int = 24000
    max_chunks: int = 16
    max_history_messages: int = 12
    tool_names: Sequence[str] = ()
    require_approval: bool = True


@dataclass(frozen=True)
class WorkloadPlan:
    kind: str
    strategy: str
    task: str
    context_messages: tuple[dict[str, Any], ...]
    units: tuple[dict[str, Any], ...]
    estimated_tokens: int
    original_source_count: int
    total_chunks: int
    execution: Mapping[str, Any]
    warnings: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


_KIND_HINTS = {
    WorkloadKind.DOCUMENT: ("document", "pdf", "docx", "spreadsheet", "xlsx", "report", "transcript"),
    WorkloadKind.PROGRAMMING: ("code", "program", "debug", "repository", "function", "class ", "stack trace"),
    WorkloadKind.RESEARCH: ("research", "investigate", "sources", "compare studies", "evidence"),
    WorkloadKind.TOOL_EXECUTION: ("run tool", "execute tool", "run command", "execute code", "deploy", "send "),
}


def infer_workload_kind(task: str, explicit: WorkloadKind | str | None = None) -> WorkloadKind:
    if explicit is not None:
        try:
            return explicit if isinstance(explicit, WorkloadKind) else WorkloadKind(str(explicit).lower())
        except ValueError as exc:
            raise ValueError(f"Unsupported workload kind: {explicit}") from exc
    value = str(task or "").lower()
    scores = {
        kind: sum(1 for marker in markers if marker in value)
        for kind, markers in _KIND_HINTS.items()
    }
    best = max(scores, key=scores.get)
    return best if scores[best] else WorkloadKind.CONVERSATION


def _strategy_for(
    kind: WorkloadKind,
    source_count: int,
    token_count: int,
    budget: int,
    total_chunks: int,
) -> ProcessingStrategy:
    if kind == WorkloadKind.TOOL_EXECUTION:
        return ProcessingStrategy.TOOL_PREPARATION
    # Character-based chunking can be required well before the token budget is
    # exhausted. A multi-unit plan must never be labelled as direct processing.
    if total_chunks <= 1 and token_count <= budget and source_count <= 1:
        return ProcessingStrategy.DIRECT
    return {
        WorkloadKind.DOCUMENT: ProcessingStrategy.SECTION_ANALYSIS,
        WorkloadKind.PROGRAMMING: ProcessingStrategy.CODE_WINDOWING,
        WorkloadKind.RESEARCH: ProcessingStrategy.EVIDENCE_SYNTHESIS,
        WorkloadKind.CONVERSATION: ProcessingStrategy.MAP_REDUCE,
        WorkloadKind.TOOL_EXECUTION: ProcessingStrategy.TOOL_PREPARATION,
    }[kind]


def prepare_workload(request: WorkloadRequest) -> WorkloadPlan:
    """Build a deterministic, source-preserving plan shared by all workload types."""
    task = str(request.task or "").strip()
    if not task:
        raise ValueError("A non-empty task instruction is required.")
    budget = max(256, int(request.token_budget))
    chunk_chars = max(256, int(request.max_chunk_chars))
    max_chunks = max(1, int(request.max_chunks))
    kind = infer_workload_kind(task, request.kind)

    messages = [dict(item) for item in request.messages if isinstance(item, Mapping)]
    compacted, history_stats = compact_messages(
        messages,
        target_tokens=budget,
        max_history_messages=request.max_history_messages,
    )
    source_units = list(request.sources)
    if not source_units:
        source_units = [SourceUnit(source_id="task", kind="instruction", content=task)]
    planned_units: list[dict[str, Any]] = []
    total_tokens = estimate_tokens(task) + estimate_messages_tokens(compacted)
    total_chunks = 0

    for source in source_units:
        content = str(source.content or "")
        if not content:
            planned_units.append({
                "source_id": source.source_id,
                "source_kind": source.kind,
                "index": 1,
                "total": 1,
                "start": 0,
                "end": 0,
                "content": "",
                "metadata": dict(source.metadata),
            })
            total_chunks += 1
            continue
        chunks = split_text_preserving_boundaries(
            content,
            max_chars=chunk_chars,
            max_chunks=max_chunks,
        )
        for chunk in chunks:
            planned_units.append({
                "source_id": source.source_id,
                "source_kind": source.kind,
                "index": chunk.index,
                "total": chunk.total,
                "start": chunk.start,
                "end": chunk.end,
                "content": chunk.text,
                "metadata": dict(source.metadata),
            })
            total_tokens += estimate_tokens(chunk.text)
        total_chunks += len(chunks)

    strategy = _strategy_for(kind, len(source_units), total_tokens, budget, total_chunks)
    warnings: list[str] = []
    if history_stats["dropped_messages"]:
        warnings.append(f"Compacted {history_stats['dropped_messages']} older conversation messages to fit the context budget.")
    if total_tokens > budget:
        warnings.append("Prepared source material exceeds the single-pass budget; process units in bounded stages and synthesize only after all units succeed.")
    if kind == WorkloadKind.TOOL_EXECUTION:
        warnings.append("Tool execution is not performed by Context Guardian. Validate permissions and require approval before side effects.")

    execution = {
        "may_execute_tools": False,
        "requires_approval": bool(request.require_approval) if kind == WorkloadKind.TOOL_EXECUTION else False,
        "requested_tools": [str(name) for name in request.tool_names],
        "side_effects_allowed": False,
        "network_allowed": False,
        "source_truncation_allowed": False,
    }
    return WorkloadPlan(
        kind=kind.value,
        strategy=strategy.value,
        task=task,
        context_messages=tuple(compacted),
        units=tuple(planned_units),
        estimated_tokens=total_tokens,
        original_source_count=len(source_units),
        total_chunks=total_chunks,
        execution=execution,
        warnings=tuple(warnings),
    )


__all__ = [
    "ProcessingStrategy",
    "SourceUnit",
    "WorkloadKind",
    "WorkloadPlan",
    "WorkloadRequest",
    "infer_workload_kind",
    "prepare_workload",
]
