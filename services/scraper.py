from __future__ import annotations

"""RevelaAI live web research provider.

The research subsystem supports:
- live/current web searches
- short-lived caching
- SerpAPI when configured
- Wikipedia + DuckDuckGo fallback
- source-page enrichment
- explicit runtime capability/status metadata
- realtime-query detection for freshness-sensitive requests

Important:
A connected research runtime is different from whether a particular
request actually required web research or whether that request returned
usable sources.
"""

import hashlib
import json
import logging
import os
import re
import socket
import threading
import time
import urllib.robotparser
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote, quote_plus, urljoin, urlparse

import requests
from bs4 import BeautifulSoup
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
import ipaddress

LOGGER = logging.getLogger(__name__)

SERPAPI_ENDPOINT = "https://serpapi.com/search"

USER_AGENT = os.getenv(
    "REVELAAI_WEB_USER_AGENT",
    "RevelaAI/2.0 (+live research)",
)

TIMEOUT = max(4, int(os.getenv("REVELAAI_WEB_TIMEOUT", "12")))

RESULT_LIMIT = max(
    1,
    min(int(os.getenv("REVELAAI_WEB_RESULTS", "5")), 10),
)

ENRICH_LIMIT = max(
    0,
    min(int(os.getenv("REVELAAI_WEB_ENRICH_RESULTS", "3")), 5),
)

MAX_CONTENT_CHARS = max(
    1200,
    int(os.getenv("REVELAAI_WEB_MAX_CHARS", "7000")),
)

MAX_FETCH_BYTES = max(
    32_768,
    min(int(os.getenv("REVELAAI_WEB_MAX_BYTES", str(2 * 1024 * 1024))), 8 * 1024 * 1024),
)
MAX_REDIRECTS = max(0, min(int(os.getenv("REVELAAI_WEB_MAX_REDIRECTS", "4")), 8))
ROBOTS_CACHE_TTL = max(60, min(int(os.getenv("REVELAAI_ROBOTS_CACHE_TTL", "21600")), 86400))
_ROBOTS_CACHE: dict[str, tuple[float, bool]] = {}

NORMAL_TTL = max(
    0,
    int(os.getenv("REVELAAI_WEB_CACHE_TTL", "900")),
)

REALTIME_TTL = max(
    0,
    int(os.getenv("REVELAAI_WEB_REALTIME_TTL", "60")),
)

CACHE_FILE = Path(
    os.getenv(
        "REVELAAI_WEB_CACHE_FILE",
        "/tmp/revelaai_web_cache.json",
    )
)

# Explicit freshness-sensitive language.
# These terms are intentionally broader than "latest"/"today".
_REALTIME_TERMS = (
    "latest",
    "newest",
    "recent",
    "recently",
    "today",
    "tonight",
    "yesterday",
    "tomorrow",
    "current",
    "currently",
    "now",
    "this week",
    "this month",
    "this year",
    "breaking",
    "live",
    "real-time",
    "real time",
    "realtime",
    "live information",
    "live data",
    "real-time information",
    "real-time data",
    "up to date",
    "up-to-date",
    "as of today",
    "as of now",
    "right now",
    "at the moment",
)

_NEWS_TERMS = (
    "news",
    "breaking",
    "headline",
    "headlines",
    "latest news",
    "today's news",
)

_SKIP_ENRICH = {
    "youtube.com",
    "youtu.be",
    "facebook.com",
    "instagram.com",
    "tiktok.com",
    "x.com",
    "twitter.com",
}

_CACHE: dict[str, dict] = {}

_LOCK = threading.RLock()
_THREAD_LOCAL = threading.local()


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso() -> str:
    return _now().isoformat()


def _parse_iso(value: Any) -> datetime | None:
    try:
        text = str(value or "").strip().replace("Z", "+00:00")

        if not text:
            return None

        result = datetime.fromisoformat(text)

        if result.tzinfo is None:
            return result.replace(tzinfo=timezone.utc)

        return result
    except (TypeError, ValueError):
        return None


def _load_cache() -> dict[str, dict]:
    global _CACHE

    with _LOCK:
        if _CACHE:
            return _CACHE

        try:
            if CACHE_FILE.exists():
                data = json.loads(
                    CACHE_FILE.read_text(encoding="utf-8")
                )

                _CACHE = data if isinstance(data, dict) else {}

        except Exception as exc:
            LOGGER.warning("Web cache load failed: %s", exc)
            _CACHE = {}

        return _CACHE


