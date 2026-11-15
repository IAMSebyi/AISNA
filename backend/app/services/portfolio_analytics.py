import asyncio
import logging
import math
import threading
import time
from typing import Any

import pandas as pd
import yfinance as yf

from app.schemas.portfolio import (
    AssetAnalytics,
    CorrelationMatrix,
    PerformancePoint,
    PortfolioAnalyticsRequest,
    PortfolioAnalyticsResponse,
    PortfolioMetricsSummary,
    SectorAllocationItem,
)

logger = logging.getLogger(__name__)

RISK_FREE_RATE = 0.0425  # ~4.25% annualized US Treasury proxy
TRADING_DAYS_PER_YEAR = 252
METADATA_TTL_SECONDS = 300
HISTORY_TTL_SECONDS = 120
_FETCH_ERRORS = (OSError, ValueError, KeyError, TypeError, AttributeError, RuntimeError)

_cache_lock = threading.Lock()
_metadata_cache: dict[str, tuple[float, dict[str, Any]]] = {}
_history_cache: dict[tuple[str, str], tuple[float, pd.Series]] = {}


def _safe_float(value: Any, default: float | None = None) -> float | None:
    try:
        if value is None:
            return default
        num = float(value)
        if not math.isfinite(num):
            return default
        return num
    except (TypeError, ValueError):
        return default


def _normalize_dividend_yield_percent(raw_yield: Any, annual_div: float, price: float) -> float:
    """Normalize yfinance dividendYield (decimal or percentage depending on version)."""
    if annual_div > 0 and price > 0:
        return round((annual_div / price) * 100, 2)
    val = _safe_float(raw_yield)
    if val is None or val <= 0:
        return 0.0
    if val < 0.25:
        return round(val * 100, 2)
    return round(val, 2)


def _fetch_ticker_metadata_sync(symbol: str, fallback_price: float) -> dict[str, Any]:
    now = time.monotonic()
    with _cache_lock:
        cached = _metadata_cache.get(symbol)
        if cached and now - cached[0] < METADATA_TTL_SECONDS:
            return cached[1]

    meta: dict[str, Any] = {
        "symbol": symbol,
        "name": symbol,
        "sector": "Other",
        "industry": None,
        "quote_type": "EQUITY",
        "current_price": fallback_price,
        "previous_close": fallback_price,
        "beta": None,
        "pe_ratio": None,
        "dividend_yield_percent": 0.0,
        "annual_dividend_per_share": 0.0,
        "fifty_two_week_low": None,
        "fifty_two_week_high": None,
    }

    try:
        ticker = yf.Ticker(symbol)
        fast = getattr(ticker, "fast_info", None)
        if fast is not None:
            last_price = _safe_float(getattr(fast, "last_price", None))
            prev_close = _safe_float(getattr(fast, "previous_close", None))
            if last_price and last_price > 0:
                meta["current_price"] = round(last_price, 2)
            if prev_close and prev_close > 0:
                meta["previous_close"] = round(prev_close, 2)
            elif meta["current_price"] > 0:
                meta["previous_close"] = meta["current_price"]

            low_52 = _safe_float(getattr(fast, "year_low", None))
            high_52 = _safe_float(getattr(fast, "year_high", None))
            if low_52 is not None:
                meta["fifty_two_week_low"] = round(low_52, 2)
            if high_52 is not None:
                meta["fifty_two_week_high"] = round(high_52, 2)

        info = ticker.info or {}
        if isinstance(info, dict) and info:
            quote_type = str(info.get("quoteType") or "EQUITY").upper()
            meta["quote_type"] = quote_type
            meta["name"] = str(info.get("shortName") or info.get("longName") or symbol)

            sector = info.get("sector")
            if not sector:
                if quote_type == "ETF":
                    category = info.get("category")
                    sector = f"ETF ({category})" if category else "ETF / Index Fund"
                elif quote_type == "MUTUALFUND":
                    sector = "Mutual Fund"
                elif quote_type == "CRYPTOCURRENCY":
                    sector = "Crypto"
                else:
                    sector = "Other"
            meta["sector"] = str(sector)
            meta["industry"] = info.get("industry")

            info_price = _safe_float(info.get("currentPrice") or info.get("regularMarketPrice"))
            if info_price and info_price > 0 and meta["current_price"] <= 0:
                meta["current_price"] = round(info_price, 2)

            info_prev = _safe_float(info.get("previousClose") or info.get("regularMarketPreviousClose"))
            if info_prev and info_prev > 0 and meta["previous_close"] <= 0:
                meta["previous_close"] = round(info_prev, 2)

            beta = _safe_float(info.get("beta") or info.get("beta3Year"))
            if beta is not None:
                meta["beta"] = round(beta, 2)

            pe_ratio = _safe_float(info.get("trailingPE") or info.get("forwardPE"))
            if pe_ratio is not None and pe_ratio > 0:
                meta["pe_ratio"] = round(pe_ratio, 2)

            annual_div = _safe_float(info.get("dividendRate"), 0.0) or 0.0
            meta["annual_dividend_per_share"] = round(max(0.0, annual_div), 4)
            meta["dividend_yield_percent"] = _normalize_dividend_yield_percent(
                info.get("dividendYield"),
                annual_div,
                meta["current_price"],
            )

            if meta["fifty_two_week_low"] is None:
                low_52 = _safe_float(info.get("fiftyTwoWeekLow"))
                if low_52 is not None:
                    meta["fifty_two_week_low"] = round(low_52, 2)
            if meta["fifty_two_week_high"] is None:
                high_52 = _safe_float(info.get("fiftyTwoWeekHigh"))
                if high_52 is not None:
                    meta["fifty_two_week_high"] = round(high_52, 2)
    except _FETCH_ERRORS as exc:
        logger.warning("Failed to fetch metadata for %s: %s", symbol, exc)

    with _cache_lock:
        _metadata_cache[symbol] = (now, meta)
    return meta


