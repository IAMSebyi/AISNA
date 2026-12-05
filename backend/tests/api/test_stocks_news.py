import time
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from fastapi.testclient import TestClient

from app.agents.news_importance import NewsImportanceAgent
from app.api.v1.endpoints import stocks
from app.main import app
from app.services import news_cache, news_decay, news_providers
from app.services.news_providers import (
    NewsProviderError,
    NewsRateLimitError,
    YahooFinanceNewsProvider,
)

client = TestClient(app)
_FIXTURE_NOW = datetime(2026, 5, 13, 0, 0, tzinfo=timezone(timedelta(0))).timestamp()


@pytest.fixture(autouse=True)
def isolate_news_dependencies(tmp_path, monkeypatch):
    news_cache.clear()
    monkeypatch.setattr(stocks.settings, "NEWS_CACHE_DIR", str(tmp_path / "news"))
    monkeypatch.setattr(stocks.settings, "OPENAI_API_KEY", None)
    monkeypatch.setattr(news_decay, "get_current_timestamp", lambda: _FIXTURE_NOW)
    monkeypatch.setattr(news_providers.httpx, "AsyncClient", FailingAsyncClient)
    install_fake_yfinance(monkeypatch, [])
    yield
    news_cache.clear()


class FakeResponse:
    def __init__(self, payload: dict, status_code: int = 200):
        self.payload = payload
        self.status_code = status_code

    def raise_for_status(self):
        if self.status_code >= 400:
            request = httpx.Request("GET", news_providers.ALPHA_VANTAGE_NEWS_URL)
            response = httpx.Response(self.status_code, request=request)
            raise httpx.HTTPStatusError(
                f"HTTP {self.status_code}",
                request=request,
                response=response,
            )

    def json(self):
        return self.payload


class FakeAsyncClient:
    def __init__(self, payload: dict, captured_request: dict, status_code: int = 200):
        self.payload = payload
        self.captured_request = captured_request
        self.status_code = status_code

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, traceback):
        return None

    async def get(self, url: str, *, params: dict, timeout: float):
        self.captured_request.update(
            {
                "url": url,
                "params": params,
                "timeout": timeout,
            }
        )
        return FakeResponse(self.payload, status_code=self.status_code)


class FailingAsyncClient:
    def __init__(self, exc: Exception | None = None):
        self.exc = exc or httpx.ConnectError("provider unavailable")

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, traceback):
        return None

    async def get(self, url: str, *, params: dict, timeout: float):
        raise self.exc


class FakeYFinanceTicker:
    def __init__(self, symbol: str, news_items: list[dict] | None = None, error: Exception | None = None):
        self.symbol = symbol
        self._news_items = news_items if news_items is not None else []
        self._error = error

    @property
    def news(self):
        if self._error is not None:
            raise self._error
        return self._news_items


def install_fake_alpha_vantage(monkeypatch, payload: dict, status_code: int = 200) -> dict:
    captured_request = {}

    def fake_async_client():
        return FakeAsyncClient(payload, captured_request, status_code=status_code)

    monkeypatch.setattr(news_providers.httpx, "AsyncClient", fake_async_client)
    return captured_request


def install_fake_yfinance(monkeypatch, news_items: list[dict]) -> list[str]:
    requested_symbols: list[str] = []

    def fake_ticker(symbol: str):
        requested_symbols.append(symbol)
        return FakeYFinanceTicker(symbol, news_items=news_items)

    monkeypatch.setattr(news_providers.yf, "Ticker", fake_ticker)
    return requested_symbols


def install_failing_yfinance(monkeypatch, error: Exception | None = None) -> list[str]:
    requested_symbols: list[str] = []
    exc = error or RuntimeError("Yahoo Finance unavailable")

    def fake_ticker(symbol: str):
        requested_symbols.append(symbol)
        return FakeYFinanceTicker(symbol, error=exc)

    monkeypatch.setattr(news_providers.yf, "Ticker", fake_ticker)
    return requested_symbols


