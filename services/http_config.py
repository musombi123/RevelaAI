"""Framework-neutral HTTP configuration for the ASGI gateway."""
from __future__ import annotations

import os
from collections.abc import Iterable


DEFAULT_CORS_ORIGINS = (
    "http://localhost:5173",
    "http://127.0.0.1:5173",
    "https://revelacode-frontend.onrender.com",
    "https://revelacode.co.ke",
    "https://www.revelacode.co.ke",
    "https://revelacode.com",
    "https://www.revelacode.com",
    # Tauri 2 desktop app and Capacitor Android app origins.
    "http://tauri.localhost",
    "https://localhost",
    "http://localhost",
)


def resolve_cors_origins(
    default_origins: Iterable[str],
    configured_value: str | None,
    environment: str | None,
) -> list[str]:
    """Resolve explicit CORS origins without leaking production origins into staging.

    Production and existing non-staging environments retain the historical
    default-plus-configured allow-list. Staging intentionally uses only the
    configured staging origins; an empty value means no browser origins are
    trusted. Credentialed wildcard origins are never introduced here.
    """
    configured = str(configured_value or "").split(",")
    is_staging = str(environment or "").strip().casefold() == "staging"
    candidates = configured if is_staging else [*default_origins, *configured]

    origins: list[str] = []
    for item in candidates:
        origin = str(item or "").strip().rstrip("/")
        if not origin or origin == "*" or origin in origins:
            continue
        origins.append(origin)
    return origins


def parse_cors_origins() -> list[str]:
    """Read trusted frontend origins with environment-specific isolation."""
    return resolve_cors_origins(
        DEFAULT_CORS_ORIGINS,
        os.getenv("CORS_ORIGINS", ""),
        os.getenv("ENVIRONMENT", "production"),
    )


CORS_ORIGINS = parse_cors_origins()
