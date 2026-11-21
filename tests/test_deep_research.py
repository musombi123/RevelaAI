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
    assert len(calls) == 2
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
