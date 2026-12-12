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
                    "provider": "tavily_news",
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
                {"query": queries[0], "provider": "tavily_news"},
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
            "providers_used": ["tavily_news"],
            "queries_executed": [{"query": "university strike", "provider": "tavily"}],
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
        "provider": "tavily_news",
        "country": "GLOBAL",
    }

    def fake_batch(queries, **kwargs):
        return [source], [{"provider": "serpapi", "query": queries[0], "code": "provider_http_error"}], [
            {"query": queries[0], "provider": "tavily"},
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


def test_explicit_country_overrides_saved_city_region_and_timezone():
    location = research.resolve_research_location(
        "Research current university strike updates in Kenya",
        location={
            "city": "London",
            "region": "Greater London",
            "country": "United Kingdom",
            "country_code": "GB",
            "timezone": "Europe/London",
            "source": "saved_preference",
            "confidence": "high",
        },
    )
    assert location["country"] == "KE"
    assert location["country_name"] == "Kenya"
    assert location["city"] == ""
    assert location["region"] == ""
    assert location["timezone"] == "Africa/Nairobi"
    assert location["source"] == "explicit_query"


def test_explicit_city_overrides_saved_timezone_and_coordinates():
    location = research.resolve_research_location(
        "Research university strike updates in Mombasa",
        location={
            "city": "London",
            "country": "United Kingdom",
            "timezone": "Europe/London",
            "permission_granted": True,
            "source": "browser_permission",
            "latitude": 51.5072,
            "longitude": -0.1276,
        },
    )
    assert location["city"] == "Mombasa"
    assert location["country"] == "KE"
    assert location["timezone"] == "Africa/Nairobi"
    assert location["coordinates"] is None


def test_custom_date_range_uses_user_timezone_and_inclusive_end_date():
    window = research.parse_time_window(
        "Research reports 2026-11-20 to 2026-11-21",
        timezone_name="Africa/Nairobi",
    )
    assert window is not None
    assert window["label"] == "2026-11-20_to_2026-11-21"
    assert window["timezone"] == "Africa/Nairobi"
    assert window["start"].isoformat() == "2026-11-19T21:00:00+00:00"
    assert window["end"] <= research._now()


def test_invalid_custom_date_range_is_rejected():
    assert research.parse_time_window(
        "Reports between 2026-11-22 and 2026-11-20"
    ) is None


def test_gdelt_seen_timestamp_is_not_misclassified_as_publication_date(monkeypatch):
    response = Mock()
    response.json.return_value = {
        "articles": [{
            "title": "Old academic paper re-indexed today",
            "url": "https://journals.example.org/old-strike-paper",
            "domain": "journals.example.org",
            "seendate": "20261121T090000Z",
            "sourceCountry": "KE",
            "language": "English",
        }]
    }
    monkeypatch.setattr(research, "_request", lambda *args, **kwargs: response)
    items = research._gdelt("university staff strike", "KE", "pd", 5)
    assert len(items) == 1
    assert items[0]["discovered_at"] == "20261121T090000Z"
    assert items[0]["published_at"] is None
    status, keep = research._window_status(
        items[0],
        research.parse_time_window("past 24 hours"),
        research._now(),
    )
    assert status == "date_unknown_excluded"
    assert keep is False


def test_retired_bing_rest_api_is_not_enabled_by_legacy_key_alone(monkeypatch):
    monkeypatch.setenv("BING_SEARCH_API_KEY", "old-key")
    monkeypatch.setenv("AZURE_BING_SEARCH_KEY", "old-key")
    monkeypatch.delenv("BING_SEARCH_API_ENDPOINT", raising=False)
    monkeypatch.delenv("BING_SEARCH_GATEWAY_KEY", raising=False)
    providers = research._provider_functions(
        "university staff strike", "KE", "ke", True, "pd", "en", 5
    )
    assert "bing" not in {name for name, _ in providers}
    assert research._bing("university strike", "KE", True, 5, "pd") == []


def test_provider_request_retries_rate_limit_then_recovers(monkeypatch):
    import requests

    limited = Mock()
    limited.status_code = 429
    limited.headers = {"Retry-After": "0"}
    limited.close = Mock()
    recovered = Mock()
    recovered.status_code = 200
    recovered.headers = {}
    recovered.raise_for_status = Mock()
    sequence = [limited, recovered]
    get = Mock(side_effect=lambda *args, **kwargs: sequence.pop(0))
    monkeypatch.setattr(requests, "get", get)
    monkeypatch.setattr(research.time, "sleep", lambda *_: None)
    result = research._request("https://search.example.org", params={"q": "test"})
    assert result is recovered
    assert get.call_count == 2


def test_deep_mode_increases_query_budget_and_page_inspection_budget(monkeypatch):
    from services import scraper

    monkeypatch.setattr(research, "_cache_get", lambda *args: None)
    monkeypatch.setattr(research, "_cache_set", lambda *args: None)
    observed = {"enriched": 0, "queries": 0}
    many = [
        {
            "title": f"University staff strike update number {i}",
            "url": f"https://publisher{i}.example.org/strike/{i}",
            "snippet": "University staff strike latest union and management update",
            "published_at": (research._now() - timedelta(hours=1)).isoformat(),
            "provider": "tavily_news",
            "country": "GLOBAL",
        }
        for i in range(14)
    ]

    def fake_batch(queries, **kwargs):
        observed["queries"] += len(queries)
        return many, [], [{"query": q, "provider": "tavily"} for q in queries]

    def fake_enrich(item):
        observed["enriched"] += 1
        return {**item, "retrieved": True, "content": "University staff strike update after a union meeting."}

    monkeypatch.setattr(research, "_run_search_batch", fake_batch)
    monkeypatch.setattr(scraper, "_enrich", fake_enrich)
    result = research.run_deep_research(
        "Research university staff strike latest in Kenya",
        depth="deep",
        limit=10,
        force_refresh=True,
    )
    assert result["research_plan"]["query_budget"] == research.MAX_DEEP_QUERIES
    assert observed["enriched"] > research.MAX_ENRICH
    assert observed["queries"] > research.MAX_QUERIES


def test_research_metadata_survives_orchestrator_online_normalization(monkeypatch):
    from ai import orchestrator as orchestrator_module

    research_result = {
        "available": True,
        "runtime_available": True,
        "status": "partial_evidence",
        "query": "university staff strike",
        "sources": [{
            "title": "University strike update",
            "url": "https://news.example.org/strike",
        }],
        "source_count": 1,
        "research_executed": True,
        "research_complete": True,
        "research_plan": {"queries": ["university staff strike Kenya"]},
        "queries_executed": [{"query": "university staff strike Kenya", "provider": "tavily"}],
        "providers_used": ["tavily_news"],
        "provider_failures": ["serpapi"],
        "location": {"country": "KE", "city": "Nairobi"},
        "time_window": {"label": "last_24_hours"},
        "progress": [{"stage": "searching_news", "status": "completed"}],
        "inspected_source_count": 1,
        "independent_domain_count": 1,
        "excluded_sources": [{"title": "old paper"}],
        "limitations": ["Only one independent publisher was found."],
        "errors": [{"provider": "serpapi", "code": "provider_http_error"}],
        "duration_ms": 1200,
    }
    monkeypatch.setattr(orchestrator_module, "get_live_research", lambda **kwargs: research_result)
    monkeypatch.setattr(orchestrator_module, "is_realtime_query", lambda _query: True)
    instance = orchestrator_module.Orchestrator.__new__(orchestrator_module.Orchestrator)
    monkeypatch.setattr(
        orchestrator_module.Orchestrator,
        "build_search_query",
        lambda self, message, domain: "university staff strike Kenya",
    )
    online = instance.gather_online_data(
        "Research university staff strike",
        research_location={"country": "KE", "city": "Nairobi"},
        research_timezone="Africa/Nairobi",
    )
    assert online["research_executed"] is True
    assert online["research_plan"] == research_result["research_plan"]
    assert online["queries_executed"] == research_result["queries_executed"]
    assert online["provider_failures"] == ["serpapi"]
    assert online["progress"] == research_result["progress"]
    assert online["limitations"] == research_result["limitations"]
    assert online["source_count"] == 1


def test_chat_research_metadata_exposes_links_without_full_documents():
    from fastapi_routes.chat import _public_research_metadata

    result = {
        "orchestrator": {
            "online": {
                "status": "partial_evidence",
                "research_executed": True,
                "research_complete": True,
                "progress": [{"stage": "verifying_evidence", "status": "completed"}],
                "sources": [{
                    "title": "University staff strike update",
                    "url": "https://news.example.org/strike",
                    "publisher": "Example News",
                    "published_at": "2026-11-21T08:00:00Z",
                    "updated_at": None,
                    "retrieved_at": "2026-11-21T09:00:00Z",
                    "content": "Long article body " * 500,
                    "extraction_status": "extracted",
                    "verification_status": "page_inspected_unverified",
                }, {
                    "title": "Invalid link",
                    "url": "javascript:alert(1)",
                }],
            }
        }
    }
    metadata = _public_research_metadata(result)
    assert metadata["research_executed"] is True
    assert metadata["progress"][0]["stage"] == "verifying_evidence"
    assert len(metadata["sources"]) == 1
    assert metadata["sources"][0]["url"] == "https://news.example.org/strike"
    assert len(metadata["sources"][0]["content_preview"]) <= 1200
    assert metadata["sources"][0]["verification_status"] == "page_inspected_unverified"


def test_geographic_query_expansion_uses_country_names_not_iso_only():
    location = research.resolve_research_location("Research university staff strike in Kenya")
    plan = research.build_research_plan(
        "Research university staff strike over the past 24 hours",
        location,
        research.parse_time_window("over the past 24 hours"),
    )
    assert any("Kenya" in query for query in plan["queries"])
    assert any("KE" not in query for query in plan["queries"] if "union" in query or "Ministry" in query)


def test_rss_updated_timestamp_does_not_become_original_publication_date(monkeypatch):
    response = Mock()
    response.content = b"<rss/>"
    updated = (research._now() - timedelta(hours=1)).isoformat()
    feed = Mock()
    feed.entries = [{
        "title": "University strike update",
        "link": "https://news.example.org/strike",
        "summary": "Union announcement",
        "updated": updated,
        "source": {"title": "Example News"},
    }]
    monkeypatch.setattr(research, "_request", lambda *args, **kwargs: response)
    monkeypatch.setattr(research.feedparser, "parse", lambda _content: feed)
    result = research._google_news_rss("university strike", "KE", "en", 5)
    assert result[0]["published_at"] is None
    assert result[0]["updated_at"] == updated
    status, keep = research._window_status(
        result[0],
        research.parse_time_window("past 24 hours"),
        research._now(),
    )
    assert status == "updated_within_window"
    assert keep is True


def test_geography_dependent_strike_research_requires_explicit_or_saved_region(monkeypatch):
    monkeypatch.delenv("REVELAAI_DEFAULT_COUNTRY", raising=False)
    location = research.resolve_research_location(
        "Research university staff strike over the past 24 hours"
    )
    assert location["requires_location"] is True
    result = research.run_deep_research(
        "Research university staff strike over the past 24 hours"
    )
    assert result["status"] == "location_required"
    assert result["research_executed"] is False


def test_explicit_global_scope_does_not_require_a_local_location(monkeypatch):
    monkeypatch.delenv("REVELAAI_DEFAULT_COUNTRY", raising=False)
    location = research.resolve_research_location(
        "Compare university staff strikes worldwide over the past 24 hours"
    )
    assert location["requires_location"] is False
    assert location["country"] == "GLOBAL"


def test_research_metadata_helper_preserves_provider_page_age_separately():
    from fastapi_routes.chat import _public_research_metadata

    metadata = _public_research_metadata({
        "orchestrator": {
            "online": {
                "sources": [{
                    "title": "Freshness hint only",
                    "url": "https://news.example.org/article",
                    "provider_page_age": "2 hours ago",
                    "published_at": None,
                    "updated_at": None,
                }]
            }
        }
    })
    assert metadata["sources"][0]["provider_page_age"] == "2 hours ago"
    assert metadata["sources"][0]["published_at"] is None


def test_permissioned_coordinates_alone_resolve_near_me_research():
    location = research.resolve_research_location(
        "Research current power outage around me",
        location={
            "source": "browser_permission",
            "permission_granted": True,
            "latitude": -4.0435,
            "longitude": 39.6682,
            "accuracy_m": 40,
            "timezone": "Africa/Nairobi",
        },
    )
    assert location["requires_location"] is False
    assert location["coordinates"]["latitude"] == -4.0435
    assert location["timezone"] == "Africa/Nairobi"
    plan = research.build_research_plan("Research power outage around me", location)
    assert "-4.0435" in plan["queries"][0]
    assert "39.6682" in plan["queries"][0]


def test_common_country_timezones_are_resolved_from_explicit_query():
    location = research.resolve_research_location(
        "Research public transport strike in France"
    )
    assert location["country"] == "FR"
    assert location["country_name"] == "France"
    assert location["timezone"] == "Europe/Paris"


def test_custom_date_range_adds_provider_date_operators_once(monkeypatch):
    captured = {}
    monkeypatch.setenv("SERPAPI_API_KEY", "test-key")
    monkeypatch.setattr(
        research,
        "_serpapi",
        lambda query, country, news, limit: captured.update(
            query=query, country=country, news=news, limit=limit
        ) or [],
    )
    start = research.parse_time_window(
        "Research reports 2026-11-10 to 2026-11-15",
        timezone_name="Africa/Nairobi",
    )
    providers = dict(research._provider_functions(
        "university staff strike",
        "KE",
        "ke",
        True,
        "",
        "en",
        5,
        start,
    ))
    providers["serpapi"]()
    assert captured["query"] == "university staff strike after:2026-11-10 before:2026-11-16"
    assert captured["query"].count("after:") == 1
    assert captured["query"].count("before:") == 1


def test_gdelt_uses_exact_custom_range_start_and_end_parameters(monkeypatch):
    response = Mock()
    response.json.return_value = {"articles": []}
    captured = {}
    def fake_request(url, *, params=None, **kwargs):
        captured.update(url=url, params=params)
        return response
    monkeypatch.setattr(research, "_request", fake_request)
    window = research.parse_time_window(
        "Research reports 2026-11-10 to 2026-11-15",
        timezone_name="Africa/Nairobi",
    )
    assert window is not None
    assert research._gdelt("university staff strike", "KE", "", 10, window) == []
    assert captured["params"]["startdatetime"] == window["start"].strftime("%Y%m%d%H%M%S")
    assert captured["params"]["enddatetime"] == window["end"].strftime("%Y%m%d%H%M%S")
    assert "timespan" not in captured["params"]


def test_custom_date_range_run_does_not_fall_back_to_rolling_month(monkeypatch):
    monkeypatch.setattr(research, "_cache_get", lambda *args: None)
    monkeypatch.setattr(research, "_cache_set", lambda *args: None)
    seen = []
    def fake_batch(queries, **kwargs):
        seen.append({"queries": list(queries), **kwargs})
        return [], [], [{"query": q, "provider": "gdelt"} for q in queries]
    monkeypatch.setattr(research, "_run_search_batch", fake_batch)
    result = research.run_deep_research(
        "Research university staff strike reports",
        location={"country": "Kenya", "country_code": "KE", "timezone": "Africa/Nairobi"},
        time_window="2026-11-10 to 2026-11-15",
        force_refresh=True,
    )
    assert result["time_window"]["label"] == "2026-11-10_to_2026-11-15"
    assert seen
    assert all(batch["freshness"] == "" for batch in seen)
    assert all(batch["time_window"]["label"] == "2026-11-10_to_2026-11-15" for batch in seen)
    assert all("after:" not in query for batch in seen for query in batch["queries"])


def test_kenya_university_strike_plan_reaches_both_official_domains():
    location = research.resolve_research_location("Research university staff strike in Kenya")
    plan = research.build_research_plan(
        "Research university staff strike over the past 24 hours",
        location,
        research.parse_time_window("over the past 24 hours"),
    )
    assert plan["query_budget"] >= 9
    assert any("site:*.ac.ke" in query for query in plan["queries"])
    assert any("site:education.go.ke" in query for query in plan["queries"])


def test_provider_circuit_breaker_opens_and_resets_after_success(monkeypatch):
    provider = "test-provider-circuit"
    research._PROVIDER_STATE.pop(provider, None)
    monkeypatch.setenv("REVELAAI_PROVIDER_CIRCUIT_FAILURES", "3")
    monkeypatch.setenv("REVELAAI_PROVIDER_CIRCUIT_COOLDOWN", "60")
    assert research._provider_circuit_open(provider) is False
    for _ in range(3):
        research._record_provider_result(provider, success=False)
    assert research._provider_circuit_open(provider) is True
    research._record_provider_result(provider, success=True)
    assert research._provider_circuit_open(provider) is False
    research._PROVIDER_STATE.pop(provider, None)


def test_structured_date_window_activates_news_and_web_research(monkeypatch):
    monkeypatch.setattr(research, "_cache_get", lambda *args: None)
    monkeypatch.setattr(research, "_cache_set", lambda *args: None)
    calls = []
    def fake_batch(queries, **kwargs):
        calls.append(kwargs)
        return [], [], [{"query": q, "provider": "provider"} for q in queries]
    monkeypatch.setattr(research, "_run_search_batch", fake_batch)
    result = research.run_deep_research(
        "Research consumer price index movement",
        location={"country": "Kenya", "country_code": "KE", "timezone": "Africa/Nairobi"},
        time_window="2026-11-10 to 2026-11-15",
        force_refresh=True,
    )
    assert result["realtime"] is True
    assert any(call["news"] is True for call in calls)
    assert any(call["news"] is False for call in calls)


def test_string_location_survives_api_label_normalization():
    location = research.resolve_research_location(
        "Research university staff strike",
        location={"label": "Mombasa, Kenya"},
    )
    assert location["city"] == "Mombasa"
    assert location["country"] == "KE"
    assert location["source"] == "request_selection"
    assert location["requires_location"] is False


def test_single_city_location_string_resolves_known_country():
    location = research.resolve_research_location(
        "Research local university staff strike",
        location="Mombasa",
    )
    assert location["city"] == "Mombasa"
    assert location["country"] == "KE"
    assert location["requires_location"] is False


def test_lowercase_city_after_time_phrase_is_explicit_location():
    location = research.resolve_research_location(
        "Research the university staff strike over the past 24 hours in mombasa",
        location={
            "city": "London",
            "country": "United Kingdom",
            "timezone": "Europe/London",
        },
    )
    assert location["city"] == "Mombasa"
    assert location["country"] == "KE"
    assert location["timezone"] == "Africa/Nairobi"
    assert location["source"] == "explicit_query"


def test_research_complete_requires_sufficient_evidence_not_only_provider_calls(monkeypatch):
    monkeypatch.setattr(research, "_cache_get", lambda *args: None)
    monkeypatch.setattr(research, "_cache_set", lambda *args: None)
    monkeypatch.setattr(research, "_run_search_batch", lambda queries, **kwargs: (
        [{
            "title": "One university strike update",
            "url": "https://single.example.org/strike",
            "snippet": "University staff strike update",
            "published_at": research._now().isoformat(),
            "provider": "tavily_news",
        }],
        [],
        [{"query": q, "provider": "tavily"} for q in queries],
    ))
    from services import scraper
    monkeypatch.setattr(scraper, "_enrich", lambda item: {
        **item, "retrieved": True, "content": "University staff strike update from one publisher."
    })
    result = research.run_deep_research(
        "Research university staff strike in Kenya",
        force_refresh=True,
    )
    assert result["research_executed"] is True
    assert result["research_complete"] is False
    assert result["status"] == "partial_evidence"


def test_natural_shorthand_time_windows():
    expected = {"last hour": 3600, "last day": 86400, "last week": 604800, "last month": 2592000}
    for phrase, seconds in expected.items():
        window = research.parse_time_window(f"Research updates over the {phrase}")
        assert window is not None
        assert abs((window["end"] - window["start"]).total_seconds() - seconds) < 2


def test_future_or_reversed_custom_range_returns_invalid_window_without_search(monkeypatch):
    monkeypatch.delenv("REVELAAI_DEFAULT_COUNTRY", raising=False)
    monkeypatch.setattr(
        research,
        "_run_search_batch",
        lambda *args, **kwargs: pytest.fail("Invalid date window must not execute a search"),
    )
    result = research.run_deep_research(
        "Research economic updates",
        location={"country": "Kenya", "country_code": "KE"},
        time_window="2030-01-01 to 2030-01-02",
    )
    assert result["status"] == "invalid_time_window"
    assert result["research_executed"] is False
    assert result["research_complete"] is False


def test_visible_time_element_is_used_for_publication_metadata():
    from services.scraper import extract_page

    html = """
    <html><head><title>Campus strike</title></head><body>
      <article>
        <h1>University staff strike</h1>
        <time datetime="2026-11-21T08:30:00Z">21 November 2026</time>
        <p>University staff have started industrial action after negotiations failed.</p>
      </article>
    </body></html>
    """
    page = extract_page("https://news.example.org/strike", html)
    assert page["published_at"] == "2026-11-21T08:30:00Z"


def test_public_fetch_helpers_respect_robots_policy(monkeypatch):
    from services import scraper

    monkeypatch.setattr(scraper, "_robots_allowed", lambda _url: False)
    monkeypatch.setattr(
        scraper,
        "_safe_public_fetch",
        lambda *args, **kwargs: pytest.fail("Disallowed page must not be fetched"),
    )
    assert scraper.fetch("https://example.org/private") == ""
    monkeypatch.setattr(scraper, "_is_safe_public_url", lambda _url: (True, None))
    result = scraper.fetch_url_source("https://example.org/private")
    assert result["retrieved"] is False
    assert result["error"]["code"] == "robots_disallowed"


def test_direct_url_retrieval_does_not_claim_publication_freshness(monkeypatch):
    from services import scraper

    monkeypatch.setattr(scraper, "fetch_url_source", lambda url: {
        "url": url,
        "retrieved": True,
        "retrieved_at": "2026-11-21T10:00:00Z",
        "published_at": None,
    })
    result = scraper.fetch_direct_urls(["https://example.org/page"])
    assert result["sources"][0]["freshness"] == "not_date_verified"


def test_swahili_university_strike_query_expands_to_english_and_swahili_variants():
    question = "Tafiti mgomo wa wafanyakazi wa vyuo vikuu Mombasa katika saa 24 zilizopita"
    location = research.resolve_research_location(question)
    assert location["country"] == "KE"
    assert location["city"] == "Mombasa"
    plan = research.build_research_plan(
        question,
        location,
        research.parse_time_window("past 24 hours"),
    )
    assert "university" in plan["topic"].casefold()
    assert "strike" in plan["topic"].casefold()
    assert any("lecturers" in query and "union" in query for query in plan["queries"])
    assert any("mgomo" in query for query in plan["queries"])


def test_swahili_time_phrases_produce_exact_freshness_windows():
    hour_window = research.parse_time_window(
        "Tafiti mgomo wa vyuo vikuu katika saa 24 zilizopita",
        timezone_name="Africa/Nairobi",
    )
    day_window = research.parse_time_window(
        "Tafiti taarifa za mgomo siku 7 zilizopita",
        timezone_name="Africa/Nairobi",
    )
    assert hour_window is not None
    assert hour_window["label"] == "last_24_hours"
    assert int((hour_window["end"] - hour_window["start"]).total_seconds()) == 86400
    assert day_window is not None
    assert day_window["label"] == "last_168_hours"


def test_unknown_publisher_geography_is_not_filled_from_search_target(monkeypatch):
    from services import scraper

    monkeypatch.setattr(research, "_cache_get", lambda *args: None)
    monkeypatch.setattr(research, "_cache_set", lambda *args: None)
    published = research._now().isoformat()
    source = {
        "title": "University staff strike update",
        "url": "https://international.example.org/strike",
        "snippet": "University staff strike and union response",
        "published_at": published,
        "country": "GLOBAL",
        "provider": "tavily_news",
    }
    monkeypatch.setattr(research, "_run_search_batch", lambda queries, **kwargs: (
        [source],
        [],
        [{"query": q, "provider": "tavily"} for q in queries],
    ))
    monkeypatch.setattr(scraper, "_enrich", lambda item: {
        **item, "retrieved": True, "content": "University staff strike and union response.",
    })
    result = research.run_deep_research(
        "Research university staff strike in Kenya",
        force_refresh=True,
    )
    assert result["sources"]
    assert result["sources"][0]["country"] is None
    assert result["sources"][0]["region"] is None
    assert result["sources"][0]["city"] is None
    assert result["location"]["country"] == "KE"


def test_regional_rss_country_name_is_normalized_for_filtering(monkeypatch):
    from research_global import engine as global_engine

    monkeypatch.setattr(global_engine, "_pack", lambda region: {
        "rss_sources": [{
            "country": "Kenya",
            "url": "https://rss.example.org/kenya.xml",
            "name": "Kenya News",
            "language": "en",
        }]
    })
    response = Mock()
    response.content = b"<rss/>"
    feed = Mock()
    feed.entries = [{
        "title": "University staff strike in Kenya",
        "link": "https://news.example.org/strike",
        "summary": "Staff union strike latest.",
        "published": "2026-11-21T08:00:00Z",
    }]
    monkeypatch.setattr(research, "_request", lambda *args, **kwargs: response)
    monkeypatch.setattr(research.feedparser, "parse", lambda _content: feed)
    results = research._regional_rss("university staff strike", "KE", "global", 5)
    assert len(results) == 1
    assert results[0]["country"] == "KE"


def test_per_provider_rate_limiter_spaces_calls(monkeypatch):
    provider = "test-rate-provider"
    research._PROVIDER_NEXT_SLOT.pop(provider, None)
    monkeypatch.setenv("REVELAAI_PROVIDER_MIN_INTERVAL", "0.25")
    clock = {"now": 10.0}
    sleeps = []
    monkeypatch.setattr(research.time, "monotonic", lambda: clock["now"])
    def fake_sleep(delay):
        sleeps.append(delay)
        clock["now"] += delay
    monkeypatch.setattr(research.time, "sleep", fake_sleep)
    research._wait_for_provider_slot(provider)
    research._wait_for_provider_slot(provider)
    assert sleeps == [0.25]
    research._PROVIDER_NEXT_SLOT.pop(provider, None)

def test_tavily_adapter_maps_news_results_and_uses_low_cost_basic_search(monkeypatch):
    monkeypatch.setenv("TAVILY_API_KEY", "test-tavily-key")
    monkeypatch.delenv("TAVILY_SEARCH_DEPTH", raising=False)
    captured = {}
    response = Mock()
    response.json.return_value = {
        "results": [{
            "title": "University staff strike update",
            "url": "https://news.example.org/university-strike",
            "content": "The staff union says the strike continues.",
            "published_date": "2026-11-21T08:00:00Z",
            "score": 0.91,
        }],
        "usage": {"credits": 1},
    }

    def post(url, *, payload, headers=None):
        captured.update({"url": url, "payload": payload, "headers": headers})
        return response

    monkeypatch.setattr(research, "_post_request", post)
    monkeypatch.setattr(research, "_wait_for_provider_slot", lambda _provider: None)
    results = research._tavily(
        "university staff strike Mombasa",
        "KE",
        True,
        5,
        "pd",
        lang="en",
    )
    assert captured["url"] == "https://api.tavily.com/search"
    assert captured["headers"]["Authorization"] == "Bearer test-tavily-key"
    assert captured["payload"]["topic"] == "news"
    assert captured["payload"]["search_depth"] == "basic"
    assert captured["payload"]["time_range"] == "day"
    assert captured["payload"]["include_published_date"] is True
    assert captured["payload"]["country"] == "Kenya"
    assert results[0]["provider"] == "tavily_news"
    assert results[0]["published_at"] == "2026-11-21T08:00:00Z"


def test_tavily_adapter_passes_exact_custom_date_range(monkeypatch):
    monkeypatch.setenv("TAVILY_API_KEY", "test-tavily-key")
    captured = {}
    response = Mock()
    response.json.return_value = {"results": []}

    def post(_url, *, payload, headers=None):
        captured.update(payload)
        return response

    monkeypatch.setattr(research, "_post_request", post)
    monkeypatch.setattr(research, "_wait_for_provider_slot", lambda _provider: None)
    window = {
        "label": "2026-11-18_to_2026-11-21",
        "start": research.parse_publication_date("2026-11-18"),
        "end": research.parse_publication_date("2026-11-21"),
    }
    research._tavily("university staff strike", "KE", True, 5, "", window)
    assert captured["start_date"] == "2026-11-18"
    assert captured["end_date"] == "2026-11-21"
    assert captured["filter_by_published_date"] is True


def test_provider_registry_prefers_tavily_and_keeps_keyless_sources(monkeypatch):
    for name in (
        "SERPAPI_API_KEY", "SERPAPI_KEY", "TAVILY_API_KEY", "BRAVE_SEARCH_API_KEY",
        "BRAVE_API_KEY", "BING_SEARCH_API_ENDPOINT", "BING_SEARCH_GATEWAY_KEY",
        "GOOGLE_CSE_API_KEY", "GOOGLE_CUSTOM_SEARCH_API_KEY", "GOOGLE_CSE_CX",
        "GOOGLE_CUSTOM_SEARCH_CX", "SEARXNG_BASE_URL",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("TAVILY_API_KEY", "test-tavily-key")
    monkeypatch.setenv("SERPAPI_API_KEY", "test-serp-key")
    monkeypatch.setattr(research, "_provider_circuit_open", lambda _provider: False)

    providers = research._provider_functions(
        "university staff strike",
        "KE",
        "ke",
        True,
        "pd",
        "en",
        5,
    )
    names = [name for name, _fn in providers]
    assert names[0] == "tavily"
    assert "serpapi" in names
    assert "gdelt" in names
    assert "google_news_rss" in names
    assert "regional_rss" in names
    assert "duckduckgo" in names
    assert "brave" not in names


def test_serpapi_runs_only_as_fallback_when_tavily_has_no_results(monkeypatch):
    monkeypatch.setenv("SERPAPI_API_KEY", "test-serp-key")
    calls = []

    def tavily_empty():
        return []

    def free_news():
        return [{
            "title": "Regional university strike coverage",
            "url": "https://regional.example.org/strike",
            "snippet": "Staff strike update",
            "provider": "gdelt",
        }]

    def serpapi(query, country, news, limit):
        calls.append((query, country, news, limit))
        return [{
            "title": "University staff strike update",
            "url": "https://news.example.org/strike",
            "snippet": "Union confirms action is ongoing",
            "provider": "serpapi_news",
        }]

    monkeypatch.setattr(
        research,
        "_provider_functions",
        lambda *args, **kwargs: [("tavily", tavily_empty), ("gdelt", free_news)],
    )
    monkeypatch.setattr(research, "_serpapi", serpapi)
    monkeypatch.setattr(research, "_provider_circuit_open", lambda _provider: False)
    monkeypatch.setattr(research, "_record_provider_result", lambda *args, **kwargs: None)

    sources, errors, attempted = research._run_search_batch(
        ["university staff strike"],
        location={"country": "KE", "region_pack": "ke"},
        news=True,
        freshness="pd",
        lang="en",
        limit=5,
    )
    assert not errors
    assert len(calls) == 1
    assert {item["provider"] for item in attempted} == {"tavily", "gdelt", "serpapi"}
    fallback = [item for item in attempted if item.get("role") == "fallback"]
    assert len(fallback) == 1
    assert len(sources) == 2

def test_successful_tavily_results_do_not_consume_serpapi_quota(monkeypatch):
    monkeypatch.setenv("SERPAPI_API_KEY", "test-serp-key")
    calls = []

    def tavily_success():
        return [{
            "title": "University staff strike update",
            "url": "https://news.example.org/strike",
            "snippet": "The union confirms its current position.",
            "provider": "tavily_news",
        }]

    def serpapi_should_not_run(*args, **kwargs):
        calls.append("serpapi")
        return []

    monkeypatch.setattr(
        research,
        "_provider_functions",
        lambda *args, **kwargs: [
            ("tavily", tavily_success),
            ("serpapi", lambda: serpapi_should_not_run()),
            ("gdelt", lambda: []),
        ],
    )
    monkeypatch.setattr(research, "_record_provider_result", lambda *args, **kwargs: None)
    monkeypatch.setattr(research, "_provider_circuit_open", lambda _provider: False)

    sources, errors, attempted = research._run_search_batch(
        ["university staff strike"],
        location={"country": "KE", "region_pack": "ke"},
        news=True,
        freshness="pd",
        lang="en",
        limit=5,
    )
    assert not errors
    assert len(sources) == 1
    assert calls == []
    assert {item["provider"] for item in attempted} == {"tavily", "gdelt"}


def test_paid_provider_query_budget_does_not_reduce_keyless_discovery(monkeypatch):
    monkeypatch.setenv("TAVILY_API_KEY", "test-tavily-key")
    monkeypatch.setenv("SERPAPI_API_KEY", "test-serp-key")
    monkeypatch.setenv("REVELAAI_API_PROVIDER_QUERIES_PER_BATCH", "1")
    tavily_queries = []
    serpapi_queries = []
    free_queries = []

    def providers_for(query, *args, **kwargs):
        return [
            ("tavily", lambda: (tavily_queries.append(query) or [])),
            ("serpapi", lambda: (_ for _ in ()).throw(AssertionError("SerpAPI must run only through the bounded fallback"))),
            ("gdelt", lambda: (free_queries.append(query) or [])),
        ]

    def fake_serpapi(query, country, news, limit):
        serpapi_queries.append(query)
        return []

    monkeypatch.setattr(research, "_provider_functions", providers_for)
    monkeypatch.setattr(research, "_serpapi", fake_serpapi)
    monkeypatch.setattr(research, "_record_provider_result", lambda *args, **kwargs: None)
    monkeypatch.setattr(research, "_provider_circuit_open", lambda _provider: False)

    sources, errors, attempted = research._run_search_batch(
        ["query one", "query two", "query three"],
        location={"country": "KE", "region_pack": "ke"},
        news=True,
        freshness="pd",
        lang="en",
        limit=5,
    )
    assert not sources
    assert not errors
    assert tavily_queries == ["query one"]
    assert serpapi_queries == ["query one"]
    assert free_queries == ["query one", "query two", "query three"]
    assert sum(item["provider"] == "tavily" for item in attempted) == 1
    assert sum(item["provider"] == "gdelt" for item in attempted) == 3

