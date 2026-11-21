"""Bounded HTTP client for the model-free USECT-ZERO Go core.

The FastAPI gateway is an HTTP proxy only: it never runs candidate code or performs
engineering operations itself. The Go core remains the source of truth for
scoped developer API keys and human-gated operation rules.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

import requests

from services.core_config import core_base_url, core_service_token

MAX_REQUEST_BYTES = 1 * 1024 * 1024
MAX_RESPONSE_BYTES = 5 * 1024 * 1024
DEFAULT_TIMEOUT_SECONDS = 75


class USECTZeroError(RuntimeError):
    """Base error for safe, user-facing USECT-ZERO integration failures."""


class USECTZeroDisabled(USECTZeroError):
    """The optional integration has not been enabled."""


class USECTZeroConfigurationError(USECTZeroError):
    """The operator-provided core configuration is invalid."""


class USECTZeroServiceTokenMissing(USECTZeroError):
    """The RevelaAI gateway's shared internal core credential is not configured."""


# Backward-compatible exception alias for callers that imported the old name.
USECTZeroAdminTokenMissing = USECTZeroServiceTokenMissing


class USECTZeroUnavailable(USECTZeroError):
    """The core service could not be reached or returned invalid data."""


class USECTZeroPayloadTooLarge(USECTZeroError):
    """An inbound request exceeds the adapter's size limit."""


class USECTZeroResponseTooLarge(USECTZeroError):
    """The core service returned more data than the adapter permits."""


@dataclass(frozen=True)
class CoreReply:
    status_code: int
    payload: dict[str, Any]


def is_enabled() -> bool:
    """Compatibility shim: USECT-ZERO is code-enabled; readiness is determined by a real request."""
    return True


def _timeout_seconds() -> int:
    """Bound cold starts with a 10-second connect and 75-second read timeout."""
    return DEFAULT_TIMEOUT_SECONDS


def _configured_base_url() -> str:
    """Resolve the service address supplied automatically by the Render Blueprint."""
    raw = core_base_url("zero")
    if not raw:
        raise USECTZeroConfigurationError(
            "The USECT-ZERO HTTPS address is missing. The Render Blueprint supplies it "
            "automatically from the core web service; no manual URL is required."
        )
    return raw


def _base_url() -> str:
    raw = _configured_base_url()

    # Current Render Blueprints inject the assigned HTTPS URL through
    # RENDER_EXTERNAL_URL. Retain legacy host:port support for existing
    # private-service deployments; explicit schemes are validated below.
    if "://" not in raw:
        endpoint = urlsplit("//" + raw)
        try:
            port = endpoint.port
        except ValueError as exc:
            raise USECTZeroConfigurationError(
                "USECT_ZERO_URL host:port reference has an invalid port."
            ) from exc
        if (
            not endpoint.hostname
            or port is None
            or endpoint.username is not None
            or endpoint.password is not None
            or endpoint.path
            or endpoint.query
            or endpoint.fragment
        ):
            raise USECTZeroConfigurationError(
                "USECT_ZERO_URL must be an absolute HTTP(S) URL or a service host:port reference."
            )
        raw = "http://" + raw

    parsed = urlsplit(raw)
    try:
        parsed.port  # Force validation of malformed/out-of-range ports.
    except ValueError as exc:
        raise USECTZeroConfigurationError(
            "USECT_ZERO_URL contains an invalid port."
        ) from exc
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.netloc
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
    ):
        raise USECTZeroConfigurationError(
            "USECT_ZERO_URL must be an absolute HTTP(S) URL without credentials, query, or fragment."
        )
    return raw.rstrip("/")


def request_core(
    method: str,
    path: str,
    *,
    body: bytes | None = None,
    query: dict[str, str] | None = None,
    api_key: str | None = None,
    admin: bool = False,
    device_token: str | None = None,
    gateway_scope: str | None = None,
) -> CoreReply:
    """Send one allowlisted, bounded request to the configured Go API.

    Every first-party request carries the single server-side RevelaAI service
    credential. First-party AI tools use a bounded gateway scope; optional
    external developer API keys and enrolled-device tokens remain independent
    product credentials and are never required from a logged-in RevelaAI user.
    """
    if not is_enabled():
        raise USECTZeroDisabled("USECT-ZERO is disabled by configuration.")

    normalized_method = method.strip().upper()
    if normalized_method not in {"GET", "POST"}:
        raise USECTZeroConfigurationError("Only GET and POST are supported.")

    if (
        not isinstance(path, str)
        or not path.startswith("/v1/")
        or "?" in path
        or "#" in path
        or any(part in {".", ".."} for part in path.split("/"))
    ):
        raise USECTZeroConfigurationError("Invalid internal USECT-ZERO path.")

    raw_body = body or b""
    if len(raw_body) > MAX_REQUEST_BYTES:
        raise USECTZeroPayloadTooLarge("Request body exceeds the 1 MiB limit.")

    headers = {"Accept": "application/json"}
    if admin or gateway_scope is not None:
        service_token = core_service_token()
        if not service_token:
            raise USECTZeroServiceTokenMissing(
                "The RevelaAI core service credential is not configured on the gateway."
            )
        headers["X-RevelaAI-Service-Token"] = service_token
    if raw_body:
        headers["Content-Type"] = "application/json"

    supplied_key = (api_key or "").strip()
    if supplied_key:
        if len(supplied_key) > 4096 or "\r" in supplied_key or "\n" in supplied_key:
            raise USECTZeroConfigurationError("Invalid developer API key header.")
        headers["X-API-Key"] = supplied_key

    supplied_device_token = (device_token or "").strip()
    if supplied_device_token:
        if len(supplied_device_token) > 256 or "\r" in supplied_device_token or "\n" in supplied_device_token:
            raise USECTZeroConfigurationError("Invalid enrolled-device token header.")
        headers["X-Device-Token"] = supplied_device_token

    if gateway_scope is not None:
        allowed_scopes = {
            "scan:read", "heal:propose", "assemble:propose",
            "radar:compare", "bridge:propose", "mind:compile",
        }
        if gateway_scope not in allowed_scopes:
            raise USECTZeroConfigurationError("Unsupported first-party gateway tool scope.")
        headers["X-RevelaAI-Tool-Scope"] = gateway_scope

    url = _base_url() + path
    response = None
    chunks: list[bytes] = []
    total_bytes = 0
    try:
        response = requests.request(
            normalized_method,
            url,
            params=query or None,
            data=raw_body if normalized_method == "POST" else None,
            headers=headers,
            timeout=(10, _timeout_seconds()),
            allow_redirects=False,
            stream=True,
        )
        for chunk in response.iter_content(chunk_size=64 * 1024):
            if not chunk:
                continue
            total_bytes += len(chunk)
            if total_bytes > MAX_RESPONSE_BYTES:
                raise USECTZeroResponseTooLarge(
                    "Core response exceeds the 5 MiB limit."
                )
            chunks.append(chunk)
    except USECTZeroResponseTooLarge:
        raise
    except requests.RequestException as exc:
        raise USECTZeroUnavailable("The USECT-ZERO core service is unavailable.") from exc
    finally:
        if response is not None:
            response.close()

    try:
        payload = json.loads(b"".join(chunks).decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise USECTZeroUnavailable("The USECT-ZERO core returned invalid JSON.") from exc

    if not isinstance(payload, dict):
        raise USECTZeroUnavailable("The USECT-ZERO core returned an unexpected response shape.")

    return CoreReply(status_code=int(response.status_code), payload=payload)
