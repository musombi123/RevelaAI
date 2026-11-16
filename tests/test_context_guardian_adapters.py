import pytest

from ai.context_guardian_adapters import (
    prepare_document_workload, prepare_programming_workload,
    prepare_research_workload, prepare_tool_workload,
)


def test_document_adapter_preserves_file_identity_and_page_metadata():
    plan = prepare_document_workload(
        "Summarize the report", filename="annual.pdf", document_type="pdf",
        page_ranges=[
            {"page": 1, "content": "First page evidence."},
            {"page": 2, "content": "Second page evidence.", "section": "Findings"},
        ],
        max_chunk_chars=256,
    )
    assert plan.kind == "document"
    assert [unit["metadata"]["page"] for unit in plan.units] == [1, 2]
    assert all(unit["metadata"]["filename"] == "annual.pdf" for unit in plan.units)


def test_programming_adapter_keeps_path_language_and_line_offsets():
    code = "\n".join(f"line_{i} = {i}" for i in range(1, 80))
    plan = prepare_programming_workload(
        "Debug this module", [{"path": "src/app.py", "language": "python", "content": code}],
        max_chunk_chars=256,
    )
    assert plan.kind == "programming"
    assert plan.strategy == "code_windowing"
    assert all(unit["metadata"]["path"] == "src/app.py" for unit in plan.units)
    assert plan.units[0]["start"] == 0
    assert plan.units[0]["metadata"]["line_start"] == 1
    assert plan.units[-1]["metadata"]["line_end"] == 79
    assert plan.units[-1]["end"] == len(code)


def test_programming_adapter_rejects_path_traversal():
    with pytest.raises(ValueError, match="traversal-free"):
        prepare_programming_workload("Review", [{"path": "../secrets.txt", "content": "x"}])


def test_research_adapter_retains_citation_identity():
    plan = prepare_research_workload(
        "Compare findings",
        [{"url": "https://example.org/paper", "title": "Study", "citation_id": "ref-1",
          "content": "A reported result."}],
    )
    assert plan.kind == "research"
    assert plan.units[0]["metadata"]["citation_id"] == "ref-1"
    assert plan.units[0]["metadata"]["url"] == "https://example.org/paper"


def test_tool_adapter_never_grants_execution_or_side_effects():
    plan = prepare_tool_workload(
        "Send an invoice", {"invoice_id": "123"}, tool_names=["send_invoice"],
    )
    assert plan.kind == "tool_execution"
    assert plan.execution["may_execute_tools"] is False
    assert plan.execution["side_effects_allowed"] is False
    assert plan.execution["requires_approval"] is True
