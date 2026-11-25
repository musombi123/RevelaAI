"""Static RPSVI guardrails for the bounded staging AI benchmark."""
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def read_repo_file(path: str) -> str:
    return (ROOT / path).read_text(encoding="utf-8")


def test_ai_benchmark_requires_exact_staging_host_and_rejects_production():
    guard = read_repo_file("tests/performance/staging-target.js")
    assert "EXPECTED_STAGING_HOST" in guard
    assert "https:" in guard and "\\/\\/" in guard
    assert "actualHost !== expectedHost" in guard
    assert '"revelaai.onrender.com"' in guard
    assert '"revelacode.co.ke"' in guard


def test_ai_benchmark_has_explicit_provider_spend_opt_in_and_hard_cap():
    script = read_repo_file("tests/performance/chat-benchmark.js")
    assert 'ENABLE_BILLABLE_AI_TESTS' in script
    assert 'enabled !== "YES"' in script
    assert "targetVus > 3" in script
    assert "iterationsPerVu > 3" in script
    assert "targetVus * iterationsPerVu > 9" in script
    assert 'baseUrl + "/api/chat"' in script


def test_ai_benchmark_separates_policy_from_actual_model_inference():
    script = read_repo_file("tests/performance/chat-benchmark.js")
    assert "POLICY_PROVIDERS" in script
    assert "reportedInference.add" in script
    assert "policyResponse.add" in script
    assert "fallbackResponse.add" in script
