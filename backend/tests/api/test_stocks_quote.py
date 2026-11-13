from types import SimpleNamespace

from fastapi.testclient import TestClient

from app.api.v1.endpoints import stocks
from app.main import app

client = TestClient(app)


class FakeQuoteTicker:
    def __init__(
        self,
        last_price: float | None,
        previous_close: float | None,
        error: Exception | None = None,
    ):
        self._fast_info = SimpleNamespace(
            last_price=last_price,
            previous_close=previous_close,
        )
        self._error = error

    @property
    def fast_info(self):
        if self._error is not None:
            raise self._error
        return self._fast_info


def install_fake_quote_ticker(
    monkeypatch,
    *,
    last_price: float | None,
    previous_close: float | None,
    error: Exception | None = None,
):
    requested_symbols: list[str] = []

    def fake_ticker(symbol: str):
        requested_symbols.append(symbol)
        return FakeQuoteTicker(last_price=last_price, previous_close=previous_close, error=error)

    monkeypatch.setattr(stocks.yf, "Ticker", fake_ticker)
    return requested_symbols


def test_get_stock_quote_returns_deterministic_yfinance_data(monkeypatch):
    requested = install_fake_quote_ticker(
        monkeypatch,
        last_price=192.5,
        previous_close=190.0,
    )

    first = client.get("/api/v1/stocks/aapl")
    second = client.get("/api/v1/stocks/aapl")

    assert first.status_code == 200
    assert second.status_code == 200
    assert requested == ["AAPL", "AAPL"]

    first_data = first.json()
    second_data = second.json()
    assert first_data["symbol"] == "AAPL"
    assert first_data["name"] == "AAPL"
    assert first_data["price"] == 192.5
    assert first_data["change"] == 2.5
    assert first_data["change_percent"] == 1.32
    assert first_data["signal"] == "BUY"
    assert first_data["sentiment_score"] == 57
    assert first_data["signal"] == second_data["signal"]
    assert first_data["sentiment_score"] == second_data["sentiment_score"]
    assert first_data["price"] == second_data["price"]


def test_get_stock_quote_sell_and_hold_signals_are_deterministic(monkeypatch):
    install_fake_quote_ticker(monkeypatch, last_price=95.0, previous_close=100.0)
    sell_resp = client.get("/api/v1/stocks/TSLA")
    assert sell_resp.status_code == 200
    assert sell_resp.json()["signal"] == "SELL"
    assert sell_resp.json()["change"] == -5.0
    assert sell_resp.json()["change_percent"] == -5.0
    assert sell_resp.json()["sentiment_score"] == 25

    install_fake_quote_ticker(monkeypatch, last_price=100.2, previous_close=100.0)
    hold_resp = client.get("/api/v1/stocks/MSFT")
    assert hold_resp.status_code == 200
    assert hold_resp.json()["signal"] == "HOLD"
    assert hold_resp.json()["sentiment_score"] == 51


def test_get_stock_quote_handles_missing_previous_close(monkeypatch):
    install_fake_quote_ticker(monkeypatch, last_price=150.0, previous_close=None)

    response = client.get("/api/v1/stocks/NVDA")

    assert response.status_code == 200
    data = response.json()
    assert data["price"] == 150.0
    assert data["change"] == 0.0
    assert data["change_percent"] == 0.0
    assert data["signal"] == "HOLD"
    assert data["sentiment_score"] == 50


def test_get_stock_quote_missing_price_returns_404(monkeypatch):
    install_fake_quote_ticker(monkeypatch, last_price=None, previous_close=100.0)

    response = client.get("/api/v1/stocks/UNKNOWN")

    assert response.status_code == 404
    assert "No quote data found" in response.json()["detail"]


def test_get_stock_quote_nan_price_returns_404(monkeypatch):
    install_fake_quote_ticker(monkeypatch, last_price=float("nan"), previous_close=100.0)

    response = client.get("/api/v1/stocks/UNKNOWN")

    assert response.status_code == 404


def test_get_stock_quote_invalid_symbol_returns_400():
    response = client.get("/api/v1/stocks/INVALID!")

    assert response.status_code == 400
    assert "Ticker symbol" in response.json()["detail"]


def test_get_stock_quote_yfinance_error_returns_502(monkeypatch):
    install_fake_quote_ticker(
        monkeypatch,
        last_price=None,
        previous_close=None,
        error=OSError("Yahoo Finance unreachable"),
    )

    response = client.get("/api/v1/stocks/AAPL")

    assert response.status_code == 502
    assert "Could not fetch stock quote" in response.json()["detail"]