def _fetch_close_series_sync(symbol: str, period: str) -> pd.Series:
    now = time.monotonic()
    cache_key = (symbol, period)
    with _cache_lock:
        cached = _history_cache.get(cache_key)
        if cached and now - cached[0] < HISTORY_TTL_SECONDS:
            return cached[1]

    series = pd.Series(dtype=float)
    try:
        hist = yf.Ticker(symbol).history(period=period)
        if not hist.empty and "Close" in hist.columns:
            close_series = pd.to_numeric(hist["Close"], errors="coerce").dropna()
            close_series.index = pd.to_datetime(close_series.index).strftime("%Y-%m-%d")
            series = close_series[~close_series.index.duplicated(keep="last")]
    except _FETCH_ERRORS as exc:
        logger.warning("Failed to fetch history for %s (%s): %s", symbol, period, exc)

    with _cache_lock:
        _history_cache[cache_key] = (now, series)
    return series


def _compute_hhi_score(weights: list[float], max_effective_n: int = 10) -> int:
    """Convert normalized weights into a 0-100 diversification score via HHI."""
    clean = [w for w in weights if w > 0]
    if len(clean) <= 1:
        return 12 if len(clean) == 1 else 0
    total = sum(clean)
    if total <= 0:
        return 0
    probs = [w / total for w in clean]
    hhi = sum(p * p for p in probs)
    eff_n = 1.0 / max(hhi, 1e-9)
    score = min(100.0, ((eff_n - 1.0) / max(1.0, min(max_effective_n, len(probs) + 2) - 1.0)) * 75.0 + 25.0)
    if len(clean) == 2:
        score = min(score, 55.0)
    elif len(clean) == 3:
        score = min(score, 72.0)
    return round(max(0.0, min(100.0, score)))