def _save_cache() -> None:
    with _LOCK:
        try:
            CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)

            tmp = CACHE_FILE.with_suffix(
                CACHE_FILE.suffix + ".tmp"
            )

            tmp.write_text(
                json.dumps(
                    _CACHE,
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )

            tmp.replace(CACHE_FILE)

        except Exception as exc:
            LOGGER.warning(
                "Web cache save failed: %s",
                exc,
            )


def _cache_key(query: str, news: bool) -> str:
    raw = (
        f"{query.strip().lower()}|"
        f"{'news' if news else 'web'}"
    )

    return hashlib.sha256(
        raw.encode("utf-8")
    ).hexdigest()


def _cache_get(
    key: str,
    ttl: int,
) -> dict | None:
    if ttl <= 0:
        return None

    item = _load_cache().get(key)

    if not isinstance(item, dict):
        return None

    retrieved_at = _parse_iso(
        item.get("retrieved_at")
    )

    if not retrieved_at:
        return None

    age_seconds = (
        _now() - retrieved_at
    ).total_seconds()

    if age_seconds > ttl:
        return None

    payload = item.get("payload")

    return payload if isinstance(payload, dict) else None


def _cache_set(
    key: str,
    payload: dict,
) -> None:
    with _LOCK:
        _load_cache()[key] = {
            "retrieved_at": payload.get(
                "retrieved_at",
                _iso(),
            ),
            "payload": payload,
        }

        _save_cache()


def _session() -> requests.Session:
    """
    One requests Session per worker thread.

    This preserves connection pooling without sharing a Session
    across concurrent enrichment threads.
    """
    session = getattr(
        _THREAD_LOCAL,
        "session",
        None,
    )

    if session is not None:
        return session

    session = requests.Session()

    retry = Retry(
        total=2,
        connect=2,
        read=2,
        backoff_factor=0.35,
        status_forcelist=[
            429,
            500,
            502,
            503,
            504,
        ],
        allowed_methods=frozenset({"GET"}),
        raise_on_status=False,
    )

    adapter = HTTPAdapter(
        max_retries=retry,
        pool_connections=10,
        pool_maxsize=10,
    )

    session.mount(
        "https://",
        adapter,
    )

    session.mount(
        "http://",
        adapter,
    )

    session.headers.update(
        {
            "User-Agent": USER_AGENT,
            "Accept": (
                "text/html,"
                "application/xhtml+xml,"
                "application/xml;q=0.9,"
                "*/*;q=0.8"
            ),
            "Accept-Language": "en-US,en;q=0.8",
            "Cache-Control": "no-cache",
        }
    )

    _THREAD_LOCAL.session = session

    return session


def normalize_query(query: str) -> str:
    return re.sub(
        r"\s+",
        " ",
        str(query or "").strip(),
    )


def _contains_phrase(
    text: str,
    phrase: str,
) -> bool:
    """
    Match complete words/phrases where possible.

    This prevents simple substring false positives such as:
    "live" matching a larger unrelated token.
    """
    normalized_text = normalize_query(text).lower()
    normalized_phrase = normalize_query(phrase).lower()

    if not normalized_phrase:
        return False

    if " " in normalized_phrase or "-" in normalized_phrase:
        return normalized_phrase in normalized_text

    pattern = rf"\b{re.escape(normalized_phrase)}\b"

    return bool(
        re.search(
            pattern,
            normalized_text,
            flags=re.IGNORECASE,
        )
    )


def is_realtime_query(query: str) -> bool:
    text = normalize_query(query)

    return any(
        _contains_phrase(text, term)
        for term in _REALTIME_TERMS
    )


def is_news_query(query: str) -> bool:
    text = normalize_query(query)

    return any(
        _contains_phrase(text, term)
        for term in _NEWS_TERMS
    )


def clean_text(text: Any) -> str:
    value = str(text or "")

    # Remove common bracket-style citation markers such as [1], [25].
    value = re.sub(
        r"\[\d{1,4}\]",
        "",
        value,
    )

    return re.sub(
        r"\s+",
        " ",
        value,
    ).strip()


def fetch(
    url: str,
    timeout: int | None = None,
) -> str:
    target = str(url or "").strip()

    if not target:
        return ""
    if not _robots_allowed(target):
        LOGGER.info("Live fetch skipped by robots policy | host=%s", urlparse(target).hostname)
        return ""

    try:
        response = _safe_public_fetch(
            target,
            timeout=timeout,
            allowed_content_types=(
                "text/html", "application/xhtml+xml", "application/xml",
                "text/xml", "text/plain", "application/json",
                "application/ld+json", "application/rss+xml", "application/atom+xml",
            ),
        )
        try:
            return response.text
        finally:
            response.close()

    except (requests.RequestException, ValueError) as exc:
        LOGGER.info(
            "Live fetch failed for %s: %s",
            target,
            exc,
        )
        return ""

# =========================================================
# DIRECT URL RETRIEVAL
# =========================================================

_DIRECT_URL_PATTERN = re.compile(
    r"https?://[^\s<>\[\]\"']+",
    re.IGNORECASE,
)

DIRECT_URL_MAX_CHARS = max(
    1200,
    int(
        os.getenv(
            "REVELAAI_DIRECT_URL_MAX_CHARS",
            "12000",
        )
    ),
)


def extract_urls(
    text: str,
) -> list[str]:
    """
    Extract explicit HTTP/HTTPS URLs supplied by the user.
    """

    value = str(
        text or ""
    ).strip()

    if not value:
        return []

    matches = (
        _DIRECT_URL_PATTERN.findall(
            value
        )
    )

    urls: list[str] = []

    for raw in matches:

        url = raw.rstrip(
            ".,;:!?)]}>"
        ).strip()

        if not url:
            continue

        parsed = urlparse(
            url
        )

        if parsed.scheme not in {
            "http",
            "https",
        }:
            continue

        if not parsed.netloc:
            continue

        if url not in urls:
            urls.append(url)

    return urls[:10]


def _is_safe_public_url(
    url: str,
) -> tuple[bool, str | None]:
    """
    Basic SSRF protection for direct URL retrieval.

    Direct user URLs may only use HTTP/HTTPS and may not
    explicitly target loopback/private/link-local hosts.
    """

    try:

        parsed = urlparse(
            str(url or "").strip()
        )

        if parsed.scheme not in {
            "http",
            "https",
        }:
            return (
                False,
                "unsupported_url_scheme",
            )

        if not parsed.hostname:
            return (
                False,
                "missing_hostname",
            )
        try:
            if parsed.port not in (None, 80, 443):
                return (False, "non_standard_port_not_allowed")
        except ValueError:
            return (False, "invalid_port")

        hostname = (
            parsed.hostname
            .strip()
            .lower()
        )

        if (
            parsed.username
            or parsed.password
        ):
            return (
                False,
                "embedded_credentials_not_allowed",
            )

        # Check literal IP addresses.
        try:

            ip = ipaddress.ip_address(
                hostname
            )

            if (
                ip.is_private
                or ip.is_loopback
                or ip.is_link_local
                or ip.is_reserved
                or ip.is_multicast
                or ip.is_unspecified
            ):
                return (
                    False,
                    "private_or_reserved_address",
                )

        except ValueError:
            # Hostnames are resolved and every returned address must be globally
            # routable. This rejects private DNS answers as well as literal IPs.
            try:
                addresses = {
                    ipaddress.ip_address(info[4][0].split("%", 1)[0])
                    for info in socket.getaddrinfo(hostname, None, type=socket.SOCK_STREAM)
                }
            except (OSError, ValueError, IndexError):
                return (False, "hostname_resolution_failed")
            if not addresses or any(not address.is_global for address in addresses):
                return (False, "hostname_resolves_to_non_public_address")

        blocked_hosts = {
            "localhost",
            "localhost.localdomain",
            "ip6-localhost",
            "ip6-loopback",
        }

        if hostname in blocked_hosts:
            return (
                False,
                "localhost_not_allowed",
            )

        if hostname.endswith((".localhost", ".local", ".internal", ".test")):
            return (False, "non_public_hostname")
        return (
            True,
            None,
        )

    except Exception:
        return (
            False,
            "invalid_url",
        )


def _safe_public_fetch(
    url: str,
    *,
    timeout: int | None = None,
    max_bytes: int | None = None,
    allowed_content_types: tuple[str, ...] | None = None,
) -> requests.Response:
    """Fetch a public URL with DNS/redirect checks, a byte ceiling and MIME checks."""
    target = str(url or "").strip()
    byte_limit = max_bytes or MAX_FETCH_BYTES
    for redirect_count in range(MAX_REDIRECTS + 1):
        safe, reason = _is_safe_public_url(target)
        if not safe:
            raise ValueError(f"unsafe_url:{reason}")
        response = _session().get(
            target,
            timeout=timeout or TIMEOUT,
            allow_redirects=False,
            stream=True,
        )
        if response.status_code in {301, 302, 303, 307, 308}:
            location = str(response.headers.get("Location") or "").strip()
            response.close()
            if not location or redirect_count >= MAX_REDIRECTS:
                raise ValueError("redirect_limit_or_missing_location")
            target = urljoin(target, location)
            continue
        if response.status_code >= 400:
            status = response.status_code
            response.close()
            raise requests.HTTPError(f"HTTP {status} while fetching public source", response=response)
        content_type = str(response.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
        if allowed_content_types and not any(
            content_type == item or content_type.startswith(item.rstrip("*"))
            for item in allowed_content_types
        ):
            response.close()
            raise ValueError(f"unsupported_content_type:{content_type or 'missing'}")
        declared_size = response.headers.get("Content-Length")
        try:
            if declared_size and int(declared_size) > byte_limit:
                response.close()
                raise ValueError("response_too_large")
        except (TypeError, ValueError):
            if declared_size and str(declared_size).isdigit() and int(declared_size) > byte_limit:
                response.close()
                raise ValueError("response_too_large")
        data = bytearray()
        try:
            for chunk in response.iter_content(chunk_size=16_384):
                if not chunk:
                    continue
                data.extend(chunk)
                if len(data) > byte_limit:
                    response.close()
                    raise ValueError("response_too_large")
        except Exception:
            response.close()
            raise
        response._content = bytes(data)
        response._content_consumed = True
        response.url = target
        return response
    raise ValueError("redirect_limit_exceeded")


def _robots_allowed(url: str) -> bool:
    """Consult and cache the site's robots.txt policy before page extraction."""
    try:
        parsed = urlparse(url)
        origin = f"{parsed.scheme}://{parsed.netloc}"
        now = time.time()
        with _LOCK:
            cached = _ROBOTS_CACHE.get(origin)
            if cached and now - cached[0] <= ROBOTS_CACHE_TTL:
                return cached[1]
        robots_url = origin + "/robots.txt"
        try:
            response = _safe_public_fetch(
                robots_url,
                timeout=5,
                max_bytes=128_000,
                allowed_content_types=("text/plain", "application/octet-stream"),
            )
            lines = response.text.splitlines()
            response.close()
            parser = urllib.robotparser.RobotFileParser()
            parser.set_url(robots_url)
            parser.parse(lines)
            allowed = bool(parser.can_fetch(USER_AGENT, url))
        except requests.HTTPError as exc:
            status = getattr(getattr(exc, "response", None), "status_code", None)
            # A missing robots file is permitted; forbidden/unreachable policy
            # endpoints fail closed rather than bypassing an access restriction.
            allowed = status == 404
        except Exception:
            allowed = False
        with _LOCK:
            _ROBOTS_CACHE[origin] = (now, allowed)
        return allowed
    except Exception:
        return False


def _render_javascript_page(url: str) -> str:
    """Optional Playwright extraction for public JS pages; disabled unless explicitly enabled."""
    if str(os.getenv("REVELAAI_PLAYWRIGHT_ENABLED", "")).strip().lower() not in {"1", "true", "yes", "on"}:
        return ""
    safe, _reason = _is_safe_public_url(url)
    if not safe or not _robots_allowed(url):
        return ""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        LOGGER.info("Playwright extraction requested but playwright is not installed")
        return ""
    browser = None
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            context = browser.new_context(
                user_agent=USER_AGENT,
                java_script_enabled=True,
                accept_downloads=False,
            )
            page = context.new_page()
            def guard_route(route):
                request_url = route.request.url
                parsed = urlparse(request_url)
                if parsed.scheme not in {"http", "https"}:
                    route.abort()
                    return
                allowed, _ = _is_safe_public_url(request_url)
                if allowed:
                    route.continue_()
                else:
                    route.abort()
            page.route("**/*", guard_route)
            page.goto(url, wait_until="domcontentloaded", timeout=15_000)
            page.wait_for_timeout(900)
            html = page.content()
            context.close()
            return html[:MAX_FETCH_BYTES]
    except Exception as exc:
        LOGGER.info("JavaScript page extraction failed | error_type=%s", type(exc).__name__)
        return ""
    finally:
        try:
            if browser:
                browser.close()
        except Exception:
            pass


def _extract_direct_response_content(
    response: requests.Response,
    url: str,
) -> dict[str, Any]:
    """
    Normalize HTML, JSON, and plain-text direct URL
    responses into one source structure.
    """

    content_type = (
        response.headers.get(
            "Content-Type",
            "",
        )
        or ""
    ).lower()

    raw_text = (
        response.text
        or ""
    ).strip()

    # -----------------------------------------------------
    # JSON
    # -----------------------------------------------------

    looks_like_json = (
        "json" in content_type
        or raw_text.startswith("{")
        or raw_text.startswith("[")
    )

    if looks_like_json:

        try:

            payload = response.json()

            if isinstance(
                payload,
                dict,
            ):

                data = payload

                nested = payload.get(
                    "data"
                )

                if isinstance(
                    nested,
                    dict,
                ):
                    data = nested

                content = str(
                    data.get(
                        "content",
                        "",
                    )
                    or data.get(
                        "text",
                        "",
                    )
                    or data.get(
                        "full_text",
                        "",
                    )
                    or data.get(
                        "description",
                        "",
                    )
                    or ""
                ).strip()

                title = str(
                    data.get(
                        "title",
                        "",
                    )
                    or data.get(
                        "name",
                        "",
                    )
                    or payload.get(
                        "type",
                        "",
                    )
                    or ""
                ).strip()

                if content:

                    return {
                        "title": title,
                        "description": "",
                        "content": content[
                            :DIRECT_URL_MAX_CHARS
                        ],
                        "url": url,
                        "canonical_url": str(data.get("url") or payload.get("url") or url),
                        "published": data.get("datePublished") or data.get("published") or payload.get("datePublished"),
                        "published_at": data.get("datePublished") or data.get("published") or payload.get("datePublished"),
                        "updated_at": data.get("dateModified") or data.get("updated") or payload.get("dateModified"),
                        "author": data.get("author"),
                        "publisher": data.get("publisher") or data.get("source"),
                        "retrieved": True,
                        "provider": "direct_url",
                        "content_type": (
                            content_type
                        ),
                    }

        except Exception as exc:

            LOGGER.info(
                "Direct JSON parsing failed for %s: %s",
                url,
                exc,
            )

    # -----------------------------------------------------
    # HTML
    # -----------------------------------------------------

    if (
        "html" in content_type
        or "<html" in raw_text[:500].lower()
        or "<!doctype" in raw_text[:500].lower()
    ):

        page = extract_page(
            url,
            raw_text,
        )

        return {
            "title": page.get(
                "title",
                "",
            ),
            "description": page.get(
                "description",
                "",
            ),
            "content": str(
                page.get(
                    "content",
                    "",
                )
                or ""
            )[
                :DIRECT_URL_MAX_CHARS
            ],
            "url": url,
            "canonical_url": page.get("canonical_url") or url,
            "published": page.get("published"),
            "published_at": page.get("published_at"),
            "updated_at": page.get("updated_at"),
            "author": page.get("author"),
            "publisher": page.get("publisher"),
            "headings": page.get("headings") or [],
            "retrieved": bool(
                page.get(
                    "content",
                    "",
                )
                or page.get(
                    "description",
                    "",
                )
            ),
            "provider": "direct_url",
            "content_type": content_type,
        }

    # -----------------------------------------------------
    # PLAIN TEXT / OTHER TEXT
    # -----------------------------------------------------

    clean = clean_text(
        raw_text
    )

    return {
        "title": "",
        "description": "",
        "content": clean[
            :DIRECT_URL_MAX_CHARS
        ],
        "url": url,
        "retrieved": bool(
            clean
        ),
        "provider": "direct_url",
        "content_type": content_type,
    }


def fetch_url_source(
    url: str,
    timeout: int | None = None,
) -> dict[str, Any]:
    """
    Fetch a single user-provided public URL.

    This supports:
        - JSON APIs
        - HTML pages
        - plain text
    """

    target = str(
        url or ""
    ).strip()

    if not target:

        return {
            "url": target,
            "retrieved": False,
            "provider": "direct_url",
            "error": {
                "code": "empty_url",
                "message": "URL is empty.",
            },
        }

    safe, reason = (
        _is_safe_public_url(
            target
        )
    )

    if not safe:

        return {
            "url": target,
            "retrieved": False,
            "provider": "direct_url",
            "error": {
                "code": "unsafe_url",
                "message": reason,
            },
        }

    if not _robots_allowed(target):
        return {
            "url": target,
            "retrieved": False,
            "provider": "direct_url",
            "error": {
                "code": "robots_disallowed",
                "message": "The target site's robots.txt does not permit retrieval.",
            },
        }

    try:

        response = _safe_public_fetch(
            target,
            timeout=timeout,
            allowed_content_types=(
                "text/html", "application/xhtml+xml", "application/xml",
                "text/xml", "text/plain", "application/json",
                "application/ld+json", "application/rss+xml", "application/atom+xml",
            ),
        )
        try:
            result = _extract_direct_response_content(response, response.url or target)
        finally:
            response.close()

        result[
            "retrieved_at"
        ] = _iso()

        result[
            "status_code"
        ] = response.status_code

        result[
            "final_url"
        ] = response.url

        return result

    except (requests.RequestException, ValueError) as exc:

        LOGGER.info(
            "Direct URL retrieval failed for %s: %s",
            target,
            type(exc).__name__,
        )

        return {
            "url": target,
            "retrieved": False,
            "provider": "direct_url",
            "retrieved_at": _iso(),
            "error": {
                "code": "direct_url_fetch_failed",
                "message": str(exc),
            },
        }


def fetch_direct_urls(
    urls: list[str],
    limit: int = 5,
) -> dict[str, Any]:
    """
    Retrieve multiple explicit user-provided URLs.
    """

    normalized_urls = []

    for url in urls:

        value = str(
            url or ""
        ).strip()

        if (
            value
            and value not in normalized_urls
        ):

            normalized_urls.append(
                value
            )

        if len(
            normalized_urls
        ) >= limit:

            break

    sources: list[dict] = []
    errors: list[dict] = []

    for url in normalized_urls:

        result = (
            fetch_url_source(
                url
            )
        )

        if result.get(
            "retrieved",
            False,
        ):

            # Retrieval time is provenance only; it is not publication
            # freshness or proof that the page describes a current event.
            result[
                "freshness"
            ] = "not_date_verified"

            sources.append(
                result
            )

        else:

            error = result.get(
                "error"
            )

            if isinstance(
                error,
                dict,
            ):

                errors.append({
                    "url": url,
                    **error,
                })

            else:

                errors.append({
                    "url": url,
                    "code": (
                        "direct_url_unavailable"
                    ),
                    "message": (
                        "The URL could not be retrieved."
                    ),
                })

    return {
        "available": bool(
            sources
        ),

        "runtime_available": True,

        "runtime_status": "connected",

        "status": (
            "active"
            if sources
            else "required_but_unavailable"
        ),

        "provider": "direct_url",

        "query": (
            " ".join(
                normalized_urls
            )
        ),

        "realtime": True,

        "freshness": "live",

        "retrieved_at": _iso(),

        "source_count": len(
            sources
        ),

        "sources": sources,

        "errors": errors,
    }


def extract_paragraphs(
    html: str,
    limit_chars: int = MAX_CONTENT_CHARS,
) -> list[str]:
    if not html:
        return []

    soup = BeautifulSoup(
        html,
        "html.parser",
    )

    for tag in soup(
        [
            "script",
            "style",
            "noscript",
            "svg",
            "nav",
            "footer",
            "header",
            "form",
            "aside",
        ]
    ):
        tag.decompose()

    output: list[str] = []
    total = 0

    content_root = (
        soup.find("article")
        or soup.find("main")
        or soup.find(attrs={"role": re.compile(r"^main$", re.I)})
        or soup.body
        or soup
    )
    for node in content_root.find_all("p"):
        text = clean_text(
            node.get_text(
                " ",
                strip=True,
            )
        )

        if len(text) < 40:
            continue

        lowered = text.lower()

        if any(
            marker in lowered
            for marker in (
                "skip to main content",
                "privacy policy",
                "cookie policy",
                "sign up",
                "log in",
            )
        ):
            continue

        remaining = limit_chars - total

        if remaining <= 0:
            break

        if len(text) > remaining:
            shortened = text[:remaining]

            if " " in shortened:
                shortened = shortened.rsplit(
                    " ",
                    1,
                )[0]

            text = shortened

        if text:
            output.append(text)
            total += len(text)

    return output


def extract_page(
    url: str,
    html: str,
) -> dict:
    """Extract article text and provenance metadata without inferring missing dates."""
    soup = BeautifulSoup(html or "", "html.parser")
    title = clean_text(
        soup.title.get_text(" ", strip=True) if soup.title else ""
    )

    def meta_value(*selectors: tuple[str, str]) -> str:
        for attribute, key in selectors:
            tag = soup.find("meta", attrs={attribute: re.compile(rf"^{re.escape(key)}$", re.I)})
            if tag and tag.get("content"):
                value = clean_text(tag.get("content"))
                if value:
                    return value
        return ""

    description = meta_value(("name", "description"), ("property", "og:description"))
    published_at = meta_value(
        ("property", "article:published_time"), ("property", "og:published_time"),
        ("name", "datePublished"), ("name", "pubdate"), ("name", "publishdate"),
        ("name", "parsely-pub-date"), ("name", "DC.date.issued"),
    )
    updated_at = meta_value(
        ("property", "article:modified_time"), ("property", "og:updated_time"),
        ("name", "dateModified"), ("name", "lastmod"),
    )
    author = meta_value(("name", "author"), ("property", "article:author"), ("name", "byl"))
    publisher = meta_value(("property", "og:site_name"), ("name", "publisher"))
    if not published_at:
        date_tag = (
            soup.find(attrs={"itemprop": re.compile(r"^datePublished$", re.I)})
            or soup.find("time", attrs={"datetime": True})
        )
        if date_tag:
            published_at = clean_text(
                date_tag.get("content") or date_tag.get("datetime")
                or date_tag.get_text(" ", strip=True)
            )
    if not updated_at:
        modified_tag = soup.find(attrs={"itemprop": re.compile(r"^dateModified$", re.I)})
        if modified_tag:
            updated_at = clean_text(
                modified_tag.get("content") or modified_tag.get("datetime")
                or modified_tag.get_text(" ", strip=True)
            )

    jsonld: list[dict[str, Any]] = []
    for script in soup.find_all("script", attrs={"type": re.compile(r"application/ld\+json", re.I)}):
        raw = script.string or script.get_text(" ", strip=True)
        if not raw:
            continue
        try:
            decoded = json.loads(raw)
        except (TypeError, ValueError):
            continue
        stack = decoded if isinstance(decoded, list) else [decoded]
        while stack:
            item = stack.pop(0)
            if not isinstance(item, dict):
                continue
            jsonld.append(item)
            graph = item.get("@graph")
            if isinstance(graph, list):
                stack.extend(graph)
    for item in jsonld:
        item_title = item.get("headline") or item.get("name")
        if item_title and not title:
            title = clean_text(item_title)
        if not published_at:
            published_at = str(item.get("datePublished") or item.get("dateCreated") or "")
        if not updated_at:
            updated_at = str(item.get("dateModified") or "")
        if not author:
            raw_author = item.get("author")
            if isinstance(raw_author, list):
                raw_author = raw_author[0] if raw_author else None
            if isinstance(raw_author, dict):
                author = clean_text(raw_author.get("name") or "")
            elif isinstance(raw_author, str):
                author = clean_text(raw_author)
        if not publisher:
            raw_publisher = item.get("publisher")
            if isinstance(raw_publisher, list):
                raw_publisher = raw_publisher[0] if raw_publisher else None
            if isinstance(raw_publisher, dict):
                publisher = clean_text(raw_publisher.get("name") or "")
            elif isinstance(raw_publisher, str):
                publisher = clean_text(raw_publisher)

    canonical_tag = soup.find("link", attrs={"rel": re.compile(r"\bcanonical\b", re.I)})
    canonical_url = urljoin(url, str(canonical_tag.get("href") or "")) if canonical_tag else url
    content_root = (
        soup.find("article")
        or soup.find("main")
        or soup.find(attrs={"role": re.compile(r"^main$", re.I)})
        or soup.body
        or soup
    )
    headings = [
        clean_text(node.get_text(" ", strip=True))
        for node in content_root.find_all(["h1", "h2", "h3"])
        if clean_text(node.get_text(" ", strip=True))
    ][:30]
    paragraphs = extract_paragraphs(html)
    return {
        "title": title,
        "description": description,
        "content": clean_text(" ".join(paragraphs)),
        "headings": headings,
        "url": url,
        "canonical_url": canonical_url,
        "published": published_at or None,
        "published_at": published_at or None,
        "updated_at": updated_at or None,
        "author": author or None,
        "publisher": publisher or None,
    }


def _serp_key() -> str:
    return (
        os.getenv("SERPAPI_API_KEY")
        or os.getenv("SERPAPI_KEY")
        or ""
    ).strip()


def _search_serpapi(
    query: str,
    limit: int,
    realtime: bool,
) -> dict:
    key = _serp_key()

    if not key:
        return {
            "available": False,
            "provider": "serpapi",
            "sources": [],
            "error": {
                "code": "missing_search_key",
                "message": (
                    "SERPAPI_API_KEY or SERPAPI_KEY "
                    "is not configured."
                ),
            },
        }

    news = is_news_query(query)

    params = {
        "engine": (
            "google_news"
            if news
            else "google"
        ),
        "q": query,
        "api_key": key,
        "hl": str(os.getenv("REVELAAI_SEARCH_LANGUAGE") or "en")[:8],
        "num": limit,
        "no_cache": (
            "true"
            if realtime
            else "false"
        ),
    }

    default_country = str(os.getenv("REVELAAI_DEFAULT_COUNTRY") or "").strip().upper()
    if re.fullmatch(r"[A-Z]{2}", default_country):
        params["gl"] = default_country.lower()

    if news:
        params["so"] = "1"

    try:
        response = _session().get(
            SERPAPI_ENDPOINT,
            params=params,
            timeout=TIMEOUT,
        )

        response.raise_for_status()

        data = response.json()

        if not isinstance(data, dict):
            raise ValueError(
                "Invalid search response"
            )

        if data.get("error"):
            return {
                "available": False,
                "provider": "serpapi",
                "sources": [],
                "error": {
                    "code": "search_provider_error",
                    "message": str(
                        data["error"]
                    ),
                },
            }

        raw = (
            data.get("news_results", [])
            if news
            else data.get(
                "organic_results",
                [],
            )
        )

        sources: list[dict] = []

        for item in (
            raw
            if isinstance(raw, list)
            else []
        ):
            if not isinstance(item, dict):
                continue

            url = str(
                item.get("link")
                or item.get("redirect_link")
                or ""
            ).strip()

            title = clean_text(
                item.get("title")
            )

            snippet = clean_text(
                item.get("snippet")
                or item.get("description")
            )

            if not (
                url
                or title
                or snippet
            ):
                continue

            sources.append(
                {
                    "title": title,
                    "snippet": snippet,
                    "url": url,
                    "source": clean_text(
                        item.get("source")
                    ),
                    "published": clean_text(
                        item.get("date")
                    ),
                    "author": clean_text(
                        item.get("author")
                    ),
                    "provider": "serpapi",
                    "position": item.get(
                        "position"
                    ),
                }
            )

        return {
            "available": bool(sources),
            "provider": "serpapi",
            "sources": sources[:limit],
        }

    except Exception as exc:
        return {
            "available": False,
            "provider": "serpapi",
            "sources": [],
            "error": {
                "code": "search_request_failed",
                "message": str(exc),
            },
        }


def wikipedia_search(query: str) -> str:
    try:
        response = _session().get(
            "https://en.wikipedia.org/w/api.php",
            params={
                "action": "query",
                "list": "search",
                "srsearch": query,
                "format": "json",
                "utf8": "1",
                "srlimit": 1,
            },
            timeout=TIMEOUT,
        )

        response.raise_for_status()

        data = response.json()

        rows = (
            data.get("query", {})
            .get("search", [])
        )

        if not rows:
            return ""

        title = str(
            rows[0].get("title")
            or ""
        ).strip()

        if not title:
            return ""

        return (
            "https://en.wikipedia.org/wiki/"
            + quote(
                title.replace(" ", "_"),
                safe="_()",
            )
        )

    except Exception as exc:
        LOGGER.info(
            "Wikipedia search failed: %s",
            exc,
        )
        return ""


# Backward-compatible public alias.
scrape_wikipedia = wikipedia_search


def duckduckgo_search(
    query: str,
) -> list[str]:
    html = fetch(
        "https://duckduckgo.com/html/?q="
        + quote_plus(query)
    )

    if not html:
        return []

    soup = BeautifulSoup(
        html,
        "html.parser",
    )

    links: list[str] = []

    for anchor in soup.select(".result__a"):
        href = str(
            anchor.get("href")
            or ""
        ).strip()

        if (
            href.startswith("http")
            and href not in links
        ):
            links.append(href)

        if len(links) >= 5:
            break

    return links


def _fallback_search(
    query: str,
    limit: int,
) -> list[dict]:
    sources: list[dict] = []

    wiki = wikipedia_search(query)

    if wiki:
        sources.append(
            {
                "title": "Wikipedia",
                "snippet": "",
                "url": wiki,
                "source": "Wikipedia",
                "published": "",
                "provider": "wikipedia",
            }
        )

    for url in duckduckgo_search(query):
        if url == wiki:
            continue

        sources.append(
            {
                "title": "",
                "snippet": "",
                "url": url,
                "source": "",
                "published": "",
                "provider": "duckduckgo",
            }
        )

        if len(sources) >= limit:
            break

    return sources[:limit]


def _host(url: str) -> str:
    try:
        host = urlparse(url).netloc.lower()

        if host.startswith("www."):
            host = host[4:]

        return host

    except Exception:
        return ""


def _enrich(source: dict) -> dict:
    result = dict(source)

    url = str(
        source.get("url")
        or ""
    ).strip()

    host = _host(url)

    if (
        not url
        or not host
        or host in _SKIP_ENRICH
        or any(
            host.endswith("." + domain)
            for domain in _SKIP_ENRICH
        )
    ):
        result["retrieved"] = False
        return result

    if not _robots_allowed(url):
        result["retrieved"] = False
        result["extraction_status"] = "robots_disallowed"
        return result

    html = fetch(url)
    if not html:
        html = _render_javascript_page(url)
    if not html:
        result["retrieved"] = False
        return result

    try:
        page = extract_page(
            url,
            html,
        )

        result["title"] = (
            result.get("title")
            or page.get("title", "")
        )

        result["snippet"] = (
            result.get("snippet")
            or page.get(
                "description",
                "",
            )
        )

        result["content"] = page.get("content", "")
        for field in ("canonical_url", "published", "published_at", "updated_at", "author", "publisher", "headings"):
            if page.get(field):
                result[field] = page[field]

        result["retrieved"] = bool(result.get("content") or result.get("snippet"))

    except Exception:
        result["retrieved"] = False

    return result


def _rank(
    sources: list[dict],
    query: str,
) -> list[dict]:
    words = {
        word
        for word in re.findall(
            r"\b\w+\b",
            query.lower(),
        )
        if len(word) >= 3
    }

    def score(item: dict) -> float:
        title = str(
            item.get("title")
            or ""
        ).lower()

        snippet = str(
            item.get("snippet")
            or ""
        ).lower()

        content = str(
            item.get("content")
            or ""
        ).lower()

        value = 0.0

        for word in words:
            value += (
                4
                if word in title
                else 0
            )

            value += (
                2
                if word in snippet
                else 0
            )

            value += (
                1
                if word in content
                else 0
            )

        value += (
            0.5
            if item.get("retrieved")
            else 0
        )

        value += (
            0.2
            if item.get("published")
            else 0
        )

        return value

    return sorted(
        sources,
        key=score,
        reverse=True,
    )


class LiveWebResearcher:
    """
    Live research service.

    runtime_available describes whether the research subsystem itself
    is operationally connected.

    available describes whether this particular query returned usable
    sources.
    """

    def search(
        self,
        query: str,
        limit: int = RESULT_LIMIT,
        *,
        realtime: bool | None = None,
        force_refresh: bool = False,
        location: dict | str | None = None,
        country: str | None = None,
        timezone_name: str | None = None,
        time_window: str | None = None,
        depth: str | int | None = None,
    ) -> dict:
        query = normalize_query(query)

        if not query:
            return {
                "available": False,
                "runtime_available": True,
                "runtime_status": "connected",
                "status": "required_but_unavailable",
                "query": "",
                "sources": [],
                "realtime": False,
                "freshness": "none",
                "retrieved_at": _iso(),
                "provider": None,
                "errors": [
                    {
                        "code": "empty_query",
                        "message": (
                            "A search query is required."
                        ),
                    }
                ],
            }

        limit = max(
            1,
            min(int(limit), 10),
        )

        realtime_mode = (
            is_realtime_query(query)
            if realtime is None
            else bool(realtime)
        )

        # Use the multi-provider research orchestrator by default. It reuses
        # this module's extraction methods and the existing cache, but scopes
        # cache entries and result ranking to location and date constraints.
        if str(os.getenv("REVELAAI_DEEP_RESEARCH_ENABLED", "true")).strip().lower() not in {"0", "false", "no", "off"}:
            from services.deep_research import run_deep_research
            return run_deep_research(
                query,
                limit=limit,
                realtime=realtime_mode,
                force_refresh=force_refresh or realtime_mode or bool(time_window),
                location=location,
                country=country,
                timezone_name=timezone_name,
                time_window=time_window,
                depth=depth,
            )

        news = is_news_query(query)

        ttl = (
            REALTIME_TTL
            if realtime_mode
            else NORMAL_TTL
        )

        key = _cache_key(
            query,
            news,
        )

        if not force_refresh:
            cached = _cache_get(
                key,
                ttl,
            )

            if cached is not None:
                cached = dict(cached)

                cached["cache"] = "hit"
                cached["freshness"] = "cached"

                # The runtime remains connected even when
                # this result came from cache.
                cached.setdefault(
                    "runtime_available",
                    True,
                )

                cached.setdefault(
                    "runtime_status",
                    "connected",
                )

                cached["status"] = (
                    "active"
                    if cached.get("available")
                    else "required_but_unavailable"
                )

                return cached

        retrieved_at = _iso()

        result = _search_serpapi(
            query,
            limit,
            realtime_mode,
        )

        errors: list[dict] = []

        if isinstance(
            result.get("error"),
            dict,
        ):
            errors.append(
                result["error"]
            )

        sources = (
            result.get("sources", [])
            if isinstance(
                result.get("sources"),
                list,
            )
            else []
        )

        provider = (
            result.get("provider")
            or None
        )

        # If SerpAPI returned no usable sources,
        # use the fallback stack.
        if not sources:
            fallback = _fallback_search(
                query,
                limit,
            )

            if fallback:
                sources = fallback
                provider = "fallback"

        enrich_n = min(
            ENRICH_LIMIT,
            len(sources),
        )

        enriched: list[dict] = []

        if enrich_n:
            with ThreadPoolExecutor(
                max_workers=enrich_n
            ) as pool:
                futures = [
                    pool.submit(
                        _enrich,
                        source,
                    )
                    for source in sources[
                        :enrich_n
                    ]
                ]

                for future in as_completed(
                    futures
                ):
                    try:
                        enriched.append(
                            future.result()
                        )
                    except Exception as exc:
                        LOGGER.info(
                            "Source enrichment failed: %s",
                            exc,
                        )

            enriched = _rank(
                enriched,
                query,
            )

            seen = {
                x.get("url")
                for x in enriched
            }

            enriched.extend(
                x
                for x in sources[
                    enrich_n:
                ]
                if x.get("url")
                not in seen
            )

        else:
            enriched = sources

        final_sources: list[dict] = []

        for source in enriched[:limit]:
            item = dict(source)

            content = str(
                item.get("content")
                or ""
            )

            item["content"] = content[
                :MAX_CONTENT_CHARS
            ]

            item["retrieved_at"] = (
                retrieved_at
            )

            item["freshness"] = (
                "live"
                if realtime_mode
                else "recent"
            )

            item["source_domain"] = _host(
                str(
                    item.get("url")
                    or ""
                )
            )

            final_sources.append(item)

        available = bool(final_sources)

        if available:
            status = "active"
        else:
            status = (
                "required_but_unavailable"
            )

        payload = {
            "available": available,

            # This is the important distinction for the
            # orchestrator/system prompt.
            "runtime_available": True,
            "runtime_status": "connected",
            "status": status,

            "query": query,
            "realtime": realtime_mode,
            "provider": provider,
            "retrieved_at": retrieved_at,
            "freshness": (
                "live"
                if realtime_mode
                else "recent"
            ),
            "source_count": len(final_sources),
            "sources": final_sources,
            "errors": errors,
            "cache": "miss",
        }

        if final_sources:
            _cache_set(
                key,
                payload,
            )

        return payload

    def scrape_knowledge(
        self,
        query: str,
        limit: int = 5,
    ) -> list[dict]:
        return scrape_knowledge(
            query,
            limit=limit,
        )


_RESEARCHER = LiveWebResearcher()


def scrape_knowledge(
    query: str,
    limit: int = 5,
    *,
    realtime: bool | None = None,
    force_refresh: bool = False,
    location: dict | str | None = None,
    country: str | None = None,
    timezone_name: str | None = None,
    time_window: str | None = None,
    depth: str | int | None = None,
) -> list[dict]:
    result = _RESEARCHER.search(
        query,
        limit=limit,
        realtime=realtime,
        force_refresh=force_refresh,
        location=location,
        country=country,
        timezone_name=timezone_name,
        time_window=time_window,
        depth=depth,
    )

    output: list[dict] = []

    for source in result.get(
        "sources",
        [],
    ):
        output.append(
            {
                "query": query,
                "title": source.get(
                    "title",
                    "",
                ),
                "text": (
                    source.get("content")
                    or source.get(
                        "snippet",
                        "",
                    )
                ),
                "url": source.get(
                    "url",
                    "",
                ),
                "source": source.get(
                    "source",
                    "",
                ),
                "published": source.get(
                    "published",
                    "",
                ),
                "retrieved_at": source.get(
                    "retrieved_at",
                    result.get(
                        "retrieved_at"
                    ),
                ),
                "realtime": result.get(
                    "realtime",
                    False,
                ),
                "freshness": result.get(
                    "freshness",
                    "unknown",
                ),
                "timestamp": time.time(),
            }
        )

    return output


def get_live_research(
    query: str,
    limit: int = 5,
    *,
    realtime: bool | None = None,
    force_refresh: bool = False,
    location: dict | str | None = None,
    country: str | None = None,
    timezone_name: str | None = None,
    time_window: str | None = None,
    depth: str | int | None = None,
) -> dict:
    return _RESEARCHER.search(
        query,
        limit=limit,
        realtime=realtime,
        force_refresh=force_refresh,
        location=location,
        country=country,
        timezone_name=timezone_name,
        time_window=time_window,
        depth=depth,
    )


__all__ = [
    "LiveWebResearcher",
    "get_live_research",
    "scrape_knowledge",
    "fetch",
    "extract_paragraphs",
    "extract_page",
    "scrape_wikipedia",
    "wikipedia_search",
    "duckduckgo_search",
    "normalize_query",
    "is_realtime_query",
    "is_news_query",
    "extract_urls",
    "fetch_url_source",
    "fetch_direct_urls",
]
