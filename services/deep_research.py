"""Geographically aware, multi-provider research orchestration.

This module is the query/planning layer for the existing services.scraper runtime.
It deliberately reuses services.scraper for public-page extraction rather than
introducing a second crawler.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import time
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.parse import quote, urlparse, urlunparse
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import feedparser
import requests

LOG = logging.getLogger("revelaai.deep_research")
REQUEST_TIMEOUT = (4, max(6, int(os.getenv("REVELAAI_RESEARCH_PROVIDER_TIMEOUT", "12"))))
MAX_QUERIES = max(3, min(int(os.getenv("REVELAAI_RESEARCH_MAX_QUERIES", "9")), 10))
MAX_DEEP_QUERIES = max(MAX_QUERIES, min(int(os.getenv("REVELAAI_RESEARCH_MAX_DEEP_QUERIES", "10")), 12))
MAX_WORKERS = max(2, min(int(os.getenv("REVELAAI_RESEARCH_CONCURRENCY", "6")), 12))
MAX_ENRICH = max(1, min(int(os.getenv("REVELAAI_DEEP_RESEARCH_ENRICH_LIMIT", "8")), 12))
MAX_SOURCES = max(5, min(int(os.getenv("REVELAAI_DEEP_RESEARCH_MAX_SOURCES", "18")), 30))
USER_AGENT = os.getenv("REVELAAI_WEB_USER_AGENT", "RevelaAI/3.0 (+public research; contact: support@revelacode.co.ke)")

_PROVIDER_STATE: dict[str, dict[str, Any]] = {}
_PROVIDER_STATE_LOCK = threading.Lock()
_PROVIDER_NEXT_SLOT: dict[str, float] = {}
_PROVIDER_SLOT_LOCK = threading.Lock()


def _wait_for_provider_slot(provider: str) -> None:
    """Apply a bounded per-provider request interval across concurrent workers."""
    try:
        interval = float(os.getenv("REVELAAI_PROVIDER_MIN_INTERVAL", "0.25"))
    except (TypeError, ValueError):
        interval = 0.25
    interval = max(0.0, min(interval, 10.0))
    if interval <= 0:
        return
    with _PROVIDER_SLOT_LOCK:
        now = time.monotonic()
        next_slot = _PROVIDER_NEXT_SLOT.get(provider, now)
        delay = max(0.0, next_slot - now)
        _PROVIDER_NEXT_SLOT[provider] = max(now, next_slot) + interval
    if delay:
        time.sleep(delay)


def _provider_circuit_open(provider: str) -> bool:
    now = time.monotonic()
    with _PROVIDER_STATE_LOCK:
        state = _PROVIDER_STATE.get(provider, {})
        opened_until = float(state.get("opened_until", 0.0) or 0.0)
        if opened_until and opened_until <= now:
            _PROVIDER_STATE[provider] = {"failures": 0, "opened_until": 0.0}
            return False
        return opened_until > now


def _record_provider_result(provider: str, *, success: bool) -> None:
    threshold = max(2, min(int(os.getenv("REVELAAI_PROVIDER_CIRCUIT_FAILURES", "4")), 12))
    cooldown = max(15, min(int(os.getenv("REVELAAI_PROVIDER_CIRCUIT_COOLDOWN", "60")), 600))
    with _PROVIDER_STATE_LOCK:
        state = _PROVIDER_STATE.setdefault(provider, {"failures": 0, "opened_until": 0.0})
        if success:
            state["failures"] = 0
            state["opened_until"] = 0.0
            return
        state["failures"] = int(state.get("failures", 0)) + 1
        if state["failures"] >= threshold:
            state["opened_until"] = time.monotonic() + cooldown


_STOP = {
    "research", "investigate", "search", "find", "look", "look up", "deep", "internet",
    "online", "information", "about", "regarding", "please", "tell", "me", "what",
    "happening", "currently", "current", "latest", "today", "now", "over", "past",
    "last", "hours", "hour", "days", "day", "week", "weeks", "month", "months",
    "the", "a", "an", "is", "are", "was", "were", "in", "on", "at", "for", "of",
    "to", "and", "or", "with", "around", "near", "nearby", "my", "area", "happening",
    "wa", "na", "ya", "katika", "zilizopita", "tafiti", "tafuta", "kuhusu", "kwa", "za",
}
_RELATIVE_LOCATION = re.compile(r"\b(?:around me|near me|nearby|in my area|where i am|my location)\b", re.I)
_GEO_DEPENDENT_QUERY = re.compile(
    r"\b(?:strike|industrial action|walkout|work stoppage|protest|demonstration|"
    r"road closure|traffic|power outage|water outage|internet outage|school closure|"
    r"university staff|public transport disruption|local election|weather alert|"
    r"mgomo|maandamano|umeme kukatika|maji kukatika)\b",
    re.I,
)
_GLOBAL_SCOPE_QUERY = re.compile(r"\b(?:global(?:ly)?|worldwide|international(?:ly)?|across countries)\b", re.I)
_TIME_WINDOW = re.compile(r"\b(?:over\s+the\s+|during\s+the\s+|within\s+the\s+|in\s+the\s+)?(?:last|past|previous)\s+(\d{1,3})\s+(hours?|hrs?|days?|weeks?)\b", re.I)
_SHORT_TIME_WINDOW = re.compile(
    r"\b(?:last|past|previous)\s+(?:(?:a|an|one)\s+)?(hour|day|week|month)\b",
    re.I,
)
_SWAHILI_TIME_WINDOW = re.compile(
    r"\b(?:(\d{1,3})\s*(saa|masaa|siku|wiki|mwezi)|(saa|masaa|siku|wiki|mwezi)\s*(\d{1,3}))\s*(?:zilizopita)?\b",
    re.I,
)
_CUSTOM_DATE_RANGE = re.compile(
    r"(20\d{2}-\d{2}-\d{2})\s*(?:to|through|until|\.\.)\s*(20\d{2}-\d{2}-\d{2})",
    re.I,
)
_COUNTRY_TZ = {
    "KE": "Africa/Nairobi", "TZ": "Africa/Dar_es_Salaam", "UG": "Africa/Kampala",
    "RW": "Africa/Kigali", "ZA": "Africa/Johannesburg", "NG": "Africa/Lagos",
    "GH": "Africa/Accra", "ET": "Africa/Addis_Ababa", "EG": "Africa/Cairo",
    "MA": "Africa/Casablanca", "SN": "Africa/Dakar",
    "GB": "Europe/London", "US": "America/New_York", "CA": "America/Toronto",
    "DE": "Europe/Berlin", "FR": "Europe/Paris", "ES": "Europe/Madrid",
    "IT": "Europe/Rome", "NL": "Europe/Amsterdam", "CH": "Europe/Zurich",
    "SE": "Europe/Stockholm", "NO": "Europe/Oslo", "PT": "Europe/Lisbon",
    "PL": "Europe/Warsaw", "UA": "Europe/Kyiv", "RU": "Europe/Moscow",
    "TR": "Europe/Istanbul",
    "IN": "Asia/Kolkata", "PK": "Asia/Karachi", "BD": "Asia/Dhaka",
    "LK": "Asia/Colombo", "NP": "Asia/Kathmandu", "CN": "Asia/Shanghai",
    "JP": "Asia/Tokyo", "KR": "Asia/Seoul", "SA": "Asia/Riyadh",
    "AE": "Asia/Dubai", "IL": "Asia/Jerusalem", "IR": "Asia/Tehran",
    "ID": "Asia/Jakarta", "TH": "Asia/Bangkok", "VN": "Asia/Ho_Chi_Minh",
    "MY": "Asia/Kuala_Lumpur", "SG": "Asia/Singapore",
    "AU": "Australia/Sydney", "NZ": "Pacific/Auckland",
    "BR": "America/Sao_Paulo", "MX": "America/Mexico_City",
    "AR": "America/Argentina/Buenos_Aires", "CL": "America/Santiago",
    "CO": "America/Bogota", "PE": "America/Lima",
}
_COUNTRY_NAMES = {
    "KE": "Kenya", "TZ": "Tanzania", "UG": "Uganda", "RW": "Rwanda",
    "ZA": "South Africa", "NG": "Nigeria", "GH": "Ghana", "ET": "Ethiopia",
    "EG": "Egypt", "MA": "Morocco", "SN": "Senegal", "GB": "United Kingdom",
    "US": "United States", "CA": "Canada", "DE": "Germany", "FR": "France",
    "ES": "Spain", "IT": "Italy", "NL": "Netherlands", "CH": "Switzerland",
    "SE": "Sweden", "NO": "Norway", "PT": "Portugal", "PL": "Poland",
    "UA": "Ukraine", "RU": "Russia", "TR": "Turkey", "IN": "India",
    "PK": "Pakistan", "BD": "Bangladesh", "LK": "Sri Lanka", "NP": "Nepal",
    "CN": "China", "JP": "Japan", "KR": "South Korea", "SA": "Saudi Arabia",
    "AE": "United Arab Emirates", "IL": "Israel", "IR": "Iran",
    "ID": "Indonesia", "TH": "Thailand", "VN": "Vietnam", "MY": "Malaysia",
    "SG": "Singapore", "AU": "Australia", "NZ": "New Zealand", "BR": "Brazil",
    "MX": "Mexico", "AR": "Argentina", "CL": "Chile", "CO": "Colombia",
    "PE": "Peru",
}
_CITY_COUNTRY = {
    "nairobi": ("KE", "Africa/Nairobi"), "mombasa": ("KE", "Africa/Nairobi"),
    "kisumu": ("KE", "Africa/Nairobi"), "nakuru": ("KE", "Africa/Nairobi"),
    "eldoret": ("KE", "Africa/Nairobi"), "kampala": ("UG", "Africa/Kampala"),
    "entebbe": ("UG", "Africa/Kampala"), "dar es salaam": ("TZ", "Africa/Dar_es_Salaam"),
    "arusha": ("TZ", "Africa/Dar_es_Salaam"), "kigali": ("RW", "Africa/Kigali"),
    "johannesburg": ("ZA", "Africa/Johannesburg"), "cape town": ("ZA", "Africa/Johannesburg"),
    "lagos": ("NG", "Africa/Lagos"), "abuja": ("NG", "Africa/Lagos"),
    "london": ("GB", "Europe/London"), "new york": ("US", "America/New_York"),
    "toronto": ("CA", "America/Toronto"), "delhi": ("IN", "Asia/Kolkata"),
    "tokyo": ("JP", "Asia/Tokyo"), "sydney": ("AU", "Australia/Sydney"),
}

def _now() -> datetime:
    return datetime.now(timezone.utc)

def _valid_timezone(value: Any) -> str:
    candidate = str(value or "").strip()
    if not candidate:
        return ""
    try:
        ZoneInfo(candidate)
        return candidate
    except (ZoneInfoNotFoundError, ValueError):
        return ""

def _country_helpers():
    try:
        from research_global.engine import _country_code, _country_from_query, _region_for_country, resolve_region
        return _country_code, _country_from_query, _region_for_country, resolve_region
    except Exception:
        return (lambda x: str(x or "").upper() if re.fullmatch(r"[A-Za-z]{2}", str(x or "")) else "GLOBAL",
                lambda _x: "", lambda _x: "global", lambda *_x: "global")

def _location_object(value: Any) -> dict[str, Any]:
    if isinstance(value, str) and value.strip():
        parts = [part.strip() for part in value.split(",") if part.strip()]
        code, _country_from_query, _region_for_country, _resolve_region = _country_helpers()
        if len(parts) == 1 and code(parts[0]) != "GLOBAL":
            city, region, resolved_country = "", "", parts[0]
        else:
            city = parts[0] if parts else ""
            region = parts[1] if len(parts) > 2 else ""
            resolved_country = parts[-1] if len(parts) > 1 else ""
        return {
            "label": value.strip()[:240],
            "city": city,
            "region": region,
            "country": resolved_country,
            "source": "request_selection",
            "confidence": "high",
        }
    if not isinstance(value, dict):
        return {}
    allowed = ("label", "city", "locality", "region", "county", "state", "province",
               "country", "country_code", "timezone", "source", "confidence",
               "permission_granted", "latitude", "longitude", "accuracy_m")
    result = {key: value.get(key) for key in allowed if value.get(key) not in (None, "")}
    # API routes may normalize a string location to {label: "..."}; recover
    # its geographic components rather than treating it as display text only.
    if result.get("label") and not any(
        result.get(key) for key in ("city", "locality", "region", "county", "state", "country", "country_code")
    ):
        return _location_object(str(result["label"]))
    return result

def resolve_research_location(
    query: str,
    *,
    location: Any = None,
    country: str | None = None,
    timezone_name: str | None = None,
) -> dict[str, Any]:
    """Resolve scope using explicit query location before user-selected defaults."""
    country_code, country_from_query, region_for_country, _resolve_region = _country_helpers()
    supplied = _location_object(location)
    explicit_country = country_from_query(query)
    explicit_city = ""
    # Prefer a known city match (case-insensitive), which also allows
    # "in the last 24 hours in Mombasa" and lower-case place names.
    for city_name in sorted(_CITY_COUNTRY, key=len, reverse=True):
        if re.search(
            rf"\b(?:in|near|around|within|across)\s+{re.escape(city_name)}\b",
            str(query or ""),
            re.I,
        ):
            explicit_city = city_name
            break
    # Also recognize a known city named directly after a topic phrase, as in
    # Swahili requests where a preposition may not precede the place name.
    if not explicit_city:
        for city_name in sorted(_CITY_COUNTRY, key=len, reverse=True):
            if re.search(rf"\b{re.escape(city_name)}\b", str(query or ""), re.I):
                explicit_city = city_name
                break
    # For other proper-noun places, scan all prepositional matches and skip
    # temporal filler; never treat the first "in the last..." as a city.
    if not explicit_city:
        for match in re.finditer(
            r"\b(?:in|near|around|within|across)\s+([A-Z][A-Za-z.'’\-]*(?:\s+[A-Z][A-Za-z.'’\-]*){0,2})",
            str(query or ""),
        ):
            candidate = match.group(1).strip(" ,.")
            if candidate.casefold() in {"the", "last", "past", "next", "my", "me", "this", "that"}:
                continue
            if country_code(candidate) == "GLOBAL":
                explicit_city = candidate
                break
    if explicit_city:
        explicit_city = explicit_city.title()

    city_key = explicit_city.casefold()
    explicit_city_info = _CITY_COUNTRY.get(city_key)
    saved_city_info = _CITY_COUNTRY.get(
        str(supplied.get("city") or supplied.get("locality") or "").casefold()
    )
    known_city = explicit_city_info or saved_city_info
    authorized_coordinates = None
    if supplied.get("permission_granted") is True and supplied.get("source") == "browser_permission":
        try:
            lat, lon = float(supplied.get("latitude")), float(supplied.get("longitude"))
            if -90 <= lat <= 90 and -180 <= lon <= 180:
                authorized_coordinates = {
                    "latitude": lat,
                    "longitude": lon,
                    "accuracy_m": supplied.get("accuracy_m"),
                }
        except (TypeError, ValueError):
            authorized_coordinates = None
    if explicit_country:
        resolved_country = explicit_country
        source = "explicit_query"
        confidence = "high"
    elif explicit_city_info:
        resolved_country = explicit_city_info[0]
        source = "explicit_query"
        confidence = "high"
    elif supplied.get("country_code") or supplied.get("country"):
        resolved_country = country_code(supplied.get("country_code") or supplied.get("country"))
        source = str(supplied.get("source") or "user_selected")
        confidence = str(supplied.get("confidence") or "high")
    elif authorized_coordinates and not explicit_city:
        resolved_country = "GLOBAL"
        source = "browser_permission"
        confidence = "high"
    elif saved_city_info:
        resolved_country = saved_city_info[0]
        source = str(supplied.get("source") or "user_selected")
        confidence = str(supplied.get("confidence") or "high")
    elif country and country_code(country) != "GLOBAL":
        resolved_country = country_code(country)
        source = "user_selected"
        confidence = "high"
    else:
        configured = str(os.getenv("REVELAAI_DEFAULT_COUNTRY") or "").strip()
        resolved_country = country_code(configured) if configured else "GLOBAL"
        source = "deployment_default" if configured else "unresolved"
        confidence = "low" if configured else "none"

    # Any place named in the current question overrides stale saved location
    # components as a unit, not only its country code.
    explicit_place = bool(explicit_country or explicit_city)
    if explicit_city:
        city = explicit_city
    elif explicit_country:
        city = ""
    else:
        city = str(supplied.get("city") or supplied.get("locality") or "").strip()
    region = "" if explicit_place else str(
        supplied.get("region") or supplied.get("county")
        or supplied.get("state") or supplied.get("province") or ""
    ).strip()
    if explicit_place:
        source = "explicit_query"
        confidence = "high"
    if explicit_country:
        tz = _COUNTRY_TZ.get(resolved_country, "UTC")
    elif known_city:
        tz = known_city[1]
    else:
        tz = _valid_timezone(supplied.get("timezone") or timezone_name) or _COUNTRY_TZ.get(resolved_country, "UTC")
    relative = bool(_RELATIVE_LOCATION.search(str(query or "")))
    geo_dependent = bool(_GEO_DEPENDENT_QUERY.search(str(query or "")))
    explicit_global = bool(_GLOBAL_SCOPE_QUERY.search(str(query or "")))
    coords = authorized_coordinates if not explicit_place else None
    has_geography = bool(city or region or resolved_country != "GLOBAL" or coords)
    needs_location = (relative or (geo_dependent and not explicit_global)) and not has_geography
    return {
        "country": resolved_country,
        "country_name": _COUNTRY_NAMES.get(resolved_country, str(supplied.get("country") or "")),
        "region": region,
        "city": city,
        "label": (
            ", ".join(x for x in (city, region, resolved_country) if x != "GLOBAL")
            if explicit_place else str(
                supplied.get("label")
                or ", ".join(x for x in (city, region, resolved_country) if x != "GLOBAL")
                or (f"{coords['latitude']:.5f}, {coords['longitude']:.5f}" if coords else "")
            )
        )[:240],
        "timezone": tz,
        "coordinates": coords,
        "source": source,
        "confidence": confidence,
        "requires_location": needs_location,
        "region_pack": region_for_country(resolved_country),
    }

def parse_time_window(query: str, explicit: str | None = None, timezone_name: str = "UTC") -> dict[str, Any] | None:
    value = str(explicit or query or "").strip().lower()
    tz_name = _valid_timezone(timezone_name) or "UTC"
    # Explicit YYYY-MM-DD to YYYY-MM-DD ranges are interpreted in the
    # requested research timezone; the inclusive final day ends at 23:59:59.
    date_range = _CUSTOM_DATE_RANGE.search(value)
    if date_range:
        try:
            start_date = datetime.strptime(date_range.group(1), "%Y-%m-%d").date()
            end_date = datetime.strptime(date_range.group(2), "%Y-%m-%d").date()
            if end_date < start_date:
                return None
            local_zone = ZoneInfo(tz_name)
            start_local = datetime.combine(start_date, datetime.min.time(), tzinfo=local_zone)
            end_local = datetime.combine(end_date, datetime.max.time().replace(microsecond=0), tzinfo=local_zone)
            start_utc = start_local.astimezone(timezone.utc)
            end_utc = min(end_local.astimezone(timezone.utc), _now())
            if start_utc > _now() or end_utc < start_utc:
                return None
            return {
                "label": f"{start_date.isoformat()}_to_{end_date.isoformat()}",
                "start": start_utc,
                "end": end_utc,
                "timezone": tz_name,
            }
        except (ValueError, ZoneInfoNotFoundError):
            return None
    hours = None
    short = _SHORT_TIME_WINDOW.search(value)
    if short:
        unit = short.group(1).lower()
        hours = {"hour": 1, "day": 24, "week": 168, "month": 720}[unit]
    if explicit and hours is None:
        m = re.search(r"(\d{1,4})\s*(h|hr|hrs|hour|hours|d|day|days|w|week|weeks)", value)
        if m:
            amount = int(m.group(1))
            unit = m.group(2)
            hours = amount * (24 if unit.startswith("d") else 168 if unit.startswith("w") else 1)
    if hours is None:
        swahili = _SWAHILI_TIME_WINDOW.search(value)
        if swahili:
            amount = int(swahili.group(1) or swahili.group(4))
            unit = (swahili.group(2) or swahili.group(3)).lower()
            hours = amount * (
                24 if unit == "siku" else
                168 if unit == "wiki" else
                720 if unit == "mwezi" else 1
            )
    if hours is None:
        m = _TIME_WINDOW.search(value)
        if m:
            amount = int(m.group(1))
            unit = m.group(2).lower()
            hours = amount * (24 if unit.startswith("day") else 168 if unit.startswith("week") else 1)
    if hours is None and re.search(r"\b(?:past|last)\s+24\s+hours?\b", value):
        hours = 24
    if hours is None and re.search(r"\b(?:today|this morning|tonight)\b", value):
        try:
            local_now = _now().astimezone(ZoneInfo(tz_name))
            local_start = local_now.replace(hour=0, minute=0, second=0, microsecond=0)
            return {"label": "today", "start": local_start.astimezone(timezone.utc),
                    "end": _now(), "timezone": tz_name}
        except (ZoneInfoNotFoundError, ValueError):
            pass
    if hours is None:
        return None
    end = _now()
    return {"label": f"last_{hours}_hours", "start": end - timedelta(hours=hours),
            "end": end, "timezone": tz_name}

def parse_publication_date(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        dt = value
    else:
        text = str(value or "").strip()
        if not text:
            return None
        dt = None
        try:
            dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            try:
                dt = parsedate_to_datetime(text)
            except (TypeError, ValueError, OverflowError):
                for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%d %b %Y", "%B %d, %Y"):
                    try:
                        dt = datetime.strptime(text, fmt)
                        break
                    except ValueError:
                        continue
    if dt is None:
        relative = re.fullmatch(r"\s*(\d+)\s*(minutes?|mins?|hours?|hrs?|days?|weeks?)\s+ago\s*", str(value or ""), re.I)
        if relative:
            amount = int(relative.group(1))
            unit = relative.group(2).lower()
            delta = timedelta(
                minutes=amount if unit.startswith(("minute", "min")) else 0,
                hours=amount if unit.startswith(("hour", "hr")) else 0,
                days=amount if unit.startswith("day") else 0,
                weeks=amount if unit.startswith("week") else 0,
            )
            return (_now() - delta).astimezone(timezone.utc)
        token = str(value or "").strip()
        for fmt in ("%Y%m%dT%H%M%SZ", "%Y%m%dT%H%M%S", "%b %d, %Y", "%B %d, %Y"):
            try:
                dt = datetime.strptime(token, fmt)
                break
            except ValueError:
                continue
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)

def _topic(query: str) -> str:
    text = re.sub(r"https?://\S+", " ", str(query or ""))
    # Normalize common East African Swahili terms to English research concepts
    # while retaining the original wording in the generated query variants.
    for pattern, replacement in (
        (r"\bvyuo\s+vikuu\b", "university"),
        (r"\bchuo\s+kikuu\b", "university"),
        (r"\bwafanyakazi\b", "staff"),
        (r"\bwahadhiri\b", "lecturers"),
        (r"\bmgomo\b", "strike"),
    ):
        text = re.sub(pattern, replacement, text, flags=re.I)
    text = re.sub(
        r"\b(?:(?:\d{1,3})\s*(?:saa|masaa|siku|wiki|mwezi)|(?:saa|masaa|siku|wiki|mwezi)\s*\d{1,3})\s*(?:zilizopita)?\b",
        " ",
        text,
        flags=re.I,
    )
    text = re.sub(r"\b(?:over\s+the\s+|during\s+the\s+|within\s+the\s+)?(?:last|past|previous)\s+\d+\s+(?:hours?|hrs?|days?|weeks?)\b", " ", text, flags=re.I)
    text = re.sub(r"\b(?:research|investigate|search|find|look up|deep research|latest|current|today|now|around me|near me)\b", " ", text, flags=re.I)
    text = re.sub(r"\s+", " ", text).strip(" .?!,:;")
    tokens = re.findall(r"[\wÀ-ÿ'’-]+", text)
    cleaned = [token for token in tokens if token.casefold() not in _STOP and len(token) > 1]
    return " ".join(cleaned)[:180] or str(query or "").strip()[:180]

def build_research_plan(
    query: str,
    location: dict[str, Any],
    time_window: dict[str, Any] | None = None,
    *,
    query_budget: int | None = None,
) -> dict[str, Any]:
    query_budget = max(3, min(int(query_budget or MAX_QUERIES), MAX_DEEP_QUERIES))
    topic = _topic(query)
    country = str(location.get("country") or "GLOBAL")
    country_label = str(location.get("country_name") or country)
    coordinate_label = ""
    if isinstance(location.get("coordinates"), dict):
        coordinate_label = (
            f"{location['coordinates'].get('latitude')}, "
            f"{location['coordinates'].get('longitude')}"
        )
    geo = " ".join(x for x in (location.get("city"), location.get("region"),
                                country_label if country != "GLOBAL" else "",
                                coordinate_label) if x)
    current = bool(time_window or re.search(r"\b(latest|recent|today|now|breaking|strike|happening|current|past \d+ hours?)\b", query, re.I))
    queries: list[str] = []
    def add(value: str):
        value = re.sub(r"\s+", " ", value).strip()
        if value and value.casefold() not in {x.casefold() for x in queries} and len(queries) < query_budget:
            queries.append(value[:250])
    add(f'"{topic}" {geo}'.strip())
    is_strike = bool(re.search(r"\b(strike|industrial action|walkout|work stoppage|labour action|labor action|mgomo)\b", topic, re.I))
    is_university = bool(re.search(
        r"\b(university|universities|college|lecturer|academic staff|non-teaching|wahadhiri)\b|vyuo\s+vikuu|chuo\s+kikuu",
        topic,
        re.I,
    ))
    if is_strike and is_university:
        add(f"university staff strike {geo} latest news".strip())
        add(f"university lecturers academic staff union industrial action {country_label}".strip())
        add(f"non-teaching university workers strike announcement {country_label}".strip())
        add(f"university management official strike update {country_label}".strip())
        add(f"Ministry of Education response university staff strike {country_label}".strip())
        if country in {"KE", "TZ", "UG"}:
            add(f"mgomo wa wafanyakazi wa vyuo vikuu wahadhiri {geo}".strip())
    elif current:
        add(f"{topic} latest news {geo}".strip())
        add(f"{topic} official announcement statement {country_label}".strip())
        add(f"{topic} government institutional update {country_label}".strip())
        add(f"{topic} local reporting {geo}".strip())
    else:
        add(f"{topic} official sources {geo}".strip())
        add(f"{topic} independent analysis {country_label}".strip())

    official_queries = []
    official_domain_pairs = {
        "KE": ("site:*.ac.ke", "site:education.go.ke"),
        "TZ": ("site:*.ac.tz", "site:moe.go.tz"),
        "UG": ("site:*.ac.ug", "site:education.go.ug"),
        "RW": ("site:*.ac.rw", "site:education.gov.rw"),
        "ZA": ("site:*.ac.za", "site:education.gov.za"),
        "NG": ("site:*.edu.ng", "site:education.gov.ng"),
        "GH": ("site:*.edu.gh", "site:ges.gov.gh"),
        "GB": ("site:*.ac.uk", "site:gov.uk"),
        "US": ("site:*.edu", "site:*.gov"),
        "CA": ("site:*.ca", "site:canada.ca"),
        "IN": ("site:*.ac.in", "site:education.gov.in"),
        "AU": ("site:*.edu.au", "site:education.gov.au"),
        "NZ": ("site:*.ac.nz", "site:education.govt.nz"),
        "DE": ("site:*.de", "site:*.bund.de"),
        "FR": ("site:*.fr", "site:*.gouv.fr"),
        "BR": ("site:*.edu.br", "site:*.gov.br"),
    }
    if country != "GLOBAL" and is_university:
        domains = official_domain_pairs.get(country)
        if domains:
            official_queries.extend(f"{domain} {topic}" for domain in domains)
        else:
            official_queries.append(f'site:*.edu {topic} "{country_label}"')
    for value in official_queries:
        add(value)
    return {
        "topic": topic, "queries": queries, "geographical_scope": location,
        "time_window": ({**time_window, "start": time_window["start"].isoformat(),
                         "end": time_window["end"].isoformat()} if time_window else None),
        "research_mode": "current_events" if current else "general",
        "query_budget": query_budget,
        "official_query_count": len(official_queries),
    }

def _country_language(country: str) -> str:
    return "sw" if country in {"KE", "TZ", "UG"} else "en"

def _request(url: str, *, params: dict | None = None, headers: dict | None = None) -> requests.Response:
    """Provider HTTP request with bounded retry and Retry-After support."""
    last: requests.RequestException | None = None
    for attempt in range(3):
        try:
            response = requests.get(
                url,
                params=params,
                headers=headers or {"User-Agent": USER_AGENT},
                timeout=REQUEST_TIMEOUT,
                allow_redirects=True,
            )
            if response.status_code in {429, 500, 502, 503, 504}:
                last = requests.HTTPError(
                    f"HTTP {response.status_code} from research provider",
                    response=response,
                )
                if attempt >= 2:
                    raise last
                retry_after = str(response.headers.get("Retry-After") or "").strip()
                try:
                    delay = float(retry_after)
                except (TypeError, ValueError):
                    delay = 0.35 * (2 ** attempt)
                response.close()
                time.sleep(min(max(delay, 0.1), 2.0))
                continue
            response.raise_for_status()
            return response
        except requests.RequestException as exc:
            last = exc
            response_status = getattr(getattr(exc, "response", None), "status_code", 0)
            retryable = isinstance(exc, requests.Timeout) or response_status == 429 or response_status in {500, 502, 503, 504}
            if attempt >= 2 or not retryable:
                raise
            retry_after = str(getattr(getattr(exc, "response", None), "headers", {}).get("Retry-After") or "").strip()
            try:
                delay = float(retry_after)
            except (TypeError, ValueError):
                delay = 0.35 * (2 ** attempt)
            time.sleep(min(max(delay, 0.1), 2.0))
    raise last or requests.RequestException("provider request failed")


def _post_request(
    url: str,
    *,
    payload: dict[str, Any],
    headers: dict[str, str] | None = None,
) -> requests.Response:
    """POST JSON to a known search API with bounded retries and no redirects."""
    last: requests.RequestException | None = None
    for attempt in range(3):
        response = None
        try:
            response = requests.post(
                url,
                json=payload,
                headers=headers or {"User-Agent": USER_AGENT},
                timeout=REQUEST_TIMEOUT,
                allow_redirects=False,
            )
            if 300 <= response.status_code < 400:
                raise requests.HTTPError(
                    "Unexpected redirect from research provider",
                    response=response,
                )
            if response.status_code in {408, 429, 500, 502, 503, 504}:
                last = requests.HTTPError(
                    f"HTTP {response.status_code} from research provider",
                    response=response,
                )
                if attempt >= 2:
                    raise last
                retry_after = str(response.headers.get("Retry-After") or "").strip()
                try:
                    delay = float(retry_after)
                except (TypeError, ValueError):
                    delay = 0.35 * (2 ** attempt)
                response.close()
                time.sleep(min(max(delay, 0.1), 2.0))
                continue
            response.raise_for_status()
            return response
        except requests.RequestException as exc:
            last = exc
            status = getattr(getattr(exc, "response", None), "status_code", 0)
            retryable = isinstance(exc, requests.Timeout) or status in {408, 429, 500, 502, 503, 504}
            if attempt >= 2 or not retryable:
                raise
            retry_after = str(
                getattr(getattr(exc, "response", None), "headers", {}).get("Retry-After") or ""
            ).strip()
            try:
                delay = float(retry_after)
            except (TypeError, ValueError):
                delay = 0.35 * (2 ** attempt)
            if response is not None:
                response.close()
            time.sleep(min(max(delay, 0.1), 2.0))
    raise last or requests.RequestException("provider request failed")


def _source(title: Any, url: Any, snippet: Any, provider: str, publisher: Any = "",
            published: Any = None, updated: Any = None, author: Any = None,
            country: str = "GLOBAL", language: str = "en", source_type: str = "",
            discovered: Any = None) -> dict[str, Any] | None:
    link = str(url or "").strip()
    if not link.startswith(("https://", "http://")):
        return None
    return {
        "title": re.sub(r"\s+", " ", str(title or "")).strip()[:500],
        "url": link[:2000], "snippet": re.sub(r"\s+", " ", str(snippet or "")).strip()[:2000],
        "source": str(publisher or "").strip()[:160], "provider": provider,
        "published": str(published or "")[:160], "published_at": str(published or "")[:160] or None,
        "updated_at": str(updated or "")[:160] or None, "author": str(author or "")[:160] or None,
        "discovered_at": str(discovered or "")[:160] or None,
        "country": country or "GLOBAL", "language": language or "en", "source_type": source_type or "",
    }


def _tavily(
    query: str,
    country: str,
    news: bool,
    limit: int,
    freshness: str,
    time_window: dict[str, Any] | None = None,
    lang: str = "en",
) -> list[dict]:
    """Search Tavily using the free-credit-conscious basic depth by default."""
    key = str(os.getenv("TAVILY_API_KEY") or "").strip()
    if not key:
        return []

    payload: dict[str, Any] = {
        "query": query,
        "search_depth": str(os.getenv("TAVILY_SEARCH_DEPTH") or "basic").strip().lower(),
        "max_results": max(1, min(int(limit), 20)),
        "topic": "news" if news else "general",
        "include_answer": False,
        "include_raw_content": False,
        "include_published_date": True,
        "filter_by_published_date": False,
        "include_usage": True,
        "safe_search": False,
    }
    if payload["search_depth"] not in {"basic", "advanced", "fast", "ultra-fast"}:
        payload["search_depth"] = "basic"
    if country and country != "GLOBAL":
        country_name = _COUNTRY_NAMES.get(country, "")
        if country_name:
            payload["country"] = country_name
    if lang:
        payload["language"] = lang

    custom_range = bool(time_window and "_to_" in str(time_window.get("label") or ""))
    if custom_range:
        start_text, end_text = str(time_window["label"]).split("_to_", 1)
        payload["start_date"] = start_text
        payload["end_date"] = end_text
        payload["filter_by_published_date"] = True
    elif freshness:
        range_map = {"pd": "day", "pw": "week", "pm": "month"}
        if freshness in range_map:
            payload["time_range"] = range_map[freshness]
            payload["filter_by_published_date"] = True

    _wait_for_provider_slot("tavily")
    response = _post_request(
        "https://api.tavily.com/search",
        payload=payload,
        headers={
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": USER_AGENT,
        },
    )
    data = response.json()
    rows = data.get("results", []) if isinstance(data, dict) else []
    usage = data.get("usage") if isinstance(data, dict) else None
    out = []
    for item in rows if isinstance(rows, list) else []:
        if not isinstance(item, dict):
            continue
        url = item.get("url")
        out_item = _source(
            item.get("title"),
            url,
            item.get("content") or item.get("snippet"),
            "tavily_news" if news else "tavily_web",
            urlparse(str(url or "")).hostname or "",
            item.get("published_date"),
            None,
            item.get("author"),
            "GLOBAL",
            lang,
        )
        if out_item:
            out_item["provider_score"] = item.get("score")
            if isinstance(usage, dict):
                out_item["provider_usage"] = usage
            out.append(out_item)
    return out


def _serpapi(query: str, country: str, news: bool, limit: int) -> list[dict]:
    key = str(os.getenv("SERPAPI_API_KEY") or os.getenv("SERPAPI_KEY") or "").strip()
    if not key:
        return []
    _wait_for_provider_slot("serpapi")
    params = {"engine": "google_news" if news else "google", "q": query, "api_key": key,
              "hl": _country_language(country), "num": min(limit, 10), "no_cache": "true"}
    if country and country != "GLOBAL":
        params["gl"] = country.lower()
    data = _request("https://serpapi.com/search", params=params).json()
    rows = data.get("news_results", []) if news else data.get("organic_results", [])
    out = []
    for item in rows if isinstance(rows, list) else []:
        if not isinstance(item, dict):
            continue
        out_item = _source(item.get("title"), item.get("link") or item.get("redirect_link"),
                           item.get("snippet") or item.get("description"),
                           "serpapi_news" if news else "serpapi_web",
                           (item.get("source") or {}).get("name") if isinstance(item.get("source"), dict) else item.get("source"),
                           item.get("date"), None, item.get("author"), "GLOBAL",
                           _country_language(country))
        if out_item:
            out.append(out_item)
    return out

def _bing(query: str, country: str, news: bool, limit: int, freshness: str) -> list[dict]:
    """Call an explicitly configured Bing-compatible gateway.

    Microsoft's classic Bing Search REST endpoints were retired in 2025.
    This adapter therefore has no vendor URL default and never calls the
    decommissioned api.bing.microsoft.com/v7.0 endpoints directly.
    A deployment may point it at its own reviewed proxy/bridge which returns
    the documented Bing-shaped JSON response. Native Azure AI Agent Grounding
    requires its own agent integration and is not impersonated here.
    """
    key = str(os.getenv("BING_SEARCH_GATEWAY_KEY") or "").strip()
    endpoint = str(os.getenv("BING_SEARCH_API_ENDPOINT") or "").strip()
    if not key or not endpoint.startswith(("https://", "http://")):
        return []
    params = {
        "q": query,
        "count": min(limit, 50),
        "mkt": (f"{_country_language(country)}-{country}" if country != "GLOBAL" else "en-US"),
        "type": "news" if news else "web",
    }
    if freshness:
        params["freshness"] = "Day" if freshness == "pd" else "Week" if freshness == "pw" else "Month"
    data = _request(
        endpoint,
        params=params,
        headers={"Ocp-Apim-Subscription-Key": key, "User-Agent": USER_AGENT},
    ).json()
    rows = data.get("value", []) if news else data.get("webPages", {}).get("value", [])
    out = []
    for item in rows if isinstance(rows, list) else []:
        if not isinstance(item, dict):
            continue
        out_item = _source(item.get("name"), item.get("url"), item.get("description"),
                           "bing_gateway_news" if news else "bing_gateway_web",
                           (item.get("provider") or [{}])[0].get("name") if isinstance(item.get("provider"), list) and item.get("provider") else "",
                           item.get("datePublished"), None, None, "GLOBAL", "en")
        if out_item:
            out.append(out_item)
    return out

def _google_cse(query: str, country: str, news: bool, limit: int, freshness: str) -> list[dict]:
    key = str(os.getenv("GOOGLE_CSE_API_KEY") or os.getenv("GOOGLE_CUSTOM_SEARCH_API_KEY") or "").strip()
    cx = str(os.getenv("GOOGLE_CSE_CX") or os.getenv("GOOGLE_CUSTOM_SEARCH_CX") or "").strip()
    if not key or not cx:
        return []
    params = {"key": key, "cx": cx, "q": query, "num": min(limit, 10)}
    if country != "GLOBAL":
        params["gl"] = country.lower()
    if freshness:
        params["dateRestrict"] = "d1" if freshness == "pd" else "w1" if freshness == "pw" else "m1"
    data = _request("https://www.googleapis.com/customsearch/v1", params=params).json()
    out = []
    for item in data.get("items", []) if isinstance(data.get("items"), list) else []:
        if not isinstance(item, dict):
            continue
        meta = item.get("pagemap") if isinstance(item.get("pagemap"), dict) else {}
        metatags = (meta.get("metatags") or [{}])[0] if meta.get("metatags") else {}
        out_item = _source(item.get("title"), item.get("link"), item.get("snippet"), "google_cse",
                           urlparse(str(item.get("link") or "")).hostname,
                           metatags.get("article:published_time") or metatags.get("og:published_time"),
                           metatags.get("article:modified_time"), None, "GLOBAL", _country_language(country))
        if out_item:
            out.append(out_item)
    return out

def _gdelt(
    query: str,
    country: str,
    freshness: str,
    limit: int,
    time_window: dict[str, Any] | None = None,
) -> list[dict]:
    params = {
        "query": query,
        "mode": "ArtList",
        "format": "json",
        "maxrecords": min(limit, 50),
        "sort": "DateDesc",
    }
    custom_range = bool(time_window and "_to_" in str(time_window.get("label") or ""))
    if custom_range:
        params["startdatetime"] = time_window["start"].strftime("%Y%m%d%H%M%S")
        params["enddatetime"] = time_window["end"].strftime("%Y%m%d%H%M%S")
    elif freshness:
        params["timespan"] = "1d" if freshness == "pd" else "7d" if freshness == "pw" else "30d"
    else:
        return []
    data = _request("https://api.gdeltproject.org/api/v2/doc/doc", params=params).json()
    out = []
    for item in data.get("articles", []) if isinstance(data.get("articles"), list) else []:
        if not isinstance(item, dict):
            continue
        raw_country = str(item.get("sourceCountry") or country or "GLOBAL")
        source_country = _country_helpers()[0](raw_country) or "GLOBAL"
        out_item = _source(
            item.get("title"), item.get("url"), item.get("title"), "gdelt",
            item.get("domain") or item.get("sourceCommonName"),
            published=None, updated=None, author=None,
            country=source_country, language=item.get("language") or _country_language(country),
            discovered=item.get("seendate"),
        )
        if out_item:
            out.append(out_item)
    return out

def _google_news_rss(query: str, country: str, lang: str, limit: int) -> list[dict]:
    gl = country if country != "GLOBAL" else "US"
    language = lang if lang in {"en", "sw", "fr", "es", "de", "ar", "pt", "ja", "zh", "hi"} else "en"
    ceid = f"{gl}:{language}"
    url = "https://news.google.com/rss/search"
    response = _request(url, params={"q": query, "hl": language, "gl": gl, "ceid": ceid})
    feed = feedparser.parse(response.content)
    out = []
    for item in feed.entries[:limit]:
        published = item.get("published")
        updated = item.get("updated")
        out_item = _source(item.get("title"), item.get("link"), item.get("summary") or item.get("description"),
                           "google_news_rss", item.get("source", {}).get("title") if isinstance(item.get("source"), dict) else "Google News",
                           published, updated, None, "GLOBAL", language)
        if out_item:
            out.append(out_item)
    return out

def _regional_rss(query: str, country: str, region: str, limit: int) -> list[dict]:
    try:
        from research_global.engine import _pack
        feeds = list(_pack("global").get("rss_sources", [])) + list(_pack(region).get("rss_sources", []))
    except Exception:
        return []
    terms = [x for x in re.findall(r"[\wÀ-ÿ]+", query.casefold()) if len(x) > 3]
    out = []
    seen = set()
    for feed in feeds[:16]:
        raw_feed_country = str(feed.get("country") or "GLOBAL")
        feed_country = _country_helpers()[0](raw_feed_country) or "GLOBAL"
        if country != "GLOBAL" and feed_country not in {"GLOBAL", country}:
            continue
        feed_url = str(feed.get("url") or "")
        if not feed_url or feed_url in seen:
            continue
        seen.add(feed_url)
        try:
            response = _request(feed_url)
            parsed = feedparser.parse(response.content)
            for entry in parsed.entries:
                title = str(entry.get("title") or "")
                summary = str(entry.get("summary") or "")
                if terms and not any(term in (title + " " + summary).casefold() for term in terms):
                    continue
                item = _source(title, entry.get("link") or feed_url, summary, "regional_rss",
                               feed.get("name"), entry.get("published"),
                               entry.get("updated"), None, feed_country, feed.get("language") or "en")
                if item:
                    out.append(item)
                if len(out) >= limit:
                    return out
        except requests.RequestException:
            continue
    return out

def _duckduckgo(query: str, limit: int) -> list[dict]:
    try:
        from services.scraper import duckduckgo_search
        urls = duckduckgo_search(query)
    except Exception:
        return []
    return [_source("", url, "", "duckduckgo", urlparse(url).hostname, country="GLOBAL") for url in urls[:limit] if url]

def _provider_functions(
    query: str,
    country: str,
    region: str,
    news: bool,
    freshness: str,
    lang: str,
    limit: int,
    time_window: dict[str, Any] | None = None,
):
    search_query = query
    provider_freshness = freshness
    if time_window and "_to_" in str(time_window.get("label") or ""):
        try:
            start_text, end_text = str(time_window["label"]).split("_to_", 1)
            end_date = datetime.strptime(end_text, "%Y-%m-%d").date()
            end_before = end_date + timedelta(days=1)
            search_query = f"{query} after:{start_text} before:{end_before.isoformat()}"
            provider_freshness = f"{start_text}to{end_text}"
        except (TypeError, ValueError):
            search_query = query
            provider_freshness = freshness
    providers = [
        # Tavily is the preferred AI-oriented API. SerpAPI is invoked only when
        # Tavily is absent/unavailable or returns no results for a selected query.
        ("tavily", lambda: _tavily(search_query, country, news, limit, provider_freshness, time_window, lang)),
        ("serpapi", lambda: _serpapi(search_query, country, news, limit)),
        ("bing", lambda: _bing(search_query, country, news, limit, freshness)),
        ("google_cse", lambda: _google_cse(search_query, country, news, limit, freshness)),
        # Keyless discovery providers remain active even when API keys are absent.
        ("gdelt", lambda: _gdelt(query, country, freshness, limit, time_window) if news else []),
        ("google_news_rss", lambda: _google_news_rss(search_query, country, lang, limit) if news else []),
        ("regional_rss", lambda: _regional_rss(query, country, region, limit) if news else []),
        ("searxng", lambda: _searxng(search_query, lang, limit)),
        ("duckduckgo", lambda: _duckduckgo(search_query, limit)),
    ]
    available = []
    for name, fn in providers:
        if name == "tavily" and not os.getenv("TAVILY_API_KEY"):
            continue
        if name == "serpapi" and not (os.getenv("SERPAPI_API_KEY") or os.getenv("SERPAPI_KEY")):
            continue
        if name == "bing" and not (
            os.getenv("BING_SEARCH_API_ENDPOINT") and os.getenv("BING_SEARCH_GATEWAY_KEY")
        ):
            continue
        if name == "google_cse" and not ((os.getenv("GOOGLE_CSE_API_KEY") or os.getenv("GOOGLE_CUSTOM_SEARCH_API_KEY")) and (os.getenv("GOOGLE_CSE_CX") or os.getenv("GOOGLE_CUSTOM_SEARCH_CX"))):
            continue
        if name == "searxng" and not os.getenv("SEARXNG_BASE_URL"):
            continue
        if _provider_circuit_open(name):
            continue
        available.append((name, fn))
    return available

def _searxng(query: str, lang: str, limit: int) -> list[dict]:
    base = str(os.getenv("SEARXNG_BASE_URL") or "").strip().rstrip("/")
    if not base:
        return []
    response = _request(base + "/search", params={"q": query, "format": "json", "language": lang,
                                                  "categories": "general,news"})
    out = []
    for item in response.json().get("results", [])[:limit]:
        if isinstance(item, dict):
            source = _source(item.get("title"), item.get("url"), item.get("content"),
                             "searxng", item.get("engine"), item.get("publishedDate"),
                             None, None, "GLOBAL", lang)
            if source:
                out.append(source)
    return out

def _freshness_filter(value: Any) -> str:
    if re.search(r"\b(?:last|past|previous)\s+(?:1|6|12|24)\s+hours?\b|\btoday\b|\bbreaking\b", str(value or ""), re.I):
        return "pd"
    if re.search(r"\b(?:last|past|previous)\s+(?:48)\s+hours?\b|\bthis week\b|\blast week\b", str(value or ""), re.I):
        return "pw"
    if re.search(r"\bthis month\b|\blast month\b|\b30 days\b", str(value or ""), re.I):
        return "pm"
    return ""

def _canonical_url(url: str) -> str:
    try:
        parsed = urlparse(url)
        host = (parsed.hostname or "").lower().removeprefix("www.")
        path = re.sub(r"/+$", "", parsed.path or "/")
        return urlunparse((parsed.scheme.lower(), host, path, "", "", ""))
    except Exception:
        return url

def _source_category(source: dict) -> tuple[str, str]:
    host = (urlparse(str(source.get("url") or "")).hostname or "").lower()
    host = host.removeprefix("www.")
    if host.endswith((
        ".gov", ".gov.uk", ".go.ke", ".gov.au", ".gov.in", ".gov.za",
        ".go.ug", ".go.tz", ".gov.ng", ".gov.gh", ".gouv.fr", ".gov.br",
        ".gov.pk", ".gov.bd", ".govt.nz",
    )):
        return "official_government", "official_government_source"
    if host.endswith((
        ".edu", ".edu.au", ".edu.in", ".edu.ng", ".edu.gh", ".edu.za",
        ".edu.pk", ".edu.bd", ".edu.br", ".ac.ke", ".ac.uk", ".ac.ug",
        ".ac.tz", ".ac.rw", ".ac.za", ".ac.in", ".ac.nz", ".ac.au",
    )):
        return "official_institution", "official_institutional_source"
    if host in {"arxiv.org", "pubmed.ncbi.nlm.nih.gov", "europepmc.org", "openalex.org", "crossref.org", "semanticscholar.org"}:
        return "academic_research", "academic_source"
    if source.get("provider") in {"google_news_rss", "gdelt", "tavily_news", "bing_news", "bing_gateway_news", "serpapi_news"}:
        return "news", "independent_reporting"
    return "web", "unclassified"


def _source_authority_hint(source_type: str) -> float:
    # A ranking hint for source category only, never a statement about truth.
    return {
        "official_government": 0.90,
        "official_institution": 0.82,
        "academic_research": 0.78,
        "news": 0.65,
        "web": 0.40,
    }.get(source_type, 0.25)

def _relevance(source: dict, topic: str) -> float:
    tokens = {x for x in re.findall(r"[\wÀ-ÿ]+", topic.casefold()) if len(x) > 2}
    if not tokens:
        return 0.0
    text = " ".join(str(source.get(k) or "") for k in ("title", "snippet", "content")).casefold()
    return min(1.0, sum(1 for token in tokens if token in text) / max(1, len(tokens)))

def _geo_relevance(source: dict, location: dict) -> float:
    country = str(location.get("country") or "GLOBAL")
    if country == "GLOBAL":
        return 0.4
    target = " ".join(str(location.get(k) or "") for k in ("city", "region", "country", "country_name")).casefold()
    text = " ".join(str(source.get(k) or "") for k in ("title", "snippet", "content", "url", "source")).casefold()
    if target and any(token and token in text for token in re.findall(r"[\wÀ-ÿ]+", target) if len(token) > 2):
        return 1.0
    if str(source.get("country") or "").upper() == country:
        return 0.85
    host = (urlparse(str(source.get("url") or "")).hostname or "").lower()
    if country == "KE" and host.endswith((".ke", ".go.ke", ".ac.ke")):
        return 0.8
    if country in {"TZ", "UG"} and host.endswith((".tz", ".ug", ".go.tz", ".go.ug")):
        return 0.8
    return 0.15

def _dedupe(sources: list[dict]) -> list[dict]:
    seen_url, seen_title = set(), set()
    out = []
    for item in sources:
        canonical = _canonical_url(str(item.get("canonical_url") or item.get("url") or ""))
        title = re.sub(r"[^a-z0-9]+", " ", str(item.get("title") or "").casefold()).strip()
        identity = hashlib.sha256((title + "|" + re.sub(r"\s+", " ", str(item.get("snippet") or "")[:240].casefold())).encode()).hexdigest() if title else ""
        if canonical in seen_url or (identity and identity in seen_title):
            item["duplicate"] = True
            continue
        if canonical:
            seen_url.add(canonical)
        if identity:
            seen_title.add(identity)
        item["canonical_url"] = canonical or item.get("url")
        out.append(item)
    return out

def _window_status(source: dict, window: dict[str, Any] | None, now: datetime) -> tuple[str, bool]:
    published = parse_publication_date(source.get("published_at") or source.get("published"))
    updated = parse_publication_date(source.get("updated_at"))
    if published and published > now + timedelta(minutes=5):
        return "invalid_future_date", False
    if window is None:
        return ("dated" if published else "date_unknown", True)
    start, end = window["start"], window["end"]
    if published and start <= published <= end:
        return "within_requested_window", True
    if updated and start <= updated <= end:
        return "updated_within_window", True
    if not published:
        return "date_unknown_excluded", False
    return "outside_requested_window", False

def _cache_key(query: str, location: dict, window: dict | None) -> str:
    material = {
        "query": query.casefold(),
        "country": location.get("country"),
        "region": location.get("region"),
        "city": location.get("city"),
        "window": window.get("label") if window else None,
    }
    return hashlib.sha256(json.dumps(material, sort_keys=True).encode()).hexdigest()

def _cache_get(key: str, ttl: int) -> dict | None:
    if ttl <= 0:
        return None
    try:
        from services import scraper
        item = scraper._load_cache().get("deep:" + key)
        retrieved = parse_publication_date(item.get("retrieved_at")) if isinstance(item, dict) else None
        if not retrieved or (_now() - retrieved).total_seconds() > ttl:
            return None
        payload = item.get("payload")
        return dict(payload) if isinstance(payload, dict) else None
    except Exception:
        return None

def _cache_set(key: str, payload: dict) -> None:
    try:
        from services import scraper
        cache = scraper._load_cache()
        with scraper._LOCK:
            cache["deep:" + key] = {"retrieved_at": _now().isoformat(), "payload": payload}
        scraper._save_cache()
    except Exception:
        LOG.debug("Research cache write failed", exc_info=True)


def _run_search_batch(
    queries: list[str],
    *,
    location: dict,
    news: bool,
    freshness: str,
    lang: str,
    limit: int,
    time_window: dict[str, Any] | None = None,
) -> tuple[list[dict], list[dict], list[dict]]:
    """Run keyless discovery broadly, with capped Tavily and SerpAPI fallback calls."""
    tasks = []
    api_query_budget = max(
        1,
        min(int(os.getenv("REVELAAI_API_PROVIDER_QUERIES_PER_BATCH", "1")), 5),
    )
    country = str(location.get("country") or "GLOBAL")
    region = str(location.get("region_pack") or "global")

    for query_index, query in enumerate(queries):
        providers = _provider_functions(
            query, country, region, news, freshness, lang, limit, time_window
        )
        if query_index >= api_query_budget:
            providers = [
                (name, fn) for name, fn in providers
                if name not in {"tavily", "serpapi"}
            ]
        tavily_selected = any(name == "tavily" for name, _fn in providers)
        if tavily_selected:
            # Do not spend the SerpAPI quota unless the preferred provider fails
            # or has no results for this query.
            providers = [(name, fn) for name, fn in providers if name != "serpapi"]
        for name, fn in providers:
            tasks.append((query, name, fn))

    raw: list[dict] = []
    errors: list[dict] = []
    attempted: list[dict] = []
    tavily_fallback_queries: set[str] = set()

    with ThreadPoolExecutor(max_workers=min(MAX_WORKERS, max(1, len(tasks)))) as pool:
        futures = {pool.submit(fn): (query, name) for query, name, fn in tasks}
        for future in as_completed(futures):
            query, name = futures[future]
            attempted.append({"query": query, "provider": name})
            try:
                found = future.result()
                _record_provider_result(name, success=True)
                if isinstance(found, list):
                    raw.extend(found)
                    # An empty successful response is still a no-results
                    # outcome; use SerpAPI only for this query as fallback.
                    if name == "tavily" and not found:
                        tavily_fallback_queries.add(query)
                elif name == "tavily":
                    tavily_fallback_queries.add(query)
            except requests.HTTPError as exc:
                _record_provider_result(name, success=False)
                status = getattr(getattr(exc, "response", None), "status_code", None)
                errors.append({
                    "provider": name,
                    "query": query,
                    "code": "rate_limited" if status in {429, 432, 433, 434} else "provider_http_error",
                })
                if name == "tavily":
                    tavily_fallback_queries.add(query)
            except requests.Timeout:
                _record_provider_result(name, success=False)
                errors.append({"provider": name, "query": query, "code": "provider_timeout"})
                if name == "tavily":
                    tavily_fallback_queries.add(query)
            except requests.RequestException:
                _record_provider_result(name, success=False)
                errors.append({"provider": name, "query": query, "code": "provider_request_failed"})
                if name == "tavily":
                    tavily_fallback_queries.add(query)
            except Exception as exc:
                _record_provider_result(name, success=False)
                LOG.info("Research provider failed | provider=%s | error_type=%s", name, type(exc).__name__)
                errors.append({"provider": name, "query": query, "code": "provider_error"})
                if name == "tavily":
                    tavily_fallback_queries.add(query)

    serpapi_key = str(os.getenv("SERPAPI_API_KEY") or os.getenv("SERPAPI_KEY") or "").strip()
    if tavily_fallback_queries and serpapi_key and not _provider_circuit_open("serpapi"):
        # SerpAPI is a real fallback, not a second always-on paid call.
        with ThreadPoolExecutor(max_workers=min(MAX_WORKERS, len(tavily_fallback_queries))) as pool:
            fallback_futures = {}
            for query in sorted(tavily_fallback_queries):
                fallback_query = query
                if time_window and "_to_" in str(time_window.get("label") or ""):
                    try:
                        start_text, end_text = str(time_window["label"]).split("_to_", 1)
                        end_before = datetime.strptime(end_text, "%Y-%m-%d").date() + timedelta(days=1)
                        fallback_query = f"{query} after:{start_text} before:{end_before.isoformat()}"
                    except (TypeError, ValueError):
                        pass
                fallback_futures[pool.submit(_serpapi, fallback_query, country, news, limit)] = query
            for future in as_completed(fallback_futures):
                query = fallback_futures[future]
                attempted.append({"query": query, "provider": "serpapi", "role": "fallback"})
                try:
                    found = future.result()
                    _record_provider_result("serpapi", success=True)
                    if isinstance(found, list):
                        raw.extend(found)
                except requests.HTTPError as exc:
                    _record_provider_result("serpapi", success=False)
                    status = getattr(getattr(exc, "response", None), "status_code", None)
                    errors.append({
                        "provider": "serpapi",
                        "query": query,
                        "code": "rate_limited" if status == 429 else "provider_http_error",
                    })
                except requests.Timeout:
                    _record_provider_result("serpapi", success=False)
                    errors.append({"provider": "serpapi", "query": query, "code": "provider_timeout"})
                except requests.RequestException:
                    _record_provider_result("serpapi", success=False)
                    errors.append({"provider": "serpapi", "query": query, "code": "provider_request_failed"})
                except Exception as exc:
                    _record_provider_result("serpapi", success=False)
                    LOG.info("SerpAPI fallback failed | error_type=%s", type(exc).__name__)
                    errors.append({"provider": "serpapi", "query": query, "code": "provider_error"})

    return raw, errors, attempted

def run_deep_research(
    query: str,
    *,
    limit: int = 8,
    realtime: bool | None = None,
    force_refresh: bool = False,
    location: Any = None,
    country: str | None = None,
    timezone_name: str | None = None,
    time_window: str | None = None,
    depth: str | int | None = None,
) -> dict[str, Any]:
    """Execute a bounded multi-stage search, page inspection and evidence triage."""
    from services import scraper

    question = re.sub(r"\s+", " ", str(query or "")).strip()
    if not question or len(question) > 1000:
        return {"available": False, "runtime_available": True, "status": "invalid_query",
                "query": question, "sources": [], "errors": [{"code": "invalid_query"}]}
    resolved = resolve_research_location(question, location=location, country=country, timezone_name=timezone_name)
    if resolved["requires_location"]:
        return {"available": False, "runtime_available": True, "status": "location_required",
                "query": question, "location": resolved, "sources": [], "source_count": 0,
                "errors": [{"code": "location_required", "message": "Choose a city, region or country, or allow location access in the client."}],
                "research_executed": False}
    window_input = str(time_window or question)
    window = parse_time_window(question, time_window, resolved["timezone"])
    if _CUSTOM_DATE_RANGE.search(window_input) and window is None:
        return {
            "available": False,
            "runtime_available": True,
            "status": "invalid_time_window",
            "query": question,
            "location": resolved,
            "sources": [],
            "source_count": 0,
            "research_executed": False,
            "research_complete": False,
            "errors": [{
                "code": "invalid_time_window",
                "message": "The custom date range is invalid, reversed or begins in the future.",
            }],
        }
    depth_value = str(depth or "standard").strip().lower()
    deep_mode = depth_value == "deep"
    try:
        deep_mode = deep_mode or int(depth_value) >= 2
    except (TypeError, ValueError):
        pass
    query_budget = MAX_DEEP_QUERIES if deep_mode else MAX_QUERIES
    enrich_budget = min(MAX_ENRICH + (4 if deep_mode else 0), 12)
    # A supplied time window is current research context even when the
    # original natural-language question does not itself contain a freshness
    # phrase (the window may have come from a structured API field).
    is_current = bool(
        window
        or (realtime if realtime is not None else scraper.is_realtime_query(question))
        or re.search(r"\b(mgomo|maandamano|sasa hivi|leo)\b", question, re.I)
    )
    is_news = bool(re.search(
        r"\b(news|strike|industrial action|breaking|protest|election|outage|accident|announcement|statement|happening|mgomo|maandamano)\b",
        question,
        re.I,
    ))
    if window and "_to_" in str(window.get("label") or ""):
        # Custom historical ranges use exact date operators instead of a
        # rolling provider freshness bucket such as the most recent month.
        freshness = ""
    elif window:
        freshness = "pd" if (window["end"] - window["start"]).total_seconds() <= 86400 else "pw" if (window["end"] - window["start"]).total_seconds() <= 7 * 86400 else "pm"
    else:
        freshness = _freshness_filter(question) if is_current else ""
        if is_current and not freshness:
            freshness = "pw"
    lang = _country_language(str(resolved.get("country") or "GLOBAL"))
    plan = build_research_plan(question, resolved, window, query_budget=query_budget)
    cache_key = _cache_key(question, resolved, window)
    ttl = 0 if force_refresh else max(0, int(os.getenv("REVELAAI_WEB_REALTIME_TTL", "60"))) if is_current else max(0, int(os.getenv("REVELAAI_WEB_CACHE_TTL", "900")))
    cached = _cache_get(cache_key, ttl)
    if cached:
        cached["cache"] = "hit"
        cached["freshness"] = "cached"
        return cached

    started = _now()
    progress = [{"stage": "understanding_request", "status": "completed"},
                {"stage": "resolving_geography", "status": "completed",
                 "country": resolved["country"], "region": resolved.get("region"), "city": resolved.get("city")},
                {"stage": "planning_queries", "status": "completed", "query_count": len(plan["queries"])}]
    all_raw, all_errors, all_attempted = [], [], []
    first_batch = plan["queries"][:min(6 if deep_mode else 4, len(plan["queries"]))]
    batch_limit = min(max(3, limit), 12 if deep_mode else 10)
    if is_news or is_current:
        raw, errors, attempted = _run_search_batch(
            first_batch, location=resolved, news=True, freshness=freshness,
            lang=lang, limit=batch_limit, time_window=window,
        )
        all_raw.extend(raw); all_errors.extend(errors); all_attempted.extend(attempted)
        progress.append({
            "stage": "searching_news", "status": "completed",
            "queries_executed": len(first_batch), "provider_calls": len(attempted),
        })

        # Search the general web separately from news indexes so official
        # institution pages and primary documents remain discoverable.
        web_queries = first_batch[:min(4 if deep_mode else 3, len(first_batch))]
        web_raw, web_errors, web_attempted = _run_search_batch(
            web_queries, location=resolved, news=False, freshness=freshness,
            lang=lang, limit=batch_limit, time_window=window,
        )
        all_raw.extend(web_raw); all_errors.extend(web_errors); all_attempted.extend(web_attempted)
        progress.append({
            "stage": "searching_general_web", "status": "completed",
            "queries_executed": len(web_queries), "provider_calls": len(web_attempted),
        })
    else:
        raw, errors, attempted = _run_search_batch(
            first_batch, location=resolved, news=False, freshness=freshness,
            lang=lang, limit=batch_limit, time_window=window,
        )
        all_raw.extend(raw); all_errors.extend(errors); all_attempted.extend(attempted)
        progress.append({
            "stage": "searching_general_web", "status": "completed",
            "queries_executed": len(first_batch), "provider_calls": len(attempted),
        })
    preliminary = _dedupe(all_raw)
    initial_qualified = [
        item for item in preliminary
        if _relevance(item, plan["topic"]) >= 0.08
        and _window_status(item, window, _now())[1]
    ]
    # Expand on evidence quality, not URL count alone: weak relevance, missing
    # dates in a strict window, or a single narrow source set trigger another pass.
    initial_domains = {
        (urlparse(str(item.get("url") or "")).hostname or "").lower()
        for item in initial_qualified
    }
    if (len(initial_qualified) < 3 or len(initial_domains) < 2) and len(plan["queries"]) > len(first_batch):
        remaining = plan["queries"][len(first_batch):]
        raw2, errors2, attempted2 = _run_search_batch(
            remaining, location=resolved, news=True,
            freshness=freshness, lang=lang, limit=batch_limit, time_window=window,
        )
        all_raw.extend(raw2); all_errors.extend(errors2); all_attempted.extend(attempted2)
        raw3, errors3, attempted3 = _run_search_batch(
            remaining[:min(3, len(remaining))], location=resolved, news=False,
            freshness=freshness, lang=lang, limit=batch_limit, time_window=window,
        )
        all_raw.extend(raw3); all_errors.extend(errors3); all_attempted.extend(attempted3)
        progress.append({"stage": "expanding_research", "status": "completed",
                         "reason": "initial relevant source, date or domain coverage was insufficient",
                         "additional_queries": len(remaining)})
    else:
        progress.append({"stage": "expanding_research", "status": "not_required"})
    progress.append({"stage": "examining_original_sources", "status": "running"})

    # Search results are normalized then passed through the existing scraper's
    # HTML extraction service. Never treat provider snippets as full inspection.
    seen = _dedupe(all_raw)
    # Provider tasks complete concurrently, so their completion order is not
    # a relevance ranking. Inspect the strongest geo/topic/authority matches
    # first instead of whichever HTTP request happened to finish earliest.
    seen.sort(
        key=lambda item: (
            _relevance(item, plan["topic"]) * 0.55
            + _geo_relevance(item, resolved) * 0.25
            + _source_authority_hint(_source_category(item)[0]) * 0.20
        ),
        reverse=True,
    )
    enriched = []
    with ThreadPoolExecutor(max_workers=min(MAX_WORKERS, max(1, min(MAX_ENRICH, len(seen))))) as pool:
        futures = {pool.submit(scraper._enrich, item): item for item in seen[:enrich_budget]}
        for future in as_completed(futures):
            original = futures[future]
            try:
                item = future.result()
                item["extraction_status"] = "extracted" if item.get("retrieved") and item.get("content") else "search_result_only"
                item["retrieved_at"] = _now().isoformat()
                enriched.append(item)
            except Exception as exc:
                item = dict(original)
                item["extraction_status"] = "failed"
                item["extraction_error"] = type(exc).__name__
                enriched.append(item)
    enriched.extend({**item, "extraction_status": "not_attempted"} for item in seen[enrich_budget:])
    progress.append({"stage": "examining_original_sources", "status": "completed",
                     "pages_inspected": sum(1 for item in enriched if item.get("extraction_status") == "extracted")})

    # Apply canonical URL and title/content de-duplication again after page
    # inspection, when pages may reveal their canonical targets.
    enriched = _dedupe(enriched)
    now = _now()
    qualified, excluded = [], []
    for item in enriched:
        host = (urlparse(str(item.get("url") or "")).hostname or "").lower().removeprefix("www.")
        item["publisher"] = str(item.get("source") or host)[:160]
        item["canonical_url"] = str(item.get("canonical_url") or item.get("url") or "")
        item["published_at"] = item.get("published_at") or item.get("published") or item.get("publishedAt")
        item["updated_at"] = item.get("updated_at") or item.get("updatedAt")
        item["retrieved_at"] = item.get("retrieved_at") or now.isoformat()
        # These fields describe the publisher/source origin, not the user's
        # requested search area. Never stamp the target city/country onto a
        # source whose own origin is unknown.
        source_country = str(item.get("country") or "").strip().upper()
        item["country"] = source_country if source_country not in {"", "GLOBAL"} else None
        item["region"] = item.get("region") or None
        item["city"] = item.get("city") or None
        item["source_type"], item["source_classification"] = _source_category(item)
        item["relevance_score"] = round(_relevance(item, plan["topic"]), 3)
        item["geographical_relevance"] = round(_geo_relevance(item, resolved), 3)
        item["source_authority_hint"] = _source_authority_hint(item["source_type"])
        item["freshness_status"], keep = _window_status(item, window, now)
        item["verification_status"] = "unverified"
        item["content"] = str(item.get("content") or "")[:max(2000, int(os.getenv("REVELAAI_WEB_MAX_CHARS", "7000")))]
        item["extraction_status"] = item.get("extraction_status") or ("extracted" if item.get("content") else "search_result_only")
        # A strict requested period must never accept unknown or historical dates.
        if keep and item["relevance_score"] >= 0.08:
            qualified.append(item)
        else:
            excluded.append({"title": item.get("title"), "url": item.get("url"),
                             "published_at": item.get("published_at"),
                             "freshness_status": item["freshness_status"],
                             "reason": "outside_time_window_or_low_relevance"})
    qualified.sort(key=lambda x: (
        x["relevance_score"] * 0.45
        + x["geographical_relevance"] * 0.20
        + (0.20 if x["freshness_status"] in {"within_requested_window", "updated_within_window", "dated"} else 0)
        + x["source_authority_hint"] * 0.15
    ), reverse=True)
    qualified = qualified[:MAX_SOURCES]

    # Report independent host coverage without treating syndicated copies as separate confirmation.
    domains = {urlparse(str(x.get("url") or "")).hostname for x in qualified if urlparse(str(x.get("url") or "")).hostname}
    for item in qualified:
        item["verification_status"] = (
            "official_source_unverified" if item["source_type"].startswith("official")
            else "page_inspected_unverified" if item.get("extraction_status") == "extracted"
            else "search_result_unverified"
        )
    inspected_count = sum(1 for item in qualified if item.get("extraction_status") == "extracted")
    enough = len(qualified) >= 2 and len(domains) >= 2 and inspected_count >= 1
    # "providers_used" means providers actually invoked, including providers
    # that returned no sources or failed. Failures remain separately listed.
    provider_names = sorted({str(x.get("provider") or "") for x in all_attempted if x.get("provider")})
    provider_failures = sorted({x["provider"] for x in all_errors if x.get("provider")})
    duration_ms = int((_now() - started).total_seconds() * 1000)
    progress.extend([
        {"stage": "verifying_evidence", "status": "completed",
         "qualified_sources": len(qualified), "excluded_sources": len(excluded),
         "independent_domains": len(domains)},
        {"stage": "preparing_report", "status": "completed"},
    ])
    payload = {
        "available": bool(qualified),
        "runtime_available": True,
        "runtime_status": "connected",
        "status": "sufficient_source_coverage" if enough else "partial_evidence" if qualified else "no_evidence",
        "research_executed": bool(all_attempted),
        "research_complete": bool(enough),
        "query": question,
        "topic": plan["topic"],
        "research_plan": plan,
        "queries_executed": all_attempted,
        "provider_count": len({x["provider"] for x in all_attempted}),
        "providers_used": provider_names,
        "provider_fallbacks": sorted({
            str(item.get("provider")) for item in all_attempted
            if item.get("role") == "fallback" and item.get("provider")
        }),
        "provider_failures": provider_failures,
        "errors": all_errors[:30],
        "location": resolved,
        "time_window": plan.get("time_window"),
        "realtime": is_current,
        "freshness": "validated" if window else "provider_filtered" if is_current else "not_restricted",
        "retrieved_at": now.isoformat(),
        "source_count": len(qualified),
        "inspected_source_count": sum(1 for x in qualified if x.get("extraction_status") == "extracted"),
        "independent_domain_count": len(domains),
        "sources": qualified,
        "excluded_sources": excluded[:20],
        "progress": progress,
        "duration_ms": duration_ms,
        "limitations": (
            ["No source met the requested publication-time window and relevance checks."] if not qualified and window else
            ["Some pages could not be inspected; provider snippets are not equivalent to original-page verification."] if any(x.get("extraction_status") != "extracted" for x in qualified) else
            ["Sources were independently published across multiple domains, but claim-level corroboration still requires synthesis against the inspected passages."]
        ),
        "cache": "miss",
    }
    if qualified:
        _cache_set(cache_key, payload)
    return payload