_AAPL_FEED = {
    "feed": [
        {
            "title": "Apple shares rise after services growth",
            "source": "Reuters",
            "url": "https://example.com/aapl-services",
            "time_published": "20260510T123000",
            "summary": "Apple services revenue continued to grow.",
            "overall_sentiment_label": "Positive",
            "category_within_source": "Markets",
            "ticker_sentiment": [
                {
                    "ticker": "AAPL",
                    "relevance_score": "0.91",
                    "ticker_sentiment_score": "0.42",
                    "ticker_sentiment_label": "Somewhat-Bullish",
                }
            ],
        }
    ]
}

_YF_NESTED_AAPL_NEWS = [
    {
        "id": "yf-1",
        "content": {
            "id": "yf-1",
            "contentType": "STORY",
            "title": "Apple expands iPhone manufacturing capacity",
            "summary": "Apple plans to increase iPhone assembly output this quarter.",
            "pubDate": "2026-05-12T14:20:00Z",
            "provider": {"displayName": "Yahoo Finance"},
            "canonicalUrl": {"url": "https://finance.yahoo.com/news/apple-iphone-capacity"},
        },
    }
]


def test_stock_news_maps_alpha_vantage_articles(monkeypatch):
    captured_request = install_fake_alpha_vantage(monkeypatch, _AAPL_FEED)
    yf_calls = install_fake_yfinance(monkeypatch, _YF_NESTED_AAPL_NEWS)

    response = client.get("/api/v1/stocks/aapl/news?limit=1")

    assert response.status_code == 200
    assert yf_calls == []
    assert captured_request["url"] == news_providers.ALPHA_VANTAGE_NEWS_URL
    assert captured_request["params"]["function"] == "NEWS_SENTIMENT"
    assert captured_request["params"]["tickers"] == "AAPL"
    assert captured_request["timeout"] == 10.0

    articles = response.json()
    assert articles == [
        {
            "source": "Reuters",
            "time": "20260510T123000",
            "title": "Apple shares rise after services growth",
            "sentiment": "Somewhat-Bullish",
            "sentiment_score": 0.42,
            "relevance_score": 0.91,
            "overall_sentiment": "Positive",
            "category": "Markets",
            "url": "https://example.com/aapl-services",
            "published_at": "2026-05-10",
            "description": "Apple services revenue continued to grow.",
            "content": "Apple services revenue continued to grow.",
            "fallback": False,
        }
    ]


def test_stock_news_returns_fallback_when_all_providers_have_no_articles(monkeypatch):
    install_fake_alpha_vantage(monkeypatch, {"Note": "API limit reached"})
    yf_calls = install_fake_yfinance(monkeypatch, [])

    response = client.get("/api/v1/stocks/tsla/news")

    assert response.status_code == 200
    assert yf_calls == ["TSLA"]
    articles = response.json()
    assert len(articles) == 1
    assert articles[0]["source"] == "Alpha Vantage Fallback"
    assert articles[0]["title"] == "TSLA news temporarily unavailable"
    assert articles[0]["sentiment"] == "Neutral"
    assert articles[0]["overall_sentiment"] == "Neutral"
    assert articles[0]["fallback"] is True


def test_stock_news_filters_articles_without_requested_company_context(monkeypatch):
    install_fake_alpha_vantage(
        monkeypatch,
        {
            "feed": [
                {
                    "title": "GitLab shares fall after restructuring plan",
                    "source": "Investing.com",
                    "url": "https://example.com/gitlab",
                    "time_published": "20260510T123000",
                    "summary": "GitLab discussed restructuring plans and customer retention risks.",
                    "overall_sentiment_label": "Neutral",
                    "category_within_source": "General",
                    "ticker_sentiment": [
                        {
                            "ticker": "MSFT",
                            "relevance_score": "0.62",
                            "ticker_sentiment_score": "0.14",
                            "ticker_sentiment_label": "Neutral",
                        }
                    ],
                },
                {
                    "title": "Microsoft cloud revenue remains resilient",
                    "source": "Reuters",
                    "url": "https://example.com/msft-cloud",
                    "time_published": "20260510T123000",
                    "summary": "Microsoft Azure revenue continued to grow despite cautious software spending.",
                    "overall_sentiment_label": "Somewhat-Bullish",
                    "category_within_source": "Markets",
                    "ticker_sentiment": [
                        {
                            "ticker": "MSFT",
                            "relevance_score": "0.78",
                            "ticker_sentiment_score": "0.31",
                            "ticker_sentiment_label": "Somewhat-Bullish",
                        }
                    ],
                },
            ]
        },
    )

    response = client.get("/api/v1/stocks/MSFT/news?limit=5")

    assert response.status_code == 200
    articles = response.json()
    assert len(articles) == 1
    assert articles[0]["title"] == "Microsoft cloud revenue remains resilient"


