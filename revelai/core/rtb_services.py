"""Evidence-backed, read-only health adapters for RevelaAI and RevelaCode hubs."""
from __future__ import annotations

import ipaddress
import json
import os
import socket
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

HUB_ENDPOINTS = (
    ("elimu", "Elimu Hub", "/api/jumuiya/elimu/health", "elimu", None),
    ("shamba", "Shamba Hub", "/api/jumuiya/shamba/health", "shamba", None),
    ("biashara", "Biashara Hub", "/api/jumuiya/biashara/health", "biashara", None),
    ("jumuiya", "Jumuiya Community", "/api/jumuiya/community/health", "community", None),
    ("faith", "Faith Hub · MissionPulse", "/api/jumuiya/faith/missionpulse/health", None, "MissionPulse"),
)


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _validated_backend_origin() -> tuple[str | None, str | None]:
    raw = os.getenv("REVELACODE_BACKEND_URL", "").strip()
    if not raw:
        return None, "not_configured"
    try:
        parsed = urlsplit(raw)
        if (
            parsed.scheme != "https" or not parsed.hostname
            or parsed.username or parsed.password
            or parsed.port not in (None, 443)
            or parsed.path not in ("", "/") or parsed.query or parsed.fragment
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
        return f"https://{host}", None
    except (ValueError, OSError):
        return None, "invalid_origin"


def _validated_backend_health_url() -> tuple[str | None, str | None]:
    origin, error = _validated_backend_origin()
    return (f"{origin}/health", None) if origin else (None, error)


def _unavailable(service_id: str, name: str, reason: str, probe: str) -> dict:
    return {
        "id": service_id, "name": name,
        "status": "not_configured" if reason == "not_configured" else "blocked",
        "evidence": reason, "probe": probe, "latency_ms": None,
    }


def _probe_endpoint(
    service_id: str, name: str, url: str | None, reason: str | None = None,
    expected_hub: str | None = None, expected_service: str | None = None,
) -> dict:
    probe = "GET " + (urlsplit(url).path if url else "/health")
    if not url:
        return _unavailable(service_id, name, reason or "not_configured", probe)
    started = time.monotonic()
    request = Request(url, headers={"Accept": "application/json", "User-Agent": "RevelaAI-RTB/1.0"})
    opener = build_opener(_NoRedirect)
    try:
        with opener.open(request, timeout=3) as response:
            status_code = int(response.status)
            raw = response.read(16385)
            if len(raw) > 16384:
                return {
                    "id": service_id, "name": name, "status": "degraded",
                    "evidence": "health_response_too_large", "probe": probe,
                    "http_status": status_code,
                    "latency_ms": round((time.monotonic() - started) * 1000, 1),
                }
        payload = json.loads(raw.decode("utf-8")) if raw else {}
        data = payload.get("data") if isinstance(payload, dict) else None
        record = data if isinstance(data, dict) else payload if isinstance(payload, dict) else {}
        declared = str(record.get("status") or payload.get("status") or "").strip().lower()
        accepted = status_code == 200 and (
            declared in {"ok", "success", "online", "healthy"}
            or payload.get("ok") is True
            or payload.get("success") is True
        )
        identity_matches = (
            (expected_hub is None or record.get("hub") == expected_hub)
            and (expected_service is None or payload.get("service") == expected_service)
        )
        backend_storage_ok = not (
            service_id == "revelacode_backend" and payload.get("mongo_connected") is False
        )
        healthy = accepted and identity_matches and backend_storage_ok
        result = {
            "id": service_id, "name": name,
            "status": "ok" if healthy else "degraded",
            "evidence": "health_endpoint_confirmed" if healthy else (
                "backend_database_unavailable" if accepted and not backend_storage_ok
                else "health_identity_mismatch" if accepted and not identity_matches
                else "health_payload_not_confirmed"
            ),
            "probe": probe, "http_status": status_code,
            "latency_ms": round((time.monotonic() - started) * 1000, 1),
        }
        version = record.get("version")
        if isinstance(version, (str, int, float)):
            result["version"] = str(version)[:40]
        return result
    except HTTPError as exc:
        return {
            "id": service_id, "name": name, "status": "degraded",
            "evidence": "http_error", "probe": probe, "http_status": int(exc.code),
            "latency_ms": round((time.monotonic() - started) * 1000, 1),
        }
    except (URLError, TimeoutError, OSError, ValueError, json.JSONDecodeError) as exc:
        return {
            "id": service_id, "name": name, "status": "unreachable",
            "evidence": type(exc).__name__, "probe": probe,
            "latency_ms": round((time.monotonic() - started) * 1000, 1),
        }


def _probe_backend(origin: str | None = None, reason: str | None = None) -> dict:
    if origin is None and reason is None:
        origin, reason = _validated_backend_origin()
    return _probe_endpoint(
        "revelacode_backend", "RevelaCode Backend",
        f"{origin}/health" if origin else None, reason,
    )


def _probe_hub(spec: tuple, origin: str | None, reason: str | None) -> dict:
    service_id, name, path, expected_hub, expected_service = spec
    return _probe_endpoint(
        service_id, name, f"{origin}{path}" if origin else None, reason,
        expected_hub=expected_hub, expected_service=expected_service,
    )


def ecosystem_health_snapshot() -> dict:
    """Check each registered hub's own health route; never infer health from the root."""
    from services.runtime_config import (
        REVELAAI_BUILD_ID, get_active_text_model, get_active_text_provider,
    )
    provider = get_active_text_provider()
    model = get_active_text_model()
    origin, origin_error = _validated_backend_origin()
    with ThreadPoolExecutor(max_workers=len(HUB_ENDPOINTS) + 1) as executor:
        backend_future = executor.submit(_probe_backend, origin, origin_error)
        hub_futures = [executor.submit(_probe_hub, spec, origin, origin_error) for spec in HUB_ENDPOINTS]
        backend = backend_future.result()
        hubs = [future.result() for future in hub_futures]
    services = [
        {
            "id": "revelaai", "name": "RevelaAI Gateway", "status": "ok",
            "evidence": "current_process_serving_authenticated_rtb_request",
            "build_id": REVELAAI_BUILD_ID, "probe": "in_process", "latency_ms": 0,
        },
        {
            "id": "revelaai_text_runtime", "name": "RevelaAI Text Runtime",
            "status": "configured" if provider != "none" and bool(model) else "degraded",
            "evidence": "provider_configuration_only", "provider": provider, "model": model,
            "probe": "local_configuration", "latency_ms": None,
        },
        backend, *hubs,
    ]
    configured_probes = [backend, *hubs]
    failed = any(item["status"] in {"degraded", "unreachable", "blocked"} for item in services)
    missing_configuration = any(item["status"] == "not_configured" for item in configured_probes)
    hub_coverage = [
        {
            "id": item["id"], "name": item["name"], "status": item["status"],
            "evidence": item["evidence"], "probe": item["probe"],
            "latency_ms": item.get("latency_ms"),
        }
        for item in hubs
    ]
    return {
        "checked_at": _now(),
        "status": "degraded" if failed else "partial" if missing_configuration else "ok",
        "summary": {
            "online": sum(1 for item in services if item["status"] in {"ok", "configured"}),
            "total": len(services),
            "hubs_online": sum(1 for item in hubs if item["status"] == "ok"),
            "hubs_total": len(hubs),
        },
        "services": services,
        "hub_coverage": hub_coverage,
        "coverage_note": (
            "Each hub is checked through its own registered health route. These routes confirm "
            "service response and identity; they do not replace deeper database, queue or user-journey tests."
        ),
        "side_effects": False, "source_mutations": False, "automatic_recovery": False,
    }
