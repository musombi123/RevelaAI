from ai.context_guardian import WorkloadKind, WorkloadRequest, prepare_workload


def test_chat_workload_preserves_system_and_latest_context():
    history = [
        {"role": "system", "content": "Permanent safety policy"},
        *[
            {"role": "user", "content": f"Earlier turn {index}"}
            for index in range(20)
        ],
        {"role": "assistant", "content": "Latest assistant context"},
    ]
    plan = prepare_workload(WorkloadRequest(
        task="Answer the latest question",
        kind=WorkloadKind.CONVERSATION,
        messages=history,
        token_budget=256,
        max_history_messages=3,
    ))
    contents = [item["content"] for item in plan.context_messages]
    assert "Permanent safety policy" in contents
    assert "Latest assistant context" in contents
    assert len(contents) <= 5
    assert plan.kind == "conversation"


def test_chat_workload_reports_compacted_history():
    history = [
        {"role": "user", "content": f"Older context {index} " + ("detail " * 100)}
        for index in range(12)
    ]
    plan = prepare_workload(WorkloadRequest(
        task="Continue our conversation",
        kind="conversation",
        messages=history,
        token_budget=256,
        max_history_messages=2,
    ))
    assert any("Compacted" in warning for warning in plan.warnings)