def test_stock_news_rejects_invalid_symbol():
    response = client.get("/api/v1/stocks/INVALID!/news")

    assert response.status_code == 400
    assert "Ticker symbol" in response.json()["detail"]


def test_stock_news_returns_provider_error_when_all_providers_fail(monkeypatch):
    monkeypatch.setattr(news_providers.httpx, "AsyncClient", FailingAsyncClient)
    yf_calls = install_failing_yfinance(monkeypatch)

    response = client.get("/api/v1/stocks/AAPL/news")

    assert yf_calls == ["AAPL"]
    assert response.status_code == 502
    assert response.json()["detail"] == (
        "Stock news provider is currently unavailable. Please try again later."
    )


def test_stock_news_falls_back_to_yfinance_on_alpha_vantage_note(monkeypatch):
    install_fake_alpha_vantage(monkeypatch, {"Note": "API limit reached"})
    yf_calls = install_fake_yfinance(monkeypatch, _YF_NESTED_AAPL_NEWS)

    response = client.get("/api/v1/stocks/AAPL/news?limit=5")

    assert response.status_code == 200
    assert yf_calls == ["AAPL"]
    assert response.json() == [
        {
            "source": "Yahoo Finance",
            "time": "20260512T142000",
            "title": "Apple expands iPhone manufacturing capacity",
            "sentiment": None,
            "sentiment_score": None,
            "relevance_score": None,
            "overall_sentiment": None,
            "category": "STORY",
            "url": "https://finance.yahoo.com/news/apple-iphone-capacity",
            "published_at": "2026-05-12",
            "description": "Apple plans to increase iPhone assembly output this quarter.",
            "content": "Apple plans to increase iPhone assembly output this quarter.",
            "fallback": False,
        }
    ]


def test_stock_news_falls_back_to_yfinance_on_alpha_vantage_information(monkeypatch):
    install_fake_alpha_vantage(
        monkeypatch,
        {"Information": "Standard API rate limit is 25 requests per day."},
    )
    yf_calls = install_fake_yfinance(monkeypatch, _YF_NESTED_AAPL_NEWS)

    response = client.get("/api/v1/stocks/AAPL/news?limit=5")

    assert response.status_code == 200
    assert yf_calls == ["AAPL"]
    assert response.json()[0]["source"] == "Yahoo Finance"
    assert response.json()[0]["title"] == "Apple expands iPhone manufacturing capacity"


def test_stock_news_falls_back_to_yfinance_on_http_429(monkeypatch):
    install_fake_alpha_vantage(monkeypatch, {"error": "Too Many Requests"}, status_code=429)
    yf_calls = install_fake_yfinance(monkeypatch, _YF_NESTED_AAPL_NEWS)

    response = client.get("/api/v1/stocks/AAPL/news?limit=5")

    assert response.status_code == 200
    assert yf_calls == ["AAPL"]
    assert response.json()[0]["source"] == "Yahoo Finance"


def test_stock_news_falls_back_to_yfinance_on_network_error(monkeypatch):
    monkeypatch.setattr(news_providers.httpx, "AsyncClient", FailingAsyncClient)
    yf_calls = install_fake_yfinance(monkeypatch, _YF_NESTED_AAPL_NEWS)

    response = client.get("/api/v1/stocks/AAPL/news?limit=5")

    assert response.status_code == 200
    assert yf_calls == ["AAPL"]
    assert response.json()[0]["source"] == "Yahoo Finance"
    assert response.json()[0]["published_at"] == "2026-05-12"