def _compute_portfolio_analytics_sync(request: PortfolioAnalyticsRequest) -> PortfolioAnalyticsResponse:
    symbols = [asset.symbol.strip().upper() for asset in request.assets]
    all_history_symbols = list(dict.fromkeys([*symbols, request.benchmark]))

    metas = {
        asset.symbol.strip().upper(): _fetch_ticker_metadata_sync(
            asset.symbol.strip().upper(), asset.current_price
        )
        for asset in request.assets
    }
    histories = {
        sym: _fetch_close_series_sync(sym, request.period)
        for sym in all_history_symbols
    }

    total_equity_value = 0.0
    total_cost = 0.0
    total_day_change = 0.0
    total_prev_equity = 0.0
    total_annual_div = 0.0

    preliminary_assets: list[dict[str, Any]] = []
    for asset in request.assets:
        sym = asset.symbol.strip().upper()
        meta = metas[sym]
        current_price = meta["current_price"] if meta["current_price"] > 0 else asset.current_price
        prev_close = meta["previous_close"] if meta["previous_close"] > 0 else current_price
        day_change = current_price - prev_close
        day_change_pct = (day_change / prev_close) * 100 if prev_close > 0 else 0.0

        market_value = asset.shares * current_price
        cost_basis = asset.shares * asset.average_price
        est_income = asset.shares * meta["annual_dividend_per_share"]
        if est_income <= 0 and meta["dividend_yield_percent"] > 0:
            est_income = market_value * (meta["dividend_yield_percent"] / 100.0)

        series = histories.get(sym, pd.Series(dtype=float))
        period_ret_pct = None
        vol_pct = None
        if len(series) >= 2 and series.iloc[0] > 0:
            period_ret_pct = round(((series.iloc[-1] - series.iloc[0]) / series.iloc[0]) * 100, 2)
            daily_rets = series.pct_change().dropna()
            if len(daily_rets) >= 2:
                std_val = _safe_float(daily_rets.std())
                if std_val is not None:
                    vol_pct = round(std_val * math.sqrt(TRADING_DAYS_PER_YEAR) * 100, 2)

        total_equity_value += market_value
        total_cost += cost_basis
        total_day_change += asset.shares * day_change
        total_prev_equity += asset.shares * prev_close
        total_annual_div += est_income

        preliminary_assets.append(
            {
                "symbol": sym,
                "name": meta["name"],
                "sector": asset.sector or meta["sector"],
                "industry": meta["industry"],
                "quote_type": meta["quote_type"],
                "shares": asset.shares,
                "average_price": round(asset.average_price, 4),
                "current_price": round(current_price, 2),
                "previous_close": round(prev_close, 2),
                "day_change": round(day_change, 2),
                "day_change_percent": round(day_change_pct, 2),
                "market_value": round(market_value, 2),
                "beta": asset.beta if asset.beta is not None else meta["beta"],
                "pe_ratio": meta["pe_ratio"],
                "dividend_yield_percent": meta["dividend_yield_percent"],
                "annual_dividend_per_share": meta["annual_dividend_per_share"],
                "estimated_annual_income": round(est_income, 2),
                "fifty_two_week_low": meta["fifty_two_week_low"],
                "fifty_two_week_high": meta["fifty_two_week_high"],
                "period_return_percent": period_ret_pct,
                "volatility_percent": vol_pct,
            }
        )

    denom_equity = total_equity_value if total_equity_value > 0 else 1.0
    asset_models: list[AssetAnalytics] = []
    sector_buckets: dict[str, dict[str, Any]] = {}

    for item in preliminary_assets:
        weight_pct = round((item["market_value"] / denom_equity) * 100, 2) if total_equity_value > 0 else 0.0
        item["weight_percent"] = weight_pct
        asset_models.append(AssetAnalytics(**item))

        sec = item["sector"]
        if sec not in sector_buckets:
            sector_buckets[sec] = {"sector": sec, "market_value": 0.0, "symbols": []}
        sector_buckets[sec]["market_value"] += item["market_value"]
        sector_buckets[sec]["symbols"].append(item["symbol"])

    sector_allocation = sorted(
        [
            SectorAllocationItem(
                sector=bucket["sector"],
                market_value=round(bucket["market_value"], 2),
                weight_percent=round((bucket["market_value"] / denom_equity) * 100, 2)
                if total_equity_value > 0
                else 0.0,
                symbols=bucket["symbols"],
            )
            for bucket in sector_buckets.values()
        ],
        key=lambda x: x.market_value,
        reverse=True,
    )

    price_frame_dict: dict[str, pd.Series] = {}
    for sym in all_history_symbols:
        ser = histories.get(sym)
        if ser is not None and not ser.empty:
            price_frame_dict[sym] = ser

    performance_series: list[PerformancePoint] = []
    portfolio_period_return_pct = 0.0
    benchmark_period_return_pct = 0.0
    annualized_volatility_pct = 0.0
    sharpe_ratio: float | None = None
    max_drawdown_pct = 0.0
    computed_beta: float | None = None
    correlation_symbols: list[str] = []
    correlation_matrix: list[list[float]] = []
    avg_pairwise_corr: float | None = None

    valid_holding_syms = [a.symbol for a in asset_models if a.symbol in price_frame_dict]
    if valid_holding_syms:
        holding_df = (
            pd.DataFrame({sym: price_frame_dict[sym] for sym in valid_holding_syms})
            .sort_index()
            .ffill()
            .dropna()
        )
        bench_series = price_frame_dict.get(request.benchmark)

        if bench_series is not None and not bench_series.empty:
            combined = holding_df.join(bench_series.rename("__BENCH__"), how="inner").dropna()
        else:
            combined = holding_df.copy()
            combined["__BENCH__"] = 100.0

        if len(combined) >= 2:
            shares_map = {a.symbol: a.shares for a in asset_models}
            portfolio_values = sum(combined[sym] * shares_map[sym] for sym in valid_holding_syms)
            start_val = float(portfolio_values.iloc[0])
            start_bench = float(combined["__BENCH__"].iloc[0])

            if start_val > 0 and start_bench > 0:
                for dt, port_val in portfolio_values.items():
                    bench_val = float(combined.loc[dt, "__BENCH__"])
                    port_ret = ((float(port_val) - start_val) / start_val) * 100.0
                    bench_ret = ((bench_val - start_bench) / start_bench) * 100.0
                    performance_series.append(
                        PerformancePoint(
                            date=str(dt),
                            portfolio_value=round(float(port_val), 2),
                            portfolio_return_percent=round(port_ret, 2),
                            benchmark_return_percent=round(bench_ret, 2),
                            benchmark_close=round(bench_val, 2),
                        )
                    )

                portfolio_period_return_pct = round(performance_series[-1].portfolio_return_percent, 2)
                benchmark_period_return_pct = round(performance_series[-1].benchmark_return_percent, 2)

                running_max = portfolio_values.cummax()
                drawdowns = ((portfolio_values - running_max) / running_max) * 100.0
                min_dd = _safe_float(drawdowns.min(), 0.0) or 0.0
                max_drawdown_pct = round(abs(min_dd), 2)

                port_daily = portfolio_values.pct_change().dropna()
                bench_daily = combined["__BENCH__"].pct_change().dropna()
                if len(port_daily) >= 3:
                    daily_std = _safe_float(port_daily.std(), 0.0) or 0.0
                    ann_vol = daily_std * math.sqrt(TRADING_DAYS_PER_YEAR)
                    annualized_volatility_pct = round(ann_vol * 100.0, 2)

                    daily_mean = _safe_float(port_daily.mean(), 0.0) or 0.0
                    ann_return = daily_mean * TRADING_DAYS_PER_YEAR
                    if ann_vol > 1e-6:
                        sharpe_ratio = round((ann_return - RISK_FREE_RATE) / ann_vol, 2)

                    bench_var = _safe_float(bench_daily.var(), 0.0) or 0.0
                    if bench_var > 1e-9:
                        cov = _safe_float(port_daily.cov(bench_daily), 0.0) or 0.0
                        computed_beta = round(cov / bench_var, 2)

        if len(valid_holding_syms) >= 2 and len(holding_df) >= 5:
            asset_daily = holding_df.pct_change().dropna()
            if len(asset_daily) >= 3:
                corr_df = asset_daily.corr().fillna(0.0)
                correlation_symbols = list(corr_df.columns)
                correlation_matrix = [
                    [round(float(corr_df.loc[r, c]), 2) for c in correlation_symbols]
                    for r in correlation_symbols
                ]
                pair_vals = []
                n = len(correlation_symbols)
                for i in range(n):
                    for j in range(i + 1, n):
                        pair_vals.append(correlation_matrix[i][j])
                if pair_vals:
                    avg_pairwise_corr = round(sum(pair_vals) / len(pair_vals), 2)

    if computed_beta is None:
        weighted_beta = sum(
            (a.weight_percent / 100.0) * (a.beta if a.beta is not None else 1.0)
            for a in asset_models
        )
        computed_beta = round(weighted_beta, 2)

    pos_weights = [a.market_value for a in asset_models]
    sec_weights = [s.market_value for s in sector_allocation]
    pos_hhi_score = _compute_hhi_score(pos_weights, max_effective_n=10)
    sec_hhi_score = _compute_hhi_score(sec_weights, max_effective_n=6)

    corr_penalty = 0.0
    if avg_pairwise_corr is not None and avg_pairwise_corr > 0.5:
        corr_penalty = (avg_pairwise_corr - 0.5) * 20.0
    diversification_score = round(
        max(0.0, min(100.0, 0.6 * pos_hhi_score + 0.4 * sec_hhi_score - corr_penalty))
    )

    day_change_pct = (total_day_change / total_prev_equity) * 100.0 if total_prev_equity > 0 else 0.0
    div_yield_pct = (total_annual_div / total_equity_value) * 100.0 if total_equity_value > 0 else 0.0
    alpha_pct = round(portfolio_period_return_pct - benchmark_period_return_pct, 2)

    metrics = PortfolioMetricsSummary(
        total_equity_value=round(total_equity_value, 2),
        total_cost=round(total_cost, 2),
        cash_balance=round(request.cash_balance, 2),
        total_account_value=round(total_equity_value + request.cash_balance, 2),
        day_change=round(total_day_change, 2),
        day_change_percent=round(day_change_pct, 2),
        portfolio_beta=computed_beta,
        annualized_volatility_percent=annualized_volatility_pct,
        sharpe_ratio=sharpe_ratio,
        max_drawdown_percent=max_drawdown_pct,
        portfolio_period_return_percent=portfolio_period_return_pct,
        benchmark_period_return_percent=benchmark_period_return_pct,
        alpha_percent=alpha_pct,
        estimated_annual_dividend=round(total_annual_div, 2),
        portfolio_dividend_yield_percent=round(div_yield_pct, 2),
        diversification_score=diversification_score,
        position_hhi_score=pos_hhi_score,
        sector_hhi_score=sec_hhi_score,
        avg_pairwise_correlation=avg_pairwise_corr,
    )

    return PortfolioAnalyticsResponse(
        period=request.period,
        benchmark=request.benchmark,
        metrics=metrics,
        assets=asset_models,
        sector_allocation=sector_allocation,
        performance_series=performance_series,
        correlations=CorrelationMatrix(
            symbols=correlation_symbols,
            matrix=correlation_matrix,
        ),
    )


async def compute_portfolio_analytics(request: PortfolioAnalyticsRequest) -> PortfolioAnalyticsResponse:
    return await asyncio.to_thread(_compute_portfolio_analytics_sync, request)
