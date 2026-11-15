import { useCallback, useEffect, useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import {
  PORTFOLIO_CHANGED_EVENT,
  PORTFOLIO_PRESETS,
  addBatchTransactions,
  addTransaction,
  computePortfolioLedger,
  deleteTransaction,
  exportTransactionsCsv,
  getPortfolioSettings,
  getTransactions,
  resetPortfolio,
  savePortfolioSettings,
  syncPortfolioFromBackend,
} from '../services/portfolioStorage';
import {
  ANALYSIS_ARCHIVE_CHANGED_EVENT,
  getSavedAnalyses,
  syncAnalysisArchiveFromBackend,
} from '../services/analysisArchiveStorage';
import { PROFILE_CHANGED_EVENT, getProfile } from '../services/profileStorage';
import { analyzePortfolioReport, fetchPortfolioAnalytics } from '../services/analysisApi';
import PortfolioPerformanceChart from '../components/portfolio/PortfolioPerformanceChart';
import AllocationCharts from '../components/portfolio/AllocationCharts';
import HoldingsTable from '../components/portfolio/HoldingsTable';
import OrderTicket from '../components/portfolio/OrderTicket';
import RebalanceWhatIfPanel from '../components/portfolio/RebalanceWhatIfPanel';

const ADVISOR_REPORT_KEY = 'aisna.portfolio.advisorReport';

export default function Portfolio() {
  const [savedAnalyses, setSavedAnalyses] = useState(() => getSavedAnalyses());
  const [profile, setProfile] = useState(() => getProfile());

  const [transactions, setTransactions] = useState(() => getTransactions());
  const [portfolioSettings, setPortfolioSettings] = useState(() => getPortfolioSettings());
  const [showAccountConfig, setShowAccountConfig] = useState(false);
  const [startingCashDraft, setStartingCashDraft] = useState(() =>
    String(getPortfolioSettings().startingCash),
  );

  // Market & Quant Analytics states (single unified backend source for holdings)
  const [marketDataBySymbol, setMarketDataBySymbol] = useState({});
  const [priceError, setPriceError] = useState('');
  const [refreshTrigger, setRefreshTrigger] = useState(0);

  const [analyticsPeriod, setAnalyticsPeriod] = useState('3mo');
  const [analyticsBenchmark, setAnalyticsBenchmark] = useState('SPY');
  const [analyticsData, setAnalyticsData] = useState(null);
  const [isFetchingAnalytics, setIsFetchingAnalytics] = useState(false);

  const [quickFillRequest, setQuickFillRequest] = useState(null);

  const [advisorReport, setAdvisorReport] = useState(() => {
    try {
      const stored = window.localStorage.getItem(ADVISOR_REPORT_KEY);
      return stored ? JSON.parse(stored) : null;
    } catch {
      return null;
    }
  });
  const [isAnalyzing, setIsAnalyzing] = useState(false);
  const [advisorError, setAdvisorError] = useState('');

  // Listen to storage events and sync SQLite persistence
  useEffect(() => {
    const handleLocalDataChanged = () => {
      setSavedAnalyses(getSavedAnalyses());
      setTransactions(getTransactions());
      const nextSettings = getPortfolioSettings();
      setPortfolioSettings(nextSettings);
      setStartingCashDraft(String(nextSettings.startingCash));
      setProfile(getProfile());
    };

    window.addEventListener(ANALYSIS_ARCHIVE_CHANGED_EVENT, handleLocalDataChanged);
    window.addEventListener(PORTFOLIO_CHANGED_EVENT, handleLocalDataChanged);
    window.addEventListener(PROFILE_CHANGED_EVENT, handleLocalDataChanged);
    window.addEventListener('storage', handleLocalDataChanged);

    void syncPortfolioFromBackend();
    void syncAnalysisArchiveFromBackend();

    return () => {
      window.removeEventListener(ANALYSIS_ARCHIVE_CHANGED_EVENT, handleLocalDataChanged);
      window.removeEventListener(PORTFOLIO_CHANGED_EVENT, handleLocalDataChanged);
      window.removeEventListener(PROFILE_CHANGED_EVENT, handleLocalDataChanged);
      window.removeEventListener('storage', handleLocalDataChanged);
    };
  }, []);

  // Deterministic base ledger (depends only on transactions & settings)
  const baseLedger = useMemo(
    () => computePortfolioLedger(transactions, portfolioSettings, {}),
    [transactions, portfolioSettings],
  );

  // Live ledger enriched with fetched quotes
  const ledger = useMemo(
    () => computePortfolioLedger(transactions, portfolioSettings, marketDataBySymbol),
    [transactions, portfolioSettings, marketDataBySymbol],
  );

  useEffect(() => {
    if (baseLedger.holdings.length === 0) {
      return undefined;
    }

    let isCancelled = false;

    async function loadAnalytics() {
      setIsFetchingAnalytics(true);
      setPriceError('');
      try {
        const payload = {
          assets: baseLedger.holdings.map((h) => ({
            symbol: h.symbol,
            shares: h.shares,
            average_price: h.averagePrice,
            current_price: h.currentPrice,
          })),
          period: analyticsPeriod,
          benchmark: analyticsBenchmark,
          cash_balance: portfolioSettings.trackCash ? Math.max(0, baseLedger.cashBalance) : 0,
        };
        const res = await fetchPortfolioAnalytics(payload);
        if (!isCancelled) {
          setAnalyticsData(res);
          if (Array.isArray(res.assets)) {
            setMarketDataBySymbol((prev) => {
              const next = { ...prev };
              res.assets.forEach((a) => {
                next[a.symbol] = {
                  ...(next[a.symbol] || {}),
                  price: a.current_price,
                  previous_close: a.previous_close,
                  change: a.day_change,
                  change_percent: a.day_change_percent,
                };
              });
              return next;
            });
          }
        }
      } catch {
        if (!isCancelled) {
          setPriceError('Failed to fetch live portfolio market data.');
        }
      } finally {
        if (!isCancelled) {
          setIsFetchingAnalytics(false);
        }
      }
    }

    void loadAnalytics();
    return () => {
      isCancelled = true;
    };
  }, [baseLedger, portfolioSettings.trackCash, analyticsPeriod, analyticsBenchmark, refreshTrigger]);

  const activeAnalytics = ledger.holdings.length > 0 ? analyticsData : null;

  const assetAnalyticsMap = useMemo(() => {
    const map = {};
    if (activeAnalytics?.assets) {
      activeAnalytics.assets.forEach((a) => {
        map[a.symbol] = a;
      });
    }
    return map;
  }, [activeAnalytics]);

  const handleAddTransaction = useCallback((txPayload) => {
    addTransaction(txPayload);
  }, []);

  const handleBatchExecuteTrades = useCallback((trades) => {
    addBatchTransactions(trades);
  }, []);

  const handleQuickTrade = useCallback((type, symbol, price) => {
    setQuickFillRequest({
      type,
      symbol,
      price,
      nonce: Date.now(),
    });
  }, []);

  const handleLoadPreset = (presetId) => {
    const preset = PORTFOLIO_PRESETS.find((p) => p.id === presetId);
    if (!preset) return;
    resetPortfolio({
      startingCash: preset.startingCash,
      trackCash: true,
      transactions: preset.transactions,
    });
    window.localStorage.removeItem(ADVISOR_REPORT_KEY);
    setAdvisorReport(null);
  };

  const handleSaveAccountConfig = (event) => {
    event.preventDefault();
    const parsedCash = parseFloat(startingCashDraft);
    savePortfolioSettings({
      startingCash: Number.isFinite(parsedCash) && parsedCash >= 0 ? parsedCash : 100000,
      trackCash: portfolioSettings.trackCash,
    });
    setShowAccountConfig(false);
  };

  const handleResetSimulator = () => {
    resetPortfolio({
      startingCash: 100000,
      trackCash: true,
      transactions: [],
    });
    window.localStorage.removeItem(ADVISOR_REPORT_KEY);
    setAdvisorReport(null);
    setAnalyticsData(null);
    setMarketDataBySymbol({});
    setPriceError('');
    setShowAccountConfig(false);
  };

  const handleExportCsv = () => {
    if (transactions.length === 0) return;
    const csv = exportTransactionsCsv(transactions);
    const blob = new Blob([csv], { type: 'text/csv;charset=utf-8;' });
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = url;
    link.download = `aisna-portfolio-${new Date().toISOString().split('T')[0]}.csv`;
    link.click();
    URL.revokeObjectURL(url);
  };

  const handleGenerateAdvisorReport = async () => {
    if (ledger.holdings.length === 0) {
      setAdvisorError('Add at least one holding to run the AI Portfolio Advisor.');
      return;
    }

    setIsAnalyzing(true);
    setAdvisorError('');
    try {
      const assetsPayload = ledger.holdings.map((h) => ({
        symbol: h.symbol,
        shares: h.shares,
        average_price: h.averagePrice,
        current_price: h.currentPrice,
        sector: assetAnalyticsMap[h.symbol]?.sector || null,
        beta: assetAnalyticsMap[h.symbol]?.beta ?? null,
      }));

      const report = await analyzePortfolioReport({
        assets: assetsPayload,
        risk_profile: profile.riskProfile,
        cash_balance: portfolioSettings.trackCash ? Math.max(0, ledger.cashBalance) : 0,
      });
      window.localStorage.setItem(ADVISOR_REPORT_KEY, JSON.stringify(report));
      setAdvisorReport(report);
    } catch (err) {
      setAdvisorError(err.message || 'Failed to generate advisory report.');
    } finally {
      setIsAnalyzing(false);
    }
  };

  const handleClearAdvisorReport = () => {
    window.localStorage.removeItem(ADVISOR_REPORT_KEY);
    setAdvisorReport(null);
  };

  const getSentimentRiskColor = (risk) => {
    const r = String(risk || '').toLowerCase();
    if (r === 'low') return 'text-emerald-300 bg-emerald-400/10 border-emerald-400/30';
    if (r === 'high') return 'text-red-300 bg-red-400/10 border-red-400/30';
    return 'text-sky-200 bg-sky-400/10 border-sky-400/30';
  };

  const getScoreColor = (score) => {
    if (score >= 75) return '#10b981';
    if (score >= 45) return '#eab308';
    return '#ef4444';
  };

  const fmtUsd = (val, showSign = false) => {
    const abs = Math.abs(val).toLocaleString(undefined, {
      minimumFractionDigits: 2,
      maximumFractionDigits: 2,
    });
    if (!showSign) return val < 0 ? `-$${abs}` : `$${abs}`;
    return val >= 0 ? `+$${abs}` : `-$${abs}`;
  };

  return (
    <div className="max-w-7xl mx-auto flex flex-col gap-lg w-full">
      <header className="flex flex-col lg:flex-row gap-md lg:items-end lg:justify-between pb-sm border-b border-outline-variant/20">
        <div>
          <div className="flex items-center gap-2">
            <p className="font-label-sm text-label-sm text-primary uppercase">AISNA Paper Terminal</p>
            <span className="rounded-full border border-primary/30 bg-primary/10 px-2 py-0.5 font-data-mono text-[10px] text-primary">
              {profile.riskProfile} Profile
            </span>
          </div>
          <h1 className="font-headline-lg text-headline-lg text-on-surface mt-1">Portfolio Simulator</h1>
          <p className="font-body-md text-body-md text-on-surface-variant mt-1 max-w-3xl">
            Paper-trade stocks with live market quotes, benchmark returns against S&amp;P 500, run Beta stress tests &amp; rebalancing, and generate AI risk advisory notes.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <select
            aria-label="Load preset portfolio"
            defaultValue=""
            onChange={(e) => {
              if (e.target.value) {
                handleLoadPreset(e.target.value);
                e.target.value = '';
              }
            }}
            className="rounded-lg border border-outline-variant/40 bg-surface-container-highest px-3 py-2 text-on-surface font-data-mono text-xs outline-none focus:border-primary cursor-pointer"
          >
            <option value="" disabled>
              Load Demo Preset...
            </option>
            {PORTFOLIO_PRESETS.map((preset) => (
              <option key={preset.id} value={preset.id}>
                {preset.name}
              </option>
            ))}
          </select>

          <button
            type="button"
            onClick={handleExportCsv}
            disabled={transactions.length === 0}
            className="inline-flex items-center gap-1.5 rounded-lg border border-outline-variant/40 bg-surface-container/60 hover:border-primary px-3 py-2 font-data-mono text-xs text-on-surface cursor-pointer disabled:opacity-40"
            title="Export transaction ledger to CSV"
          >
            <span className="material-symbols-outlined text-base">download</span>
            CSV
          </button>

          <button
            type="button"
            onClick={() => setShowAccountConfig((v) => !v)}
            className="inline-flex items-center gap-1.5 rounded-lg border border-outline-variant/40 bg-surface-container/60 hover:border-primary px-3 py-2 font-data-mono text-xs text-on-surface cursor-pointer"
          >
            <span className="material-symbols-outlined text-base">account_balance_wallet</span>
            Cash &amp; Reset
          </button>

          <Link
            className="inline-flex items-center gap-1.5 rounded-lg border border-outline-variant/40 bg-surface-container/60 px-3 py-2 font-data-mono text-xs text-on-surface-variant hover:text-on-surface hover:border-primary transition-colors"
            to="/favorites"
          >
            <span className="material-symbols-outlined text-base">star</span>
            Open Favorites Watchlist
          </Link>
        </div>
      </header>

      {showAccountConfig && (
        <section className="glass-panel rounded-xl p-md flex flex-col md:flex-row md:items-center justify-between gap-md border border-primary/30">
          <form onSubmit={handleSaveAccountConfig} className="flex flex-wrap items-center gap-md">
            <label className="flex items-center gap-2 text-xs font-data-mono text-on-surface cursor-pointer">
              <input
                type="checkbox"
                checked={portfolioSettings.trackCash}
                onChange={(e) =>
                  savePortfolioSettings({
                    ...portfolioSettings,
                    trackCash: e.target.checked,
                  })
                }
                className="accent-primary"
              />
              Simulate Paper Cash Ledger
            </label>

            {portfolioSettings.trackCash && (
              <label className="flex items-center gap-2 text-xs font-data-mono text-on-surface-variant">
                <span>Starting Cash ($):</span>
                <input
                  type="number"
                  min="0"
                  step="1000"
                  value={startingCashDraft}
                  onChange={(e) => setStartingCashDraft(e.target.value)}
                  className="w-32 rounded-lg border border-outline-variant/40 bg-surface-container-highest px-2.5 py-1.5 text-on-surface font-data-mono text-xs outline-none focus:border-primary"
                />
              </label>
            )}

            <button
              type="submit"
              className="rounded-lg bg-primary px-3 py-1.5 text-on-primary font-data-mono text-xs font-bold cursor-pointer hover:bg-primary-fixed"
            >
              Save Cash Settings
            </button>
          </form>

          <button
            type="button"
            onClick={handleResetSimulator}
            className="inline-flex items-center gap-1.5 rounded-lg border border-error/40 bg-error-container/20 px-3 py-1.5 font-data-mono text-xs text-error cursor-pointer hover:bg-error-container/35 w-fit"
          >
            <span className="material-symbols-outlined text-base">restart_alt</span>
            Reset All Trades ($100k Cash)
          </button>
        </section>
      )}

      <section className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-md">
        <div className="glass-panel rounded-xl p-md flex items-center gap-3">
          <span className="material-symbols-outlined text-primary">account_balance</span>
          <div className="min-w-0">
            <div className="font-label-sm text-label-sm text-on-surface-variant uppercase">
              {portfolioSettings.trackCash ? 'Total Account Value' : 'Portfolio Value'}
            </div>
            <div className="font-headline-md text-headline-md mt-1 text-on-surface truncate">
              {fmtUsd(ledger.totalAccountValue)}
            </div>
            <div
              className={`font-data-mono text-[11px] mt-0.5 ${
                ledger.totalDayChange >= 0 ? 'text-emerald-300' : 'text-red-300'
              }`}
            >
              Today: {fmtUsd(ledger.totalDayChange, true)} ({ledger.totalDayChangePercent >= 0 ? '+' : ''}
              {ledger.totalDayChangePercent.toFixed(2)}%)
            </div>
          </div>
        </div>

        <div className="glass-panel rounded-xl p-md flex items-center gap-3">
          <span className="material-symbols-outlined text-primary">payments</span>
          <div className="min-w-0">
            <div className="font-label-sm text-label-sm text-on-surface-variant uppercase">
              {portfolioSettings.trackCash ? 'Equity / Paper Cash' : 'Invested Cost Basis'}
            </div>
            <div className="font-headline-md text-headline-md mt-1 text-on-surface truncate">
              {fmtUsd(ledger.totalHoldingsValue)}
            </div>
            <div className="font-data-mono text-[11px] text-on-surface-variant mt-0.5">
              {portfolioSettings.trackCash
                ? `Cash: ${fmtUsd(ledger.cashBalance)}`
                : `Cost: ${fmtUsd(ledger.totalCost)}`}
            </div>
          </div>
        </div>

        <div className="glass-panel rounded-xl p-md flex items-center gap-3">
          <span
            className={`material-symbols-outlined ${
              ledger.totalUnrealizedPnL >= 0 ? 'text-emerald-400' : 'text-red-400'
            }`}
          >
            {ledger.totalUnrealizedPnL >= 0 ? 'trending_up' : 'trending_down'}
          </span>
          <div className="min-w-0">
            <div className="font-label-sm text-label-sm text-on-surface-variant uppercase">
              Unrealized P&amp;L
            </div>
            <div
              className={`font-headline-md text-headline-md mt-1 truncate ${
                ledger.totalUnrealizedPnL >= 0 ? 'text-emerald-300' : 'text-red-300'
              }`}
            >
              {fmtUsd(ledger.totalUnrealizedPnL, true)}
            </div>
            <div
              className={`font-data-mono text-[11px] mt-0.5 ${
                ledger.totalUnrealizedPercent >= 0 ? 'text-emerald-300' : 'text-red-300'
              }`}
            >
              {ledger.totalUnrealizedPercent >= 0 ? '+' : ''}
              {ledger.totalUnrealizedPercent.toFixed(2)}% on {fmtUsd(ledger.totalCost)} cost
            </div>
          </div>
        </div>

        <div className="glass-panel rounded-xl p-md flex items-center gap-3">
          <span className="material-symbols-outlined text-primary">workspace_premium</span>
          <div className="min-w-0">
            <div className="font-label-sm text-label-sm text-on-surface-variant uppercase">
              Realized + Dividends
            </div>
            <div
              className={`font-headline-md text-headline-md mt-1 truncate ${
                ledger.totalNetProfit >= 0 ? 'text-emerald-300' : 'text-red-300'
              }`}
            >
              {fmtUsd(ledger.totalNetProfit, true)}
            </div>
            <div className="font-data-mono text-[11px] text-on-surface-variant mt-0.5">
              Realized {fmtUsd(ledger.totalRealizedPnL, true)} · Div {fmtUsd(ledger.totalDividends)}
            </div>
          </div>
        </div>
      </section>

      <div className="grid grid-cols-1 xl:grid-cols-12 gap-gutter">
        <div className="xl:col-span-8">
          <PortfolioPerformanceChart
            series={activeAnalytics?.performance_series || []}
            metrics={activeAnalytics?.metrics || null}
            period={analyticsPeriod}
            benchmark={analyticsBenchmark}
            onPeriodChange={setAnalyticsPeriod}
            onBenchmarkChange={setAnalyticsBenchmark}
            isLoading={isFetchingAnalytics}
          />
        </div>
        <div className="xl:col-span-4">
          <AllocationCharts
            holdings={ledger.holdings}
            sectorAllocation={activeAnalytics?.sector_allocation || []}
            cashBalance={ledger.cashBalance}
            trackCash={portfolioSettings.trackCash}
          />
        </div>
      </div>

      <div className="grid grid-cols-1 xl:grid-cols-12 gap-gutter">
        <div className="xl:col-span-7 flex flex-col gap-md">
          <HoldingsTable
            holdings={ledger.holdings}
            assetAnalyticsMap={assetAnalyticsMap}
            isFetchingPrices={isFetchingAnalytics}
            priceError={priceError}
            onRefreshPrices={() => setRefreshTrigger((c) => c + 1)}
            onQuickTrade={handleQuickTrade}
          />

          <OrderTicket
            key={quickFillRequest?.nonce || 'order-ticket'}
            holdings={ledger.holdings}
            cashBalance={ledger.cashBalance}
            trackCash={portfolioSettings.trackCash}
            quickFillRequest={quickFillRequest}
            onSubmitTransaction={handleAddTransaction}
          />

          <RebalanceWhatIfPanel
            holdings={ledger.holdings}
            assetAnalyticsMap={assetAnalyticsMap}
            metrics={activeAnalytics?.metrics || null}
            correlations={activeAnalytics?.correlations || null}
            cashBalance={ledger.cashBalance}
            trackCash={portfolioSettings.trackCash}
            riskProfile={profile.riskProfile}
            onExecuteTrades={handleBatchExecuteTrades}
          />

          {ledger.closedPositions.length > 0 && (
            <section className="glass-panel rounded-xl p-lg flex flex-col gap-sm">
              <div className="flex items-center gap-2">
                <span className="material-symbols-outlined text-primary text-base">inventory_2</span>
                <h3 className="font-label-sm text-label-sm uppercase text-on-surface">
                  Closed Positions History
                </h3>
              </div>
              <div className="flex flex-wrap gap-sm">
                {ledger.closedPositions.map((cp) => (
                  <div
                    key={cp.symbol}
                    className="rounded-lg border border-outline-variant/20 bg-surface-container/50 px-3 py-2 font-data-mono text-xs flex items-center gap-3"
                  >
                    <span className="font-bold text-primary">{cp.symbol}</span>
                    <span className={cp.realizedPnL >= 0 ? 'text-emerald-300' : 'text-red-300'}>
                      Realized {fmtUsd(cp.realizedPnL, true)}
                    </span>
                    {cp.dividendsReceived > 0 && (
                      <span className="text-on-surface-variant">Div {fmtUsd(cp.dividendsReceived)}</span>
                    )}
                  </div>
                ))}
              </div>
            </section>
          )}
        </div>

        <div className="xl:col-span-5 flex flex-col gap-md">
          <section className="glass-panel rounded-xl p-lg flex flex-col gap-md">
            <div className="flex items-center justify-between gap-md">
              <div className="flex items-center gap-3">
                <span className="material-symbols-outlined text-primary">psychology</span>
                <h2 className="font-headline-md text-headline-md text-on-surface">AI Portfolio Advisor</h2>
              </div>
              <div className="flex items-center gap-2">
                {advisorReport && (
                  <>
                    <button
                      className="text-primary hover:underline cursor-pointer font-data-mono text-xs disabled:opacity-50"
                      onClick={handleGenerateAdvisorReport}
                      disabled={isAnalyzing}
                      type="button"
                    >
                      {isAnalyzing ? 'Refreshing...' : 'Re-run'}
                    </button>
                    <button
                      className="text-on-surface-variant hover:text-error transition-colors cursor-pointer font-data-mono text-xs"
                      onClick={handleClearAdvisorReport}
                      type="button"
                    >
                      Reset
                    </button>
                  </>
                )}
              </div>
            </div>

            {(activeAnalytics?.metrics || advisorReport) && (
              <div className="rounded-lg border border-outline-variant/20 bg-surface-container/60 p-md">
                <div className="flex items-center justify-between gap-md mb-xs">
                  <div>
                    <span className="font-label-sm text-xs text-on-surface-variant uppercase">
                      Diversification Score
                    </span>
                    {activeAnalytics?.metrics && (
                      <div className="font-data-mono text-[10px] text-on-surface-variant mt-0.5">
                        Pos HHI {activeAnalytics.metrics.position_hhi_score} · Sector HHI{' '}
                        {activeAnalytics.metrics.sector_hhi_score}
                      </div>
                    )}
                  </div>
                  <span
                    className="font-data-mono text-sm font-bold"
                    style={{
                      color: getScoreColor(
                        activeAnalytics?.metrics?.diversification_score ??
                          advisorReport?.diversification_score ??
                          0,
                      ),
                    }}
                  >
                    {activeAnalytics?.metrics?.diversification_score ??
                      advisorReport?.diversification_score ??
                      0}
                    /100
                  </span>
                </div>
                <div className="w-full bg-surface-container-highest rounded-full h-2">
                  <div
                    className="h-2 rounded-full transition-all duration-500"
                    style={{
                      width: `${
                        activeAnalytics?.metrics?.diversification_score ??
                        advisorReport?.diversification_score ??
                        0
                      }%`,
                      backgroundColor: getScoreColor(
                        activeAnalytics?.metrics?.diversification_score ??
                          advisorReport?.diversification_score ??
                          0,
                      ),
                    }}
                  />
                </div>
              </div>
            )}

            {advisorError && (
              <div className="rounded-lg border border-error/30 bg-error-container/20 p-md text-error font-body-md text-sm">
                {advisorError}
              </div>
            )}

            {!advisorReport ? (
              <div className="flex flex-col gap-md items-center py-md text-center">
                <p className="font-body-md text-sm text-on-surface-variant max-w-[380px]">
                  Run an AI risk check tailored to your <strong>{profile.riskProfile}</strong> profile to evaluate news sentiment risk across holdings and get rebalancing notes.
                </p>
                <button
                  className="inline-flex items-center justify-center gap-2 rounded-lg bg-primary px-4 py-2.5 text-on-primary hover:bg-primary-fixed transition-colors font-label-sm text-xs cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed"
                  onClick={handleGenerateAdvisorReport}
                  disabled={isAnalyzing || ledger.holdings.length === 0}
                  type="button"
                >
                  <span className={`material-symbols-outlined text-base ${isAnalyzing ? 'animate-spin' : ''}`}>
                    {isAnalyzing ? 'sync' : 'bolt'}
                  </span>
                  {isAnalyzing ? 'Analyzing Portfolio...' : 'Generate AI Advisor Report'}
                </button>
              </div>
            ) : (
              <div className="flex flex-col gap-md">
                <div className="flex items-center justify-between gap-md rounded-lg border border-outline-variant/20 bg-surface-container/60 p-md">
                  <span className="font-label-sm text-xs text-on-surface-variant uppercase">
                    Collective Sentiment Risk
                  </span>
                  <span
                    className={`rounded px-2.5 py-1 font-label-sm text-xs uppercase border ${getSentimentRiskColor(
                      advisorReport.sentiment_risk,
                    )}`}
                  >
                    {advisorReport.sentiment_risk} Risk
                  </span>
                </div>

                <p className="font-body-md text-sm text-on-surface leading-relaxed border-b border-outline-variant/10 pb-md">
                  {advisorReport.summary}
                </p>

                <div className="flex flex-col gap-sm">
                  <span className="font-label-sm text-xs text-on-surface-variant uppercase">
                    Strategic Advisory Notes
                  </span>
                  {advisorReport.advisory_notes.map((note, idx) => (
                    <div className="flex gap-2 text-on-surface-variant font-body-md text-sm" key={idx}>
                      <span className="material-symbols-outlined text-primary text-base mt-0.5 shrink-0">
                        campaign
                      </span>
                      <span className="flex-1">{note}</span>
                    </div>
                  ))}
                </div>
              </div>
            )}
          </section>

          <section className="glass-panel rounded-xl p-lg flex flex-col gap-md">
            <div className="flex items-center justify-between gap-sm">
              <div className="flex items-center gap-3">
                <span className="material-symbols-outlined text-primary">receipt_long</span>
                <h2 className="font-headline-md text-headline-md text-on-surface">Transaction Log</h2>
              </div>
              <span className="font-data-mono text-xs text-on-surface-variant">
                {transactions.length} entries
              </span>
            </div>

            {transactions.length === 0 ? (
              <p className="font-body-md text-sm text-on-surface-variant">
                No transactions recorded yet.
              </p>
            ) : (
              <div className="flex flex-col gap-sm max-h-80 overflow-y-auto pr-xs">
                {[...transactions].reverse().map((tx) => {
                  const badgeStyle =
                    tx.type === 'SELL'
                      ? 'bg-red-500/15 border-red-400/30 text-red-300'
                      : tx.type === 'DIVIDEND'
                        ? 'bg-emerald-500/15 border-emerald-400/30 text-emerald-300'
                        : tx.type === 'DEPOSIT' || tx.type === 'WITHDRAW'
                          ? 'bg-amber-500/15 border-amber-400/30 text-amber-200'
                          : 'bg-primary/10 border-primary/25 text-primary';

                  return (
                    <div
                      className="rounded-lg border border-outline-variant/20 bg-surface-container/60 p-sm flex items-center justify-between gap-md"
                      key={tx.id}
                    >
                      <div className="min-w-0">
                        <div className="flex items-center gap-2">
                          <span className="font-data-mono text-sm text-primary font-bold">
                            {tx.symbol}
                          </span>
                          <span
                            className={`rounded border px-1.5 py-0.5 font-data-mono text-[10px] uppercase ${badgeStyle}`}
                          >
                            {tx.type}
                          </span>
                          {tx.notes && (
                            <span className="font-data-mono text-[10px] text-on-surface-variant truncate">
                              · {tx.notes}
                            </span>
                          )}
                        </div>
                        <div className="font-data-mono text-[11px] text-on-surface-variant mt-1">
                          {tx.type === 'BUY' || tx.type === 'SELL'
                            ? `${tx.shares} sh @ $${tx.price.toFixed(2)} ($${(tx.shares * tx.price).toLocaleString(undefined, { maximumFractionDigits: 2 })}) on ${tx.date}`
                            : `$${tx.amount.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })} on ${tx.date}`}
                        </div>
                      </div>
                      <button
                        className="text-on-surface-variant hover:text-error transition-colors cursor-pointer shrink-0"
                        onClick={() => deleteTransaction(tx.id)}
                        title="Delete transaction"
                        type="button"
                      >
                        <span className="material-symbols-outlined text-base">delete</span>
                      </button>
                    </div>
                  );
                })}
              </div>
            )}
          </section>

          <section className="glass-panel rounded-xl p-lg flex flex-col gap-md">
            <div className="flex items-center gap-3">
              <span className="material-symbols-outlined text-primary">history</span>
              <h2 className="font-headline-md text-headline-md text-on-surface">Recent Reports</h2>
            </div>
            {savedAnalyses.length === 0 ? (
              <p className="font-body-md text-sm text-on-surface-variant">
                Run an analysis in News Analysis to save a report.
              </p>
            ) : (
              <div className="flex flex-col gap-sm">
                {savedAnalyses.slice(0, 3).map((record) => (
                  <article
                    className="rounded-lg border border-outline-variant/20 bg-surface-container/60 p-sm"
                    key={record.id}
                  >
                    <div className="flex items-center justify-between gap-sm">
                      <Link
                        className="font-data-mono text-sm text-primary font-bold hover:underline"
                        to={`/analysis?symbol=${encodeURIComponent(record.symbol)}`}
                      >
                        {record.symbol}
                      </Link>
                      <span className="font-data-mono text-[10px] text-on-surface-variant">
                        {record.report?.recommendation?.action || 'HOLD'}
                      </span>
                    </div>
                    <div className="font-data-mono text-[10px] text-on-surface-variant mt-1 truncate">
                      {record.report?.summary?.short_summary || 'Saved analysis'}
                    </div>
                  </article>
                ))}
              </div>
            )}
          </section>
        </div>
      </div>
    </div>
  );
}