def test_stock_news_falls_back_to_yfinance_on_empty_primary_feed(monkeypatch):
    install_fake_alpha_vantage(monkeypatch, {"feed": []})
    yf_calls = install_fake_yfinance(monkeypatch, _YF_NESTED_AAPL_NEWS)

    response = client.get("/api/v1/stocks/AAPL/news?limit=5")

    assert response.status_code == 200
    assert yf_calls == ["AAPL"]
    assert response.json()[0]["source"] == "Yahoo Finance"


def test_stock_news_yfinance_supports_legacy_format_and_filters_context(monkeypatch):
    install_fake_alpha_vantage(monkeypatch, {"Note": "Rate limit"})
    install_fake_yfinance(
        monkeypatch,
        [
            {
                "title": "Unrelated biotech rally",
                "publisher": "MarketWatch",
                "link": "https://example.com/biotech",
                "providerPublishTime": 1778594400,
                "type": "STORY",
            },
            {
                "title": "Microsoft Azure AI demand accelerates",
                "publisher": "Barron's",
                "link": "https://example.com/msft-azure",
                "providerPublishTime": 1778594400,
                "type": "STORY",
            },
            {
                "title": "Microsoft Copilot adoption grows across enterprise",
                "publisher": "Reuters",
                "link": "https://example.com/msft-copilot",
                "providerPublishTime": 1778594400,
                "type": "STORY",
            },
        ],
    )

    response = client.get("/api/v1/stocks/MSFT/news?limit=1")

    assert response.status_code == 200
    articles = response.json()
    assert len(articles) == 1
    assert articles[0]["title"] == "Microsoft Azure AI demand accelerates"
    assert articles[0]["source"] == "Barron's"
    assert articles[0]["url"] == "https://example.com/msft-azure"
    assert articles[0]["published_at"] == "2026-05-12"


def test_stock_news_uses_fallback_provider_via_provider_abstraction(monkeypatch):
    class SimulatedFailingPrimaryProvider:
        name = "simulated_primary"

        async def fetch_news(self, symbol: str):
            raise NewsRateLimitError(f"Simulated rate limit for {symbol}")

    install_fake_yfinance(monkeypatch, _YF_NESTED_AAPL_NEWS)
    monkeypatch.setattr(
        stocks,
        "get_news_providers",
        lambda: [SimulatedFailingPrimaryProvider(), YahooFinanceNewsProvider()],
    )

    response = client.get("/api/v1/stocks/AAPL/news?limit=5")

    assert response.status_code == 200
    articles = response.json()
    assert len(articles) == 1
    assert articles[0]["source"] == "Yahoo Finance"
    assert articles[0]["title"] == "Apple expands iPhone manufacturing capacity"


def test_stock_news_uses_fallback_when_custom_primary_raises_provider_error(monkeypatch):
    class BrokenPrimaryProvider:
        name = "broken_primary"

        async def fetch_news(self, symbol: str):
            raise NewsProviderError("Connection reset by peer")

    class StubFallbackProvider:
        name = "stub_fallback"

        async def fetch_news(self, symbol: str):
            return [
                {
                    "source": "Yahoo Finance",
                    "time": "20260512T100000",
                    "title": f"{symbol} fallback headline",
                    "sentiment": None,
                    "sentiment_score": None,
                    "relevance_score": None,
                    "overall_sentiment": None,
                    "category": "STORY",
                    "url": "https://finance.yahoo.com/news/fallback",
                    "published_at": "2026-05-12",
                    "description": f"{symbol} fallback description",
                    "content": f"{symbol} fallback description",
                }
            ]

    monkeypatch.setattr(
        stocks,
        "get_news_providers",
        lambda: [BrokenPrimaryProvider(), StubFallbackProvider()],
    )

    response = client.get("/api/v1/stocks/NVDA/news?limit=5")

    assert response.status_code == 200
    assert response.json()[0]["title"] == "NVDA fallback headline"
    assert response.json()[0]["source"] == "Yahoo Finance"


