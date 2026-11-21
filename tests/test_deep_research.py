from __future__ import annotations

from datetime import timedelta, timezone
from unittest.mock import Mock

import pytest

import services.deep_research as research


def _location(**overrides):
    value = {
        "city": "Nairobi",
        "country": "Kenya",
        "country_code": "KE",
        "timezone": "Africa/Nairobi",
        "source": "saved_preference",
        "confidence": "high",
    }
    value.update(overrides)
    return value


def test_explicit_country_in_query_overrides_saved_location():
    location = research.resolve_research_location(
        "Research university staff strike in South Africa",
        location=_location(),
    )
    assert location["country"] == "ZA"
    assert location["source"] == "explicit_query"


def test_explicit_city_overrides_saved_geography():
    location = research.resolve_research_location(
        "Find reports about a university strike in Mombasa",
        location={"city": "London", "country": "United Kingdom", "timezone": "Europe/London"},
    )
    assert location["city"] == "Mombasa"
    assert location["country"] == "KE"
    assert location["timezone"] == "Africa/Nairobi"


def test_relative_location_requires_user_selected_location(monkeypatch):
    monkeypatch.delenv("REVELAAI_DEFAULT_COUNTRY", raising=False)
    missing = research.resolve_research_location("Find news happening around me")
    assert missing["requires_location"] is True

    selected = research.resolve_research_location(
        "Find news happening around me",
        location=_location(),
    )
    assert selected["requires_location"] is False
    assert selected["country"] == "KE"


def test_untrusted_coordinates_are_not_used():
    denied = research.resolve_research_location(
        "Weather around me",
        location=_location(
            permission_granted=False,
            source="request_selection",
            latitude=-4.04,
            longitude=39.66,
        ),
    )
    assert denied["coordinates"] is None

    granted = research.resolve_research_location(
        "Weather around me",
        location=_location(
            permission_granted=True,
            source="browser_permission",
            latitude=-4.04,
            longitude=39.66,
            accuracy_m=35,
        ),
    )
    assert granted["coordinates"] == {
        "latitude": -4.04,
        "longitude": 39.66,
        "accuracy_m": 35,
    }


def test_invalid_timezone_uses_country_timezone():
    location = research.resolve_research_location(
        "News in Kenya",
        location={"country": "Kenya", "timezone": "../../etc/passwd"},
    )
    assert location["timezone"] == "Africa/Nairobi"


def test_last_24_hours_window_is_normalized_to_utc():
    window = research.parse_time_window(
        "Research the university staff strike over the past 24 hours",
        timezone_name="Africa/Nairobi",
    )
    assert window is not None
    assert window["label"] == "last_24_hours"
    assert window["end"].tzinfo == timezone.utc
    assert int((window["end"] - window["start"]).total_seconds()) == 86400


def test_relative_and_gdelt_publication_dates_are_parsed():
    relative = research.parse_publication_date("3 hours ago")
    gdelt = research.parse_publication_date("20261121T081500Z")
    assert relative is not None
    assert gdelt is not None
    assert (research._now() - relative).total_seconds() < 4 * 3600
    assert gdelt.isoformat().startswith("2026-11-21T08:15:00")


def test_strict_window_rejects_historical_and_undated_sources():
    window = research.parse_time_window("Research university staff strike over the past 24 hours")
    assert window is not None
    now = research._now()
    old = {
        "published_at": (now - timedelta(days=10)).isoformat(),
        "updated_at": None,
    }
    undated = {"published_at": None, "updated_at": None}
    recent_update = {
        "published_at": (now - timedelta(days=10)).isoformat(),
        "updated_at": (now - timedelta(hours=2)).isoformat(),
    }
    assert research._window_status(old, window, now) == ("outside_requested_window", False)
    assert research._window_status(undated, window, now) == ("date_unknown_excluded", False)
    assert research._window_status(recent_update, window, now) == ("updated_within_window", True)


def test_university_strike_plan_expands_into_distinct_geo_queries():
    location = research.resolve_research_location(
        "Research the university staff strike over the past 24 hours in Kenya"
    )
    window = research.parse_time_window("Research the university staff strike over the past 24 hours")
    plan = research.build_research_plan(
        "Research the university staff strike over the past 24 hours",
        location,
        window,
    )
    queries = plan["queries"]
    assert len(queries) >= 5
    assert any("lecturers" in query and "union" in query for query in queries)
    assert any("non-teaching" in query for query in queries)
    assert any("Ministry of Education" in query for query in queries)
    assert any("site:*.ac.ke" in query for query in queries)


