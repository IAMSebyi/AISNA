import { useEffect, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import {
  getPlanMeta,
  getProfile,
  PROFILE_CHANGED_EVENT,
  resetAnalysisUsage,
  SUBSCRIPTION_PLANS,
  syncProfileFromBackend,
  upgradeSubscriptionPlan,
} from '../services/profileStorage';

const CARD_BRANDS = ['Demo card', 'Visa', 'Mastercard', 'Amex'];

export default function Billing() {
  const [searchParams, setSearchParams] = useSearchParams();
  const [profile, setProfile] = useState(() => getProfile());
  const initialCycle = searchParams.get('cycle') === 'annual' ? 'annual' : 'monthly';
  const [billingCycle, setBillingCycle] = useState(initialCycle);

  const requestedPlan = searchParams.get('plan');
  const validRequestedPlan =
    requestedPlan && SUBSCRIPTION_PLANS.some((p) => p.id === requestedPlan) ? requestedPlan : null;

  const [checkoutPlanId, setCheckoutPlanId] = useState(() =>
    validRequestedPlan && validRequestedPlan !== getProfile().planTier ? validRequestedPlan : null,
  );
  const [paymentBrand, setPaymentBrand] = useState(() => getProfile().paymentBrand || 'Demo card');
  const [paymentLast4, setPaymentLast4] = useState(() => getProfile().paymentLast4 || '0000');
  const [billingEmail, setBillingEmail] = useState(() => getProfile().email || 'analyst@aisna.io');
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [notice, setNotice] = useState('');
  const [error, setError] = useState('');

  useEffect(() => {
    const refresh = () => {
      const next = getProfile();
      setProfile(next);
    };
    window.addEventListener(PROFILE_CHANGED_EVENT, refresh);
    window.addEventListener('storage', refresh);
    void syncProfileFromBackend().then((synced) => {
      setProfile(synced);
      setPaymentBrand(synced.paymentBrand || 'Demo card');
      setPaymentLast4(synced.paymentLast4 || '0000');
      setBillingEmail(synced.email || 'analyst@aisna.io');
    });

    return () => {
      window.removeEventListener(PROFILE_CHANGED_EVENT, refresh);
      window.removeEventListener('storage', refresh);
    };
  }, []);

  const usagePercent = Math.min(
    100,
    Math.round((profile.analysesUsed / Math.max(1, profile.monthlyLimit)) * 100),
  );
  const isQuotaReached = profile.analysesUsed >= profile.monthlyLimit;

  const openCheckout = (planId) => {
    setError('');
    setNotice('');
    setPaymentBrand(profile.paymentBrand || 'Demo card');
    setPaymentLast4(profile.paymentLast4 || '0000');
    setBillingEmail(profile.email || 'analyst@aisna.io');
    setCheckoutPlanId(planId);
  };

  const closeCheckout = () => {
    setCheckoutPlanId(null);
    if (searchParams.has('plan')) {
      const nextParams = new URLSearchParams(searchParams);
      nextParams.delete('plan');
      setSearchParams(nextParams, { replace: true });
    }
  };

  const handleCheckoutSubmit = async (event) => {
    event.preventDefault();
    if (!checkoutPlanId) return;

    const cleanLast4 = paymentLast4.replace(/\D/g, '');
    if (cleanLast4.length !== 4) {
      setError('Enter 4 digits for the mock card ending.');
      return;
    }

    if (!/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(billingEmail.trim())) {
      setError('Enter a valid billing email address.');
      return;
    }

    setIsSubmitting(true);
    setError('');
    try {
      const updated = await upgradeSubscriptionPlan({
        planTier: checkoutPlanId,
        billingCycle,
        paymentBrand,
        paymentLast4: cleanLast4,
        billingEmail: billingEmail.trim(),
      });
      setProfile(updated);
      setNotice(
        `Switched to ${updated.planName} plan (${updated.monthlyLimit} analyses/month). Mock invoice recorded.`,
      );
      closeCheckout();
    } catch (err) {
      setError(err.message || 'Could not update subscription plan.');
    } finally {
      setIsSubmitting(false);
    }
  };

  const handleResetUsage = async () => {
    setError('');
    const updated = await resetAnalysisUsage();
    setProfile(updated);
    setNotice('Monthly analysis usage counter reset to 0 for demo testing.');
  };

  const selectedCheckoutPlan = checkoutPlanId ? getPlanMeta(checkoutPlanId) : null;
  const checkoutChargeUsd = selectedCheckoutPlan
    ? billingCycle === 'annual'
      ? Number((selectedCheckoutPlan.priceAnnual * 12).toFixed(2))
      : Number(selectedCheckoutPlan.priceMonthly.toFixed(2))
    : 0;

  return (
    <div className="max-w-7xl mx-auto flex flex-col gap-lg w-full">
      <header className="flex flex-col lg:flex-row gap-md lg:items-end lg:justify-between pb-sm border-b border-outline-variant/20">
        <div>
          <p className="font-label-sm text-label-sm text-primary uppercase">AISNA Subscription &amp; Quota</p>
          <h1 className="font-headline-lg text-headline-lg text-on-surface mt-1">
            Billing &amp; Plans
          </h1>
          <p className="font-body-md text-body-md text-on-surface-variant mt-2 max-w-3xl">
            Manage your monthly AI stock analysis quota, switch between Free, Normal, Pro, and Ultra plans, and review simulated billing invoices.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <Link
            to="/settings"
            className="inline-flex items-center gap-2 rounded-lg border border-outline-variant/40 bg-surface-container/60 px-4 py-2.5 text-on-surface-variant hover:text-on-surface hover:border-primary transition-colors font-label-sm text-xs"
          >
            <span className="material-symbols-outlined text-base">manage_accounts</span>
            Edit Profile
          </Link>
          <Link
            to="/analysis"
            className="inline-flex items-center gap-2 rounded-lg bg-primary px-4 py-2.5 text-on-primary hover:bg-primary-fixed transition-colors font-label-sm text-xs"
          >
            <span className="material-symbols-outlined text-base">psychology</span>
            Open Analysis
          </Link>
        </div>
      </header>

      <div
        role="note"
        aria-label="Simulated billing notice"
        className="rounded-xl border border-amber-400/40 bg-amber-500/10 p-md text-amber-200 font-body-md text-sm flex items-start gap-2"
      >
        <span className="material-symbols-outlined text-base mt-0.5">science</span>
        <span>
          <strong>Simulated billing (demo only).</strong> No payment processor is contacted, no card is
          charged, and no real card data is stored. Plans, payment methods, and invoices below exist only to
          demonstrate the monthly analysis quota.
        </span>
      </div>

      {notice && (
        <div
          role="status"
          className="rounded-xl border border-emerald-400/35 bg-emerald-500/10 p-md text-emerald-300 font-body-md text-sm flex items-center gap-2"
        >
          <span className="material-symbols-outlined text-base">check_circle</span>
          <span>{notice}</span>
        </div>
      )}

      {error && !checkoutPlanId && (
        <div
          role="alert"
          className="rounded-xl border border-error/40 bg-error-container/20 p-md text-error font-body-md text-sm flex items-center gap-2"
        >
          <span className="material-symbols-outlined text-base">error</span>
          <span>{error}</span>
        </div>
      )}

      {/* Current Plan & Usage Meter */}
      <section className="glass-panel rounded-2xl p-lg grid grid-cols-1 lg:grid-cols-12 gap-lg items-center">
        <div className="lg:col-span-7 flex flex-col gap-sm">
          <div className="flex flex-wrap items-center gap-2">
            <span className="font-label-sm text-xs text-on-surface-variant uppercase">
              Active Subscription
            </span>
            <span className="rounded-full border border-primary/40 bg-primary/15 px-3 py-0.5 font-data-mono text-xs text-primary font-bold">
              {profile.planName} Plan
            </span>
            <span className="rounded-full border border-outline-variant/30 bg-surface-container-highest px-2.5 py-0.5 font-data-mono text-[11px] text-on-surface-variant capitalize">
              {profile.billingCycle}
            </span>
          </div>

          <div className="flex items-baseline justify-between gap-4 mt-1">
            <div className="font-headline-md text-2xl text-on-surface">
              {profile.analysesUsed} / {profile.monthlyLimit}{' '}
              <span className="text-base font-normal text-on-surface-variant">
                analyses used ({profile.billingPeriod})
              </span>
            </div>
            <span
              className={`font-data-mono text-xs font-semibold ${
                isQuotaReached ? 'text-error' : 'text-emerald-300'
              }`}
            >
              {profile.analysesRemaining} remaining
            </span>
          </div>

          <div
            className="w-full h-3 rounded-full bg-surface-container-highest overflow-hidden border border-outline-variant/20"
            role="progressbar"
            aria-valuenow={profile.analysesUsed}
            aria-valuemin={0}
            aria-valuemax={profile.monthlyLimit}
          >
            <div
              className={`h-full rounded-full transition-all duration-300 ${
                isQuotaReached
                  ? 'bg-error'
                  : usagePercent >= 80
                    ? 'bg-amber-400'
                    : 'bg-primary'
              }`}
              style={{ width: `${usagePercent}%` }}
            />
          </div>

          <p className="font-data-mono text-xs text-on-surface-variant">
            {isQuotaReached
              ? 'Your monthly quota is exhausted. Upgrade your plan below or reset usage for demo testing.'
              : `Cached reports in your archive do not consume additional monthly quota.`}
          </p>
        </div>

        <div className="lg:col-span-5 rounded-xl border border-outline-variant/25 bg-surface-container/60 p-md flex flex-col gap-sm">
          <div className="flex items-center justify-between text-xs font-data-mono">
            <span className="text-on-surface-variant">Payment Method (Mock)</span>
            <span className="text-on-surface font-semibold">
              {profile.paymentBrand} •••• {profile.paymentLast4}
            </span>
          </div>
          <div className="flex items-center justify-between text-xs font-data-mono">
            <span className="text-on-surface-variant">Billing Email</span>
            <span className="text-on-surface truncate max-w-[200px]">{profile.email}</span>
          </div>
          <div className="flex items-center justify-between text-xs font-data-mono">
            <span className="text-on-surface-variant">Next Renewal</span>
            <span className="text-on-surface">
              {profile.renewsAt ? formatShortDate(profile.renewsAt) : 'No renewal (Free tier)'}
            </span>
          </div>

          <button
            type="button"
            onClick={handleResetUsage}
            className="mt-xs inline-flex items-center justify-center gap-2 rounded-lg border border-outline-variant/40 bg-surface-container-highest/60 px-3 py-2 text-on-surface-variant hover:text-primary hover:border-primary transition-colors font-data-mono text-xs cursor-pointer"
          >
            <span className="material-symbols-outlined text-base">restart_alt</span>
            Reset Monthly Usage (Demo)
          </button>
        </div>
      </section>

      {/* Plans Grid */}
      <section className="flex flex-col gap-md">
        <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-sm">
          <div>
            <h2 className="font-headline-md text-headline-md text-on-surface">
              Subscription Plans
            </h2>
            <p className="font-body-md text-sm text-on-surface-variant">
              Mock billing tiers persisted in SQLite. Choose the monthly analysis allowance you need.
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
              <article
                key={plan.id}
                className={`glass-panel rounded-2xl p-lg flex flex-col justify-between gap-md transition-all ${
                  isCurrent
                    ? 'border-emerald-400/60 shadow-lg shadow-emerald-500/10'
                    : isPopular
                      ? 'border-primary/60'
                      : ''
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
                      {isCurrent ? 'Active' : plan.badge}
                    </span>
                  </div>

                  <div className="flex items-baseline gap-1 mt-1">
                    <span className="font-headline-lg text-3xl font-bold text-on-surface">
                      ${displayPrice}
                    </span>
                    <span className="font-data-mono text-xs text-on-surface-variant">
                      / month {billingCycle === 'annual' && displayPrice > 0 ? '(billed yearly)' : ''}
                    </span>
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

                <button
                  type="button"
                  onClick={() => openCheckout(plan.id)}
                  className={`inline-flex items-center justify-center gap-2 rounded-xl px-4 py-3 font-label-sm text-xs transition-colors cursor-pointer ${
                    isCurrent
                      ? 'border border-emerald-400/40 bg-emerald-400/10 text-emerald-300 hover:bg-emerald-400/20'
                      : isPopular
                        ? 'bg-primary text-on-primary hover:bg-primary-fixed'
                        : 'border border-outline-variant/40 bg-surface-container/70 text-on-surface hover:border-primary hover:text-primary'
                  }`}
                >
                  {isCurrent ? `Switch Billing (${plan.name})` : `Select ${plan.name}`}
                </button>
              </article>
            );
          })}
        </div>
      </section>

      {/* Mock Billing Invoices */}
      <section className="glass-panel rounded-2xl p-lg flex flex-col gap-md">
        <div className="flex items-center justify-between gap-sm">
          <div className="flex items-center gap-3">
            <span className="material-symbols-outlined text-primary">receipt_long</span>
            <h2 className="font-headline-md text-headline-md text-on-surface">
              Billing History &amp; Invoices (Simulated)
            </h2>
          </div>
          <span className="font-data-mono text-xs text-on-surface-variant">
            {profile.invoices.length} invoice{profile.invoices.length === 1 ? '' : 's'}
          </span>
        </div>

        {profile.invoices.length === 0 ? (
          <div className="rounded-xl border border-outline-variant/20 bg-surface-container/50 p-md text-on-surface-variant font-body-md text-sm">
            No mock invoices yet. Upgrade or switch plans above to generate a simulated billing receipt in SQLite.
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left border-collapse">
              <thead>
                <tr className="border-b border-outline-variant/20 font-data-mono text-[11px] uppercase text-on-surface-variant">
                  <th className="py-2.5 pr-4">Invoice</th>
                  <th className="py-2.5 pr-4">Plan</th>
                  <th className="py-2.5 pr-4">Period</th>
                  <th className="py-2.5 pr-4">Payment</th>
                  <th className="py-2.5 pr-4">Amount</th>
                  <th className="py-2.5 pr-4">Status</th>
                  <th className="py-2.5">Date</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-outline-variant/15 font-data-mono text-xs">
                {profile.invoices.map((inv) => (
                  <tr key={inv.id} className="hover:bg-surface-container/40">
                    <td className="py-3 pr-4 text-primary font-semibold">{inv.id}</td>
                    <td className="py-3 pr-4 text-on-surface">{inv.planName}</td>
                    <td className="py-3 pr-4 text-on-surface-variant">{inv.periodLabel}</td>
                    <td className="py-3 pr-4 text-on-surface-variant">{inv.paymentMethod}</td>
                    <td className="py-3 pr-4 text-on-surface font-semibold">
                      ${Number(inv.amountUsd || 0).toFixed(2)}
                    </td>
                    <td className="py-3 pr-4">
                      <span className="rounded border border-emerald-400/35 bg-emerald-400/10 px-2 py-0.5 text-[10px] uppercase text-emerald-300">
                        {inv.status}
                      </span>
                    </td>
                    <td className="py-3 text-on-surface-variant">{formatShortDate(inv.issuedAt)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {/* Mock Checkout Modal */}
      {selectedCheckoutPlan && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 backdrop-blur-sm p-4 overflow-y-auto"
          role="dialog"
          aria-modal="true"
          aria-labelledby="mock-checkout-title"
          onClick={(e) => {
            if (e.target === e.currentTarget) {
              closeCheckout();
            }
          }}
        >
          <form
            onSubmit={handleCheckoutSubmit}
            className="w-full max-w-lg max-h-[calc(100vh-2rem)] overflow-y-auto rounded-2xl border border-outline-variant/30 bg-surface-container-high p-md sm:p-lg shadow-2xl flex flex-col gap-md"
          >
            <div className="flex items-start justify-between gap-md">
              <div>
                <p className="font-data-mono text-[11px] uppercase text-primary">
                  Simulated Checkout
                </p>
                <h2 id="mock-checkout-title" className="font-headline-md text-xl text-on-surface mt-0.5">
                  Activate {selectedCheckoutPlan.name} Plan
                </h2>
              </div>
              <button
                type="button"
                onClick={closeCheckout}
                aria-label="Close checkout"
                className="rounded-lg p-1 text-on-surface-variant hover:text-on-surface hover:bg-surface-variant/40 cursor-pointer shrink-0"
              >
                <span className="material-symbols-outlined">close</span>
              </button>
            </div>

            <div className="rounded-xl border border-primary/25 bg-primary/10 p-sm sm:p-md flex items-center justify-between gap-4">
              <div className="min-w-0">
                <div className="font-label-sm text-sm text-on-surface">
                  {selectedCheckoutPlan.name} ({selectedCheckoutPlan.monthlyLimit} analyses / month)
                </div>
                <div className="font-data-mono text-xs text-on-surface-variant mt-0.5 capitalize">
                  {billingCycle} billing cycle
                </div>
              </div>
              <div className="font-headline-md text-2xl text-primary font-bold shrink-0">
                ${checkoutChargeUsd.toFixed(2)}
              </div>
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-sm">
              <label className="flex flex-col gap-1.5">
                <span className="font-label-sm text-xs text-on-surface-variant uppercase">
                  Card Brand
                </span>
                <select
                  value={paymentBrand}
                  onChange={(e) => setPaymentBrand(e.target.value)}
                  className="rounded-lg border border-outline-variant/40 bg-surface-container-highest px-3 py-2.5 text-sm text-on-surface outline-none focus:border-primary"
                >
                  {CARD_BRANDS.map((brand) => (
                    <option key={brand} value={brand}>
                      {brand}
                    </option>
                  ))}
                </select>
              </label>

              <label className="flex flex-col gap-1.5">
                <span className="font-label-sm text-xs text-on-surface-variant uppercase">
                  Card Last 4 Digits
                </span>
                <input
                  type="text"
                  maxLength={4}
                  value={paymentLast4}
                  onChange={(e) => setPaymentLast4(e.target.value.replace(/\D/g, '').slice(0, 4))}
                  placeholder="0000"
                  className="rounded-lg border border-outline-variant/40 bg-surface-container-highest px-3 py-2.5 font-data-mono text-sm text-on-surface outline-none focus:border-primary"
                />
              </label>
            </div>

            <label className="flex flex-col gap-1.5">
              <span className="font-label-sm text-xs text-on-surface-variant uppercase">
                Billing Email
              </span>
              <input
                type="email"
                maxLength={120}
                value={billingEmail}
                onChange={(e) => setBillingEmail(e.target.value)}
                className="rounded-lg border border-outline-variant/40 bg-surface-container-highest px-3 py-2.5 text-sm text-on-surface outline-none focus:border-primary"
              />
            </label>

            {error && (
              <div role="alert" className="rounded-lg border border-error/40 bg-error-container/20 p-sm text-xs text-error">
                {error}
              </div>
            )}

            <p className="font-data-mono text-[11px] text-on-surface-variant">
              Demo mode: No real card is charged. Plan limits and mock receipts are saved to SQLite.
            </p>

            <div className="flex flex-wrap items-center justify-end gap-sm pt-xs">
              <button
                type="button"
                onClick={closeCheckout}
                className="rounded-lg border border-outline-variant/40 px-4 py-2.5 font-label-sm text-xs text-on-surface-variant hover:text-on-surface cursor-pointer"
              >
                Cancel
              </button>
              <button
                type="submit"
                disabled={isSubmitting}
                className="inline-flex items-center gap-2 rounded-lg bg-primary px-5 py-2.5 text-on-primary hover:bg-primary-fixed font-label-sm text-xs cursor-pointer disabled:opacity-50"
              >
                <span className="material-symbols-outlined text-base">verified</span>
                {isSubmitting ? 'Activating...' : `Confirm ${selectedCheckoutPlan.name} Plan`}
              </button>
            </div>
          </form>
        </div>
      )}
    </div>
  );
}

function formatShortDate(value) {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) {
    return value || '-';
  }
  return date.toLocaleDateString();
}
