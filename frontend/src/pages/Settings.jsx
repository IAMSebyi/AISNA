import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import {
  AVATAR_COLORS,
  AVATAR_COLOR_OPTIONS,
  getProfile,
  PREFERRED_SECTOR_OPTIONS,
  PROFILE_CHANGED_EVENT,
  resetAnalysisUsage,
  RISK_PROFILES,
  saveProfile,
  syncProfileFromBackend,
} from '../services/profileStorage';

const RISK_PROFILE_META = {
  Conservative: {
    icon: 'shield',
    description:
      'Prioritizes downside risks, regulatory concerns, and red flags. Highly critical of positive sentiment.',
  },
  Balanced: {
    icon: 'balance',
    description:
      'Weighs growth drivers and positive developments equally against risk factors and headwinds.',
  },
  Aggressive: {
    icon: 'rocket_launch',
    description:
      'Focuses on growth catalysts, market expansion, and upside momentum. De-emphasizes minor risks.',
  },
};

export default function Settings() {
  const [profile, setProfile] = useState(() => getProfile());
  const [notice, setNotice] = useState('');
  const [error, setError] = useState('');

  useEffect(() => {
    const syncLocal = () => setProfile(getProfile());
    window.addEventListener(PROFILE_CHANGED_EVENT, syncLocal);
    window.addEventListener('storage', syncLocal);
    void syncProfileFromBackend().then((synced) => {
      setProfile(synced);
    });
    return () => {
      window.removeEventListener(PROFILE_CHANGED_EVENT, syncLocal);
      window.removeEventListener('storage', syncLocal);
    };
  }, []);

  const initials =
    profile.name
      .split(/\s+/)
      .filter(Boolean)
      .slice(0, 2)
      .map((part) => part[0]?.toUpperCase())
      .join('') || 'AI';

  const avatarMeta = AVATAR_COLORS[profile.avatarColor] || AVATAR_COLORS.blue;
  const usagePercent = Math.min(
    100,
    Math.round((profile.analysesUsed / Math.max(1, profile.monthlyLimit)) * 100),
  );

  const toggleSector = (sector) => {
    setProfile((current) => {
      const exists = current.preferredSectors.includes(sector);
      const nextSectors = exists
        ? current.preferredSectors.filter((item) => item !== sector)
        : [...current.preferredSectors, sector];
      return { ...current, preferredSectors: nextSectors };
    });
  };

  const handleSubmit = (event) => {
    event.preventDefault();
    setError('');
    if (profile.email && !/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(profile.email.trim())) {
      setError('Enter a valid email address before saving.');
      return;
    }
    const savedProfile = saveProfile(profile);
    setProfile(savedProfile);
    setNotice('Profile updated and synced.');
  };

  const handleResetUsage = async () => {
    const updated = await resetAnalysisUsage();
    setProfile(updated);
    setNotice('Monthly analysis usage counter reset to 0.');
  };

  return (
    <div className="max-w-7xl mx-auto flex flex-col gap-lg w-full">
      <header className="flex flex-col lg:flex-row gap-md lg:items-end lg:justify-between pb-sm border-b border-outline-variant/20">
        <div>
          <p className="font-label-sm text-label-sm text-primary uppercase">AISNA Profile</p>
          <h1 className="font-headline-lg text-headline-lg text-on-surface mt-1">
            User Profile &amp; Settings
          </h1>
          <p className="font-body-md text-body-md text-on-surface-variant mt-2 max-w-3xl">
            Manage your analyst identity, sector coverage, risk appetite, and active subscription quota stored in SQLite.
          </p>
        </div>

        <Link
          to="/billing"
          className="inline-flex w-fit items-center gap-2 rounded-lg border border-primary/40 bg-primary/10 px-4 py-2.5 text-primary hover:bg-primary hover:text-on-primary transition-colors font-label-sm text-xs"
        >
          <span className="material-symbols-outlined text-base">workspace_premium</span>
          Billing &amp; Plans
        </Link>
      </header>

      {/* Top User Profile Identity Card */}
      <section className="glass-panel rounded-2xl p-lg flex flex-col md:flex-row md:items-center justify-between gap-md">
        <div className="flex items-center gap-md min-w-0">
          <span
            className={`inline-flex h-16 w-16 shrink-0 items-center justify-center rounded-2xl text-xl font-bold shadow-md ${avatarMeta.badgeClass}`}
          >
            {initials}
          </span>
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <h2 className="font-headline-md text-xl text-on-surface truncate">{profile.name}</h2>
              <span className="rounded-full border border-primary/35 bg-primary/10 px-2.5 py-0.5 font-data-mono text-[11px] text-primary">
                {profile.riskProfile} Risk
              </span>
              <span className="rounded-full border border-emerald-400/35 bg-emerald-400/10 px-2.5 py-0.5 font-data-mono text-[11px] text-emerald-300">
                {profile.planName} Plan
              </span>
            </div>
            <p className="font-body-md text-sm text-on-surface-variant truncate mt-0.5">
              {profile.role} · {profile.organization}
            </p>
            <p className="font-data-mono text-xs text-on-surface-variant/80 truncate mt-0.5">
              {profile.email} · Default Ticker: <span className="text-primary">{profile.defaultSymbol}</span>
            </p>
          </div>
        </div>

        <div className="flex flex-col items-start md:items-end gap-1 shrink-0">
          <span className="font-data-mono text-xs text-on-surface-variant">
            Monthly Quota ({profile.billingPeriod})
          </span>
          <span className="font-headline-md text-lg text-on-surface">
            {profile.analysesUsed} / {profile.monthlyLimit} analyses
          </span>
          <Link
            to="/billing"
            className="font-data-mono text-xs text-primary hover:underline"
          >
            Upgrade plan ({profile.analysesRemaining} left) →
          </Link>
        </div>
      </section>

      <section className="grid grid-cols-1 xl:grid-cols-12 gap-gutter">
        <form
          className="xl:col-span-7 glass-panel rounded-2xl p-lg flex flex-col gap-md"
          onSubmit={handleSubmit}
        >
          <div className="flex items-center gap-3">
            <span className="material-symbols-outlined text-primary">manage_accounts</span>
            <h2 className="font-headline-md text-headline-md text-on-surface">Analyst Profile</h2>
          </div>

          <div className="grid grid-cols-1 md:grid-cols-2 gap-md">
            <label className="flex flex-col gap-2">
              <span className="font-label-sm text-label-sm text-on-surface-variant uppercase">
                Name
              </span>
              <input
                className="rounded-lg border border-outline-variant/40 bg-surface-container-highest px-4 py-3 text-on-surface outline-none focus:border-primary"
                maxLength={60}
                onChange={(event) =>
                  setProfile((current) => ({ ...current, name: event.target.value }))
                }
                value={profile.name}
              />
            </label>

            <label className="flex flex-col gap-2">
              <span className="font-label-sm text-label-sm text-on-surface-variant uppercase">
                Email
              </span>
              <input
                type="email"
                className="rounded-lg border border-outline-variant/40 bg-surface-container-highest px-4 py-3 text-on-surface outline-none focus:border-primary"
                maxLength={120}
                onChange={(event) =>
                  setProfile((current) => ({ ...current, email: event.target.value }))
                }
                value={profile.email}
              />
            </label>

            <label className="flex flex-col gap-2">
              <span className="font-label-sm text-label-sm text-on-surface-variant uppercase">
                Role
              </span>
              <input
                className="rounded-lg border border-outline-variant/40 bg-surface-container-highest px-4 py-3 text-on-surface outline-none focus:border-primary"
                maxLength={80}
                onChange={(event) =>
                  setProfile((current) => ({ ...current, role: event.target.value }))
                }
                value={profile.role}
              />
            </label>

            <label className="flex flex-col gap-2">
              <span className="font-label-sm text-label-sm text-on-surface-variant uppercase">
                Organization
              </span>
              <input
                className="rounded-lg border border-outline-variant/40 bg-surface-container-highest px-4 py-3 text-on-surface outline-none focus:border-primary"
                maxLength={80}
                onChange={(event) =>
                  setProfile((current) => ({ ...current, organization: event.target.value }))
                }
                value={profile.organization}
              />
            </label>

            <label className="flex flex-col gap-2">
              <span className="font-label-sm text-label-sm text-on-surface-variant uppercase">
                Default Ticker
              </span>
              <input
                className="rounded-lg border border-outline-variant/40 bg-surface-container-highest px-4 py-3 font-data-mono text-on-surface uppercase outline-none focus:border-primary"
                maxLength={12}
                onChange={(event) =>
                  setProfile((current) => ({
                    ...current,
                    defaultSymbol: event.target.value.toUpperCase(),
                  }))
                }
                value={profile.defaultSymbol}
              />
            </label>

            <div className="flex flex-col gap-2">
              <span className="font-label-sm text-label-sm text-on-surface-variant uppercase">
                Avatar Color
              </span>
              <div className="flex items-center gap-2.5 pt-1">
                {AVATAR_COLOR_OPTIONS.map((option) => {
                  const isSelected = profile.avatarColor === option.id;
                  return (
                    <button
                      key={option.id}
                      type="button"
                      onClick={() =>
                        setProfile((current) => ({ ...current, avatarColor: option.id }))
                      }
                      aria-label={`Select ${option.label} avatar`}
                      title={option.label}
                      className={`h-9 w-9 rounded-lg border-2 flex items-center justify-center transition-transform cursor-pointer ${
                        isSelected
                          ? 'border-white scale-110 shadow-md'
                          : 'border-outline-variant/40 opacity-75 hover:opacity-100'
                      }`}
                    >
                      <span className={`h-5 w-5 rounded ${option.swatchClass}`} />
                    </button>
                  );
                })}
              </div>
            </div>
          </div>

          <label className="flex flex-col gap-2">
            <span className="font-label-sm text-label-sm text-on-surface-variant uppercase">
              Research Bio
            </span>
            <textarea
              className="min-h-20 w-full resize-y rounded-lg border border-outline-variant/40 bg-surface-container-highest px-4 py-3 text-sm text-on-surface outline-none focus:border-primary"
              maxLength={320}
              onChange={(event) =>
                setProfile((current) => ({ ...current, bio: event.target.value }))
              }
              value={profile.bio}
              placeholder="Summarize your investment horizon and focus sectors..."
            />
          </label>

          <div className="flex flex-col gap-2">
            <span className="font-label-sm text-label-sm text-on-surface-variant uppercase">
              Preferred Sectors
            </span>
            <div className="flex flex-wrap gap-2">
              {PREFERRED_SECTOR_OPTIONS.map((sector) => {
                const active = profile.preferredSectors.includes(sector);
                return (
                  <button
                    key={sector}
                    type="button"
                    onClick={() => toggleSector(sector)}
                    className={`rounded-lg border px-3 py-1.5 font-data-mono text-xs transition-colors cursor-pointer ${
                      active
                        ? 'border-primary/60 bg-primary/15 text-primary'
                        : 'border-outline-variant/40 text-on-surface-variant hover:text-on-surface hover:border-primary'
                    }`}
                  >
                    {sector}
                  </button>
                );
              })}
            </div>
          </div>

          <div className="flex flex-col gap-2">
            <span className="font-label-sm text-label-sm text-on-surface-variant uppercase">
              Risk Profile
            </span>
            <div className="grid grid-cols-1 sm:grid-cols-3 gap-sm">
              {RISK_PROFILES.map((riskProfile) => {
                const isSelected = profile.riskProfile === riskProfile;
                const meta = RISK_PROFILE_META[riskProfile];
                return (
                  <button
                    className={`rounded-lg border px-4 py-3 text-left flex flex-col gap-1 transition-colors cursor-pointer ${
                      isSelected
                        ? 'border-primary/60 bg-primary/10 text-primary'
                        : 'border-outline-variant/40 text-on-surface-variant hover:text-on-surface hover:border-primary'
                    }`}
                    key={riskProfile}
                    onClick={() => setProfile((current) => ({ ...current, riskProfile }))}
                    type="button"
                  >
                    <span className="flex items-center gap-2 font-label-sm text-label-sm">
                      <span className="material-symbols-outlined text-base">{meta.icon}</span>
                      {riskProfile}
                    </span>
                    <span
                      className={`font-body-md text-[11px] leading-tight ${
                        isSelected ? 'text-primary/70' : 'text-on-surface-variant/70'
                      }`}
                    >
                      {meta.description}
                    </span>
                  </button>
                );
              })}
            </div>
          </div>

          <label className="flex items-center gap-3 rounded-lg border border-outline-variant/25 bg-surface-container/50 p-3 cursor-pointer">
            <input
              type="checkbox"
              checked={Boolean(profile.notificationsEnabled)}
              onChange={(event) =>
                setProfile((current) => ({
                  ...current,
                  notificationsEnabled: event.target.checked,
                }))
              }
              className="accent-primary"
            />
            <span className="font-body-md text-sm text-on-surface">
              Receive workspace alerts when watched tickers trigger high-impact news
            </span>
          </label>

          <button
            className="inline-flex w-fit items-center justify-center gap-2 rounded-lg bg-primary px-5 py-3 text-on-primary hover:bg-primary-fixed transition-colors font-label-sm text-label-sm cursor-pointer"
            type="submit"
          >
            <span className="material-symbols-outlined text-base">save</span>
            Save Profile
          </button>

          {error && (
            <div
              role="alert"
              className="rounded-lg border border-error/40 bg-error-container/20 p-md text-error font-body-md text-sm"
            >
              {error}
            </div>
          )}

          {notice && (
            <div
              role="status"
              className="rounded-lg border border-primary/30 bg-primary/10 p-md text-primary font-body-md text-body-md"
            >
              {notice}
            </div>
          )}
        </form>

        <aside className="xl:col-span-5 flex flex-col gap-md">
          {/* Subscription & Monthly Quota Card */}
          <div className="glass-panel rounded-2xl p-lg flex flex-col gap-md">
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-3">
                <span className="material-symbols-outlined text-primary">workspace_premium</span>
                <h2 className="font-headline-md text-headline-md text-on-surface">
                  Subscription &amp; Quota
                </h2>
              </div>
              <span className="rounded-full border border-primary/40 bg-primary/15 px-2.5 py-0.5 font-data-mono text-xs text-primary font-bold">
                {profile.planName}
              </span>
            </div>

            <div className="rounded-xl border border-outline-variant/25 bg-surface-container/60 p-md flex flex-col gap-2">
              <div className="flex items-center justify-between font-data-mono text-xs">
                <span className="text-on-surface-variant">Monthly Analyses Used</span>
                <span className="text-on-surface font-bold">
                  {profile.analysesUsed} / {profile.monthlyLimit}
                </span>
              </div>
              <div className="w-full h-2.5 rounded-full bg-surface-container-highest overflow-hidden">
                <div
                  className={`h-full rounded-full transition-all ${
                    profile.analysesUsed >= profile.monthlyLimit ? 'bg-error' : 'bg-primary'
                  }`}
                  style={{ width: `${usagePercent}%` }}
                />
              </div>
              <div className="flex items-center justify-between font-data-mono text-[11px] text-on-surface-variant">
                <span>{profile.analysesRemaining} remaining this month</span>
                <span className="capitalize">{profile.billingCycle} billing</span>
              </div>
            </div>

            <div className="flex flex-wrap gap-sm">
              <Link
                to="/billing"
                className="flex-1 inline-flex items-center justify-center gap-2 rounded-lg bg-primary px-4 py-2.5 text-on-primary hover:bg-primary-fixed transition-colors font-label-sm text-xs"
              >
                <span className="material-symbols-outlined text-base">credit_card</span>
                Manage Plan &amp; Billing
              </Link>
              <button
                type="button"
                onClick={handleResetUsage}
                className="inline-flex items-center justify-center gap-1.5 rounded-lg border border-outline-variant/40 px-3 py-2.5 font-data-mono text-xs text-on-surface-variant hover:text-primary hover:border-primary transition-colors cursor-pointer"
              >
                <span className="material-symbols-outlined text-base">restart_alt</span>
                Reset Usage
              </button>
            </div>
          </div>

          {/* Analysis Preferences Card */}
          <div className="glass-panel rounded-2xl p-lg flex flex-col gap-md">
            <div className="flex items-center gap-3">
              <span className="material-symbols-outlined text-primary">security</span>
              <h2 className="font-headline-md text-headline-md text-on-surface">
                Analysis Preferences
              </h2>
            </div>
            <ul className="flex flex-col gap-2 font-body-md text-body-md text-on-surface-variant">
              <li>Use ticker symbols such as AAPL, MSFT, NVDA, or BRK.B.</li>
              <li>Choose a risk profile that matches how cautious you want the workspace to feel.</li>
              <li>Saved reports stay available in your SQLite archive and never double-charge your monthly quota.</li>
              <li>Recommendations summarize news sentiment and should be reviewed alongside your own research.</li>
            </ul>
          </div>
        </aside>
      </section>
    </div>
  );
}
