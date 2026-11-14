import { useEffect, useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import StockAutocompleteInput from '../components/StockAutocompleteInput';
import {
  ANALYSIS_ARCHIVE_CHANGED_EVENT,
  getSavedAnalyses,
  syncAnalysisArchiveFromBackend,
} from '../services/analysisArchiveStorage';
import {
  addFavoriteTicker,
  FAVORITES_CHANGED_EVENT,
  getFavoriteTickers,
  removeFavoriteTicker,
} from '../services/favoritesStorage';
import {
  fetchMarketSnapshot,
  isValidStockSymbol,
  resolveStockSymbolInput,
} from '../services/stocksApi';

export default function Favorites() {
  const [favoriteTickers, setFavoriteTickers] = useState(() => getFavoriteTickers());
  const [savedAnalyses, setSavedAnalyses] = useState(() => getSavedAnalyses());
  const [snapshotsBySymbol, setSnapshotsBySymbol] = useState({});
  const [isLoadingSnapshots, setIsLoadingSnapshots] = useState(false);
  const [snapshotError, setSnapshotError] = useState('');
  const [refreshTick, setRefreshTick] = useState(0);

  const [symbolInput, setSymbolInput] = useState('');
  const [symbolSuggestions, setSymbolSuggestions] = useState([]);
  const [formError, setFormError] = useState('');

  useEffect(() => {
    const syncLocalStores = () => {
      setFavoriteTickers(getFavoriteTickers());
      setSavedAnalyses(getSavedAnalyses());
    };

    window.addEventListener(FAVORITES_CHANGED_EVENT, syncLocalStores);
    window.addEventListener(ANALYSIS_ARCHIVE_CHANGED_EVENT, syncLocalStores);
    window.addEventListener('storage', syncLocalStores);

    void syncAnalysisArchiveFromBackend();

    return () => {
      window.removeEventListener(FAVORITES_CHANGED_EVENT, syncLocalStores);
      window.removeEventListener(ANALYSIS_ARCHIVE_CHANGED_EVENT, syncLocalStores);
      window.removeEventListener('storage', syncLocalStores);
    };
  }, []);

  useEffect(() => {
    let isCancelled = false;

    async function loadSnapshots() {
      if (favoriteTickers.length === 0) {
        setSnapshotsBySymbol({});
        setSnapshotError('');
        setIsLoadingSnapshots(false);
        return;
      }

      setIsLoadingSnapshots(true);
      setSnapshotError('');
      try {
        const snapshots = await fetchMarketSnapshot(favoriteTickers);
        if (!isCancelled) {
          const nextMap = {};
          (snapshots || []).forEach((item) => {
            if (item?.symbol) {
              nextMap[item.symbol] = item;
            }
          });
          setSnapshotsBySymbol(nextMap);
        }
      } catch (err) {
        if (!isCancelled) {
          setSnapshotError(
            err instanceof Error
              ? err.message
              : 'Live quotes for favorites are temporarily unavailable.',
          );
        }
      } finally {
        if (!isCancelled) {
          setIsLoadingSnapshots(false);
        }
      }
    }

    void loadSnapshots();

    return () => {
      isCancelled = true;
    };
  }, [favoriteTickers, refreshTick]);

  const latestReportBySymbol = useMemo(() => {
    const map = {};
    savedAnalyses.forEach((record) => {
      if (record?.symbol && !map[record.symbol]) {
        map[record.symbol] = record;
      }
    });
    return map;
  }, [savedAnalyses]);

  const gainersCount = useMemo(
    () =>
      favoriteTickers.filter((symbol) => {
        const snap = snapshotsBySymbol[symbol];
        return snap && typeof snap.change_percent === 'number' && snap.change_percent > 0;
      }).length,
    [favoriteTickers, snapshotsBySymbol],
  );

  const handleAddFavorite = async (event) => {
    event.preventDefault();
    const resolved = await resolveStockSymbolInput(symbolInput, symbolSuggestions);
    if (!isValidStockSymbol(resolved)) {
      setFormError('Enter a valid ticker (e.g. AAPL) or pick a company from autocomplete.');
      return;
    }
    if (favoriteTickers.includes(resolved)) {
      setFormError(`${resolved} is already in your favorites.`);
      return;
    }

    setFormError('');
    addFavoriteTicker(resolved);
    setFavoriteTickers(getFavoriteTickers());
    setSymbolInput('');
    setSymbolSuggestions([]);
  };

  const handleRemoveFavorite = (symbol) => {
    removeFavoriteTicker(symbol);
    setFavoriteTickers(getFavoriteTickers());
  };

  return (
    <div className="max-w-7xl mx-auto flex flex-col gap-lg w-full">
      <header className="flex flex-col lg:flex-row gap-md lg:items-end lg:justify-between pb-sm border-b border-outline-variant/20">
        <div>
          <p className="font-label-sm text-label-sm text-primary uppercase">AISNA Watchlist</p>
          <h1 className="font-headline-lg text-headline-lg text-on-surface mt-1">Favorite Tickers</h1>
          <p className="font-body-md text-body-md text-on-surface-variant mt-2 max-w-3xl">
            Track bookmarked stocks, live intraday quotes, and saved AI research reports separately from the Portfolio Simulator.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-sm">
          <button
            className="inline-flex items-center gap-2 rounded-lg border border-outline-variant/40 bg-surface-container-highest px-4 py-2 font-label-sm text-label-sm text-on-surface hover:border-primary/60 hover:text-primary transition-colors cursor-pointer disabled:opacity-50"
            disabled={isLoadingSnapshots || favoriteTickers.length === 0}
            onClick={() => setRefreshTick((tick) => tick + 1)}
            type="button"
          >
            <span className={`material-symbols-outlined text-base ${isLoadingSnapshots ? 'animate-spin' : ''}`}>
              refresh
            </span>
            {isLoadingSnapshots ? 'Refreshing...' : 'Refresh Quotes'}
          </button>
          <Link
            className="inline-flex items-center gap-2 rounded-lg border border-outline-variant/40 bg-surface-container/60 px-4 py-2 font-label-sm text-label-sm text-on-surface-variant hover:text-on-surface hover:border-primary/60 transition-colors"
            to="/portfolio"
          >
            <span className="material-symbols-outlined text-base">pie_chart</span>
            Open Portfolio Simulator
          </Link>
        </div>
      </header>

      <section className="grid grid-cols-1 sm:grid-cols-3 gap-md">
        <SummaryCard icon="star" label="Saved Favorites" value={favoriteTickers.length} />
        <SummaryCard icon="trending_up" label="Up Today" value={gainersCount} />
        <SummaryCard icon="history" label="Saved Reports" value={savedAnalyses.length} />
      </section>

      <section className="glass-panel rounded-xl p-lg flex flex-col gap-md">
        <div className="flex items-center gap-3">
          <span className="material-symbols-outlined text-primary">bookmark_add</span>
          <h2 className="font-headline-md text-headline-md text-on-surface">Add Ticker to Favorites</h2>
        </div>
        <form className="flex flex-col sm:flex-row gap-sm items-stretch sm:items-end" onSubmit={handleAddFavorite}>
          <div className="flex-1 min-w-0">
            <StockAutocompleteInput
              ariaLabel="Favorite ticker or company name"
              className="w-full rounded-lg border border-outline-variant/40 bg-surface-container-highest px-3 py-2.5 text-on-surface outline-none focus:border-primary font-data-mono text-sm"
              onChange={(val) => {
                setSymbolInput(val);
                if (formError) setFormError('');
              }}
              onSelect={(item) => {
                const picked = String(item?.symbol || '').trim().toUpperCase();
                if (!picked) return;
                if (favoriteTickers.includes(picked)) {
                  setFormError(`${picked} is already in your favorites.`);
                  return;
                }
                setFormError('');
                addFavoriteTicker(picked);
                setFavoriteTickers(getFavoriteTickers());
                setSymbolInput('');
                setSymbolSuggestions([]);
              }}
              onSuggestionsChange={setSymbolSuggestions}
              placeholder="Search ticker or company (e.g. AAPL, Nvidia, SpaceX)"
              trailingSlot={null}
              value={symbolInput}
            />
          </div>
          <button
            className="inline-flex items-center justify-center gap-2 rounded-lg bg-primary px-5 py-2.5 font-label-sm text-label-sm text-on-primary hover:bg-primary-fixed transition-colors cursor-pointer shrink-0"
            type="submit"
          >
            <span className="material-symbols-outlined text-base">star</span>
            Add Favorite
          </button>
        </form>
        {formError && (
          <p className="font-body-md text-body-md text-error" role="alert">
            {formError}
          </p>
        )}
      </section>

      {snapshotError && (
        <div
          className="rounded-lg border border-error/30 bg-error-container/20 p-md text-error font-body-md text-body-md flex items-center gap-2"
          role="alert"
        >
          <span className="material-symbols-outlined text-base">error</span>
          <span>{snapshotError}</span>
        </div>
      )}

      <div className="grid grid-cols-1 xl:grid-cols-12 gap-gutter">
        <section className="xl:col-span-8 glass-panel rounded-xl p-lg flex flex-col gap-md">
          <div className="flex items-center justify-between gap-md">
            <div className="flex items-center gap-3">
              <span className="material-symbols-outlined text-primary">star</span>
              <h2 className="font-headline-md text-headline-md text-on-surface">Watchlist Stocks</h2>
            </div>
            <span className="font-data-mono text-xs text-on-surface-variant">
              {favoriteTickers.length} ticker{favoriteTickers.length === 1 ? '' : 's'}
            </span>
          </div>

          {favoriteTickers.length === 0 ? (
            <div className="rounded-lg border border-dashed border-outline-variant/30 p-lg text-center flex flex-col items-center gap-sm">
              <p className="font-body-md text-body-md text-on-surface-variant">
                No favorite tickers saved yet. Add one above or bookmark stocks from News Analysis.
              </p>
              <div className="flex flex-wrap justify-center gap-sm mt-1">
                <Link
                  className="inline-flex items-center gap-1.5 rounded-lg border border-primary/40 bg-primary/10 px-4 py-2 font-label-sm text-label-sm text-primary hover:bg-primary/20 transition-colors"
                  to="/analysis"
                >
                  Open Analysis
                </Link>
                <Link
                  className="inline-flex items-center gap-1.5 rounded-lg border border-outline-variant/40 bg-surface-container/60 px-4 py-2 font-label-sm text-label-sm text-on-surface hover:border-primary transition-colors"
                  to="/screener"
                >
                  Browse Screener
                </Link>
              </div>
            </div>
          ) : (
            <div className="grid grid-cols-1 md:grid-cols-2 gap-md">
              {favoriteTickers.map((symbol) => {
                const snap = snapshotsBySymbol[symbol];
                const latestReport = latestReportBySymbol[symbol];
                const changePct = typeof snap?.change_percent === 'number' ? snap.change_percent : null;
                const isUp = changePct !== null && changePct >= 0;

                return (
                  <article
                    className="rounded-xl border border-outline-variant/25 bg-surface-container/60 p-md flex flex-col gap-sm justify-between hover:border-primary/40 transition-colors"
                    key={symbol}
                  >
                    <div className="flex items-start justify-between gap-sm">
                      <div>
                        <Link
                          className="font-data-mono text-lg font-bold text-primary hover:underline"
                          to={`/analysis?symbol=${encodeURIComponent(symbol)}`}
                        >
                          {symbol}
                        </Link>
                        {snap ? (
                          <div className="flex items-baseline gap-2 mt-1">
                            <span className="font-data-mono text-base font-semibold text-on-surface">
                              ${snap.price.toFixed(2)}
                            </span>
                            {changePct !== null && (
                              <span
                                className={`font-data-mono text-xs font-semibold ${
                                  isUp ? 'text-emerald-300' : 'text-red-300'
                                }`}
                              >
                                {isUp ? '+' : ''}
                                {changePct.toFixed(2)}%
                              </span>
                            )}
                          </div>
                        ) : (
                          <p className="font-data-mono text-xs text-on-surface-variant mt-1">
                            {isLoadingSnapshots ? 'Loading quote...' : 'Quote unavailable'}
                          </p>
                        )}
                      </div>

                      <button
                        aria-label={`Remove ${symbol} from favorites`}
                        className="inline-flex h-8 w-8 items-center justify-center rounded-lg border border-outline-variant/30 text-on-surface-variant hover:border-error/50 hover:text-error transition-colors cursor-pointer"
                        onClick={() => handleRemoveFavorite(symbol)}
                        title={`Remove ${symbol} from favorites`}
                        type="button"
                      >
                        <span className="material-symbols-outlined text-base">close</span>
                      </button>
                    </div>

                    {latestReport ? (
                      <div className="rounded-lg border border-outline-variant/20 bg-surface-container-highest/50 px-3 py-2">
                        <div className="flex items-center justify-between gap-2">
                          <span className="font-label-sm text-[10px] text-on-surface-variant uppercase">
                            Latest AI Signal
                          </span>
                          <span className="font-data-mono text-xs font-bold text-primary">
                            {latestReport.report?.recommendation?.action || 'Hold'}
                          </span>
                        </div>
                        <p className="font-body-md text-xs text-on-surface-variant mt-1 line-clamp-2">
                          {latestReport.report?.summary?.short_summary || 'Saved AI analysis report'}
                        </p>
                      </div>
                    ) : (
                      <p className="font-body-md text-xs text-on-surface-variant">
                        No saved AI analysis report yet for {symbol}.
                      </p>
                    )}

                    <div className="flex flex-wrap items-center justify-between gap-sm pt-xs border-t border-outline-variant/15">
                      <Link
                        className="inline-flex items-center gap-1 font-label-sm text-xs text-primary hover:underline"
                        to={`/analysis?symbol=${encodeURIComponent(symbol)}`}
                      >
                        <span className="material-symbols-outlined text-sm">article</span>
                        Analyze Stock
                      </Link>
                      <Link
                        className="inline-flex items-center gap-1 font-label-sm text-xs text-on-surface-variant hover:text-on-surface"
                        to="/screener"
                      >
                        <span className="material-symbols-outlined text-sm">filter_list</span>
                        Open Screener
                      </Link>
                    </div>
                  </article>
                );
              })}
            </div>
          )}
        </section>

        <aside className="xl:col-span-4 glass-panel rounded-xl p-lg flex flex-col gap-md">
          <div className="flex items-center gap-3">
            <span className="material-symbols-outlined text-primary">history</span>
            <h2 className="font-headline-md text-headline-md text-on-surface">Recent Reports</h2>
          </div>
          {savedAnalyses.length === 0 ? (
            <p className="font-body-md text-body-md text-on-surface-variant">
              Run an analysis in News Analysis to archive reports here.
            </p>
          ) : (
            <div className="flex flex-col gap-sm">
              {savedAnalyses.slice(0, 6).map((record) => (
                <article
                  className="rounded-lg border border-outline-variant/20 bg-surface-container/60 p-sm"
                  key={record.id}
                >
                  <div className="flex items-center justify-between gap-sm">
                    <Link
                      className="font-data-mono text-data-mono text-primary font-bold hover:underline"
                      to={`/analysis?symbol=${encodeURIComponent(record.symbol)}`}
                    >
                      {record.symbol}
                    </Link>
                    <span className="font-data-mono text-[10px] text-on-surface-variant">
                      {record.report?.recommendation?.action || 'HOLD'}
                    </span>
                  </div>
                  <p className="font-body-md text-xs text-on-surface-variant mt-1 truncate">
                    {record.report?.summary?.short_summary || 'Saved analysis'}
                  </p>
                </article>
              ))}
            </div>
          )}
        </aside>
      </div>
    </div>
  );
}

function SummaryCard({ icon, label, value }) {
  return (
    <div className="glass-panel rounded-xl p-md flex items-center gap-3">
      <span className="material-symbols-outlined text-primary">{icon}</span>
      <div>
        <div className="font-label-sm text-label-sm text-on-surface-variant uppercase">{label}</div>
        <div className="font-headline-md text-headline-md text-on-surface mt-1">{value}</div>
      </div>
    </div>
  );
}
