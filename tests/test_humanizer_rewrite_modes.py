"""Regression tests for the Humanizer's substantive rewrite modes."""

from fastapi_routes.humanizer import GEMINI_STYLE_GUIDANCE, _humanizer_system_prompt


def test_all_supported_rewrite_modes_have_explicit_guidance():
    expected = {
        "natural",
        "neutral",
        "conversational",
        "clear",
        "concise",
        "formal",
        "academic",
        "professional",
    }
    assert set(GEMINI_STYLE_GUIDANCE) == expected
    for style in expected:
        prompt = _humanizer_system_prompt(style)
        assert GEMINI_STYLE_GUIDANCE[style] in prompt


def test_natural_rewrite_targets_formulaic_ai_sounding_prose():
    prompt = _humanizer_system_prompt("natural").lower()
    assert "robotic" in prompt
    assert "repetitive sentence patterns" in prompt
    assert "mechanical transitions" in prompt
    assert "not a synonym spinner" in prompt


def test_editorial_rewrite_preserves_facts_and_does_not_claim_detector_evasion():
    prompt = _humanizer_system_prompt("natural").lower()
    for protected_item in (
        "meaning",
        "claims",
        "evidence",
        "uncertainty",
        "names",
        "dates",
        "numbers",
        "citations",
        "urls",
    ):
        assert protected_item in prompt
    assert "do not attempt to evade ai detectors" in prompt
    assert "do not add facts" in prompt


def test_retry_requests_structural_rewrite_not_cosmetic_synonyms():
    prompt = _humanizer_system_prompt("natural", retry=True).lower()
    assert "rebuild sentence structure" in prompt
    assert "do not merely change punctuation" in prompt