def test_article_page_extractor_reads_jsonld_dates_author_publisher_and_canonical():
    from services.scraper import extract_page

    html = """
    <html><head>
      <title>University staff strike update</title>
      <meta property="og:description" content="Latest strike update">
      <link rel="canonical" href="/news/strike">
      <script type="application/ld+json">
        {
          "@context": "https://schema.org",
          "@type": "NewsArticle",
          "datePublished": "2026-11-21T08:00:00Z",
          "dateModified": "2026-11-21T09:00:00Z",
          "author": {"@type": "Person", "name": "Jane Reporter"},
          "publisher": {"@type": "Organization", "name": "Example News"}
        }
      </script>
    </head><body>
      <nav><p>Home Latest Menu</p></nav>
      <article><h1>University staff strike</h1><h2>Management response</h2>
        <p>University staff began industrial action after a pay dispute.</p>
        <p>Management says it is engaging union representatives.</p>
      </article>
    </body></html>
    """
    page = extract_page("https://example.org/archive", html)
    assert page["canonical_url"] == "https://example.org/news/strike"
    assert page["published_at"] == "2026-11-21T08:00:00Z"
    assert page["updated_at"] == "2026-11-21T09:00:00Z"
    assert page["author"] == "Jane Reporter"
    assert page["publisher"] == "Example News"
    assert "Management response" in page["headings"]
    assert "Home Latest Menu" not in page["content"]


def test_public_url_guard_rejects_private_network_targets(monkeypatch):
    import socket
    from services.scraper import _is_safe_public_url

    assert _is_safe_public_url("http://127.0.0.1/admin")[0] is False
    assert _is_safe_public_url("http://169.254.169.254/latest/meta-data")[0] is False
    assert _is_safe_public_url("file:///etc/passwd")[0] is False

    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *args, **kwargs: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.5", 443))
        ],
    )
    assert _is_safe_public_url("https://private-dns.example.org")[0] is False


def test_redirects_are_checked_before_following(monkeypatch):
    from services import scraper

    redirect = Mock()
    redirect.status_code = 302
    redirect.headers = {"Location": "http://127.0.0.1/private"}
    redirect.close = Mock()
    client = Mock()
    client.get.return_value = redirect
    monkeypatch.setattr(scraper, "_session", lambda: client)
    monkeypatch.setattr(scraper, "_is_safe_public_url", lambda url: (not url.startswith("http://127."), "blocked"))
    with pytest.raises(ValueError, match="unsafe_url"):
        scraper._safe_public_fetch("https://public.example.org/start")
    assert client.get.call_count == 1
    assert client.get.call_args.kwargs["allow_redirects"] is False


def test_javascript_fallback_is_opt_in(monkeypatch):
    from services.scraper import _render_javascript_page

    monkeypatch.delenv("REVELAAI_PLAYWRIGHT_ENABLED", raising=False)
    assert _render_javascript_page("https://example.org/article") == ""


def test_deep_research_expands_after_historical_results_and_inspects_sources(monkeypatch):
    from services import scraper

    monkeypatch.delenv("REVELAAI_DEFAULT_COUNTRY", raising=False)
    monkeypatch.setattr(research, "_cache_get", lambda *args: None)
    monkeypatch.setattr(research, "_cache_set", lambda *args: None)

    old_date = (research._now() - timedelta(days=30)).isoformat()
    recent_date = (research._now() - timedelta(hours=2)).isoformat()
    calls = []

    def fake_batch(queries, **kwargs):
        calls.append(list(queries))
        if len(calls) == 1:
            return (
                [{
                    "title": "Historical academic paper on university staff strikes",
                    "url": "https://journals.example.org/paper-1",
                    "snippet": "Effects of university staff strike action",
                    "published_at": old_date,
                    "provider": "serpapi",
                    "country": "GLOBAL",
                }],
                [],
                [{"query": queries[0], "provider": "serpapi"}],
            )
        return (
            [
                {
                    "title": "University staff strike update in Kenya",
                    "url": "https://ku.ac.ke/news/staff-strike",
                    "snippet": "University staff union strike update and management response",
                    "published_at": recent_date,
                    "provider": "brave_news",
                    "country": "GLOBAL",
                },
                {
                    "title": "Kenya university staff industrial action latest",
                    "url": "https://nation.africa/kenya/news/university-staff-action",
                    "snippet": "University staff strike, lecturers union and ministry response",
                    "published_at": recent_date,
                    "provider": "gdelt",
                    "country": "GLOBAL",
                },
            ],
            [],
            [
                {"query": queries[0], "provider": "brave_news"},
                {"query": queries[-1], "provider": "gdelt"},
            ],
        )

    monkeypatch.setattr(research, "_run_search_batch", fake_batch)
    monkeypatch.setattr(
        scraper,
        "_enrich",
        lambda item: {
            **item,
            "retrieved": True,
            "content": "University staff and lecturers began industrial action after a pay dispute. Management is engaging union officials.",
            "extraction_status": "extracted",
        },
    )

    result = research.run_deep_research(
        "Research the university staff strike over the past 24 hours",
        location=_location(),
        force_refresh=True,
    )
    assert len(calls) >= 4  # news + web discovery, then an adaptive second pass
    assert result["research_executed"] is True
    assert result["source_count"] == 2
    assert result["inspected_source_count"] == 2
    assert result["independent_domain_count"] == 2
    assert result["status"] == "sufficient_source_coverage"
    assert all(item["freshness_status"] == "within_requested_window" for item in result["sources"])
    assert any(item["freshness_status"] == "outside_requested_window" for item in result["excluded_sources"])
    assert any(item["stage"] == "expanding_research" for item in result["progress"])


