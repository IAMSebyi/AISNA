import { useMemo, useState } from 'react';
import StockAutocompleteInput from '../StockAutocompleteInput';
import { normalizeStockSymbol } from '../../services/stocksApi';

const STRESS_PRESETS = [
  { label: 'Crash -20%', shock: -20 },
  { label: 'Correction -15%', shock: -15 },
  { label: 'Pullback -10%', shock: -10 },
  { label: 'Rally +15%', shock: 15 },
];

export default function RebalanceWhatIfPanel({
  holdings = [],
  assetAnalyticsMap = {},
  metrics = null,
  correlations = null,
  cashBalance = 0,
  trackCash = true,
  riskProfile = 'Balanced',
  onExecuteTrades,
}) {
  const [activeTab, setActiveTab] = useState('rebalance'); // 'rebalance' | 'stress' | 'correlation'

  const [targetOverrides, setTargetOverrides] = useState({});
  const [extraCashInput, setExtraCashInput] = useState('0');
  const [rebalanceNotice, setRebalanceNotice] = useState('');

  const [marketShockPct, setMarketShockPct] = useState(-15);
  const [simAction, setSimAction] = useState('BUY');
  const [simSymbol, setSimSymbol] = useState('');
  const [simDollarAmount, setSimDollarAmount] = useState('5000');
  const [simAssetBeta, setSimAssetBeta] = useState(1.1);

  const targets = useMemo(() => {
    const map = {};
    holdings.forEach((h) => {
      map[h.symbol] =
        targetOverrides[h.symbol] !== undefined
          ? targetOverrides[h.symbol]
          : Number(h.weightPercent.toFixed(1));
    });
    return map;
  }, [holdings, targetOverrides]);

  const totalTargetPct = useMemo(
    () => Object.values(targets).reduce((acc, v) => acc + (Number(v) || 0), 0),
    [targets],
  );

  const applyEqualWeight = () => {
    if (holdings.length === 0) return;
    const each = Number((100 / holdings.length).toFixed(1));
    const next = {};
    holdings.forEach((h, idx) => {
      next[h.symbol] = idx === 0 ? Number((100 - each * (holdings.length - 1)).toFixed(1)) : each;
    });
    setTargetOverrides(next);
    setRebalanceNotice('');
  };

  const applyInverseVolWeight = () => {
    if (holdings.length === 0) return;
    const rawWeights = holdings.map((h) => {
      const vol = assetAnalyticsMap[h.symbol]?.volatility_percent || 25;
      if (riskProfile === 'Conservative') return 1 / Math.max(vol, 5);
      if (riskProfile === 'Aggressive') return Math.sqrt(Math.max(vol, 5));
      return 1 / Math.sqrt(Math.max(vol, 5));
    });
    const sumRaw = rawWeights.reduce((a, b) => a + b, 0) || 1;
    const next = {};
    let running = 0;
    holdings.forEach((h, idx) => {
      if (idx === holdings.length - 1) {
        next[h.symbol] = Number(Math.max(0, 100 - running).toFixed(1));
      } else {
        const w = Number(((rawWeights[idx] / sumRaw) * 100).toFixed(1));
        running += w;
        next[h.symbol] = w;
      }
    });
    setTargetOverrides(next);
    setRebalanceNotice('');
  };

  const normalizeTargets = () => {
    const sum = totalTargetPct || 1;
    const next = {};
    let running = 0;
    holdings.forEach((h, idx) => {
      if (idx === holdings.length - 1) {
        next[h.symbol] = Number(Math.max(0, 100 - running).toFixed(1));
      } else {
        const w = Number((((Number(targets[h.symbol]) || 0) / sum) * 100).toFixed(1));
        running += w;
        next[h.symbol] = w;
      }
    });
    setTargetOverrides(next);
  };

  const rebalancePlan = useMemo(() => {
    const equityVal = holdings.reduce((acc, h) => acc + h.marketValue, 0);
    const extraCash = parseFloat(extraCashInput) || 0;
    const targetPortfolioTotal = Math.max(0, equityVal + extraCash);
    const normFactor = totalTargetPct > 0 ? 100 / totalTargetPct : 0;

    return holdings.map((h) => {
      const rawTarget = Number(targets[h.symbol]) || 0;
      const effectiveTargetPct = rawTarget * normFactor;
      const targetDollar = targetPortfolioTotal * (effectiveTargetPct / 100);
      const deltaDollar = targetDollar - h.marketValue;
      const deltaShares = h.currentPrice > 0 ? deltaDollar / h.currentPrice : 0;
      const action = Math.abs(deltaDollar) < 25 ? 'HOLD' : deltaDollar > 0 ? 'BUY' : 'SELL';
      return {
        symbol: h.symbol,
        currentWeight: h.weightPercent,
        targetWeight: effectiveTargetPct,
        currentPrice: h.currentPrice,
        deltaDollar,
        deltaShares,
        action,
      };
    });
  }, [holdings, targets, extraCashInput, totalTargetPct]);

  const actionableOrders = rebalancePlan.filter((item) => item.action !== 'HOLD');

  const handleExecuteRebalance = () => {
    if (actionableOrders.length === 0) return;
    const trades = actionableOrders.map((o) => ({
      type: o.action,
      symbol: o.symbol,
      shares: Number(Math.abs(o.deltaShares).toFixed(4)),
      price: Number(o.currentPrice.toFixed(2)),
      date: new Date().toISOString().split('T')[0],
      notes: 'Smart Rebalance',
    }));
    onExecuteTrades(trades);
    setExtraCashInput('0');
    setRebalanceNotice(`Executed ${trades.length} rebalance trades in simulator.`);
  };

  const stressResults = useMemo(() => {
    const totalEquity = holdings.reduce((acc, h) => acc + h.marketValue, 0);
    const rows = holdings.map((h) => {
      const beta = assetAnalyticsMap[h.symbol]?.beta ?? 1.0;
      const projectedAssetMovePct = marketShockPct * beta;
      const projectedDollarImpact = h.marketValue * (projectedAssetMovePct / 100);
      return {
        symbol: h.symbol,
        beta,
        projectedMovePct: projectedAssetMovePct,
        dollarImpact: projectedDollarImpact,
      };
    });
    const totalDollarImpact = rows.reduce((acc, r) => acc + r.dollarImpact, 0);
    const totalPctImpact = totalEquity > 0 ? (totalDollarImpact / totalEquity) * 100 : 0;
    const projectedAccountValue = totalEquity + totalDollarImpact + (trackCash ? cashBalance : 0);
    return { rows, totalDollarImpact, totalPctImpact, projectedAccountValue };
  }, [holdings, assetAnalyticsMap, marketShockPct, cashBalance, trackCash]);

  const whatIfPreview = useMemo(() => {
    const amount = Math.max(0, parseFloat(simDollarAmount) || 0);
    const sym = normalizeStockSymbol(simSymbol);
    const currentEquity = holdings.reduce((acc, h) => acc + h.marketValue, 0);
    const currentBeta = metrics?.portfolio_beta ?? 1.0;

    if (!sym || amount <= 0 || currentEquity <= 0) return null;

    const existing = holdings.find((h) => h.symbol === sym);
    const signedDelta = simAction === 'BUY' ? amount : -Math.min(amount, existing?.marketValue || 0);
    const newEquity = Math.max(0.01, currentEquity + signedDelta);
    const newCash = trackCash ? cashBalance - signedDelta : cashBalance;
    const newPosValue = Math.max(0, (existing?.marketValue || 0) + signedDelta);
    const newPosWeight = (newPosValue / newEquity) * 100;

    const betaSum =
      holdings.reduce((acc, h) => {
        const b = assetAnalyticsMap[h.symbol]?.beta ?? 1.0;
        const val = h.symbol === sym ? newPosValue : h.marketValue;
        return acc + val * b;
      }, 0) + (!existing && simAction === 'BUY' ? amount * simAssetBeta : 0);
    const projectedBeta = betaSum / newEquity;

    return {
      symbol: sym,
      currentPosWeight: existing ? existing.weightPercent : 0,
      newPosWeight,
      newCash,
      currentBeta,
      projectedBeta,
      cashWarning: trackCash && simAction === 'BUY' && amount > cashBalance,
    };
  }, [simSymbol, simDollarAmount, simAction, simAssetBeta, holdings, metrics, assetAnalyticsMap, cashBalance, trackCash]);

  return (
    <section className="glass-panel rounded-xl p-lg flex flex-col gap-md">
      <div className="flex flex-col gap-sm">
        <div className="flex items-center gap-3">
          <span className="material-symbols-outlined text-primary">tune</span>
          <h2 className="font-headline-md text-headline-md text-on-surface">
            Quant Workbench &amp; Simulator
          </h2>
        </div>

        <div className="grid grid-cols-3 sm:inline-flex sm:w-fit items-center bg-surface-container/80 rounded-lg p-1 border border-outline-variant/30 gap-1">
          {[
            { id: 'rebalance', label: 'Rebalancer' },
            { id: 'stress', label: 'Stress & What-If' },
            { id: 'correlation', label: 'Correlations' },
          ].map((tab) => (
            <button
              key={tab.id}
              type="button"
              onClick={() => setActiveTab(tab.id)}
              className={`px-3 py-1.5 rounded-md font-data-mono text-xs whitespace-nowrap text-center transition-colors cursor-pointer ${
                activeTab === tab.id
                  ? 'bg-primary text-on-primary font-bold'
                  : 'text-on-surface-variant hover:text-on-surface'
              }`}
            >
              {tab.label}
            </button>
          ))}
        </div>
      </div>

      {activeTab === 'rebalance' && (
        <div className="flex flex-col gap-md">
          {holdings.length === 0 ? (
            <p className="text-sm text-on-surface-variant py-md text-center border border-dashed border-outline-variant/20 rounded-lg">
              Add positions to calculate target allocation and rebalancing orders.
            </p>
          ) : (
            <>
              <div className="flex flex-wrap items-center justify-between gap-sm">
                <div className="flex flex-wrap items-center gap-2">
                  <button
                    type="button"
                    onClick={applyEqualWeight}
                    className="rounded-lg border border-outline-variant/40 bg-surface-container/70 hover:border-primary px-3 py-1.5 font-data-mono text-xs text-on-surface cursor-pointer transition-colors"
                  >
                    Equal Weight
                  </button>
                  <button
                    type="button"
                    onClick={applyInverseVolWeight}
                    className="rounded-lg border border-outline-variant/40 bg-surface-container/70 hover:border-primary px-3 py-1.5 font-data-mono text-xs text-on-surface cursor-pointer transition-colors"
                    title={`Weights adjusted for your ${riskProfile} profile volatility`}
                  >
                    {riskProfile} Risk-Parity
                  </button>
                  {Math.abs(totalTargetPct - 100) > 0.2 && (
                    <button
                      type="button"
                      onClick={normalizeTargets}
                      className="rounded-lg border border-amber-400/40 bg-amber-400/10 px-3 py-1.5 font-data-mono text-xs text-amber-200 cursor-pointer"
                    >
                      Normalize ({totalTargetPct.toFixed(1)}% → 100%)
                    </button>
                  )}
                </div>

                <label className="flex items-center gap-2 text-xs font-data-mono text-on-surface-variant">
                  <span>Deploy Cash ($):</span>
                  <input
                    type="number"
                    step="100"
                    value={extraCashInput}
                    onChange={(e) => setExtraCashInput(e.target.value)}
                    className="w-28 rounded-lg border border-outline-variant/40 bg-surface-container-highest px-2.5 py-1.5 text-on-surface font-data-mono text-xs outline-none focus:border-primary"
                  />
                </label>
              </div>

              <div className="flex flex-col gap-2">
                {rebalancePlan.map((row) => (
                  <div
                    key={row.symbol}
                    className="grid grid-cols-12 items-center gap-2 rounded-lg border border-outline-variant/20 bg-surface-container/50 px-3 py-2"
                  >
                    <div className="col-span-3 sm:col-span-2 font-data-mono text-xs font-bold text-primary">
                      {row.symbol}
                      <div className="text-[10px] font-normal text-on-surface-variant">
                        Now {row.currentWeight.toFixed(1)}%
                      </div>
                    </div>

                    <div className="col-span-5 sm:col-span-6 flex items-center gap-2">
                      <input
                        type="range"
                        min="0"
                        max="100"
                        step="0.5"
                        value={targets[row.symbol] ?? 0}
                        onChange={(e) =>
                          setTargetOverrides((prev) => ({
                            ...prev,
                            [row.symbol]: parseFloat(e.target.value) || 0,
                          }))
                        }
                        className="flex-1 accent-primary cursor-pointer"
                      />
                      <div className="flex items-center gap-1 w-16">
                        <input
                          type="number"
                          min="0"
                          max="100"
                          step="0.5"
                          value={targets[row.symbol] ?? 0}
                          onChange={(e) =>
                            setTargetOverrides((prev) => ({
                              ...prev,
                              [row.symbol]: parseFloat(e.target.value) || 0,
                            }))
                          }
                          className="w-12 rounded border border-outline-variant/40 bg-surface-container-highest px-1.5 py-1 font-data-mono text-xs text-right text-on-surface outline-none focus:border-primary"
                        />
                        <span className="font-data-mono text-[10px] text-on-surface-variant">%</span>
                      </div>
                    </div>

                    <div className="col-span-4 text-right font-data-mono text-xs">
                      {row.action === 'HOLD' ? (
                        <span className="text-on-surface-variant">On Target</span>
                      ) : (
                        <span
                          className={
                            row.action === 'BUY' ? 'text-emerald-300 font-bold' : 'text-red-300 font-bold'
                          }
                        >
                          {row.action} {Math.abs(row.deltaShares).toFixed(2)} sh
                          <div className="text-[10px] opacity-80">
                            ({row.deltaDollar >= 0 ? '+' : '-'}$
                            {Math.abs(row.deltaDollar).toLocaleString(undefined, {
                              maximumFractionDigits: 0,
                            })}
                            )
                          </div>
                        </span>
                      )}
                    </div>
                  </div>
                ))}
              </div>

              <div className="flex flex-wrap items-center justify-between gap-sm pt-xs">
                <span className="font-data-mono text-xs text-on-surface-variant">
                  Target Sum:{' '}
                  <strong
                    className={
                      Math.abs(totalTargetPct - 100) <= 0.2 ? 'text-emerald-300' : 'text-amber-300'
                    }
                  >
                    {totalTargetPct.toFixed(1)}%
                  </strong>
                  {rebalanceNotice && (
                    <span className="ml-3 text-emerald-300">{rebalanceNotice}</span>
                  )}
                </span>

                <button
                  type="button"
                  disabled={actionableOrders.length === 0}
                  onClick={handleExecuteRebalance}
                  className="inline-flex items-center gap-2 rounded-lg bg-primary px-4 py-2 text-on-primary hover:bg-primary-fixed transition-colors font-label-sm text-xs cursor-pointer disabled:opacity-40 disabled:cursor-not-allowed"
                >
                  <span className="material-symbols-outlined text-base">published_with_changes</span>
                  Execute {actionableOrders.length} Rebalance Trades
                </button>
              </div>
            </>
          )}
        </div>
      )}

      {activeTab === 'stress' && (
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-md">
          <div className="rounded-lg border border-outline-variant/20 bg-surface-container/50 p-md flex flex-col gap-sm">
            <div className="flex items-center justify-between">
              <span className="font-label-sm text-xs uppercase text-primary">
                Beta Stress Test
              </span>
              <span className="font-data-mono text-xs font-bold text-on-surface">
                Market: {marketShockPct >= 0 ? '+' : ''}
                {marketShockPct}%
              </span>
            </div>

            <div className="flex flex-wrap gap-1.5">
              {STRESS_PRESETS.map((p) => (
                <button
                  key={p.label}
                  type="button"
                  onClick={() => setMarketShockPct(p.shock)}
                  className={`rounded px-2 py-1 font-data-mono text-[11px] border cursor-pointer transition-colors ${
                    marketShockPct === p.shock
                      ? 'border-primary bg-primary/15 text-primary font-bold'
                      : 'border-outline-variant/30 text-on-surface-variant hover:text-on-surface'
                  }`}
                >
                  {p.label}
                </button>
              ))}
            </div>

            <input
              type="range"
              min="-40"
              max="40"
              step="1"
              value={marketShockPct}
              onChange={(e) => setMarketShockPct(parseInt(e.target.value, 10))}
              className="w-full accent-primary cursor-pointer"
            />

            {holdings.length === 0 ? (
              <p className="text-xs text-on-surface-variant">Add holdings to run stress scenarios.</p>
            ) : (
              <>
                <div className="rounded-lg border border-outline-variant/20 bg-surface-container-highest/50 p-sm flex items-center justify-between">
                  <div>
                    <div className="text-[10px] font-data-mono uppercase text-on-surface-variant">
                      Projected Equity Impact
                    </div>
                    <div
                      className={`font-data-mono text-base font-bold ${
                        stressResults.totalDollarImpact >= 0 ? 'text-emerald-300' : 'text-red-300'
                      }`}
                    >
                      {stressResults.totalDollarImpact >= 0 ? '+' : '-'}$
                      {Math.abs(stressResults.totalDollarImpact).toLocaleString(undefined, {
                        maximumFractionDigits: 0,
                      })}{' '}
                      ({stressResults.totalPctImpact >= 0 ? '+' : ''}
                      {stressResults.totalPctImpact.toFixed(1)}%)
                    </div>
                  </div>
                  <div className="text-right">
                    <div className="text-[10px] font-data-mono uppercase text-on-surface-variant">
                      Post-Shock Account
                    </div>
                    <div className="font-data-mono text-sm font-bold text-on-surface">
                      ${stressResults.projectedAccountValue.toLocaleString(undefined, { maximumFractionDigits: 0 })}
                    </div>
                  </div>
                </div>

                <div className="flex flex-col gap-1 max-h-36 overflow-y-auto pr-xs">
                  {stressResults.rows.map((r) => (
                    <div key={r.symbol} className="flex items-center justify-between text-xs font-data-mono">
                      <span className="text-on-surface-variant">
                        {r.symbol} <span className="opacity-65">(β {r.beta.toFixed(2)})</span>
                      </span>
                      <span className={r.dollarImpact >= 0 ? 'text-emerald-300' : 'text-red-300'}>
                        {r.projectedMovePct >= 0 ? '+' : ''}
                        {r.projectedMovePct.toFixed(1)}% ({r.dollarImpact >= 0 ? '+' : '-'}$
                        {Math.abs(r.dollarImpact).toLocaleString(undefined, { maximumFractionDigits: 0 })})
                      </span>
                    </div>
                  ))}
                </div>
              </>
            )}
          </div>

          <div className="rounded-lg border border-outline-variant/20 bg-surface-container/50 p-md flex flex-col gap-sm">
            <span className="font-label-sm text-xs uppercase text-primary">
              Pre-Trade Impact Simulator
            </span>
            <p className="text-xs text-on-surface-variant">
              Preview how a hypothetical trade shifts concentration, cash, and Beta before buying.
            </p>

            <div className="grid grid-cols-3 gap-2 items-center">
              <select
                aria-label="What-if trade action"
                value={simAction}
                onChange={(e) => setSimAction(e.target.value)}
                className="h-[38px] rounded-lg border border-outline-variant/40 bg-surface-container-highest px-2 font-data-mono text-xs text-on-surface outline-none"
              >
                <option value="BUY">BUY</option>
                <option value="SELL">SELL</option>
              </select>
              <StockAutocompleteInput
                ariaLabel="What-if ticker or company"
                value={simSymbol}
                onChange={setSimSymbol}
                onSelect={(item) => {
                  const sym = item.symbol;
                  setSimSymbol(sym);
                  const knownBeta = assetAnalyticsMap[sym]?.beta;
                  if (knownBeta) setSimAssetBeta(knownBeta);
                }}
                placeholder="Ticker"
                className="h-[38px] w-full rounded-lg border border-outline-variant/40 bg-surface-container-highest px-2.5 pr-7 font-data-mono text-xs text-on-surface outline-none focus:border-primary"
              />
              <input
                aria-label="What-if dollar amount"
                type="number"
                min="0"
                step="100"
                placeholder="$ Amount"
                value={simDollarAmount}
                onChange={(e) => setSimDollarAmount(e.target.value)}
                className="h-[38px] rounded-lg border border-outline-variant/40 bg-surface-container-highest px-2.5 font-data-mono text-xs text-on-surface outline-none focus:border-primary"
              />
            </div>

            {whatIfPreview ? (
              <div className="rounded-lg border border-outline-variant/20 bg-surface-container-highest/50 p-sm flex flex-col gap-1.5 font-data-mono text-xs mt-1">
                <div className="flex justify-between">
                  <span className="text-on-surface-variant">{whatIfPreview.symbol} Weight:</span>
                  <span className="text-on-surface font-bold">
                    {whatIfPreview.currentPosWeight.toFixed(1)}% → {whatIfPreview.newPosWeight.toFixed(1)}%
                  </span>
                </div>
                <div className="flex justify-between">
                  <span className="text-on-surface-variant">Portfolio Beta:</span>
                  <span className="text-on-surface font-bold">
                    {whatIfPreview.currentBeta.toFixed(2)} → {whatIfPreview.projectedBeta.toFixed(2)}
                  </span>
                </div>
                {trackCash && (
                  <div className="flex justify-between">
                    <span className="text-on-surface-variant">Remaining Cash:</span>
                    <span className={whatIfPreview.cashWarning ? 'text-red-300 font-bold' : 'text-emerald-300'}>
                      ${whatIfPreview.newCash.toLocaleString(undefined, { maximumFractionDigits: 0 })}
                    </span>
                  </div>
                )}
              </div>
            ) : (
              <div className="text-xs text-on-surface-variant italic mt-2">
                Enter a ticker and dollar amount to preview portfolio impact.
              </div>
            )}
          </div>
        </div>
      )}

      {activeTab === 'correlation' && (
        <div className="flex flex-col gap-md">
          {metrics && (
            <div className="grid grid-cols-1 sm:grid-cols-3 gap-sm">
              <div className="rounded-lg border border-outline-variant/20 bg-surface-container/50 p-sm">
                <div className="text-[10px] font-data-mono uppercase text-on-surface-variant">
                  Quant Diversification
                </div>
                <div className="font-data-mono text-lg font-bold text-primary mt-0.5">
                  {metrics.diversification_score}/100
                </div>
              </div>
              <div className="rounded-lg border border-outline-variant/20 bg-surface-container/50 p-sm">
                <div className="text-[10px] font-data-mono uppercase text-on-surface-variant">
                  Position / Sector Spread
                </div>
                <div className="font-data-mono text-sm font-bold text-on-surface mt-1">
                  Pos {metrics.position_hhi_score} · Sector {metrics.sector_hhi_score}
                </div>
              </div>
              <div className="rounded-lg border border-outline-variant/20 bg-surface-container/50 p-sm">
                <div className="text-[10px] font-data-mono uppercase text-on-surface-variant">
                  Avg Pairwise Correlation
                </div>
                <div
                  className={`font-data-mono text-lg font-bold mt-0.5 ${
                    (metrics.avg_pairwise_correlation ?? 0) > 0.7
                      ? 'text-amber-300'
                      : 'text-emerald-300'
                  }`}
                >
                  {metrics.avg_pairwise_correlation !== null
                    ? metrics.avg_pairwise_correlation.toFixed(2)
                    : '—'}
                </div>
              </div>
            </div>
          )}

          {correlations && correlations.symbols && correlations.symbols.length >= 2 ? (
            <div className="overflow-x-auto">
              <table className="w-full border-collapse font-data-mono text-xs">
                <thead>
                  <tr>
                    <th className="p-2 text-left text-on-surface-variant">Ticker</th>
                    {correlations.symbols.map((sym) => (
                      <th key={sym} className="p-2 text-center text-on-surface-variant">
                        {sym}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {correlations.symbols.map((rowSym, rIdx) => (
                    <tr key={rowSym} className="border-t border-outline-variant/15">
                      <td className="p-2 font-bold text-primary">{rowSym}</td>
                      {correlations.matrix[rIdx].map((val, cIdx) => {
                        const isDiag = rIdx === cIdx;
                        const bgClass = isDiag
                          ? 'bg-surface-container-highest text-on-surface-variant'
                          : val >= 0.75
                            ? 'bg-red-500/20 text-red-300'
                            : val >= 0.45
                              ? 'bg-amber-500/15 text-amber-200'
                              : val <= 0.15
                                ? 'bg-emerald-500/20 text-emerald-300'
                                : 'bg-sky-500/15 text-sky-200';
                        return (
                          <td key={`${rowSym}-${cIdx}`} className="p-1 text-center">
                            <span className={`inline-block w-14 rounded py-1 ${bgClass}`}>
                              {val.toFixed(2)}
                            </span>
                          </td>
                        );
                      })}
                    </tr>
                  ))}
                </tbody>
              </table>
              <p className="text-[11px] text-on-surface-variant mt-2">
                Values near +1.00 move together (low diversification benefit); values below 0.30 hedge volatility effectively.
              </p>
            </div>
          ) : (
            <p className="text-sm text-on-surface-variant text-center py-md border border-dashed border-outline-variant/20 rounded-lg">
              Hold at least 2 tickers with overlapping trading history to inspect pairwise return correlations.
            </p>
          )}
        </div>
      )}
    </section>
  );
}