def test_stock_news_caches_fallback_articles_on_subsequent_requests(monkeypatch):
    monkeypatch.setattr(news_providers.httpx, "AsyncClient", FailingAsyncClient)
    yf_calls = install_fake_yfinance(monkeypatch, _YF_NESTED_AAPL_NEWS)

    first = client.get("/api/v1/stocks/AAPL/news?limit=1")
    second = client.get("/api/v1/stocks/AAPL/news?limit=1")

    assert first.status_code == 200
    assert second.status_code == 200
    assert first.json()[0]["source"] == "Yahoo Finance"
    assert second.json()[0]["source"] == "Yahoo Finance"
    assert yf_calls == ["AAPL"]


def test_stock_news_cache_hit_skips_second_api_call(monkeypatch):
    call_count = {"n": 0}

    class CountingClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            return None

        async def get(self, url, *, params, timeout):
            call_count["n"] += 1
            return FakeResponse(_AAPL_FEED)

    monkeypatch.setattr(news_providers.httpx, "AsyncClient", CountingClient)

    client.get("/api/v1/stocks/AAPL/news?limit=1")
    client.get("/api/v1/stocks/AAPL/news?limit=1")

    assert call_count["n"] == 1


def test_stock_news_cache_expired_triggers_refetch(monkeypatch):
    call_count = {"n": 0}

    class CountingClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            return None

        async def get(self, url, *, params, timeout):
            call_count["n"] += 1
            return FakeResponse(_AAPL_FEED)

    monkeypatch.setattr(news_providers.httpx, "AsyncClient", CountingClient)

    client.get("/api/v1/stocks/AAPL/news?limit=1")

    # Manually expire the cache entry
    news_cache._store["AAPL"]["fetched_at"] = time.time() - 9999

    client.get("/api/v1/stocks/AAPL/news?limit=1")

    assert call_count["n"] == 2


def test_stock_news_stale_cache_served_on_api_failure(monkeypatch):
    install_fake_alpha_vantage(monkeypatch, _AAPL_FEED)
    client.get("/api/v1/stocks/AAPL/news?limit=1")

    # Expire and then make both primary and fallback fail
    news_cache._store["AAPL"]["fetched_at"] = time.time() - 9999
    monkeypatch.setattr(news_providers.httpx, "AsyncClient", FailingAsyncClient)
    install_failing_yfinance(monkeypatch)

    response = client.get("/api/v1/stocks/AAPL/news?limit=1")

    assert response.status_code == 200
    articles = response.json()
    assert len(articles) == 1
    assert articles[0]["source"] == "Reuters"


def test_stock_news_stale_cache_served_on_rate_limit(monkeypatch):
    install_fake_alpha_vantage(monkeypatch, _AAPL_FEED)
    client.get("/api/v1/stocks/AAPL/news?limit=1")

    news_cache._store["AAPL"]["fetched_at"] = time.time() - 9999
    install_fake_alpha_vantage(monkeypatch, {"Note": "Thank you for using Alpha Vantage!"})
    install_fake_yfinance(monkeypatch, [])

    response = client.get("/api/v1/stocks/AAPL/news?limit=1")

    assert response.status_code == 200
    assert response.json()[0]["source"] == "Reuters"


def test_stock_news_returns_fallback_when_no_cache_and_rate_limited(monkeypatch):
    install_fake_alpha_vantage(monkeypatch, {"Note": "Thank you for using Alpha Vantage!"})
    install_fake_yfinance(monkeypatch, [])

    response = client.get("/api/v1/stocks/TSLA/news")

    assert response.status_code == 200
    assert response.json()[0]["source"] == "Alpha Vantage Fallback"
    assert response.json()[0]["fallback"] is True


def test_stock_news_falls_back_to_yfinance_on_http_500(monkeypatch):
    install_fake_alpha_vantage(monkeypatch, {"error": "Internal Server Error"}, status_code=500)
    yf_calls = install_fake_yfinance(monkeypatch, _YF_NESTED_AAPL_NEWS)

    response = client.get("/api/v1/stocks/AAPL/news?limit=5")

    assert response.status_code == 200
    assert yf_calls == ["AAPL"]
    assert response.json()[0]["source"] == "Yahoo Finance"