def test_no_evidence_is_not_reported_as_success(monkeypatch):
    monkeypatch.setattr(research, "_cache_get", lambda *args: None)
    monkeypatch.setattr(research, "_cache_set", lambda *args: None)
    monkeypatch.setattr(research, "_run_search_batch", lambda queries, **kwargs: ([], [], [
        {"query": query, "provider": "gdelt"} for query in queries
    ]))
    result = research.run_deep_research(
        "Research current university staff strike news in Kenya over the past 24 hours",
        force_refresh=True,
    )
    assert result["status"] == "no_evidence"
    assert result["source_count"] == 0
    assert result["research_executed"] is True
    assert result["research_complete"] is False
    assert result["limitations"]


def test_missing_near_me_location_does_not_claim_search_executed(monkeypatch):
    monkeypatch.delenv("REVELAAI_DEFAULT_COUNTRY", raising=False)
    monkeypatch.setattr(
        research,
        "_run_search_batch",
        lambda *args, **kwargs: pytest.fail("Search must not run without required location"),
    )
    result = research.run_deep_research("Research strike news around me")
    assert result["status"] == "location_required"
    assert result["research_executed"] is False


def test_gemini_research_tool_calls_the_same_production_scraper(monkeypatch):
    from services import scraper
    from ai.gemini_tool_gateway import _dispatch_gemini_tool_impl

    received = {}
    def fake_search(**kwargs):
        received.update(kwargs)
        return {
            "status": "sufficient_source_coverage",
            "research_executed": True,
            "sources": [{"title": "Verified article", "url": "https://example.org/news"}],
            "source_count": 1,
            "inspected_source_count": 1,
            "independent_domain_count": 1,
            "providers_used": ["brave_news"],
            "queries_executed": [{"query": "university strike", "provider": "brave"}],
        }

    monkeypatch.setattr(scraper, "get_live_research", fake_search)
    location = _location(city="Kisumu")
    outcome = _dispatch_gemini_tool_impl(
        "revelaai_research",
        {"query": "Research latest university staff strike", "depth": "deep"},
        user_id=None,
        research_location=location,
        research_timezone="Africa/Nairobi",
    )
    assert outcome["status"] == "executed"
    assert outcome["executed"] is True
    assert received["location"] == location
    assert received["timezone_name"] == "Africa/Nairobi"
    assert received["limit"] == 10


def test_duplicate_articles_are_removed_by_canonical_url_and_title():
    duplicates = [
        {
            "title": "University staff strike latest",
            "url": "https://www.example.org/news/strike?utm_source=feed",
            "snippet": "University staff are on strike",
        },
        {
            "title": "University staff strike latest",
            "url": "https://example.org/news/strike",
            "snippet": "University staff are on strike",
        },
    ]
    unique = research._dedupe(duplicates)
    assert len(unique) == 1
    assert unique[0]["canonical_url"] == "https://example.org/news/strike"


def test_search_executes_multiple_providers_and_survives_a_provider_timeout(monkeypatch):
    import requests

    def success():
        return [{
            "title": "University staff strike update",
            "url": "https://news.example.org/strike",
            "snippet": "University strike",
        }]

    def fail():
        raise requests.Timeout("provider timeout")

    monkeypatch.setattr(
        research,
        "_provider_functions",
        lambda *args, **kwargs: [("provider_a", success), ("provider_b", fail)],
    )
    sources, errors, attempted = research._run_search_batch(
        ["university staff strike"],
        location={"country": "KE", "region_pack": "ke"},
        news=True,
        freshness="pd",
        lang="en",
        limit=5,
    )
    assert len(attempted) == 2
    assert len(sources) == 1
    assert errors == [{
        "provider": "provider_b",
        "query": "university staff strike",
        "code": "provider_timeout",
    }]


