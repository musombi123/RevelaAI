from ai.context_guardian import (
    SourceUnit,
    WorkloadKind,
    WorkloadRequest,
    infer_workload_kind,
    prepare_workload,
)


def test_guardian_routes_supported_workload_types():
    assert infer_workload_kind("Review this PDF report") == WorkloadKind.DOCUMENT
    assert infer_workload_kind("Debug this Python function") == WorkloadKind.PROGRAMMING
    assert infer_workload_kind("Research and compare the evidence") == WorkloadKind.RESEARCH
    assert infer_workload_kind("Execute tool to send invoice") == WorkloadKind.TOOL_EXECUTION
    assert infer_workload_kind("Hello, how are you?") == WorkloadKind.CONVERSATION


def test_guardian_preserves_document_source_order_and_metadata():
    content = ("Section with evidence and citations.\n\n" * 40) + "Final section."
    plan = prepare_workload(WorkloadRequest(
        task="Summarise the uploaded document",
        kind=WorkloadKind.DOCUMENT,
        sources=[SourceUnit("upload-1", "pdf_text", content, {"filename": "report.pdf"})],
        max_chunk_chars=300,
        max_chunks=20,
    ))
    assert plan.kind == "document"
    assert plan.strategy == "section_analysis"
    assert "".join(unit["content"] for unit in plan.units) == content
    assert all(unit["metadata"]["filename"] == "report.pdf" for unit in plan.units)
    assert [unit["index"] for unit in plan.units] == list(range(1, len(plan.units) + 1))


def test_guardian_programming_plan_uses_code_windowing():
    plan = prepare_workload(WorkloadRequest(
        task="Debug this repository code",
        kind="programming",
        sources=[SourceUnit("src", "source_code", "def f():\n    return 1\n" * 100)],
        max_chunk_chars=300,
    ))
    assert plan.strategy == "code_windowing"
    assert plan.total_chunks > 1


def test_guardian_tool_execution_is_preparation_only_and_denies_side_effects():
    plan = prepare_workload(WorkloadRequest(
        task="Execute tool to deploy the application",
        kind="tool_execution",
        tool_names=["deploy"],
    ))
    assert plan.strategy == "tool_preparation"
    assert plan.execution["may_execute_tools"] is False
    assert plan.execution["side_effects_allowed"] is False
    assert plan.execution["network_allowed"] is False
    assert plan.execution["requires_approval"] is True


def test_guardian_rejects_unknown_workload_kind_and_empty_task():
    try:
        infer_workload_kind("task", "unknown")
    except ValueError:
        pass
    else:
        raise AssertionError("unknown workload kinds must fail closed")
    try:
        prepare_workload(WorkloadRequest(task=" "))
    except ValueError:
        pass
    else:
        raise AssertionError("empty tasks must be rejected")
