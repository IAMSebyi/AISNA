import { useEffect, useState } from 'react';
import StockAutocompleteInput from '../StockAutocompleteInput';
import { getTodayIsoDate } from '../../services/portfolioStorage';
import {
  fetchMarketSnapshot,
  fetchStockPriceOnDate,
  isValidStockSymbol,
  normalizeStockSymbol,
  resolveStockSymbolInput,
} from '../../services/stocksApi';

const TX_TABS = [
  { id: 'BUY', label: 'Buy' },
  { id: 'SELL', label: 'Sell' },
  { id: 'DIVIDEND', label: 'Dividend' },
  { id: 'CASH', label: 'Cash' },
];

export default function OrderTicket({
  holdings = [],
  cashBalance = 0,
  trackCash = true,
  quickFillRequest = null,
  onSubmitTransaction,
}) {
  const [txType, setTxType] = useState(() => quickFillRequest?.type || 'BUY');
  const [cashAction, setCashAction] = useState('DEPOSIT');
  const [symbol, setSymbol] = useState(() => quickFillRequest?.symbol || '');
  const [symbolSuggestions, setSymbolSuggestions] = useState([]);
  const [shares, setShares] = useState('');
  const [priceState, setPriceState] = useState(() => ({
    value:
      quickFillRequest?.price !== undefined && quickFillRequest?.price !== null
        ? Number(quickFillRequest.price)
        : null,
    symbol: quickFillRequest?.symbol || '',
    date: getTodayIsoDate(),
    mode: 'live', // 'live' | 'historical'
    matchedDate: getTodayIsoDate(),
    error: '',
  }));
  const [amount, setAmount] = useState('');
  const [date, setDate] = useState(() => getTodayIsoDate());
  const [notes, setNotes] = useState('');
  const [error, setError] = useState('');
  const [isSubmitting, setIsSubmitting] = useState(false);

  const normalizedSymbol = normalizeStockSymbol(symbol);
  const currentHolding = holdings.find((h) => h.symbol === normalizedSymbol);
  const todayIso = getTodayIsoDate();
  const isTodayOrFuture = !date || date >= todayIso;

  // Auto-fetch live or historical market price whenever symbol/date/tab changes (and poll live every 15s)
  useEffect(() => {
    if (txType !== 'BUY' && txType !== 'SELL') return undefined;
    if (!isValidStockSymbol(normalizedSymbol)) return undefined;

    let isCancelled = false;

    const loadQuote = () => {
      if (isTodayOrFuture) {
        fetchMarketSnapshot([normalizedSymbol])
          .then((snap) => {
            if (isCancelled) return;
            if (!snap || snap.length === 0) {
              setPriceState({
                value: null,
                symbol: normalizedSymbol,
                date,
                mode: 'live',
                matchedDate: todayIso,
                error: `No live quote found for "${normalizedSymbol}". Pick a company from search or check ticker.`,
              });
              return;
            }
            setPriceState({
              value: snap[0].price,
              symbol: normalizedSymbol,
              date,
              mode: 'live',
              matchedDate: todayIso,
              error: '',
            });
          })
          .catch((err) => {
            if (isCancelled) return;
            setPriceState((prev) => ({
              ...prev,
              symbol: normalizedSymbol,
              date,
              error: err.message || 'Failed to fetch live quote.',
            }));
          });
      } else {
        fetchStockPriceOnDate(normalizedSymbol, date)
          .then((res) => {
            if (isCancelled) return;
            setPriceState({
              value: res.close,
              symbol: normalizedSymbol,
              date,
              mode: 'historical',
              matchedDate: res.matched_date,
              error: '',
            });
          })
          .catch((err) => {
            if (isCancelled) return;
            setPriceState({
              value: null,
              symbol: normalizedSymbol,
              date,
              mode: 'historical',
              matchedDate: date,
              error: err.message || 'Failed to fetch historical close.',
            });
          });
      }
    };

    const debounceTimer = setTimeout(loadQuote, 260);
    const pollInterval = isTodayOrFuture ? setInterval(loadQuote, 15000) : null;

    return () => {
      isCancelled = true;
      clearTimeout(debounceTimer);
      if (pollInterval) clearInterval(pollInterval);
    };
  }, [txType, normalizedSymbol, date, isTodayOrFuture, todayIso]);

  const effectivePrice =
    priceState.symbol === normalizedSymbol &&
    priceState.date === date &&
    priceState.value !== null
      ? priceState.value
      : null;

  const isPricePending =
    (txType === 'BUY' || txType === 'SELL') &&
    isValidStockSymbol(normalizedSymbol) &&
    (priceState.symbol !== normalizedSymbol || priceState.date !== date) &&
    !priceState.error;

  const parsedShares = parseFloat(shares) || 0;
  const orderTotal = effectivePrice !== null ? parsedShares * effectivePrice : 0;

  const projectedSellPnL =
    txType === 'SELL' && currentHolding && parsedShares > 0 && effectivePrice !== null
      ? (effectivePrice - currentHolding.averagePrice) * Math.min(parsedShares, currentHolding.shares)
      : null;

  const handleQuickBuyCashPct = (pct) => {
    if (!trackCash || cashBalance <= 0 || !effectivePrice || effectivePrice <= 0) return;
    const alloc = cashBalance * pct;
    const qty = Math.floor((alloc / effectivePrice) * 10000) / 10000;
    setShares(String(qty));
  };

  const handleQuickSellPct = (pct) => {
    if (!currentHolding || currentHolding.shares <= 0) return;
    const qty =
      pct === 1
        ? currentHolding.shares
        : Math.floor(currentHolding.shares * pct * 10000) / 10000;
    setShares(String(qty));
  };

  const handleSubmit = async (event) => {
    event.preventDefault();
    setError('');
    setIsSubmitting(true);

    try {
      if (txType === 'CASH') {
        const cashAmt = parseFloat(amount);
        if (Number.isNaN(cashAmt) || cashAmt <= 0) {
          setError('Cash amount must be greater than 0.');
          return;
        }
        if (cashAction === 'WITHDRAW' && cashAmt > cashBalance) {
          setError(`Insufficient cash. Available: $${cashBalance.toFixed(2)}.`);
          return;
        }
        onSubmitTransaction({
          type: cashAction,
          symbol: 'CASH',
          amount: cashAmt,
          date,
          notes,
        });
        setAmount('');
        setNotes('');
        return;
      }

      const resolvedSymbol = await resolveStockSymbolInput(symbol, symbolSuggestions);
      if (!isValidStockSymbol(resolvedSymbol)) {
        setError('Select or enter a valid ticker symbol.');
        return;
      }

      if (txType === 'DIVIDEND') {
        const divAmt = parseFloat(amount);
        if (Number.isNaN(divAmt) || divAmt <= 0) {
          setError('Dividend amount must be greater than 0.');
          return;
        }
        onSubmitTransaction({
          type: 'DIVIDEND',
          symbol: resolvedSymbol,
          amount: divAmt,
          date,
          notes,
        });
        setAmount('');
        setNotes('');
        return;
      }

      const qty = parseFloat(shares);
      if (Number.isNaN(qty) || qty <= 0) {
        setError('Shares quantity must be greater than 0.');
        return;
      }

      // Always verify/resolve fresh market price from backend at execution time
      let executionPrice = resolvedSymbol === normalizedSymbol ? effectivePrice : null;
      if (isTodayOrFuture) {
        const snapshot = await fetchMarketSnapshot([resolvedSymbol]);
        if (!snapshot || snapshot.length === 0) {
          setError(`Ticker "${resolvedSymbol}" is not active or could not be found.`);
          return;
        }
        executionPrice = snapshot[0].price;
      } else if (executionPrice === null) {
        const histRes = await fetchStockPriceOnDate(resolvedSymbol, date);
        executionPrice = histRes.close;
      }

      if (executionPrice === null || executionPrice < 0) {
        setError(`Could not determine market execution price for ${resolvedSymbol}.`);
        return;
      }

      if (txType === 'SELL') {
        const holdingForTrade = holdings.find((h) => h.symbol === resolvedSymbol);
        if (!holdingForTrade || holdingForTrade.shares <= 0) {
          setError(`You do not own any shares of ${resolvedSymbol}.`);
          return;
        }
        if (qty > holdingForTrade.shares + 1e-6) {
          setError(
            `Cannot sell ${qty} shares — you hold ${holdingForTrade.shares} shares of ${resolvedSymbol}.`,
          );
          return;
        }
      }

      if (txType === 'BUY' && trackCash && qty * executionPrice > cashBalance + 0.01) {
        setError(
          `Insufficient paper cash ($${cashBalance.toFixed(2)} available, order requires $${(qty * executionPrice).toFixed(2)}). Deposit cash or reduce shares.`,
        );
        return;
      }

      onSubmitTransaction({
        type: txType,
        symbol: resolvedSymbol,
        shares: qty,
        price: executionPrice,
        date,
        notes,
      });

      setShares('');
      setNotes('');
      if (txType === 'BUY') {
        setSymbol('');
        setSymbolSuggestions([]);
      }
    } catch (err) {
      setError(err.message || 'Failed to record transaction.');
    } finally {
      setIsSubmitting(false);
    }
  };

  return (
    <section className="glass-panel rounded-xl p-lg flex flex-col gap-md">
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-sm">
        <div className="flex items-center gap-3">
          <span className="material-symbols-outlined text-primary">add_card</span>
          <h2 className="font-headline-md text-headline-md text-on-surface">Order &amp; Cash Ticket</h2>
        </div>

        <div className="inline-flex items-center bg-surface-container/80 rounded-lg p-1 border border-outline-variant/30 self-start sm:self-auto">
          {TX_TABS.map((tab) => (
            <button
              key={tab.id}
              type="button"
              onClick={() => {
                setTxType(tab.id);
                setError('');
              }}
              className={`px-3 py-1 rounded-md font-data-mono text-xs whitespace-nowrap transition-colors cursor-pointer ${
                txType === tab.id
                  ? tab.id === 'SELL'
                    ? 'bg-red-500/80 text-white font-bold'
                    : 'bg-primary text-on-primary font-bold'
                  : 'text-on-surface-variant hover:text-on-surface'
              }`}
            >
              {tab.label}
            </button>
          ))}
        </div>
      </div>

      <form className="flex flex-col gap-md" onSubmit={handleSubmit}>
        {(txType === 'BUY' || txType === 'SELL') && (
          <>
            <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-md items-end">
              <div className="flex flex-col gap-1.5">
                <span className="font-label-sm text-xs text-on-surface-variant uppercase leading-4">
                  Ticker
                </span>
                {txType === 'SELL' && holdings.length > 0 ? (
                  <select
                    aria-label="Holding to sell"
                    value={symbol}
                    onChange={(e) => setSymbol(e.target.value)}
                    className="h-[42px] w-full rounded-lg border border-outline-variant/40 bg-surface-container-highest px-3 text-on-surface outline-none focus:border-primary font-data-mono text-sm"
                    required
                  >
                    <option value="">Select holding...</option>
                    {holdings.map((h) => (
                      <option key={h.symbol} value={h.symbol}>
                        {h.symbol} ({Number(h.shares.toFixed(4))} sh)
                      </option>
                    ))}
                  </select>
                ) : (
                  <StockAutocompleteInput
                    ariaLabel="Order ticker or company"
                    value={symbol}
                    onChange={(val) => {
                      setSymbol(val);
                      setError('');
                    }}
                    onSelect={(item) => {
                      setSymbol(item.symbol);
                      setError('');
                    }}
                    onSuggestionsChange={setSymbolSuggestions}
                    placeholder="Ticker or company"
                    className="h-[42px] w-full rounded-lg border border-outline-variant/40 bg-surface-container-highest px-3 pr-8 text-on-surface outline-none focus:border-primary font-data-mono text-sm"
                    required
                  />
                )}
              </div>

              <label className="flex flex-col gap-1.5">
                <span className="font-label-sm text-xs text-on-surface-variant uppercase leading-4">
                  Shares
                </span>
                <input
                  className="h-[42px] w-full rounded-lg border border-outline-variant/40 bg-surface-container-highest px-3 text-on-surface outline-none focus:border-primary font-data-mono text-sm"
                  min="0.0001"
                  step="any"
                  onChange={(e) => setShares(e.target.value)}
                  placeholder="Quantity"
                  type="number"
                  value={shares}
                  required
                />
              </label>

              <div className="flex flex-col gap-1.5">
                <span className="font-label-sm text-xs text-on-surface-variant uppercase leading-4">
                  Market Price ($)
                </span>
                <div
                  className="h-[42px] w-full rounded-lg border border-outline-variant/30 bg-surface-container/80 px-3 flex items-center justify-between gap-2 font-data-mono text-sm select-none"
                  title="Market execution price is automatically locked to live or historical closing quotes"
                >
                  <span className={effectivePrice !== null ? 'text-on-surface font-bold' : 'text-on-surface-variant'}>
                    {isPricePending
                      ? 'Fetching...'
                      : effectivePrice !== null
                        ? `$${effectivePrice.toFixed(2)}`
                        : '—'}
                  </span>
                  {isPricePending ? (
                    <span className="material-symbols-outlined text-sm text-primary animate-spin">sync</span>
                  ) : effectivePrice !== null ? (
                    <span
                      className={`inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-[9px] uppercase border ${
                        isTodayOrFuture
                          ? 'border-emerald-400/30 bg-emerald-400/10 text-emerald-300'
                          : 'border-sky-400/30 bg-sky-400/10 text-sky-300'
                      }`}
                    >
                      {isTodayOrFuture && (
                        <span className="h-1.5 w-1.5 rounded-full bg-emerald-400 animate-pulse" />
                      )}
                      {isTodayOrFuture ? 'LIVE' : 'CLOSE'}
                    </span>
                  ) : (
                    <span className="material-symbols-outlined text-sm text-on-surface-variant">lock</span>
                  )}
                </div>
              </div>

              <label className="flex flex-col gap-1.5">
                <span className="font-label-sm text-xs text-on-surface-variant uppercase leading-4">
                  Date
                </span>
                <input
                  className="h-[42px] w-full rounded-lg border border-outline-variant/40 bg-surface-container-highest px-3 text-on-surface outline-none focus:border-primary font-data-mono text-sm"
                  max={todayIso}
                  onChange={(e) => setDate(e.target.value)}
                  type="date"
                  value={date}
                  required
                />
              </label>
            </div>

            <div className="flex flex-wrap items-center justify-between gap-sm rounded-lg border border-outline-variant/20 bg-surface-container/50 px-3 py-2 text-xs font-data-mono">
              <div className="flex flex-wrap items-center gap-1.5">
                {txType === 'BUY' && trackCash && (
                  <>
                    <span className="text-on-surface-variant mr-1">Cash Size:</span>
                    {[0.1, 0.25, 0.5].map((pct) => (
                      <button
                        key={pct}
                        type="button"
                        disabled={!effectivePrice || effectivePrice <= 0 || cashBalance <= 0}
                        onClick={() => handleQuickBuyCashPct(pct)}
                        className="rounded border border-outline-variant/30 px-2 py-0.5 text-[11px] text-on-surface-variant hover:border-primary hover:text-primary cursor-pointer disabled:opacity-40"
                      >
                        {pct * 100}%
                      </button>
                    ))}
                  </>
                )}
                {txType === 'SELL' && currentHolding && (
                  <>
                    <span className="text-on-surface-variant mr-1">Sell Qty:</span>
                    {[0.25, 0.5, 1].map((pct) => (
                      <button
                        key={pct}
                        type="button"
                        onClick={() => handleQuickSellPct(pct)}
                        className="rounded border border-outline-variant/30 px-2 py-0.5 text-[11px] text-on-surface-variant hover:border-primary hover:text-primary cursor-pointer"
                      >
                        {pct === 1 ? 'All (100%)' : `${pct * 100}%`}
                      </button>
                    ))}
                  </>
                )}
              </div>

              <div className="flex flex-wrap items-center gap-md">
                <span className="text-on-surface-variant">
                  Order Total:{' '}
                  <strong className="text-on-surface">
                    ${orderTotal.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}
                  </strong>
                </span>
                {projectedSellPnL !== null && (
                  <span className={projectedSellPnL >= 0 ? 'text-emerald-300' : 'text-red-300'}>
                    Est. Realized P&amp;L: {projectedSellPnL >= 0 ? '+' : '-'}$
                    {Math.abs(projectedSellPnL).toFixed(2)}
                  </span>
                )}
              </div>
            </div>
          </>
        )}

        {txType === 'DIVIDEND' && (
          <div className="grid grid-cols-1 md:grid-cols-3 gap-md items-end">
            <div className="flex flex-col gap-1.5">
              <span className="font-label-sm text-xs text-on-surface-variant uppercase leading-4">
                Ticker
              </span>
              <StockAutocompleteInput
                ariaLabel="Dividend ticker or company"
                value={symbol}
                onChange={setSymbol}
                onSelect={(item) => setSymbol(item.symbol)}
                onSuggestionsChange={setSymbolSuggestions}
                placeholder="Search ticker or company"
                className="h-[42px] w-full rounded-lg border border-outline-variant/40 bg-surface-container-highest px-3 pr-8 text-on-surface outline-none focus:border-primary font-data-mono text-sm"
                required
              />
            </div>
            <label className="flex flex-col gap-1.5">
              <span className="font-label-sm text-xs text-on-surface-variant uppercase leading-4">
                Dividend ($)
              </span>
              <input
                className="h-[42px] w-full rounded-lg border border-outline-variant/40 bg-surface-container-highest px-3 text-on-surface outline-none focus:border-primary font-data-mono text-sm"
                min="0.01"
                step="any"
                onChange={(e) => setAmount(e.target.value)}
                placeholder="Total payout"
                type="number"
                value={amount}
                required
              />
            </label>
            <label className="flex flex-col gap-1.5">
              <span className="font-label-sm text-xs text-on-surface-variant uppercase leading-4">
                Payout Date
              </span>
              <input
                className="h-[42px] w-full rounded-lg border border-outline-variant/40 bg-surface-container-highest px-3 text-on-surface outline-none focus:border-primary font-data-mono text-sm"
                onChange={(e) => setDate(e.target.value)}
                type="date"
                value={date}
                required
              />
            </label>
          </div>
        )}

        {txType === 'CASH' && (
          <div className="grid grid-cols-1 md:grid-cols-3 gap-md items-end">
            <label className="flex flex-col gap-1.5">
              <span className="font-label-sm text-xs text-on-surface-variant uppercase leading-4">
                Action
              </span>
              <select
                value={cashAction}
                onChange={(e) => setCashAction(e.target.value)}
                className="h-[42px] w-full rounded-lg border border-outline-variant/40 bg-surface-container-highest px-3 text-on-surface outline-none focus:border-primary font-data-mono text-sm"
              >
                <option value="DEPOSIT">Deposit Cash (+)</option>
                <option value="WITHDRAW">Withdraw Cash (-)</option>
              </select>
            </label>
            <label className="flex flex-col gap-1.5">
              <span className="font-label-sm text-xs text-on-surface-variant uppercase leading-4">
                Amount ($)
              </span>
              <input
                className="h-[42px] w-full rounded-lg border border-outline-variant/40 bg-surface-container-highest px-3 text-on-surface outline-none focus:border-primary font-data-mono text-sm"
                min="0.01"
                step="any"
                onChange={(e) => setAmount(e.target.value)}
                placeholder="e.g. 10000"
                type="number"
                value={amount}
                required
              />
            </label>
            <label className="flex flex-col gap-1.5">
              <span className="font-label-sm text-xs text-on-surface-variant uppercase leading-4">
                Date
              </span>
              <input
                className="h-[42px] w-full rounded-lg border border-outline-variant/40 bg-surface-container-highest px-3 text-on-surface outline-none focus:border-primary font-data-mono text-sm"
                onChange={(e) => setDate(e.target.value)}
                type="date"
                value={date}
                required
              />
            </label>
          </div>
        )}

        <div className="flex flex-wrap items-center justify-between gap-md">
          <div className="flex-1 min-w-[200px]">
            {(error || (priceState.symbol === normalizedSymbol && priceState.error)) && (
              <span className="font-label-sm text-xs text-error" role="alert">
                {error || priceState.error}
              </span>
            )}
            {!error &&
              !(priceState.symbol === normalizedSymbol && priceState.error) &&
              effectivePrice !== null &&
              (txType === 'BUY' || txType === 'SELL') && (
                <span className="font-label-sm text-xs text-emerald-300">
                  {priceState.mode === 'live'
                    ? `Live market quote: ${normalizedSymbol} @ $${effectivePrice.toFixed(2)} (auto-updates)`
                    : `Historical close on ${priceState.matchedDate}: ${normalizedSymbol} @ $${effectivePrice.toFixed(2)}`}
                </span>
              )}
          </div>

          <button
            className={`inline-flex items-center justify-center gap-2 rounded-lg px-4 py-2 transition-colors font-label-sm text-xs cursor-pointer ml-auto disabled:opacity-50 disabled:cursor-not-allowed ${
              txType === 'SELL'
                ? 'bg-red-500/85 text-white hover:bg-red-500'
                : 'bg-primary text-on-primary hover:bg-primary-fixed'
            }`}
            type="submit"
            disabled={
              isSubmitting ||
              ((txType === 'BUY' || txType === 'SELL') && (isPricePending || effectivePrice === null))
            }
          >
            <span className={`material-symbols-outlined text-base ${isSubmitting ? 'animate-spin' : ''}`}>
              {isSubmitting ? 'sync' : txType === 'SELL' ? 'sell' : 'add'}
            </span>
            {isSubmitting
              ? 'Executing...'
              : txType === 'BUY'
                ? 'Record Buy'
                : txType === 'SELL'
                  ? 'Record Sell'
                  : txType === 'DIVIDEND'
                    ? 'Record Dividend'
                    : cashAction === 'DEPOSIT'
                      ? 'Deposit Cash'
                      : 'Withdraw Cash'}
          </button>
        </div>
      </form>
    </section>
  );
}