def test_provider_rate_limit_is_reported_without_aborting_search(monkeypatch):
    import requests

    response = Mock(status_code=429)
    def rate_limited():
        raise requests.HTTPError("rate limited", response=response)

    monkeypatch.setattr(
        research,
        "_provider_functions",
        lambda *args, **kwargs: [("rate_limited_provider", rate_limited)],
    )
    sources, errors, attempted = research._run_search_batch(
        ["university staff strike"],
        location={"country": "KE", "region_pack": "ke"},
        news=True,
        freshness="pd",
        lang="en",
        limit=5,
    )
    assert sources == []
    assert len(attempted) == 1
    assert errors[0]["code"] == "rate_limited"


def test_safe_public_fetch_enforces_streaming_byte_limit(monkeypatch):
    from services import scraper

    class FakeResponse:
        status_code = 200
        headers = {"Content-Type": "text/html", "Content-Length": "50"}
        url = "https://public.example.org"
        def iter_content(self, chunk_size):
            yield b"x" * 51
        def close(self):
            self.closed = True

    response = FakeResponse()
    client = Mock()
    client.get.return_value = response
    monkeypatch.setattr(scraper, "_session", lambda: client)
    monkeypatch.setattr(scraper, "_is_safe_public_url", lambda url: (True, None))
    with pytest.raises(ValueError, match="response_too_large"):
        scraper._safe_public_fetch(
            "https://public.example.org",
            max_bytes=50,
            allowed_content_types=("text/html",),
        )


def test_official_and_academic_source_classes_are_separate():
    assert research._source_category({"url": "https://education.go.ke/updates"})[0] == "official_government"
    assert research._source_category({"url": "https://www.ku.ac.ke/news"})[0] == "official_institution"
    assert research._source_category({"url": "https://arxiv.org/abs/1234"})[0] == "academic_research"


def test_future_publication_dates_are_rejected():
    now = research._now()
    window = {"start": now - timedelta(hours=24), "end": now}
    status, keep = research._window_status({
        "published_at": (now + timedelta(days=1)).isoformat(),
    }, window, now)
    assert status == "invalid_future_date"
    assert keep is False


def test_saved_user_location_is_read_from_preferences_without_ip_lookup(monkeypatch):
    from services import user_preferences

    record = Mock(settings_json={
        "language_region": {
            "research_location": {
                "city": "Kisumu",
                "country": "Kenya",
                "country_code": "KE",
                "timezone": "Africa/Nairobi",
                "latitude": -0.0917,
                "longitude": 34.7680,
            }
        }
    })

    class FakeSession:
        def __enter__(self):
            return self
        def __exit__(self, *args):
            return False
        def get(self, model, user_id):
            return record if user_id == "user-123" else None

    monkeypatch.setattr(user_preferences, "SessionLocal", lambda: FakeSession())
    location = user_preferences.get_user_research_location("user-123")
    assert location["city"] == "Kisumu"
    assert location["source"] == "saved_preference"
    assert "latitude" not in location
    assert "longitude" not in location


def test_partial_provider_failures_are_reported_with_surviving_evidence(monkeypatch):
    from services import scraper

    monkeypatch.setattr(research, "_cache_get", lambda *args: None)
    monkeypatch.setattr(research, "_cache_set", lambda *args: None)
    published = (research._now() - timedelta(hours=1)).isoformat()
    source = {
        "title": "University staff strike latest",
        "url": "https://ku.ac.ke/news/strike",
        "snippet": "University staff strike in Kenya",
        "published_at": published,
        "provider": "brave_news",
        "country": "GLOBAL",
    }

    def fake_batch(queries, **kwargs):
        return [source], [{"provider": "serpapi", "query": queries[0], "code": "provider_http_error"}], [
            {"query": queries[0], "provider": "brave"},
            {"query": queries[0], "provider": "serpapi"},
        ]

    monkeypatch.setattr(research, "_run_search_batch", fake_batch)
    monkeypatch.setattr(scraper, "_enrich", lambda item: {
        **item, "retrieved": True, "content": "University staff strike update from the institution."
    })
    result = research.run_deep_research(
        "Research university staff strike in Kenya over the past 24 hours",
        force_refresh=True,
    )
    assert result["research_executed"] is True
    assert result["source_count"] == 1
    assert "serpapi" in result["provider_failures"]
    assert result["status"] == "partial_evidence"
