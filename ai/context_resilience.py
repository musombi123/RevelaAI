"""Context resilience helpers for long Gemini requests.

These helpers are deterministic and provider-independent. Token estimates are
conservative heuristics, not substitutes for Gemini's countTokens endpoint or
the provider's final request validation.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Any, Sequence


@dataclass(frozen=True)
class TextChunk:
    index: int
    total: int
    start: int
    end: int
    text: str


def estimate_tokens(text: str) -> int:
    """Return a conservative, tokenizer-agnostic estimate for ordinary text/code."""
    value = str(text or "")
    if not value:
        return 0
    # The character heuristic intentionally errs high for code, identifiers,
    # punctuation-heavy JSON, and many non-English scripts.
    ascii_characters = sum(1 for character in value if ord(character) < 128)
    non_ascii_characters = len(value) - ascii_characters
    by_characters = math.ceil(ascii_characters / 2.8 + non_ascii_characters / 1.0)
    by_words = math.ceil(len(re.findall(r"\S+", value)) * 1.35)
    return max(1, by_characters, by_words)


def estimate_messages_tokens(messages: Sequence[dict[str, Any]]) -> int:
    total = 0
    for message in messages:
        if isinstance(message, dict):
            total += estimate_tokens(str(message.get("content") or "")) + 8
    return total


def adaptive_chunk_size(
    source_chars: int,
    configured_chunk_chars: int,
    *,
    force: bool = False,
    minimum_chunk_chars: int = 256,
) -> int:
    """Choose a bounded chunk size; force mode targets at least two source pieces."""
    configured = max(minimum_chunk_chars, int(configured_chunk_chars))
    length = max(0, int(source_chars))
    if not force or length <= 1:
        return configured
    return min(configured, max(minimum_chunk_chars, math.ceil(length / 2)))


def compact_messages(
    messages: Sequence[dict[str, Any]],
    *,
    target_tokens: int,
    max_history_messages: int = 12,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Drop oldest conversational context first; never drop system or latest input."""
    original = [dict(item) for item in messages if isinstance(item, dict)]
    if not original:
        return [], {"estimated_tokens": 0, "dropped_messages": 0, "kept_messages": 0}

    system_indexes = [i for i, item in enumerate(original) if str(item.get("role") or "").lower() == "system"]
    conversational_indexes = [i for i in range(len(original)) if i not in system_indexes]
    latest_index = conversational_indexes[-1] if conversational_indexes else None

    mandatory = set(system_indexes)
    if latest_index is not None:
        mandatory.add(latest_index)

    selected = set(mandatory)
    budget = max(1, int(target_tokens))
    used = estimate_messages_tokens([original[i] for i in sorted(selected)])

    history = [i for i in conversational_indexes if i != latest_index]
    kept_history = 0
    for index in reversed(history):
        if kept_history >= max(0, int(max_history_messages)):
            break
        item_tokens = estimate_messages_tokens([original[index]])
        if used + item_tokens > budget:
            continue
        selected.add(index)
        used += item_tokens
        kept_history += 1

    compacted = [original[i] for i in sorted(selected)]
    return compacted, {
        "estimated_tokens": estimate_messages_tokens(compacted),
        "dropped_messages": len(original) - len(compacted),
        "kept_messages": len(compacted),
    }


def _choose_boundary(text: str, start: int, hard_end: int) -> int:
    """Prefer paragraph, line, sentence, then word boundaries without losing bytes."""
    search_start = start + max(1, int((hard_end - start) * 0.55))
    candidates = (
        text.rfind("\n\n", search_start, hard_end),
        text.rfind("\n", search_start, hard_end),
        text.rfind(". ", search_start, hard_end),
        text.rfind("? ", search_start, hard_end),
        text.rfind("! ", search_start, hard_end),
        text.rfind(" ", search_start, hard_end),
    )
    boundary = max(candidates)
    if boundary >= search_start:
        # Keep the separator in the preceding chunk.
        return boundary + (2 if text[boundary:boundary + 2] in {"\n\n", ". ", "? ", "! "} else 1)
    return hard_end


def split_text_preserving_boundaries(
    text: str,
    *,
    max_chars: int = 24000,
    max_chunks: int = 16,
) -> list[TextChunk]:
    """Split text into ordered chunks while preserving every original character."""
    source = str(text or "")
    if not source:
        return []
    size = max(256, int(max_chars))
    limit = max(1, int(max_chunks))
    ranges: list[tuple[int, int]] = []
    start = 0
    while start < len(source):
        hard_end = min(len(source), start + size)
        end = hard_end if hard_end == len(source) else _choose_boundary(source, start, hard_end)
        if end <= start:
            end = hard_end
        ranges.append((start, end))
        if len(ranges) > limit:
            raise ValueError(f"Input requires more than {limit} processing chunks.")
        start = end

    total = len(ranges)
    return [
        TextChunk(index=i + 1, total=total, start=start, end=end, text=source[start:end])
        for i, (start, end) in enumerate(ranges)
    ]


def split_task_and_source(text: str) -> tuple[str, str]:
    """Separate common document markers from the instruction that accompanies them."""
    value = str(text or "").strip()
    marker = re.search(
        r"(?:^|\n)\s*(?:document content|source content|source text|attached document|uploaded document|extracted document text|transcript)\s*:\s*\n",
        value,
        flags=re.IGNORECASE,
    )
    if marker:
        task = value[:marker.start()].strip()
        source = value[marker.end():].strip()
        return (
            task or "Review the supplied source and complete the user's requested task.",
            source,
        )
    return (
        "Follow the user's complete original request as expressed in the source text below. "
        "The opening section may contain the task instructions; identify and preserve them. "
        "If the source contains no separate operation, do not invent one.",
        value,
    )


def is_input_token_limit_error(
    *,
    status_code: int | None,
    error_code: str | None,
    message: str | None,
) -> bool:
    code = str(error_code or "").strip().lower()
    detail = str(message or "").lower()
    markers = (
        "input token count",
        "maximum number of tokens",
        "exceeds the maximum number",
        "too many input tokens",
        "context length",
        "prompt is too long",
        "token limit",
    )
    return code in {"gemini_input_too_large", "context_length_exceeded"} or (
        status_code == 400 and any(marker in detail for marker in markers)
    )


__all__ = [
    "TextChunk",
    "adaptive_chunk_size",
    "compact_messages",
    "estimate_messages_tokens",
    "estimate_tokens",
    "is_input_token_limit_error",
    "split_task_and_source",
    "split_text_preserving_boundaries",
]
