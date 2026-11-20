"""Fail-closed bridge to RevelaCode's authoritative revenue entitlements.

RevelaAI never creates subscription records or falls back to a locally inferred
premium grant. Transient gateway failures are retried within a bounded budget;
a denial or authentication failure is never retried or converted to an allow.
"""
from __future__ import annotations

import logging
import os
import time
from urllib.parse import urlsplit

import requests
from fastapi.responses import JSONResponse

from fastapi_routes.auth import REVELACODE_BACKEND_URL

logger = logging.getLogger("revelaai.revenue_entitlements")
_TIMEOUT_SECONDS = 4.0
_TRANSIENT_HTTP_STATUSES = {408, 425, 429, 500, 502, 503, 504}


def _bounded_int_env(name: str, default: int, minimum: int, maximum: int) -> int:
    try:
        value = int(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        value = default
    return max(minimum, min(maximum, value))


def _bounded_float_env(name: str, default: float, minimum: float, maximum: float) -> float:
    try:
        value = float(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        value = default
    return max(minimum, min(maximum, value))


def _verification_error(
    code: str,
    message: str,
    *,
    legacy_code: str | None = None,
    status_code: int = 503,
    attempts: int | None = None,
    request_id: str | None = None,
) -> JSONResponse:
    body = {
        "status": "error",
        "code": legacy_code or code.lower(),
        "error_code": code,
        "stage": "entitlement_verification",
        "retryable": code == "ENTITLEMENT_VERIFICATION_UNAVAILABLE",
        "message": message,
    }
    if attempts is not None:
        body["attempts"] = attempts
    if request_id and str(request_id) != "none":
        body["request_id"] = str(request_id)[:160]
    return JSONResponse(body, status_code=status_code)


def check_entitlement(
    authorization: str,
    *,
    hub: str,
    feature: str,
    timeout_seconds: float | None = None,
    request_id: str | None = None,
) -> tuple[dict | None, JSONResponse | None]:
    """Return a verified central entitlement or a safe, structured HTTP error."""
    token = str(authorization or "").strip()
    trace_id = str(request_id or "").strip()[:160] or "none"
    if not token.startswith("Bearer ") or not token[7:].strip():
        return None, _verification_error(
            "ENTITLEMENT_AUTHENTICATION_REQUIRED",
            "Sign in with a valid RevelaCode session before using this capability.",
            legacy_code="premium_login_required",
            status_code=401,
            request_id=trace_id,
        )

    # Read the environment at call time as well as the imported default. This
    # keeps deployment configuration explicit and makes diagnostics predictable.
    base = str(os.getenv("REVELACODE_BACKEND_URL") or REVELACODE_BACKEND_URL or "").strip().rstrip("/")
    parsed = urlsplit(base)
    if (
        parsed.scheme not in {"https", "http"}
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
        or (parsed.scheme != "https" and parsed.hostname not in {"localhost", "127.0.0.1"})
    ):
        logger.error("Entitlement verification failed: invalid backend URL | hub=%s feature=%s request_id=%s", hub, feature, trace_id)
        return None, _verification_error(
            "ENTITLEMENT_VERIFICATION_UNAVAILABLE",
            "Premium access could not be verified because the entitlement gateway is not configured correctly.",
            legacy_code="revenue_gateway_not_configured",
            request_id=trace_id,
        )

    configured_timeout = (
        timeout_seconds
        if timeout_seconds is not None
        else _bounded_float_env("REVELAAI_ENTITLEMENT_TIMEOUT_SECONDS", _TIMEOUT_SECONDS, 0.5, 15.0)
    )
    timeout = max(0.25, min(15.0, float(configured_timeout)))
    max_retries = _bounded_int_env("REVELAAI_ENTITLEMENT_MAX_RETRIES", 2, 0, 3)
    backoff = _bounded_float_env("REVELAAI_ENTITLEMENT_RETRY_BACKOFF_SECONDS", 0.25, 0.05, 1.5)
    max_attempts = max_retries + 1
    started = time.monotonic()
    last_status: int | None = None
    last_error: str | None = None
    response = None

    for attempt in range(1, max_attempts + 1):
        try:
            response = requests.get(
                f"{base}/api/revenue/entitlements",
                params={"hub": hub, "feature": feature},
                headers={"Authorization": token, "Accept": "application/json"},
                timeout=timeout,
                allow_redirects=False,
                proxies={"http": "", "https": ""},
            )
            last_status = int(response.status_code)
            if last_status in _TRANSIENT_HTTP_STATUSES and attempt < max_attempts:
                retry_after = 0.0
                try:
                    retry_after = float(getattr(response, "headers", {}).get("Retry-After", 0) or 0)
                except (TypeError, ValueError):
                    retry_after = 0.0
                delay = min(1.5, max(backoff * (2 ** (attempt - 1)), retry_after))
                logger.warning(
                    "Entitlement gateway transient response; retrying | hub=%s feature=%s status=%s attempt=%s/%s request_id=%s",
                    hub, feature, last_status, attempt, max_attempts, trace_id,
                )
                time.sleep(delay)
                continue
            break
        except requests.RequestException as exc:
            last_error = type(exc).__name__
            if attempt < max_attempts:
                logger.warning(
                    "Entitlement gateway request failed; retrying | hub=%s feature=%s error=%s attempt=%s/%s request_id=%s",
                    hub, feature, last_error, attempt, max_attempts, trace_id,
                )
                time.sleep(min(1.5, backoff * (2 ** (attempt - 1))))
                continue
            response = None
            break

    elapsed_ms = int((time.monotonic() - started) * 1000)
    if response is None:
        logger.error(
            "Entitlement verification unavailable after retries | hub=%s feature=%s attempts=%s elapsed_ms=%s error=%s request_id=%s",
            hub, feature, max_attempts, elapsed_ms, last_error or "request_failed", trace_id,
        )
        return None, _verification_error(
            "ENTITLEMENT_VERIFICATION_UNAVAILABLE",
            "Premium access could not be verified after retrying the entitlement service. No protected operation was started.",
            legacy_code="revenue_entitlement_unavailable",
            attempts=max_attempts,
            request_id=trace_id,
        )

    if 300 <= last_status < 400:
        logger.error("Entitlement gateway redirect rejected | hub=%s feature=%s status=%s request_id=%s", hub, feature, last_status, trace_id)
        return None, _verification_error(
            "ENTITLEMENT_VERIFICATION_UNAVAILABLE",
            "The entitlement gateway returned an unexpected redirect. No protected operation was started.",
            legacy_code="revenue_redirect_rejected",
            attempts=attempt,
            request_id=trace_id,
        )
    if last_status in {401, 403}:
        return None, _verification_error(
            "ENTITLEMENT_AUTHENTICATION_FAILED",
            "RevelaCode could not authenticate this session for entitlement verification.",
            legacy_code="premium_authentication_required",
            status_code=last_status,
            attempts=attempt,
            request_id=trace_id,
        )
    if last_status != 200:
        logger.error(
            "Entitlement gateway unavailable | hub=%s feature=%s status=%s attempts=%s elapsed_ms=%s request_id=%s",
            hub, feature, last_status, attempt, elapsed_ms, trace_id,
        )
        return None, _verification_error(
            "ENTITLEMENT_VERIFICATION_UNAVAILABLE",
            "Premium access could not be verified. No protected operation was started.",
            legacy_code="revenue_entitlement_unavailable",
            attempts=attempt,
            request_id=trace_id,
        )

    try:
        payload = response.json()
    except (ValueError, TypeError):
        payload = None
    if not isinstance(payload, dict) or payload.get("success") is not True or type(payload.get("allowed")) is not bool:
        logger.error("Entitlement gateway returned an invalid contract | hub=%s feature=%s request_id=%s", hub, feature, trace_id)
        return None, _verification_error(
            "ENTITLEMENT_VERIFICATION_UNAVAILABLE",
            "The entitlement gateway returned an invalid response. No protected operation was started.",
            legacy_code="invalid_revenue_entitlement_response",
            attempts=attempt,
            request_id=trace_id,
        )

    if payload["allowed"] is not True:
        logger.info("Entitlement denied | hub=%s feature=%s tier=%s request_id=%s", hub, feature, payload.get("tier", "free"), trace_id)
        feature_labels = {
            "image_generation": "image generation",
            "document_analysis": "document analysis",
            "voice_generation": "voice generation",
            "long_memory": "persistent memory",
            "vision_analysis": "Live Vision analysis",
            "automation": "advanced AI tools",
            "advanced_ai": "advanced AI workspace capabilities",
        }
        hub_label = "RevelaAI" if hub == "smart_ai" else hub.replace("_", " ").title()
        feature_label = feature_labels.get(feature, "this premium capability")
        return None, JSONResponse(
            {
                "status": "error",
                "code": "premium_entitlement_required",
                "error_code": "ENTITLEMENT_DENIED",
                "stage": "entitlement_verification",
                "request_id": trace_id if trace_id != "none" else None,
                "retryable": False,
                "message": f"Start your one-time 30-day {hub_label} trial or subscribe to enable {feature_label}.",
                "entitlement": {
                    "hub": hub,
                    "feature": feature,
                    "allowed": False,
                    "tier": payload.get("tier", "free"),
                    "trial_status": payload.get("trial_status", "not_started"),
                    "premium_access": payload.get("premium_access", False),
                },
            },
            status_code=402,
        )

    logger.info(
        "Entitlement verified | hub=%s feature=%s tier=%s attempts=%s elapsed_ms=%s request_id=%s",
        hub, feature, payload.get("tier", "unknown"), attempt, elapsed_ms, trace_id,
    )
    return payload, None
