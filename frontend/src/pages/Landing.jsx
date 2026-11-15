import { useEffect, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import StockAutocompleteInput from '../components/StockAutocompleteInput';
import { isValidStockSymbol, resolveStockSymbolInput } from '../services/stocksApi';
import {
  getProfile,
  PROFILE_CHANGED_EVENT,
  SUBSCRIPTION_PLANS,
  syncProfileFromBackend,
} from '../services/profileStorage';

const TICKER_STRIP_ITEMS = [
  { symbol: 'NVDA', change: '+2.84%', sentiment: 'Bullish', positive: true },
  { symbol: 'AAPL', change: '+1.42%', sentiment: 'Bullish', positive: true },
  { symbol: 'MSFT', change: '+0.95%', sentiment: 'Bullish', positive: true },
  { symbol: 'TSLA', change: '-1.18%', sentiment: 'Neutral', positive: false },
  { symbol: 'GOOGL', change: '+1.76%', sentiment: 'Bullish', positive: true },
  { symbol: 'META', change: '+2.10%', sentiment: 'Bullish', positive: true },
  { symbol: 'JPM', change: '+0.64%', sentiment: 'Neutral', positive: true },
  { symbol: 'AMD', change: '+3.12%', sentiment: 'Bullish', positive: true },
];

const QUICK_TICKERS = ['NVDA', 'AAPL', 'MSFT', 'TSLA', 'GOOGL', 'META'];

const PREVIEW_SCENARIOS = [
  {
    id: 'nvda',
    symbol: 'NVDA',
    company: 'NVIDIA Corp.',
    riskProfile: 'Aggressive',
    action: 'Buy',
    actionClass: 'text-emerald-300 bg-emerald-400/10 border-emerald-400/30',
    confidence: '88%',
    score: '+0.79',
    upside: '+22.4%',
    headline: 'Hyperscaler AI capex expansion accelerates next-gen GPU backlog into 2027.',
    tiers: [
      { label: 'Long-term · 94%', tone: 'text-amber-300 border-amber-400/30 bg-amber-400/10' },
      { label: 'Medium-term · 78%', tone: 'text-sky-200 border-sky-400/30 bg-sky-400/10' },
    ],
    factors: [
      'Data center demand visibility extends 4+ quarters ahead of consensus.',
      'Analyst consensus mean ($168.00) implies +22.4% upside.',
    ],
  },
  {
    id: 'aapl',
    symbol: 'AAPL',
    company: 'Apple Inc.',
    riskProfile: 'Balanced',
    action: 'Buy',
    actionClass: 'text-emerald-300 bg-emerald-400/10 border-emerald-400/30',
    confidence: '76%',
    score: '+0.54',
    upside: '+14.2%',
    headline: 'High-margin Services recurring revenue offsets cyclical smartphone hardware pacing.',
    tiers: [
      { label: 'Long-term · 88%', tone: 'text-amber-300 border-amber-400/30 bg-amber-400/10' },
      { label: 'Short-term · 41%', tone: 'text-on-surface-variant border-outline-variant/30 bg-surface-container-high' },
    ],
    factors: [
      'Services gross margin expansion lifts blended earnings durability.',
      'On-device AI upgrade cycle supports steady replacement velocity.',
    ],
  },
  {
    id: 'jpm',
    symbol: 'JPM',
    company: 'JPMorgan Chase & Co.',
    riskProfile: 'Conservative',
    action: 'Hold',
    actionClass: 'text-sky-200 bg-sky-400/10 border-sky-400/30',
    confidence: '68%',
    score: '+0.12',
    upside: '+4.8%',
    headline: 'Net interest income steadies while credit reserve builds temper near-term upside.',
    tiers: [
      { label: 'Medium-term · 72%', tone: 'text-sky-200 border-sky-400/30 bg-sky-400/10' },
      { label: 'Short-term · 39%', tone: 'text-on-surface-variant border-outline-variant/30 bg-surface-container-high' },
    ],
    factors: [
      'Conservative risk profile weights regulatory capital buffers heavily.',
      'Current price trades near fresh Wall Street consensus target range.',
    ],
  },
];

const CAPABILITY_CARDS = [
  {
    icon: 'psychology',
    tag: 'Structured LLM Agents',
    title: 'AI News Synthesis',
    description:
      'Generate executive summaries, risk callouts, and article-level sentiment backed by strict JSON schemas and inline citations.',
  },
  {
    icon: 'schedule',
    tag: 'Decay & Tiering',
    title: 'Time-Decay Importance',
    description:
      'Distinguish structural multi-quarter catalysts from short-lived intraday noise with exponential time-decay weighting.',
  },
  {
    icon: 'tune',
    tag: 'Adaptive Scoring',
    title: 'Risk-Profile Personalization',
    description:
      'Switch between Conservative, Balanced, and Aggressive profiles to reshape how red flags and growth catalysts are weighted.',
  },
  {
    icon: 'track_changes',
    tag: 'Valuation Context',
    title: 'Wall Street Target Blending',
    description:
      'Blend real-time news sentiment with analyst mean/median targets, recency freshness checks, and implied upside.',
  },
  {
    icon: 'account_balance_wallet',
    tag: 'Quant Terminal',
    title: 'Portfolio Simulator & Advisor',
    description:
      'Paper-trade holdings, benchmark returns against SPY, inspect HHI diversification, Beta, Sharpe ratio, and AI rebalancing notes.',
  },
  {
    icon: 'travel_explore',
    tag: 'Discovery Queue',
    title: 'Priority-Queue Stock Screener',
    description:
      'Scan market caps and sectors ranked by analyst upside and signal conviction across a live SQLite-backed universe.',
  },
];

const WORKFLOW_STEPS = [
  {
    step: '01',
    icon: 'search',
    title: 'Search & Sync Coverage',
    description:
      'Resolve any ticker or company name, pull multi-provider financial headlines, and store importance-classified articles in SQLite.',
  },
  {
    step: '02',
    icon: 'auto_awesome',
    title: 'Run Multi-Agent Synthesis',
    description:
      'Execute summary, sentiment, and valuation-blended recommendation agents tailored to your saved risk profile and monthly plan.',
  },
  {
    step: '03',
    icon: 'insights',
    title: 'Track & Rebalance',
    description:
      'Pin favorite tickers, correlate price charts with news sentiment markers, and test allocation trades in the Portfolio Simulator.',
  },
];

export default function Landing() {
  const navigate = useNavigate();
  const [searchInput, setSearchInput] = useState('');
  const [suggestions, setSuggestions] = useState([]);
  const [searchError, setSearchError] = useState('');
  const [activeScenarioId, setActiveScenarioId] = useState('nvda');
  const [billingCycle, setBillingCycle] = useState('monthly');
  const [profile, setProfile] = useState(() => getProfile());

  useEffect(() => {
    const refreshProfile = () => setProfile(getProfile());
    window.addEventListener(PROFILE_CHANGED_EVENT, refreshProfile);
    window.addEventListener('storage', refreshProfile);
    void syncProfileFromBackend();
    return () => {
      window.removeEventListener(PROFILE_CHANGED_EVENT, refreshProfile);
      window.removeEventListener('storage', refreshProfile);
    };
  }, []);

  const activeScenario =
    PREVIEW_SCENARIOS.find((item) => item.id === activeScenarioId) || PREVIEW_SCENARIOS[0];

  const handleHeroSearch = async (event) => {
    event.preventDefault();
    const resolved = await resolveStockSymbolInput(searchInput, suggestions);
    if (!isValidStockSymbol(resolved)) {
      setSearchError('Enter a valid ticker or company name (e.g. NVDA or Apple).');
      return;
    }
    navigate(`/analysis?symbol=${encodeURIComponent(resolved)}`);
  };

  return (
    <div className="max-w-7xl mx-auto flex flex-col gap-xl w-full">
      {/* Live Market Sentiment Ticker Strip */}
      <div className="rounded-xl border border-outline-variant/25 bg-surface-container/70 px-4 py-2.5 overflow-hidden">
        <div className="ticker-wrap">
          <div className="ticker inline-flex items-center gap-6">
            {[...TICKER_STRIP_ITEMS, ...TICKER_STRIP_ITEMS].map((item, idx) => (
              <Link
                key={`${item.symbol}-${idx}`}
                to={`/analysis?symbol=${encodeURIComponent(item.symbol)}`}
                className="inline-flex items-center gap-2 font-data-mono text-xs text-on-surface-variant hover:text-primary transition-colors"
              >
                <span className="font-bold text-on-surface">{item.symbol}</span>
                <span className={item.positive ? 'text-emerald-300' : 'text-red-300'}>
                  {item.change}
                </span>
                <span className="rounded border border-outline-variant/30 bg-surface-container-highest/60 px-1.5 py-0.5 text-[10px] uppercase text-primary">
                  {item.sentiment}
                </span>
              </Link>
            ))}
          </div>
        </div>
      </div>

      {/* Hero Section */}
      <section className="relative rounded-2xl border border-outline-variant/25 bg-gradient-to-br from-surface-container-low via-surface to-surface-container p-lg md:p-xl overflow-hidden">
        <div className="pointer-events-none absolute -top-24 -right-24 h-72 w-72 rounded-full bg-primary-container/15 blur-3xl" />
        <div className="pointer-events-none absolute -bottom-24 -left-24 h-72 w-72 rounded-full bg-tertiary/10 blur-3xl" />

        <div className="relative grid grid-cols-1 lg:grid-cols-12 gap-lg items-center">
          {/* Left Hero Copy & Quick Launch */}
          <div className="lg:col-span-7 flex flex-col gap-md">
            <div className="inline-flex w-fit items-center gap-2 rounded-full border border-primary/30 bg-primary/10 px-3 py-1.5">
              <span className="h-2 w-2 rounded-full bg-primary pulse-live" />
              <span className="font-data-mono text-[11px] uppercase tracking-wider text-primary">
                AISNA Intelligence Engine · v2.0
              </span>
            </div>

            <h1 className="text-3xl sm:text-5xl font-bold tracking-tight leading-[1.1] text-on-surface">
              Turn Breaking Financial News Into{' '}
              <span className="bg-gradient-to-r from-primary via-secondary to-tertiary bg-clip-text text-transparent">
                High-Conviction Decisions
              </span>
            </h1>

            <p className="font-body-lg text-body-lg text-on-surface-variant max-w-2xl">
              Aggregate multi-source market news, weigh structural catalysts with exponential time decay, blend Wall Street analyst targets, and test portfolio risk in one AI terminal.
            </p>

            {/* Quick Ticker Search */}
            <form onSubmit={handleHeroSearch} className="flex flex-col gap-2 max-w-xl">
              <div className="flex flex-col sm:flex-row gap-2">
                <div className="relative flex-1">
                  <div className="absolute inset-y-0 left-0 pl-3.5 flex items-center pointer-events-none">
                    <span className="material-symbols-outlined text-outline text-lg">search</span>
                  </div>
                  <StockAutocompleteInput
                    ariaLabel="Landing ticker or company search"
                    className={`w-full rounded-xl border bg-surface-container-highest pl-10 pr-4 py-3.5 font-data-mono text-sm text-on-surface placeholder-outline outline-none focus:border-primary transition-colors ${
                      searchError ? 'border-error/70' : 'border-outline-variant/40'
                    }`}
                    value={searchInput}
                    onChange={(nextValue) => {
                      setSearchInput(nextValue);
                      setSearchError('');
                    }}
                    onSuggestionsChange={setSuggestions}
                    onSelect={(item) => {
                      setSearchError('');
                      navigate(`/analysis?symbol=${encodeURIComponent(item.symbol)}`);
                    }}
                    placeholder="Analyze ticker or company (e.g. NVDA, Apple)"
                    trailingSlot={null}
                    wrapperClassName="w-full"
                  />
                </div>
                <button
                  type="submit"
                  className="inline-flex items-center justify-center gap-2 rounded-xl bg-primary px-5 py-3.5 text-on-primary hover:bg-primary-fixed transition-colors font-label-sm text-label-sm cursor-pointer shrink-0"
                >
                  <span className="material-symbols-outlined text-base">psychology</span>
                  Analyze Ticker
                </button>
              </div>
              {searchError && (
                <span className="font-data-mono text-xs text-error" role="alert">
                  {searchError}
                </span>
              )}
              <div className="flex flex-wrap items-center gap-2 pt-1">
                <span className="font-data-mono text-[11px] text-on-surface-variant">Popular:</span>
                {QUICK_TICKERS.map((ticker) => (
                  <Link
                    key={ticker}
                    to={`/analysis?symbol=${encodeURIComponent(ticker)}`}
                    className="rounded-lg border border-outline-variant/30 bg-surface-container/70 px-2.5 py-1 font-data-mono text-[11px] text-on-surface-variant hover:text-primary hover:border-primary/50 transition-colors"
                  >
                    {ticker}
                  </Link>
                ))}
              </div>
            </form>

            {/* Primary Navigation CTAs */}
            <div className="flex flex-wrap items-center gap-sm pt-xs">
              <Link
                to="/dashboard"
                className="inline-flex items-center gap-2 rounded-xl bg-primary-container px-5 py-3 text-on-primary-container font-label-sm text-label-sm font-bold hover:brightness-110 transition-all shadow-lg shadow-primary-container/20"
              >
                <span className="material-symbols-outlined text-base">terminal</span>
                Launch Terminal
              </Link>
              <Link
                to="/billing"
                className="inline-flex items-center gap-2 rounded-xl border border-outline-variant/40 bg-surface-container/60 px-5 py-3 text-on-surface hover:border-primary hover:text-primary transition-colors font-label-sm text-label-sm"
              >
                <span className="material-symbols-outlined text-base">workspace_premium</span>
                View Plans &amp; Pricing
              </Link>
              <Link
                to="/portfolio"
                className="inline-flex items-center gap-2 rounded-xl border border-outline-variant/40 bg-surface-container/60 px-5 py-3 text-on-surface-variant hover:border-primary hover:text-on-surface transition-colors font-label-sm text-label-sm"
              >
                <span className="material-symbols-outlined text-base">pie_chart</span>
                Portfolio Simulator
              </Link>
            </div>

            {/* Active Workspace Quota Pill */}
            <div className="flex flex-wrap items-center gap-4 pt-sm border-t border-outline-variant/20 font-data-mono text-xs text-on-surface-variant">
              <span className="inline-flex items-center gap-1.5">
                <span className="material-symbols-outlined text-primary text-sm">verified</span>
                Active Plan: <strong className="text-primary">{profile.planName}</strong> ({profile.analysesUsed}/{profile.monthlyLimit} analyses used)
              </span>
              <span className="inline-flex items-center gap-1.5">
                <span className="material-symbols-outlined text-primary text-sm">shield</span>
                Risk Profile: <strong className="text-on-surface">{profile.riskProfile}</strong>
              </span>
            </div>
          </div>

          {/* Right Column: Interactive AI Intelligence Preview Card */}
          <div className="lg:col-span-5">
            <div className="glass-panel rounded-2xl p-md md:p-lg flex flex-col gap-md border border-primary/20 shadow-2xl">
              <div className="flex items-center justify-between gap-2">
                <div>
                  <p className="font-data-mono text-[10px] uppercase tracking-wider text-primary">
                    Interactive Signal Preview
                  </p>
                  <h2 className="font-headline-md text-lg text-on-surface font-semibold">
                    Live Agent Output
                  </h2>
                </div>
                <div className="flex items-center gap-1 rounded-lg bg-surface-container-lowest/80 p-1 border border-outline-variant/25">
                  {PREVIEW_SCENARIOS.map((scenario) => (
                    <button
                      key={scenario.id}
                      type="button"
                      onClick={() => setActiveScenarioId(scenario.id)}
                      className={`rounded-md px-2.5 py-1 font-data-mono text-[11px] transition-colors cursor-pointer ${
                        activeScenario.id === scenario.id
                          ? 'bg-primary text-on-primary font-bold'
                          : 'text-on-surface-variant hover:text-on-surface'
                      }`}
                    >
                      {scenario.symbol}
                    </button>
                  ))}
                </div>
              </div>

              <div className="rounded-xl border border-outline-variant/25 bg-surface-container/75 p-md flex flex-col gap-sm">
                <div className="flex items-start justify-between gap-3">
                  <div>
                    <div className="flex items-center gap-2">
                      <span className="font-data-mono text-base font-bold text-primary">
                        {activeScenario.symbol}
                      </span>
                      <span className="font-body-md text-xs text-on-surface-variant">
                        {activeScenario.company}
                      </span>
                    </div>
                    <span className="inline-block mt-1 rounded border border-outline-variant/30 px-2 py-0.5 font-data-mono text-[10px] text-on-surface-variant">
                      {activeScenario.riskProfile} Risk Profile
                    </span>
                  </div>
                  <span
                    className={`rounded-lg border px-3 py-1 font-label-sm text-sm font-bold ${activeScenario.actionClass}`}
                  >
                    {activeScenario.action}
                  </span>
                </div>

                <p className="font-body-md text-sm text-on-surface leading-relaxed">
                  {activeScenario.headline}
                </p>

                <div className="flex flex-wrap gap-2">
                  {activeScenario.tiers.map((tier) => (
                    <span
                      key={tier.label}
                      className={`rounded border px-2 py-0.5 font-data-mono text-[10px] uppercase ${tier.tone}`}
                    >
                      {tier.label}
                    </span>
                  ))}
                </div>

                <div className="grid grid-cols-3 gap-2 pt-xs">
                  <div className="rounded-lg border border-outline-variant/20 bg-surface-container-highest/50 p-2.5">
                    <div className="font-data-mono text-[10px] text-on-surface-variant uppercase">
                      Score
                    </div>
                    <div className="font-data-mono text-sm font-bold text-on-surface mt-0.5">
                      {activeScenario.score}
                    </div>
                  </div>
                  <div className="rounded-lg border border-outline-variant/20 bg-surface-container-highest/50 p-2.5">
                    <div className="font-data-mono text-[10px] text-on-surface-variant uppercase">
                      Confidence
                    </div>
                    <div className="font-data-mono text-sm font-bold text-primary mt-0.5">
                      {activeScenario.confidence}
                    </div>
                  </div>
                  <div className="rounded-lg border border-outline-variant/20 bg-surface-container-highest/50 p-2.5">
                    <div className="font-data-mono text-[10px] text-on-surface-variant uppercase">
                      Target Upside
                    </div>
                    <div className="font-data-mono text-sm font-bold text-emerald-300 mt-0.5">
                      {activeScenario.upside}
                    </div>
                  </div>
                </div>

                <div className="flex flex-col gap-1.5 pt-xs border-t border-outline-variant/20">
                  {activeScenario.factors.map((factor) => (
                    <div
                      key={factor}
                      className="flex items-start gap-2 font-body-md text-xs text-on-surface-variant"
                    >
                      <span className="material-symbols-outlined text-primary text-sm mt-0.5">
                        check_circle
                      </span>
                      <span>{factor}</span>
                    </div>
                  ))}
                </div>
              </div>

              <Link
                to={`/analysis?symbol=${encodeURIComponent(activeScenario.symbol)}`}
                className="inline-flex items-center justify-center gap-2 rounded-xl border border-primary/40 bg-primary/10 px-4 py-2.5 text-primary hover:bg-primary hover:text-on-primary transition-colors font-label-sm text-xs"
              >
                Open Live {activeScenario.symbol} Analysis
                <span className="material-symbols-outlined text-base">arrow_forward</span>
              </Link>
            </div>
          </div>
        </div>
      </section>

      {/* Bento Grid: Platform Capabilities */}
      <section className="flex flex-col gap-md">
        <div className="flex flex-col md:flex-row md:items-end justify-between gap-sm">
          <div>
            <p className="font-label-sm text-label-sm text-primary uppercase">Platform Architecture</p>
            <h2 className="font-headline-lg text-headline-lg text-on-surface mt-1">
              Built for Grounded Financial Intelligence
            </h2>
          </div>
          <p className="font-body-md text-body-md text-on-surface-variant max-w-xl">
            Every signal pairs LLM reasoning with deterministic quant metrics, strict schema validation, and SQLite persistence.
          </p>
        </div>

        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-md">
          {CAPABILITY_CARDS.map((card) => (
            <article
              key={card.title}
              className="glass-panel rounded-xl p-lg flex flex-col gap-sm hover:border-primary/40 transition-colors"
            >
              <div className="flex items-center justify-between gap-2">
                <span className="inline-flex h-10 w-10 items-center justify-center rounded-lg bg-primary/15 text-primary border border-primary/25">
                  <span className="material-symbols-outlined">{card.icon}</span>
                </span>
                <span className="rounded-full border border-outline-variant/30 bg-surface-container-highest/60 px-2.5 py-0.5 font-data-mono text-[10px] uppercase text-on-surface-variant">
                  {card.tag}
                </span>
              </div>
              <h3 className="font-headline-md text-xl text-on-surface mt-1">{card.title}</h3>
              <p className="font-body-md text-sm text-on-surface-variant leading-relaxed">
                {card.description}
              </p>
            </article>
          ))}
        </div>
      </section>

      {/* 3-Step Workflow Pipeline */}
      <section className="glass-panel rounded-2xl p-lg md:p-xl flex flex-col gap-md">
        <div>
          <p className="font-label-sm text-label-sm text-primary uppercase">Research Pipeline</p>
          <h2 className="font-headline-lg text-headline-lg text-on-surface mt-1">
            From Breaking Headline to Portfolio Action in 3 Steps
          </h2>
        </div>

        <div className="grid grid-cols-1 md:grid-cols-3 gap-md">
          {WORKFLOW_STEPS.map((item) => (
            <div
              key={item.step}
              className="rounded-xl border border-outline-variant/25 bg-surface-container/60 p-md flex flex-col gap-sm"
            >
              <div className="flex items-center justify-between">
                <span className="font-data-mono text-xs font-bold text-primary">
                  STEP {item.step}
                </span>
                <span className="material-symbols-outlined text-primary">{item.icon}</span>
              </div>
              <h3 className="font-headline-md text-lg text-on-surface">{item.title}</h3>
              <p className="font-body-md text-sm text-on-surface-variant leading-relaxed">
                {item.description}
              </p>
            </div>
          ))}
        </div>
      </section>

      {/* Embedded Pricing & Plans Preview */}
      <section className="flex flex-col gap-md">
        <div className="flex flex-col md:flex-row md:items-end justify-between gap-md">
          <div>
            <p className="font-label-sm text-label-sm text-primary uppercase">Plans &amp; Monthly Quotas</p>
            <h2 className="font-headline-lg text-headline-lg text-on-surface mt-1">
              Scale Your Monthly AI Analysis Capacity
            </h2>
            <p className="font-body-md text-body-md text-on-surface-variant mt-1">
              Start free with 1 analysis per month, or unlock up to 200 monthly deep-dive reports across Normal, Pro, and Ultra tiers.
            </p>
          </div>

          <div className="inline-flex items-center rounded-xl border border-outline-variant/30 bg-surface-container p-1 w-fit">
            <button
              type="button"
              onClick={() => setBillingCycle('monthly')}
              className={`rounded-lg px-3.5 py-2 font-data-mono text-xs transition-colors cursor-pointer ${
                billingCycle === 'monthly'
                  ? 'bg-primary text-on-primary font-bold'
                  : 'text-on-surface-variant hover:text-on-surface'
              }`}
            >
              Monthly
            </button>
            <button
              type="button"
              onClick={() => setBillingCycle('annual')}
              className={`rounded-lg px-3.5 py-2 font-data-mono text-xs transition-colors cursor-pointer ${
                billingCycle === 'annual'
                  ? 'bg-primary text-on-primary font-bold'
                  : 'text-on-surface-variant hover:text-on-surface'
              }`}
            >
              Annual <span className="text-emerald-400 ml-1">(-20%)</span>
            </button>
          </div>
        </div>

        <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-4 gap-md">
          {SUBSCRIPTION_PLANS.map((plan) => {
            const isCurrent = profile.planTier === plan.id;
            const isPopular = plan.id === 'pro';
            const displayPrice = billingCycle === 'annual' ? plan.priceAnnual : plan.priceMonthly;

            return (
              <div
                key={plan.id}
                className={`glass-panel rounded-2xl p-lg flex flex-col justify-between gap-md transition-all ${
                  isPopular ? 'border-primary/60 shadow-lg shadow-primary/10' : ''
                }`}
              >
                <div className="flex flex-col gap-sm">
                  <div className="flex items-center justify-between gap-2">
                    <h3 className="font-headline-md text-xl text-on-surface">{plan.name}</h3>
                    <span
                      className={`rounded-full px-2.5 py-0.5 font-data-mono text-[10px] uppercase border ${
                        isCurrent
                          ? 'border-emerald-400/40 bg-emerald-400/10 text-emerald-300'
                          : isPopular
                            ? 'border-primary/40 bg-primary/15 text-primary'
                            : 'border-outline-variant/30 bg-surface-container-highest text-on-surface-variant'
                      }`}
                    >
                      {isCurrent ? 'Current Plan' : plan.badge}
                    </span>
                  </div>

                  <div className="flex items-baseline gap-1 mt-1">
                    <span className="font-headline-lg text-3xl font-bold text-on-surface">
                      ${displayPrice}
                    </span>
                    <span className="font-data-mono text-xs text-on-surface-variant">/ month</span>
                  </div>

                  <div className="rounded-lg border border-primary/25 bg-primary/10 px-3 py-2 font-data-mono text-xs text-primary font-semibold">
                    {plan.monthlyLimit} {plan.monthlyLimit === 1 ? 'analysis' : 'analyses'} / month
                  </div>

                  <p className="font-body-md text-xs text-on-surface-variant leading-relaxed">
                    {plan.description}
                  </p>

                  <ul className="flex flex-col gap-2 pt-xs border-t border-outline-variant/20">
                    {plan.features.map((feature) => (
                      <li
                        key={feature}
                        className="flex items-start gap-2 font-body-md text-xs text-on-surface-variant"
                      >
                        <span className="material-symbols-outlined text-primary text-sm mt-0.5">
                          check
                        </span>
                        <span>{feature}</span>
                      </li>
                    ))}
                  </ul>
                </div>

                <Link
                  to={
                    isCurrent
                      ? '/analysis'
                      : `/billing?plan=${encodeURIComponent(plan.id)}&cycle=${encodeURIComponent(billingCycle)}`
                  }
                  className={`inline-flex items-center justify-center gap-2 rounded-xl px-4 py-3 font-label-sm text-xs transition-colors ${
                    isPopular
                      ? 'bg-primary text-on-primary hover:bg-primary-fixed'
                      : 'border border-outline-variant/40 bg-surface-container/70 text-on-surface hover:border-primary hover:text-primary'
                  }`}
                >
                  {isCurrent ? 'Open Analysis Workspace' : `Choose ${plan.name}`}
                  <span className="material-symbols-outlined text-base">arrow_forward</span>
                </Link>
              </div>
            );
          })}
        </div>
      </section>
    </div>
  );
}
