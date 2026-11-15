import { Link } from 'react-router-dom';

export default function HoldingsTable({
  holdings = [],
  assetAnalyticsMap = {},
  isFetchingPrices,
  priceError,
  onRefreshPrices,
  onQuickTrade,
}) {
  return (
    <section className="glass-panel rounded-xl p-lg flex flex-col gap-md">
      <div className="flex items-center justify-between gap-md">
        <div>
          <div className="flex items-center gap-3">
            <span className="material-symbols-outlined text-primary">analytics</span>
            <h2 className="font-headline-md text-headline-md text-on-surface">Holdings Summary</h2>
            <span className="rounded-full border border-outline-variant/30 bg-surface-container px-2.5 py-0.5 font-data-mono text-[11px] text-on-surface-variant">
              {holdings.length} {holdings.length === 1 ? 'position' : 'positions'}
            </span>
          </div>
        </div>

        <button
          className="inline-flex items-center gap-1.5 rounded-lg border border-outline-variant/40 hover:border-primary px-3 py-1.5 text-on-surface-variant hover:text-primary transition-colors cursor-pointer disabled:opacity-50 font-data-mono text-xs"
          onClick={onRefreshPrices}
          disabled={isFetchingPrices || holdings.length === 0}
          title="Refresh Live Prices & Analytics"
          type="button"
        >
          <span className={`material-symbols-outlined text-base ${isFetchingPrices ? 'animate-spin' : ''}`}>
            refresh
          </span>
          <span className="hidden sm:inline">{isFetchingPrices ? 'Updating...' : 'Refresh'}</span>
        </button>
      </div>

      {priceError && (
        <div className="rounded-lg border border-error/30 bg-error-container/20 p-sm text-error font-body-md text-sm flex items-center gap-2">
          <span className="material-symbols-outlined text-base">error</span>
          <span>{priceError}</span>
        </div>
      )}

      {holdings.length === 0 ? (
        <div className="font-body-md text-sm text-on-surface-variant py-lg text-center border border-dashed border-outline-variant/20 rounded-lg">
          No open stock holdings. Record a buy trade or load a preset portfolio above to start simulating.
        </div>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full border-collapse text-left text-sm">
            <thead>
              <tr className="border-b border-outline-variant/30 text-on-surface-variant font-data-mono text-[11px] uppercase">
                <th className="py-3 pr-3">Asset</th>
                <th className="py-3 px-2 text-right">Shares / Avg</th>
                <th className="py-3 px-2 text-right">Live / Day</th>
                <th className="py-3 px-2 text-right hidden md:table-cell">52W Range</th>
                <th className="py-3 px-2 text-right">Weight</th>
                <th className="py-3 px-2 text-right">Market Value</th>
                <th className="py-3 px-2 text-right">Total P&amp;L</th>
                <th className="py-3 pl-2 text-right">Trade</th>
              </tr>
            </thead>
            <tbody>
              {holdings.map((h) => {
                const meta = assetAnalyticsMap[h.symbol] || {};
                const low52 = meta.fifty_two_week_low;
                const high52 = meta.fifty_two_week_high;
                const rangePct =
                  low52 && high52 && high52 > low52
                    ? Math.max(0, Math.min(100, ((h.currentPrice - low52) / (high52 - low52)) * 100))
                    : null;

                return (
                  <tr
                    className="border-b border-outline-variant/10 hover:bg-surface-container/35 transition-colors"
                    key={h.symbol}
                  >
                    <td className="py-3 pr-3">
                      <div className="flex flex-col">
                        <div className="flex items-center gap-2">
                          <Link
                            className="font-data-mono text-primary font-bold hover:underline"
                            to={`/analysis?symbol=${encodeURIComponent(h.symbol)}`}
                          >
                            {h.symbol}
                          </Link>
                          {meta.beta !== null && meta.beta !== undefined && (
                            <span className="rounded bg-surface-container-highest px-1.5 py-0.5 font-data-mono text-[10px] text-on-surface-variant">
                              β {Number(meta.beta).toFixed(2)}
                            </span>
                          )}
                        </div>
                        <span className="text-xs text-on-surface-variant truncate max-w-[165px]">
                          {meta.name && meta.name !== h.symbol ? meta.name : 'Equity'}
                        </span>
                        <div className="flex flex-wrap items-center gap-1 mt-1">
                          {meta.sector && (
                            <span className="rounded border border-outline-variant/25 bg-surface-container/70 px-1.5 py-0.5 font-data-mono text-[9px] text-on-surface-variant">
                              {meta.sector}
                            </span>
                          )}
                          {meta.dividend_yield_percent > 0 && (
                            <span className="rounded border border-emerald-400/25 bg-emerald-400/10 px-1.5 py-0.5 font-data-mono text-[9px] text-emerald-300">
                              Div {meta.dividend_yield_percent.toFixed(2)}%
                            </span>
                          )}
                        </div>
                      </div>
                    </td>

                    <td className="py-3 px-2 text-right font-data-mono">
                      <div className="text-on-surface">{Number(h.shares.toFixed(4))}</div>
                      <div className="text-[11px] text-on-surface-variant">
                        @ ${h.averagePrice.toFixed(2)}
                      </div>
                    </td>

                    <td className="py-3 px-2 text-right font-data-mono">
                      <div className="text-on-surface">${h.currentPrice.toFixed(2)}</div>
                      <div
                        className={`text-[11px] ${
                          h.dayChangePercent >= 0 ? 'text-emerald-400' : 'text-red-400'
                        }`}
                      >
                        {h.dayChangePercent >= 0 ? '+' : ''}
                        {h.dayChangePercent.toFixed(2)}%
                      </div>
                    </td>

                    <td className="py-3 px-2 text-right font-data-mono hidden md:table-cell">
                      {rangePct !== null ? (
                        <div className="w-24 ml-auto flex flex-col gap-1">
                          <div className="relative h-1.5 rounded-full bg-surface-container-highest">
                            <div
                              className="absolute top-1/2 -translate-y-1/2 h-2.5 w-2.5 rounded-full bg-primary border border-surface"
                              style={{ left: `calc(${rangePct}% - 5px)` }}
                            />
                          </div>
                          <div className="flex justify-between text-[9px] text-on-surface-variant">
                            <span>${low52.toFixed(0)}</span>
                            <span>${high52.toFixed(0)}</span>
                          </div>
                        </div>
                      ) : (
                        <span className="text-xs text-on-surface-variant">—</span>
                      )}
                    </td>

                    <td className="py-3 px-2 text-right font-data-mono">
                      <div className="text-on-surface">{h.weightPercent.toFixed(1)}%</div>
                      <div className="w-14 ml-auto h-1 rounded-full bg-surface-container-highest mt-1 overflow-hidden">
                        <div
                          className="h-full bg-primary rounded-full"
                          style={{ width: `${Math.min(100, h.weightPercent)}%` }}
                        />
                      </div>
                    </td>

                    <td className="py-3 px-2 text-right font-data-mono font-bold text-on-surface">
                      ${h.marketValue.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}
                    </td>

                    <td
                      className={`py-3 px-2 text-right font-data-mono font-bold ${
                        h.gainLoss >= 0 ? 'text-emerald-400' : 'text-red-400'
                      }`}
                    >
                      <div>
                        {h.gainLoss >= 0 ? '+' : '-'}$
                        {Math.abs(h.gainLoss).toLocaleString(undefined, {
                          minimumFractionDigits: 2,
                          maximumFractionDigits: 2,
                        })}
                      </div>
                      <div className="text-[10px] opacity-85">
                        ({h.gainLossPercent >= 0 ? '+' : ''}
                        {h.gainLossPercent.toFixed(1)}%)
                      </div>
                    </td>

                    <td className="py-3 pl-2 text-right">
                      <div className="inline-flex items-center gap-1">
                        <button
                          type="button"
                          onClick={() => onQuickTrade('BUY', h.symbol, h.currentPrice)}
                          className="rounded border border-emerald-400/30 bg-emerald-400/10 hover:bg-emerald-400/20 px-2 py-1 font-data-mono text-[10px] text-emerald-300 cursor-pointer transition-colors"
                          title={`Buy more ${h.symbol}`}
                        >
                          +Buy
                        </button>
                        <button
                          type="button"
                          onClick={() => onQuickTrade('SELL', h.symbol, h.currentPrice)}
                          className="rounded border border-red-400/30 bg-red-400/10 hover:bg-red-400/20 px-2 py-1 font-data-mono text-[10px] text-red-300 cursor-pointer transition-colors"
                          title={`Sell ${h.symbol}`}
                        >
                          Sell
                        </button>
                      </div>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