def test_stock_news_yfinance_skips_malformed_items_and_sanitizes_urls(monkeypatch):
    install_fake_alpha_vantage(monkeypatch, {"Note": "Rate limit"})
    install_fake_yfinance(
        monkeypatch,
        [
            None,
            {"title": ""},
            {
                "content": {
                    "title": "   ",
                    "summary": "No title article",
                }
            },
            {
                "title": "Apple launches updated MacBook lineup",
                "publisher": "CNBC",
                "link": "javascript:alert(1)",
                "providerPublishTime": "not-a-timestamp",
            },
        ],
    )

    response = client.get("/api/v1/stocks/AAPL/news?limit=5")

    assert response.status_code == 200
    articles = response.json()
    assert len(articles) == 1
    assert articles[0]["title"] == "Apple launches updated MacBook lineup"
    assert articles[0]["source"] == "CNBC"
    assert articles[0]["url"] == ""
    assert articles[0]["published_at"] == ""


def test_stock_news_stale_cache_refreshed_by_yfinance_when_primary_fails(monkeypatch):
    install_fake_alpha_vantage(monkeypatch, _AAPL_FEED)
    first = client.get("/api/v1/stocks/AAPL/news?limit=1")
    assert first.json()[0]["source"] == "Reuters"

    news_cache._store["AAPL"]["fetched_at"] = time.time() - 9999
    monkeypatch.setattr(news_providers.httpx, "AsyncClient", FailingAsyncClient)
    install_fake_yfinance(monkeypatch, _YF_NESTED_AAPL_NEWS)

    refreshed = client.get("/api/v1/stocks/AAPL/news?limit=1")

    assert refreshed.status_code == 200
    assert refreshed.json()[0]["source"] == "Yahoo Finance"
    assert refreshed.json()[0]["title"] == "Apple expands iPhone manufacturing capacity"


def test_stock_news_legacy_raw_cache_format_is_normalized(monkeypatch):
    news_cache.set("AAPL", _AAPL_FEED["feed"])

    response = client.get("/api/v1/stocks/AAPL/news?limit=1")

    assert response.status_code == 200
    articles = response.json()
    assert len(articles) == 1
    assert articles[0]["source"] == "Reuters"
    assert articles[0]["published_at"] == "2026-05-10"
    assert articles[0]["sentiment"] == "Somewhat-Bullish"


def test_stock_news_on_demand_fetch_classifies_new_articles_and_watches_symbol(monkeypatch):
    class SpyImportanceLLM:
        def __init__(self):
            self.calls: list[str] = []

        async def generate_json(self, **kwargs):
            self.calls.append(kwargs["prompt"])
            return {
                "classifications": [
                    {
                        "article_index": 1,
                        "importance_tier": "structural",
                        "importance_score": 0.92,
                        "reason": "Long-term services revenue growth driver.",
                    }
                ]
            }

    spy_llm = SpyImportanceLLM()
    monkeypatch.setattr(
        stocks,
        "get_news_importance_agent",
        lambda: NewsImportanceAgent(llm_client=spy_llm),
    )
    install_fake_alpha_vantage(monkeypatch, _AAPL_FEED)

    first = client.get("/api/v1/stocks/AAPL/news?limit=5&include_importance=true")
    assert first.status_code == 200
    items = first.json()
    assert len(items) == 1
    assert items[0]["importance_tier"] == "structural"
    assert items[0]["importance_score"] == pytest.approx(0.92)
    assert items[0]["effective_weight"] > 0.8
    assert len(spy_llm.calls) == 1

    sync_state = news_cache.get_repository().get_sync_state("AAPL")
    assert sync_state is not None
    assert sync_state["is_watched"] is True

    # Expire TTL and refetch same article: already-persisted hash should NOT re-run LLM.
    news_cache._store["AAPL"]["fetched_at"] = time.time() - 9999
    second = client.get("/api/v1/stocks/AAPL/news?limit=5&include_importance=true")
    assert second.status_code == 200
    assert len(spy_llm.calls) == 1

