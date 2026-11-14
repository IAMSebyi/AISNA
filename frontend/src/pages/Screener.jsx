import { useEffect, useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import {
  discoverScreenerStocks,
  fetchStockScreener,
  isValidStockSymbol,
  resolveStockSymbolInput,
} from '../services/stocksApi';
import StockAutocompleteInput from '../components/StockAutocompleteInput';

const MARKET_CAP_OPTIONS = [
  { value: 'All', label: 'All Caps' },
  { value: 'Mega', label: 'Mega (>$200B)' },
  { value: 'Large', label: 'Large ($10B-$200B)' },
  { value: 'Mid', label: 'Mid ($2B-$10B)' },
  { value: 'Small', label: 'Small (<$2B)' },
];

const SORT_OPTIONS = [
  { value: 'upside_desc', label: 'Upside: High to Low' },
  { value: 'upside_asc', label: 'Upside: Low to High' },
  { value: 'market_cap_desc', label: 'Market Cap: High to Low' },
  { value: 'freshness_desc', label: 'Target Freshness: Newest' },
  { value: 'symbol_asc', label: 'Ticker: A-Z' },
];

const SIGNAL_META = {
  high_conviction: {
    label: 'High Conviction',
    style: 'text-emerald-300 bg-emerald-400/10 border-emerald-400/30',
  },
  speculative_upside: {
    label: 'Speculative / High Risk',
    style: 'text-amber-300 bg-amber-400/10 border-amber-400/30',
  },
  stale_target: {
    label: 'Aged Target',
    style: 'text-amber-200 bg-amber-400/10 border-amber-400/30',
  },
  overextended: {
    label: 'Above Target',
    style: 'text-red-300 bg-red-400/10 border-red-400/30',
  },
  balanced: {
    label: 'Aligned',
    style: 'text-sky-200 bg-sky-400/10 border-sky-400/30',
  },
};

const CAP_TIER_STYLE = {
  Mega: 'text-emerald-300 bg-emerald-400/10 border-emerald-400/30',
  Large: 'text-sky-200 bg-sky-400/10 border-sky-400/30',
  Mid: 'text-amber-200 bg-amber-400/10 border-amber-400/30',
  Small: 'text-red-300 bg-red-400/10 border-red-400/30',
  Unknown: 'text-on-surface-variant bg-surface-container-high border-outline-variant/30',
};

const SORT_COMPARATORS = {
  upside_desc: (a, b) => (b.upside_percent - a.upside_percent) || ((b.market_cap || 0) - (a.market_cap || 0)),
  upside_asc: (a, b) => (a.upside_percent - b.upside_percent) || ((a.market_cap || 0) - (b.market_cap || 0)),
  market_cap_desc: (a, b) => ((b.market_cap ?? -1) - (a.market_cap ?? -1)) || (b.upside_percent - a.upside_percent),
  freshness_desc: (a, b) => (b.freshness_weight - a.freshness_weight) || (b.upside_percent - a.upside_percent),
  symbol_asc: (a, b) => a.symbol.localeCompare(b.symbol),
};

export default function Screener() {
  const [screenerData, setScreenerData] = useState({
    items: [],
    available_sectors: [],
    available_market_caps: [],
    generated_at: '',
    cached: false,
    universe_total: 0,
    evaluated_count: 0,
    pending_in_queue: 0,
    batch_processed: 0,
    discovered_count: 0,
  });
  const [selectedSector, setSelectedSector] = useState('All');
  const [selectedMarketCap, setSelectedMarketCap] = useState('All');
  const [sortBy, setSortBy] = useState('upside_desc');
  const [customTickerInput, setCustomTickerInput] = useState('');
  const [extraSymbols, setExtraSymbols] = useState([]);
  const [isLoading, setIsLoading] = useState(true);
  const [isDiscovering, setIsDiscovering] = useState(false);
  const [error, setError] = useState('');
  const [statusNotice, setStatusNotice] = useState('');

  const applyScreenerResponse = (response) => {
    setScreenerData({
      items: Array.isArray(response?.items) ? response.items : [],
      available_sectors: Array.isArray(response?.available_sectors) ? response.available_sectors : [],
      available_market_caps: Array.isArray(response?.available_market_caps) ? response.available_market_caps : [],
      generated_at: response?.generated_at || '',
      cached: Boolean(response?.cached),
      universe_total: Number(response?.universe_total) || 0,
      evaluated_count: Number(response?.evaluated_count) || 0,
      pending_in_queue: Number(response?.pending_in_queue) || 0,
      batch_processed: Number(response?.batch_processed) || 0,
      discovered_count: Number(response?.discovered_count) || 0,
    });
  };

  useEffect(() => {
    let isCancelled = false;

    fetchStockScreener({
      sortBy: 'upside_desc',
      extraSymbols,
      refresh: false,
    })
      .then((response) => {
        if (!isCancelled) {
          applyScreenerResponse(response);
        }
      })
      .catch((err) => {
        if (!isCancelled) {
          setError(err.message || 'Failed to load analyst upside screener.');
        }
      })
      .finally(() => {
        if (!isCancelled) {
          setIsLoading(false);
        }
      });

    return () => {
      isCancelled = true;
    };
  }, [extraSymbols]);

  const handleRefresh = async () => {
    setIsLoading(true);
    setError('');
    setStatusNotice('');
    try {
      const response = await fetchStockScreener({
        sortBy: 'upside_desc',
        extraSymbols,
        refresh: true,
      });
      applyScreenerResponse(response);
      if (response?.batch_processed > 0) {
        setStatusNotice(
          `Refreshed top ${response.batch_processed} priority stocks (${response.evaluated_count || response.items?.length || 0}/${response.universe_total || response.items?.length || 0} evaluated).`,
        );
      }
    } catch (err) {
      setError(err.message || 'Failed to load analyst upside screener.');
    } finally {
      setIsLoading(false);
    }
  };

  const handleDiscoverMore = async () => {
    setIsDiscovering(true);
    setError('');
    setStatusNotice('');
    try {
      const response = await discoverScreenerStocks({
        targetSector: selectedSector,
        targetMarketCap: selectedMarketCap,
        sortBy: 'upside_desc',
        extraSymbols,
        batchSize: 25,
      });
      applyScreenerResponse(response);
      const discovered = Number(response?.discovered_count) || 0;
      const evaluatedBatch = Number(response?.batch_processed) || 0;
      const totalEvaluated = Number(response?.evaluated_count) || response?.items?.length || 0;
      const totalUniverse = Number(response?.universe_total) || totalEvaluated;
      const queued = Number(response?.pending_in_queue) || 0;
      setStatusNotice(
        `Evaluated +${evaluatedBatch} queued stocks (${discovered} new from Yahoo Finance). ${totalEvaluated}/${totalUniverse} active (${queued} queued).`,
      );
    } catch (err) {
      setError(err.message || 'Failed to discover additional screener stocks.');
    } finally {
      setIsDiscovering(false);
    }
  };

  const [tickerSuggestions, setTickerSuggestions] = useState([]);

  const addResolvedCustomTicker = (normalized) => {
    if (!isValidStockSymbol(normalized)) {
      setError('Enter a valid ticker or company name (e.g. AMD or Apple).');
      return;
    }
    setError('');
    setCustomTickerInput('');
    if (extraSymbols.includes(normalized) || screenerData.items.some((item) => item.symbol === normalized)) {
      return;
    }
    setIsLoading(true);
    setExtraSymbols((current) => [...current, normalized]);
  };

  const handleAddCustomTicker = async (event) => {
    event.preventDefault();
    const resolved = await resolveStockSymbolInput(customTickerInput, tickerSuggestions);
    addResolvedCustomTicker(resolved);
  };

  const sectorOptions = useMemo(() => {
    const sectors = screenerData.available_sectors.length > 0
      ? screenerData.available_sectors
      : [...new Set(screenerData.items.map((item) => item.sector).filter(Boolean))].sort();
    return ['All', ...sectors];
  }, [screenerData.available_sectors, screenerData.items]);

  const visibleItems = useMemo(() => {
    const filtered = screenerData.items.filter((item) => {
      const matchesSector = selectedSector === 'All' || item.sector === selectedSector;
      const matchesCap = selectedMarketCap === 'All' || item.market_cap_tier === selectedMarketCap;
      return matchesSector && matchesCap;
    });
    const comparator = SORT_COMPARATORS[sortBy] || SORT_COMPARATORS.upside_desc;
    return [...filtered].sort(comparator);
  }, [screenerData.items, selectedSector, selectedMarketCap, sortBy]);

  const summaryStats = useMemo(() => {
    if (visibleItems.length === 0) {
      return {
        count: 0,
        avgUpside: null,
        highConviction: 0,
        cautionCount: 0,
      };
    }
    const avgUpside = visibleItems.reduce((sum, item) => sum + item.upside_percent, 0) / visibleItems.length;
    const highConviction = visibleItems.filter((item) => item.signal === 'high_conviction').length;
    const cautionCount = visibleItems.filter(
      (item) => item.signal === 'speculative_upside' || item.signal === 'stale_target',
    ).length;
    return {
      count: visibleItems.length,
      avgUpside,
      highConviction,
      cautionCount,
    };
  }, [visibleItems]);

  return (
    <div className="max-w-7xl mx-auto flex flex-col gap-lg w-full">
      <header className="flex flex-col lg:flex-row gap-md lg:items-end lg:justify-between pb-sm border-b border-outline-variant/20">
        <div>
          <p className="font-label-sm text-label-sm text-primary uppercase">AISNA Market Screener</p>
          <h1 className="font-headline-lg text-headline-lg text-on-surface mt-1">Analyst Upside Screener</h1>
          <p className="font-body-md text-body-md text-on-surface-variant mt-2 max-w-3xl">
            Compare live prices against consensus analyst targets by sector, market cap tier, and target freshness. Mega-cap upside signals quality; small-cap steep upside carries higher execution and lag risk.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <form className="flex items-center gap-2" onSubmit={handleAddCustomTicker}>
            <StockAutocompleteInput
              ariaLabel="Add custom ticker"
              className="w-48 rounded-lg border border-outline-variant/40 bg-surface-container-highest px-3 py-2 font-data-mono text-data-mono text-on-surface outline-none focus:border-primary"
              onChange={setCustomTickerInput}
              onSelect={(item) => addResolvedCustomTicker(item.symbol)}
              onSuggestionsChange={setTickerSuggestions}
              placeholder="Ticker or company..."
              trailingSlot={null}
              value={customTickerInput}
            />
            <button
              className="inline-flex items-center gap-1.5 rounded-lg border border-outline-variant/40 px-3 py-2 text-on-surface-variant hover:text-on-surface hover:border-primary transition-colors font-label-sm text-label-sm cursor-pointer"
              type="submit"
            >
              <span aria-hidden="true" className="material-symbols-outlined text-base">add</span>
              Add
            </button>
          </form>

          <button
            className="inline-flex items-center gap-1.5 rounded-lg border border-primary/40 bg-primary/10 px-3 py-2 text-primary hover:bg-primary/20 transition-colors font-label-sm text-label-sm disabled:opacity-50 cursor-pointer"
            type="button"
            disabled={isLoading || isDiscovering}
            onClick={handleDiscoverMore}
          >
            <span aria-hidden="true" className={`material-symbols-outlined text-base ${isDiscovering ? 'animate-spin' : ''}`}>travel_explore</span>
            {isDiscovering ? 'Discovering' : 'Discover (+25)'}
          </button>

          <button
            className="inline-flex items-center gap-1.5 rounded-lg bg-primary px-4 py-2 text-on-primary hover:bg-primary-fixed transition-colors font-label-sm text-label-sm disabled:opacity-50 cursor-pointer"
            type="button"
            disabled={isLoading || isDiscovering}
            onClick={handleRefresh}
          >
            <span aria-hidden="true" className={`material-symbols-outlined text-base ${isLoading ? 'animate-spin' : ''}`}>refresh</span>
            {isLoading ? 'Loading' : 'Refresh'}
          </button>
        </div>
      </header>

      <section className="grid grid-cols-2 lg:grid-cols-4 gap-md">
        <SummaryCard
          label="Stocks Shown"
          value={String(summaryStats.count)}
          subtext={screenerData.universe_total > 0 ? `${screenerData.evaluated_count}/${screenerData.universe_total} evaluated · ${screenerData.pending_in_queue} queued` : ''}
        />
        <SummaryCard
          label="Average Upside"
          value={summaryStats.avgUpside === null ? 'N/A' : formatPercent(summaryStats.avgUpside)}
          valueClass={summaryStats.avgUpside !== null && summaryStats.avgUpside >= 0 ? 'text-emerald-300' : 'text-red-300'}
        />
        <SummaryCard
          label="High Conviction"
          value={String(summaryStats.highConviction)}
          subtext="Mega / Large >= +10%"
          valueClass="text-emerald-300"
        />
        <SummaryCard
          label="Speculative / Aged"
          value={String(summaryStats.cautionCount)}
          subtext="Small/Mid steep or >45d old"
          valueClass="text-amber-300"
        />
      </section>

      <section className="glass-panel rounded-xl p-md flex flex-col gap-md">
        <div className="flex flex-col lg:flex-row lg:items-center lg:justify-between gap-md">
          <div className="flex flex-col gap-1.5">
            <span className="font-label-sm text-[11px] text-on-surface-variant uppercase">Sector / Category</span>
            <div className="flex flex-wrap gap-1.5">
              {sectorOptions.map((sector) => {
                const active = selectedSector === sector;
                return (
                  <button
                    key={sector}
                    type="button"
                    onClick={() => setSelectedSector(sector)}
                    className={`rounded-lg border px-3 py-1.5 font-label-sm text-[12px] transition-colors cursor-pointer ${
                      active
                        ? 'border-primary bg-primary/15 text-primary'
                        : 'border-outline-variant/30 bg-surface-container/60 text-on-surface-variant hover:text-on-surface hover:border-outline-variant/60'
                    }`}
                  >
                    {sector}
                  </button>
                );
              })}
            </div>
          </div>

          <div className="flex flex-wrap items-end gap-3 shrink-0">
            <label className="flex flex-col gap-1">
              <span className="font-label-sm text-[11px] text-on-surface-variant uppercase">Market Cap</span>
              <select
                aria-label="Market Cap Filter"
                className="rounded-lg border border-outline-variant/40 bg-surface-container-highest px-3 py-2 font-body-md text-body-md text-on-surface outline-none focus:border-primary"
                value={selectedMarketCap}
                onChange={(event) => setSelectedMarketCap(event.target.value)}
              >
                {MARKET_CAP_OPTIONS.map((option) => (
                  <option key={option.value} value={option.value}>{option.label}</option>
                ))}
              </select>
            </label>

            <label className="flex flex-col gap-1">
              <span className="font-label-sm text-[11px] text-on-surface-variant uppercase">Sort By</span>
              <select
                aria-label="Sort Screener"
                className="rounded-lg border border-outline-variant/40 bg-surface-container-highest px-3 py-2 font-body-md text-body-md text-on-surface outline-none focus:border-primary"
                value={sortBy}
                onChange={(event) => setSortBy(event.target.value)}
              >
                {SORT_OPTIONS.map((option) => (
                  <option key={option.value} value={option.value}>{option.label}</option>
                ))}
              </select>
            </label>
          </div>
        </div>
      </section>

      {statusNotice && !error && (
        <div role="status" className="rounded-lg border border-primary/30 bg-primary/10 px-md py-3 text-primary font-body-md text-body-md flex items-center gap-2">
          <span aria-hidden="true" className="material-symbols-outlined text-base">travel_explore</span>
          <span>{statusNotice}</span>
        </div>
      )}

      {error && (
        <div role="alert" className="rounded-lg border border-error/40 bg-error-container/20 p-md text-error font-body-md text-body-md flex items-center gap-2">
          <span aria-hidden="true" className="material-symbols-outlined text-base">error</span>
          <span>{error}</span>
        </div>
      )}

      <section className="glass-panel rounded-xl overflow-hidden">
        {isLoading && screenerData.items.length === 0 ? (
          <div className="p-xl text-center text-on-surface-variant font-body-md text-body-md">
            Loading live analyst price targets across sectors...
          </div>
        ) : visibleItems.length === 0 ? (
          <div className="p-xl text-center text-on-surface-variant font-body-md text-body-md flex flex-col items-center gap-3">
            <span>No stocks match the selected sector and market cap filters yet.</span>
            <button
              className="inline-flex items-center gap-1.5 rounded-lg border border-primary/40 bg-primary/10 px-4 py-2 text-primary hover:bg-primary/20 transition-colors font-label-sm text-label-sm disabled:opacity-50 cursor-pointer"
              type="button"
              disabled={isLoading || isDiscovering}
              onClick={handleDiscoverMore}
            >
              <span aria-hidden="true" className="material-symbols-outlined text-base">travel_explore</span>
              Discover Matching Stocks (+25)
            </button>
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left border-collapse">
              <thead>
                <tr className="border-b border-outline-variant/20 bg-surface-container/60 font-label-sm text-[11px] text-on-surface-variant uppercase">
                  <th className="py-3 px-4">Ticker</th>
                  <th className="py-3 px-4">Sector &amp; Market Cap</th>
                  <th className="py-3 px-4">Current vs Target</th>
                  <th className="py-3 px-4">Upside</th>
                  <th className="py-3 px-4">Freshness</th>
                  <th className="py-3 px-4">Signal / Risk</th>
                  <th className="py-3 px-4 text-right">Action</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-outline-variant/15">
                {visibleItems.map((item) => {
                  const targetValue = item.target_mean ?? item.target_median;
                  const signalMeta = SIGNAL_META[item.signal] || SIGNAL_META.balanced;
                  const capStyle = CAP_TIER_STYLE[item.market_cap_tier] || CAP_TIER_STYLE.Unknown;
                  const upsidePositive = item.upside_percent >= 0;

                  return (
                    <tr key={item.symbol} className="hover:bg-surface-container/40 transition-colors">
                      <td className="py-3 px-4 align-top">
                        <div className="font-data-mono font-bold text-data-mono text-primary">{item.symbol}</div>
                        <div className="font-body-md text-[12px] text-on-surface-variant max-w-[180px] truncate" title={item.name}>
                          {item.name}
                        </div>
                      </td>

                      <td className="py-3 px-4 align-top">
                        <div className="font-body-md text-[13px] text-on-surface">{item.sector}</div>
                        <div className="flex flex-wrap items-center gap-1.5 mt-1">
                          <span className={`inline-flex rounded border px-1.5 py-0.5 font-label-sm text-[10px] uppercase ${capStyle}`}>
                            {item.market_cap_tier}
                          </span>
                          <span className="font-data-mono text-[11px] text-on-surface-variant">
                            {formatMarketCap(item.market_cap)}
                          </span>
                        </div>
                      </td>

                      <td className="py-3 px-4 align-top font-data-mono">
                        <div className="text-[13px] text-on-surface">
                          {formatCurrency(item.current_price)} <span className="text-on-surface-variant">→</span>{' '}
                          <span className="font-semibold">{formatCurrency(targetValue)}</span>
                        </div>
                        {item.target_low != null && item.target_high != null && (
                          <div className="text-[11px] text-on-surface-variant mt-0.5">
                            Range: {formatCurrency(item.target_low)} - {formatCurrency(item.target_high)}
                            {item.analyst_count ? ` (${item.analyst_count})` : ''}
                          </div>
                        )}
                      </td>

                      <td className="py-3 px-4 align-top font-data-mono">
                        <div className={`text-body-md font-bold ${upsidePositive ? 'text-emerald-300' : 'text-red-300'}`}>
                          {formatPercent(item.upside_percent)}
                        </div>
                        {typeof item.target_spread_percent === 'number' && (
                          <div className="text-[11px] text-on-surface-variant mt-0.5">
                            Spread: {item.target_spread_percent.toFixed(0)}%
                          </div>
                        )}
                      </td>

                      <td className="py-3 px-4 align-top font-data-mono">
                        <div className="text-[12px] text-on-surface">
                          {Math.round(item.freshness_weight * 100)}%
                        </div>
                        <div className="text-[11px] text-on-surface-variant mt-0.5">
                          {item.latest_rating_date ? item.latest_rating_date : 'Date unverified'}
                        </div>
                      </td>

                      <td className="py-3 px-4 align-top max-w-xs">
                        <span className={`inline-flex rounded border px-2 py-0.5 font-label-sm text-[11px] uppercase ${signalMeta.style}`}>
                          {signalMeta.label}
                        </span>
                        <p className="font-body-md text-[12px] text-on-surface-variant mt-1">
                          {item.risk_note}
                        </p>
                      </td>

                      <td className="py-3 px-4 align-top text-right">
                        <Link
                          className="inline-flex items-center gap-1 rounded-lg border border-outline-variant/40 px-3 py-1.5 text-primary hover:border-primary hover:bg-primary/10 transition-colors font-label-sm text-[12px]"
                          to={`/analysis?symbol=${encodeURIComponent(item.symbol)}`}
                        >
                          Analyze
                          <span aria-hidden="true" className="material-symbols-outlined text-sm">arrow_forward</span>
                        </Link>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  );
}

function SummaryCard({ label, value, subtext = '', valueClass = 'text-on-surface' }) {
  return (
    <div className="glass-panel rounded-xl p-md">
      <div className="font-label-sm text-[11px] text-on-surface-variant uppercase">{label}</div>
      <div className={`font-headline-md text-headline-md mt-1 ${valueClass}`}>{value}</div>
      {subtext && <div className="font-data-mono text-[11px] text-on-surface-variant mt-0.5">{subtext}</div>}
    </div>
  );
}

function formatCurrency(value) {
  return typeof value === 'number' && Number.isFinite(value) ? `$${value.toFixed(2)}` : 'N/A';
}

function formatPercent(value) {
  if (typeof value !== 'number' || !Number.isFinite(value)) return 'N/A';
  const sign = value >= 0 ? '+' : '';
  return `${sign}${value.toFixed(1)}%`;
}

function formatMarketCap(value) {
  if (typeof value !== 'number' || !Number.isFinite(value) || value <= 0) return 'Cap N/A';
  if (value >= 1e12) return `$${(value / 1e12).toFixed(2)}T`;
  if (value >= 1e9) return `$${(value / 1e9).toFixed(1)}B`;
  if (value >= 1e6) return `$${(value / 1e6).toFixed(0)}M`;
  return `$${Math.round(value)}`;
}
