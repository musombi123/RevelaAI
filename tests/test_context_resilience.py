from ai.context_resilience import (
    adaptive_chunk_size,
    compact_messages,
    estimate_tokens,
    is_input_token_limit_error,
    split_task_and_source,
    split_text_preserving_boundaries,
)


def test_splitter_preserves_every_character_and_orders_chunks():
    source = ("Paragraph one with details.\n\n" * 80) + "End."
    chunks = split_text_preserving_boundaries(source, max_chars=320, max_chunks=20)

    assert len(chunks) > 1
    assert "".join(chunk.text for chunk in chunks) == source
    assert [chunk.index for chunk in chunks] == list(range(1, len(chunks) + 1))
    assert all(chunk.total == len(chunks) for chunk in chunks)


def test_splitter_fails_closed_when_chunk_limit_is_exceeded():
    source = "word " * 1000

    try:
        split_text_preserving_boundaries(source, max_chars=256, max_chunks=2)
    except ValueError as exc:
        assert "more than 2" in str(exc)
    else:
        raise AssertionError("oversized input must not be silently truncated")


def test_task_and_document_marker_are_separated():
    task, source = split_task_and_source(
        "Compare the document's findings.\n\nDocument content:\nFirst finding.\nSecond finding."
    )

    assert task == "Compare the document's findings."
    assert source == "First finding.\nSecond finding."


def test_compaction_keeps_system_and_latest_user_message():
    messages = [
        {"role": "system", "content": "Keep all safety and grounding rules."},
        {"role": "user", "content": "Old question " * 150},
        {"role": "assistant", "content": "Old answer " * 150},
        {"role": "user", "content": "Latest instruction must remain intact."},
    ]

    compacted, metadata = compact_messages(messages, target_tokens=80)

    assert compacted[0] == messages[0]
    assert compacted[-1] == messages[-1]
    assert metadata["dropped_messages"] >= 1
    assert metadata["kept_messages"] == len(compacted)


def test_token_estimate_is_nonzero_for_code_and_unicode():
    assert estimate_tokens("const x = { name: 'RevelaAI' };") > 0
    assert estimate_tokens("Habari dunia 🌍") > 0
    assert estimate_tokens("") == 0


def test_input_token_limit_error_is_classified_separately_from_unavailable():
    assert is_input_token_limit_error(
        status_code=400,
        error_code="INVALID_ARGUMENT",
        message="The input token count exceeds the maximum number of tokens allowed.",
    )
    assert not is_input_token_limit_error(
        status_code=503,
        error_code="UNAVAILABLE",
        message="The upstream service is temporarily unavailable.",
    )


def test_adaptive_chunk_size_forces_multiple_sections_after_provider_rejection():
    source = "Important source evidence. " * 120
    chunk_size = adaptive_chunk_size(
        len(source),
        configured_chunk_chars=24_000,
        force=True,
    )
    chunks = split_text_preserving_boundaries(
        source,
        max_chars=chunk_size,
        max_chunks=12,
    )

    assert chunk_size < len(source)
    assert len(chunks) >= 2
    assert "".join(chunk.text for chunk in chunks) == source


def test_adaptive_chunk_size_keeps_normal_configured_limit_without_force():
    assert adaptive_chunk_size(10_000, 24_000) == 24_000
