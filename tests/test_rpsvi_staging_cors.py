"""RPSVI staging-only CORS isolation tests."""
from services.http_config import resolve_cors_origins


def test_staging_uses_only_explicit_stage_origins():
    assert resolve_cors_origins(
        ("https://revelacode.co.ke", "http://localhost:5173"),
        "https://frontend-staging.example.test,https://revelaai-staging.example.test",
        "staging",
    ) == [
        "https://frontend-staging.example.test",
        "https://revelaai-staging.example.test",
    ]


def test_empty_staging_cors_does_not_inherit_production_or_local_origins():
    assert resolve_cors_origins(
        ("https://revelacode.co.ke", "http://localhost:5173"),
        "",
        "staging",
    ) == []


def test_staging_never_accepts_credentialed_wildcard_origin():
    assert resolve_cors_origins(
        ("https://revelacode.co.ke",),
        "*,https://frontend-staging.example.test",
        "staging",
    ) == ["https://frontend-staging.example.test"]


def test_production_retains_default_and_configured_origins():
    assert resolve_cors_origins(
        ("https://revelacode.co.ke", "https://www.revelacode.co.ke"),
        "https://extra-trusted.example.test/,https://revelacode.co.ke",
        "production",
    ) == [
        "https://revelacode.co.ke",
        "https://www.revelacode.co.ke",
        "https://extra-trusted.example.test",
    ]


def test_non_staging_environments_keep_the_legacy_allow_list():
    assert resolve_cors_origins(
        ("https://revelacode.co.ke",),
        "https://qa.example.test",
        "development",
    ) == ["https://revelacode.co.ke", "https://qa.example.test"]
