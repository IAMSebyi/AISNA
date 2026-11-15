import { useMemo, useState } from 'react';

const PALETTE = [
  '#4d8eff',
  '#10b981',
  '#f59e0b',
  '#ec4899',
  '#8b5cf6',
  '#06b6d4',
  '#f97316',
  '#84cc16',
  '#6366f1',
  '#14b8a6',
];

export default function AllocationCharts({
  holdings = [],
  sectorAllocation = [],
  cashBalance = 0,
  trackCash = true,
}) {
  const [mode, setMode] = useState('assets'); // 'assets' | 'sectors'
  const [hoveredName, setHoveredName] = useState(null);

  const slices = useMemo(() => {
    if (mode === 'sectors') {
      return sectorAllocation.map((s, idx) => ({
        name: s.sector,
        value: s.market_value,
        percent: s.weight_percent,
        sublabel: s.symbols.join(', '),
        color: PALETTE[idx % PALETTE.length],
      }));
    }

    const totalAssetsVal = holdings.reduce((acc, h) => acc + h.marketValue, 0);
    const includeCash = trackCash && cashBalance > 0;
    const total = totalAssetsVal + (includeCash ? cashBalance : 0);
    const denom = total > 0 ? total : 1;

    const items = holdings.map((h, idx) => ({
      name: h.symbol,
      value: h.marketValue,
      percent: (h.marketValue / denom) * 100,
      sublabel: `${h.shares} sh`,
      color: PALETTE[idx % PALETTE.length],
    }));

    if (includeCash) {
      items.push({
        name: 'CASH',
        value: cashBalance,
        percent: (cashBalance / denom) * 100,
        sublabel: 'Dry powder',
        color: '#64748b',
      });
    }

    return items;
  }, [mode, holdings, sectorAllocation, cashBalance, trackCash]);

  const totalValue = useMemo(() => slices.reduce((acc, s) => acc + s.value, 0), [slices]);

  const topHolding = holdings[0];
  const topSector = sectorAllocation[0];
  const concentrationWarning =
    topHolding && topHolding.weightPercent > 30
      ? `Concentration Alert: ${topHolding.symbol} is ${topHolding.weightPercent.toFixed(1)}% of invested equity.`
      : topSector && topSector.weight_percent > 50 && sectorAllocation.length > 1
        ? `Sector Tilt: ${topSector.sector} accounts for ${topSector.weight_percent.toFixed(1)}% of equity.`
        : null;

  const size = 190;
  const center = size / 2;
  const radius = 72;
  const strokeWidth = 24;
  const circumference = 2 * Math.PI * radius;

  const arcSegments = [];
  let cumulativePercent = 0;
  slices.forEach((slice) => {
    const frac = totalValue > 0 ? slice.value / totalValue : 0;
    const dash = frac * circumference;
    const offset = -cumulativePercent * circumference;
    cumulativePercent += frac;
    arcSegments.push({ ...slice, dash, offset });
  });

  const activeSlice = slices.find((s) => s.name === hoveredName) || null;

  return (
    <section className="glass-panel rounded-xl p-lg flex flex-col gap-md">
      <div className="flex flex-wrap items-center justify-between gap-sm">
        <div className="flex items-center gap-3">
          <span className="material-symbols-outlined text-primary">pie_chart</span>
          <h2 className="font-headline-md text-headline-md text-on-surface">Allocation</h2>
        </div>

        <div className="flex items-center bg-surface-container/80 rounded-lg p-1 border border-outline-variant/30">
          <button
            type="button"
            onClick={() => {
              setMode('assets');
              setHoveredName(null);
            }}
            className={`px-2.5 py-1 rounded-md font-data-mono text-xs transition-colors cursor-pointer ${
              mode === 'assets'
                ? 'bg-primary text-on-primary font-bold'
                : 'text-on-surface-variant hover:text-on-surface'
            }`}
          >
            Assets
          </button>
          <button
            type="button"
            onClick={() => {
              setMode('sectors');
              setHoveredName(null);
            }}
            className={`px-2.5 py-1 rounded-md font-data-mono text-xs transition-colors cursor-pointer ${
              mode === 'sectors'
                ? 'bg-primary text-on-primary font-bold'
                : 'text-on-surface-variant hover:text-on-surface'
            }`}
          >
            Sectors
          </button>
        </div>
      </div>

      {slices.length === 0 ? (
        <div className="py-lg text-center text-sm text-on-surface-variant border border-dashed border-outline-variant/20 rounded-lg">
          {mode === 'sectors'
            ? 'Sector breakdown loads once you hold at least one equity or ETF.'
            : 'No assets or cash in portfolio yet.'}
        </div>
      ) : (
        <div className="flex flex-col sm:flex-row items-center gap-md">
          <div className="relative shrink-0 w-[190px] h-[190px]">
            <svg viewBox={`0 0 ${size} ${size}`} className="w-full h-full -rotate-90">
              <circle
                cx={center}
                cy={center}
                r={radius}
                fill="none"
                stroke="var(--color-surface-container-highest)"
                strokeWidth={strokeWidth}
              />
              {arcSegments.map((seg) => {
                const isHovered = hoveredName === seg.name;
                return (
                  <circle
                    key={seg.name}
                    cx={center}
                    cy={center}
                    r={radius}
                    fill="none"
                    stroke={seg.color}
                    strokeWidth={isHovered ? strokeWidth + 5 : strokeWidth}
                    strokeDasharray={`${Math.max(0, seg.dash - 1.5)} ${circumference}`}
                    strokeDashoffset={seg.offset}
                    opacity={hoveredName && !isHovered ? 0.45 : 1}
                    className="transition-all duration-150 cursor-pointer"
                    onMouseEnter={() => setHoveredName(seg.name)}
                    onMouseLeave={() => setHoveredName(null)}
                  />
                );
              })}
            </svg>

            <div className="absolute inset-0 flex flex-col items-center justify-center text-center pointer-events-none px-4">
              <span className="font-data-mono text-[10px] uppercase text-on-surface-variant truncate max-w-[110px]">
                {activeSlice ? activeSlice.name : mode === 'sectors' ? 'Equity' : 'Total'}
              </span>
              <span className="font-data-mono text-sm font-bold text-on-surface mt-0.5">
                {activeSlice
                  ? `${activeSlice.percent.toFixed(1)}%`
                  : `$${totalValue.toLocaleString(undefined, { maximumFractionDigits: 0 })}`}
              </span>
              {activeSlice && (
                <span className="font-data-mono text-[10px] text-on-surface-variant">
                  ${activeSlice.value.toLocaleString(undefined, { maximumFractionDigits: 0 })}
                </span>
              )}
            </div>
          </div>

          <div className="flex-1 w-full flex flex-col gap-1.5 max-h-[200px] overflow-y-auto pr-xs">
            {slices.map((slice) => {
              const isHovered = hoveredName === slice.name;
              return (
                <div
                  key={slice.name}
                  onMouseEnter={() => setHoveredName(slice.name)}
                  onMouseLeave={() => setHoveredName(null)}
                  className={`flex items-center justify-between gap-sm rounded-lg px-2.5 py-1.5 transition-colors cursor-default ${
                    isHovered ? 'bg-surface-container-high' : 'bg-surface-container/40'
                  }`}
                >
                  <div className="flex items-center gap-2 min-w-0">
                    <span
                      className="h-2.5 w-2.5 rounded-full shrink-0"
                      style={{ backgroundColor: slice.color }}
                    />
                    <div className="min-w-0">
                      <div className="font-data-mono text-xs text-on-surface font-bold truncate">
                        {slice.name}
                      </div>
                      <div className="font-data-mono text-[10px] text-on-surface-variant truncate">
                        {slice.sublabel}
                      </div>
                    </div>
                  </div>
                  <div className="text-right shrink-0">
                    <div className="font-data-mono text-xs text-on-surface font-bold">
                      {slice.percent.toFixed(1)}%
                    </div>
                    <div className="font-data-mono text-[10px] text-on-surface-variant">
                      ${slice.value.toLocaleString(undefined, { maximumFractionDigits: 0 })}
                    </div>
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      )}

      {concentrationWarning && (
        <div className="rounded-lg border border-amber-400/30 bg-amber-400/10 px-3 py-2 text-amber-200 text-xs flex items-center gap-2">
          <span className="material-symbols-outlined text-base shrink-0">warning</span>
          <span>{concentrationWarning}</span>
        </div>
      )}
    </section>
  );
}
