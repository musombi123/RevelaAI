"""Fixed, read-only first-party service health adapters for Revela RTB.

Only the explicitly configured RevelaCode backend origin is contacted. Targets are
HTTPS-only, public-address-only, root-health-only, redirect-disabled and bounded
by a short timeout/response cap. Hub modules sharing that backend are not falsely
reported as independently healthy.
"""
from __future__ import annotations

import ipaddress
import json
import os
import socket
import time
from datetime import datetime, timezone
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _validated_backend_health_url() -> tuple[str | None, str | None]:
    raw = os.getenv("REVELACODE_BACKEND_URL", "").strip()
    if not raw:
        return None, "not_configured"
    try:
        parsed = urlsplit(raw)
        if (
            parsed.scheme != "https"
            or not parsed.hostname
            or parsed.username
            or parsed.password
            or parsed.port not in (None, 443)
            or parsed.path not in ("", "/")
            or parsed.query
            or parsed.fragment
        ):
            return None, "invalid_origin"
        host = parsed.hostname.rstrip(".").lower()
        if host in {"localhost", "localhost.localdomain"}:
            return None, "non_public_host"
        addresses = {item[4][0] for item in socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)}
        if not addresses:
            return None, "dns_unavailable"
        if any(not ipaddress.ip_address(address).is_global for address in addresses):
            return None, "non_public_address"
        return f"https://{host}/health", None
    except (ValueError, OSError):
        return None, "invalid_origin"


def _probe_backend() -> dict:
    url, error = _validated_backend_health_url()
    if error:
        return {
            "id": "revelacode_backend",
            "name": "RevelaCode Backend",
            "status": "not_configured" if error == "not_configured" else "blocked",
            "evidence": error,
            "probe": "GET /health",
            "latency_ms": None,
        }

    started = time.monotonic()
    request = Request(url, headers={"Accept": "application/json", "User-Agent": "RevelaAI-RTB/1.0"})
    opener = build_opener(_NoRedirect)
    try:
        with opener.open(request, timeout=3) as response:
            status_code = int(response.status)
            raw = response.read(16385)
            if len(raw) > 16384:
                return {
                    "id": "revelacode_backend",
                    "name": "RevelaCode Backend",
                    "status": "degraded",
                    "evidence": "health_response_too_large",
                    "probe": "GET /health",
                    "http_status": status_code,
                    "latency_ms": round((time.monotonic() - started) * 1000, 1),
                }
        payload = json.loads(raw.decode("utf-8")) if raw else {}
        declared = str(payload.get("status", "")).strip().lower() if isinstance(payload, dict) else ""
        healthy = status_code == 200 and declared in {"ok", "success", "online", "healthy"}
        return {
            "id": "revelacode_backend",
            "name": "RevelaCode Backend",
            "status": "ok" if healthy else "degraded",
            "evidence": "health_endpoint_confirmed" if healthy else "health_payload_not_confirmed",
            "probe": "GET /health",
            "http_status": status_code,
            "latency_ms": round((time.monotonic() - started) * 1000, 1),
        }
    except HTTPError as exc:
        return {
            "id": "revelacode_backend",
            "name": "RevelaCode Backend",
            "status": "degraded",
            "evidence": "http_error",
            "probe": "GET /health",
            "http_status": int(exc.code),
            "latency_ms": round((time.monotonic() - started) * 1000, 1),
        }
    except (URLError, TimeoutError, OSError, ValueError, json.JSONDecodeError) as exc:
        return {
            "id": "revelacode_backend",
            "name": "RevelaCode Backend",
            "status": "unreachable",
            "evidence": type(exc).__name__,
            "probe": "GET /health",
            "latency_ms": round((time.monotonic() - started) * 1000, 1),
        }


def ecosystem_health_snapshot() -> dict:
    """Return evidence-backed service health without exposing URLs or credentials."""
    from services.runtime_config import (
        REVELAAI_BUILD_ID,
        get_active_text_model,
        get_active_text_provider,
    )

    provider = get_active_text_provider()
    model = get_active_text_model()
    backend = _probe_backend()
    services = [
        {
            "id": "revelaai",
            "name": "RevelaAI Gateway",
            "status": "ok",
            "evidence": "current_process_serving_authenticated_rtb_request",
            "build_id": REVELAAI_BUILD_ID,
            "probe": "in_process",
            "latency_ms": 0,
        },
        {
            "id": "revelaai_text_runtime",
            "name": "RevelaAI Text Runtime",
            "status": "configured" if provider != "none" and bool(model) else "degraded",
            "evidence": "provider_configuration_only",
            "provider": provider,
            "model": model,
            "probe": "local_configuration",
            "latency_ms": None,
        },
        backend,
    ]
    hub_coverage = [
        {
            "id": hub,
            "name": label,
            "status": "not_independently_probed",
            "evidence": "shares_revelacode_backend_deployment",
            "dependency": "revelacode_backend",
        }
        for hub, label in (
            ("elimu", "Elimu Hub"),
            ("shamba", "Shamba Hub"),
            ("biashara", "Biashara Hub"),
            ("jumuiya", "Jumuiya Community"),
            ("faith", "Faith Hub"),
        )
    ]
    degraded = any(item["status"] in {"degraded", "unreachable", "blocked"} for item in services)
    return {
        "checked_at": _now(),
        "status": "degraded" if degraded else "partial",
        "services": services,
        "hub_coverage": hub_coverage,
        "coverage_note": (
            "Hub health is not inferred from the shared backend root check. "
            "Dedicated hub readiness contracts are required before each hub can be reported independently."
        ),
        "side_effects": False,
        "source_mutations": False,
        "automatic_recovery": False,
    }
