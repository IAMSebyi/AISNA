import { useState } from 'react';

const PERIODS = [
  { value: '1mo', label: '1M' },
  { value: '3mo', label: '3M' },
  { value: '6mo', label: '6M' },
  { value: '1y', label: '1Y' },
];

const BENCHMARKS = [
  { value: 'SPY', label: 'S&P 500 (SPY)' },
  { value: 'QQQ', label: 'NASDAQ 100 (QQQ)' },
  { value: 'DIA', label: 'Dow Jones (DIA)' },
];

export default function PortfolioPerformanceChart({
  series = [],
  metrics = null,
  period,
  benchmark,
  onPeriodChange,
  onBenchmarkChange,
  isLoading,
}) {
  const [hoverIdx, setHoverIdx] = useState(null);

  const width = 760;
  const height = 270;
  const padLeft = 52;
  const padRight = 18;
  const padTop = 20;
  const padBottom = 34;
  const chartW = width - padLeft - padRight;
  const chartH = height - padTop - padBottom;

  const hasData = series.length >= 2;

  let yMin = -5;
  let yMax = 5;
  let portPoints = [];
  let benchPoints = [];

  if (hasData) {
    const allVals = series.flatMap((pt) => [
      pt.portfolio_return_percent,
      pt.benchmark_return_percent,
    ]);
    const minVal = Math.min(...allVals, 0);
    const maxVal = Math.max(...allVals, 0);
    const span = Math.max(maxVal - minVal, 1);
    const margin = span * 0.12;
    yMin = minVal - margin;
    yMax = maxVal + margin;
    const ySpan = yMax - yMin;

    portPoints = series.map((pt, i) => {
      const x = padLeft + (i / (series.length - 1)) * chartW;
      const y = padTop + chartH - ((pt.portfolio_return_percent - yMin) / ySpan) * chartH;
      return { x, y, ...pt };
    });

    benchPoints = series.map((pt, i) => {
      const x = padLeft + (i / (series.length - 1)) * chartW;
      const y = padTop + chartH - ((pt.benchmark_return_percent - yMin) / ySpan) * chartH;
      return { x, y, ...pt };
    });
  }

  const zeroY =
    hasData && yMax > yMin
      ? padTop + chartH - ((0 - yMin) / (yMax - yMin)) * chartH
      : padTop + chartH / 2;

  const portPath = portPoints.map((p, i) => `${i === 0 ? 'M' : 'L'} ${p.x} ${p.y}`).join(' ');
  const benchPath = benchPoints.map((p, i) => `${i === 0 ? 'M' : 'L'} ${p.x} ${p.y}`).join(' ');
  const portAreaPath =
    portPoints.length > 0
      ? `${portPath} L ${portPoints[portPoints.length - 1].x} ${zeroY} L ${portPoints[0].x} ${zeroY} Z`
      : '';

  const gridCount = 5;
  const gridLines = Array.from({ length: gridCount }, (_, i) => {
    const val = yMin + (i / (gridCount - 1)) * (yMax - yMin);
    const y = padTop + chartH - (i / (gridCount - 1)) * chartH;
    return { val, y };
  });

  const xLabels = hasData
    ? [
        portPoints[0],
        portPoints[Math.floor(portPoints.length / 2)],
        portPoints[portPoints.length - 1],
      ]
    : [];

  const handleMouseMove = (event) => {
    if (!hasData) return;
    const rect = event.currentTarget.getBoundingClientRect();
    const mouseX = ((event.clientX - rect.left) / rect.width) * width;
    const rawIdx = Math.round(((mouseX - padLeft) / chartW) * (series.length - 1));
    const idx = Math.max(0, Math.min(series.length - 1, rawIdx));
    setHoverIdx(idx);
  };

  const activePoint =
    hoverIdx !== null && hasData
      ? portPoints[hoverIdx]
      : hasData
        ? portPoints[portPoints.length - 1]
        : null;
  const activeBench =
    hoverIdx !== null && hasData
      ? benchPoints[hoverIdx]
      : hasData
        ? benchPoints[benchPoints.length - 1]
        : null;
  const alphaSpread =
    activePoint && activeBench
      ? activePoint.portfolio_return_percent - activeBench.benchmark_return_percent
      : 0;

  return (
    <section className="glass-panel rounded-xl p-lg flex flex-col gap-md">
      <div className="flex flex-col lg:flex-row lg:items-center lg:justify-between gap-md">
        <div>
          <div className="flex items-center gap-3">
            <span className="material-symbols-outlined text-primary">show_chart</span>
            <h2 className="font-headline-md text-headline-md text-on-surface">
              Performance vs Benchmark
            </h2>
          </div>
          <p className="font-body-md text-xs text-on-surface-variant mt-1">
            Backtested return of your current holdings against {benchmark} over the selected window.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-sm">
          <select
            aria-label="Benchmark index"
            className="rounded-lg border border-outline-variant/40 bg-surface-container-highest px-3 py-1.5 text-on-surface font-data-mono text-xs outline-none focus:border-primary cursor-pointer"
            value={benchmark}
            onChange={(e) => onBenchmarkChange(e.target.value)}
          >
            {BENCHMARKS.map((b) => (
              <option key={b.value} value={b.value}>
                vs {b.label}
              </option>
            ))}
          </select>

          <div className="flex items-center bg-surface-container/80 rounded-lg p-1 border border-outline-variant/30">
            {PERIODS.map((p) => (
              <button
                key={p.value}
                type="button"
                onClick={() => onPeriodChange(p.value)}
                className={`px-2.5 py-1 rounded-md font-data-mono text-xs transition-colors cursor-pointer ${
                  period === p.value
                    ? 'bg-primary text-on-primary font-bold'
                    : 'text-on-surface-variant hover:text-on-surface'
                }`}
              >
                {p.label}
              </button>
            ))}
          </div>
        </div>
      </div>

      {hasData && activePoint && (
        <div className="flex flex-wrap items-center justify-between gap-md rounded-lg border border-outline-variant/20 bg-surface-container/50 px-md py-sm">
          <div className="flex flex-wrap items-center gap-md">
            <span className="font-data-mono text-xs text-on-surface-variant">
              {activePoint.date}
            </span>
            <span className="flex items-center gap-1.5 font-data-mono text-xs">
              <span className="h-2.5 w-2.5 rounded-full bg-primary inline-block" />
              <span className="text-on-surface-variant">Portfolio:</span>
              <span
                className={
                  activePoint.portfolio_return_percent >= 0
                    ? 'text-emerald-400 font-bold'
                    : 'text-red-400 font-bold'
                }
              >
                {activePoint.portfolio_return_percent >= 0 ? '+' : ''}
                {activePoint.portfolio_return_percent.toFixed(2)}%
              </span>
              <span className="text-on-surface-variant">
                (${activePoint.portfolio_value.toLocaleString(undefined, { maximumFractionDigits: 0 })})
              </span>
            </span>
            <span className="flex items-center gap-1.5 font-data-mono text-xs">
              <span className="h-2.5 w-2.5 rounded-full bg-amber-400 inline-block" />
              <span className="text-on-surface-variant">{benchmark}:</span>
              <span
                className={
                  activePoint.benchmark_return_percent >= 0 ? 'text-emerald-300' : 'text-red-300'
                }
              >
                {activePoint.benchmark_return_percent >= 0 ? '+' : ''}
                {activePoint.benchmark_return_percent.toFixed(2)}%
              </span>
            </span>
          </div>

          <div className="font-data-mono text-xs">
            <span className="text-on-surface-variant mr-1.5">Alpha:</span>
            <span className={alphaSpread >= 0 ? 'text-emerald-400 font-bold' : 'text-red-400 font-bold'}>
              {alphaSpread >= 0 ? '+' : ''}
              {alphaSpread.toFixed(2)}%
            </span>
          </div>
        </div>
      )}

      <div className="relative w-full h-[250px]">
        {isLoading && (
          <div className="absolute inset-0 bg-surface-container/40 flex items-center justify-center rounded-lg z-10 backdrop-blur-[1px]">
            <span className="material-symbols-outlined text-primary animate-spin text-3xl">sync</span>
          </div>
        )}

        {!hasData && !isLoading ? (
          <div className="h-full flex items-center justify-center rounded-lg border border-dashed border-outline-variant/20 text-on-surface-variant text-sm text-center px-md">
            Add at least one holding to plot historical portfolio performance against {benchmark}.
          </div>
        ) : hasData ? (
          <svg
            className="w-full h-full select-none overflow-visible"
            viewBox={`0 0 ${width} ${height}`}
            preserveAspectRatio="none"
          >
            <defs>
              <linearGradient id="portPerfGrad" x1="0" y1="0" x2="0" y2="1">
                <stop offset="0%" stopColor="var(--color-primary)" stopOpacity="0.24" />
                <stop offset="100%" stopColor="var(--color-primary)" stopOpacity="0" />
              </linearGradient>
            </defs>

            {gridLines.map((line, i) => (
              <g key={i} className="opacity-45">
                <line
                  x1={padLeft}
                  y1={line.y}
                  x2={width - padRight}
                  y2={line.y}
                  stroke="var(--color-outline-variant)"
                  strokeWidth="1"
                  strokeDasharray="4 4"
                />
                <text
                  x={padLeft - 8}
                  y={line.y + 4}
                  fill="var(--color-on-surface-variant)"
                  fontSize="10"
                  textAnchor="end"
                  className="font-data-mono"
                >
                  {line.val >= 0 ? '+' : ''}
                  {line.val.toFixed(1)}%
                </text>
              </g>
            ))}

            {zeroY >= padTop && zeroY <= padTop + chartH && (
              <line
                x1={padLeft}
                y1={zeroY}
                x2={width - padRight}
                y2={zeroY}
                stroke="var(--color-outline)"
                strokeWidth="1"
                strokeOpacity="0.5"
              />
            )}

            {portAreaPath && <path d={portAreaPath} fill="url(#portPerfGrad)" />}

            {benchPath && (
              <path
                d={benchPath}
                fill="none"
                stroke="#f59e0b"
                strokeWidth="2"
                strokeDasharray="5 4"
                strokeLinecap="round"
                strokeLinejoin="round"
              />
            )}

            {portPath && (
              <path
                d={portPath}
                fill="none"
                stroke="var(--color-primary)"
                strokeWidth="2.5"
                strokeLinecap="round"
                strokeLinejoin="round"
              />
            )}

            {xLabels.map((pt, idx) => (
              <text
                key={idx}
                x={pt.x}
                y={height - 10}
                fill="var(--color-on-surface-variant)"
                fontSize="10"
                textAnchor={idx === 0 ? 'start' : idx === 2 ? 'end' : 'middle'}
                className="font-data-mono opacity-65"
              >
                {pt.date}
              </text>
            ))}

            {hoverIdx !== null && portPoints[hoverIdx] && benchPoints[hoverIdx] && (
              <g>
                <line
                  x1={portPoints[hoverIdx].x}
                  y1={padTop}
                  x2={portPoints[hoverIdx].x}
                  y2={padTop + chartH}
                  stroke="var(--color-outline)"
                  strokeWidth="1"
                  strokeDasharray="3 3"
                />
                <circle
                  cx={benchPoints[hoverIdx].x}
                  cy={benchPoints[hoverIdx].y}
                  r="4"
                  fill="#f59e0b"
                  stroke="var(--color-surface)"
                  strokeWidth="1.5"
                />
                <circle
                  cx={portPoints[hoverIdx].x}
                  cy={portPoints[hoverIdx].y}
                  r="5"
                  fill="var(--color-primary)"
                  stroke="var(--color-surface)"
                  strokeWidth="1.5"
                />
              </g>
            )}

            <rect
              x={padLeft}
              y={padTop}
              width={chartW}
              height={chartH}
              fill="transparent"
              className="cursor-crosshair"
              onMouseMove={handleMouseMove}
              onMouseLeave={() => setHoverIdx(null)}
            />
          </svg>
        ) : null}
      </div>

      {metrics && (
        <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-sm pt-xs border-t border-outline-variant/20">
          <QuantStat
            label={`Alpha vs ${benchmark}`}
            value={`${metrics.alpha_percent >= 0 ? '+' : ''}${metrics.alpha_percent.toFixed(2)}%`}
            tone={metrics.alpha_percent >= 0 ? 'positive' : 'negative'}
            hint="Excess return over benchmark"
          />
          <QuantStat
            label="Portfolio Beta"
            value={metrics.portfolio_beta.toFixed(2)}
            tone={metrics.portfolio_beta > 1.3 ? 'warn' : 'neutral'}
            hint="Sensitivity to market moves"
          />
          <QuantStat
            label="Sharpe Ratio"
            value={metrics.sharpe_ratio !== null ? metrics.sharpe_ratio.toFixed(2) : '—'}
            tone={
              metrics.sharpe_ratio >= 1
                ? 'positive'
                : metrics.sharpe_ratio !== null && metrics.sharpe_ratio < 0
                  ? 'negative'
                  : 'neutral'
            }
            hint="Risk-adjusted return (>1 is strong)"
          />
          <QuantStat
            label="Max Drawdown"
            value={`-${metrics.max_drawdown_percent.toFixed(2)}%`}
            tone={metrics.max_drawdown_percent > 15 ? 'negative' : 'neutral'}
            hint="Worst peak-to-trough drop"
          />
          <QuantStat
            label="Ann. Volatility"
            value={`${metrics.annualized_volatility_percent.toFixed(1)}%`}
            tone={metrics.annualized_volatility_percent > 30 ? 'warn' : 'neutral'}
            hint="Annualized return std dev"
          />
          <QuantStat
            label="Est. Div Income"
            value={`$${metrics.estimated_annual_dividend.toLocaleString(undefined, { maximumFractionDigits: 0 })}/yr`}
            tone="positive"
            hint={`${metrics.portfolio_dividend_yield_percent.toFixed(2)}% portfolio yield`}
          />
        </div>
      )}
    </section>
  );
}

function QuantStat({ label, value, tone = 'neutral', hint }) {
  const colorClass =
    tone === 'positive'
      ? 'text-emerald-300'
      : tone === 'negative'
        ? 'text-red-300'
        : tone === 'warn'
          ? 'text-amber-300'
          : 'text-on-surface';

  return (
    <div className="rounded-lg border border-outline-variant/20 bg-surface-container/50 p-sm" title={hint}>
      <div className="font-label-sm text-[10px] text-on-surface-variant uppercase truncate">{label}</div>
      <div className={`font-data-mono text-sm font-bold mt-1 ${colorClass}`}>{value}</div>
    </div>
  );
}
