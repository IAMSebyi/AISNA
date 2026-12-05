const PROFILE_KEY = 'aisna.profile';
const PROFILE_PENDING_SYNC_KEY = 'aisna.profile.pendingSync';
const PROFILE_CHANGED_EVENT = 'aisna:profile-changed';
const PROFILE_API_BASE = '/api/v1/profile';

const RISK_PROFILES = ['Conservative', 'Balanced', 'Aggressive'];

const SUBSCRIPTION_PLANS = [
  {
    id: 'free',
    name: 'Free',
    monthlyLimit: 1,
    priceMonthly: 0,
    priceAnnual: 0,
    badge: 'Starter',
    description: 'Essential ticker lookup and 1 monthly AI deep-dive report.',
    features: [
      '1 AI stock analysis / month',
      'Live quote & chart sentiment markers',
      'Basic portfolio paper ledger',
      'Standard watchlist favorites',
    ],
  },
  {
    id: 'normal',
    name: 'Normal',
    monthlyLimit: 5,
    priceMonthly: 9,
    priceAnnual: 7,
    badge: 'Standard',
    description: 'For active retail investors tracking a core watchlist every week.',
    features: [
      '5 AI stock analyses / month',
      'Risk-profile tuned news synthesis',
      'Wall Street analyst target blending',
      'Cloud-synced analysis archive',
    ],
  },
  {
    id: 'pro',
    name: 'Pro',
    monthlyLimit: 50,
    priceMonthly: 29,
    priceAnnual: 24,
    badge: 'Most Popular',
    description: 'Full quant research terminal with portfolio simulation & AI advisory.',
    features: [
      '50 AI stock analyses / month',
      'Full AI Portfolio Advisor & Beta stress test',
      'Time-decay importance weighting & sync',
      'Priority stock screener discovery',
    ],
  },
  {
    id: 'ultra',
    name: 'Ultra',
    monthlyLimit: 200,
    priceMonthly: 79,
    priceAnnual: 65,
    badge: 'Institutional',
    description: 'High-volume research desk quota with maximum monthly AI capacity.',
    features: [
      '200 AI stock analyses / month',
      'Multi-sector coverage & custom desk profile',
      'Unlimited saved reports & CSV exports',
      'Priority news cache refresh',
    ],
  },
];

const PLAN_BY_ID = Object.fromEntries(SUBSCRIPTION_PLANS.map((plan) => [plan.id, plan]));

const AVATAR_COLORS = {
  blue: {
    id: 'blue',
    label: 'Cobalt Blue',
    badgeClass: 'bg-primary text-on-primary',
    swatchClass: 'bg-[#adc6ff]',
    borderClass: 'border-primary/60',
  },
  emerald: {
    id: 'emerald',
    label: 'Emerald Green',
    badgeClass: 'bg-emerald-400 text-slate-950',
    swatchClass: 'bg-emerald-400',
    borderClass: 'border-emerald-400/60',
  },
  violet: {
    id: 'violet',
    label: 'Indigo Violet',
    badgeClass: 'bg-violet-400 text-slate-950',
    swatchClass: 'bg-violet-400',
    borderClass: 'border-violet-400/60',
  },
  amber: {
    id: 'amber',
    label: 'Amber Gold',
    badgeClass: 'bg-amber-300 text-slate-950',
    swatchClass: 'bg-amber-300',
    borderClass: 'border-amber-300/60',
  },
};

const AVATAR_COLOR_OPTIONS = Object.values(AVATAR_COLORS);

const PREFERRED_SECTOR_OPTIONS = [
  'Technology',
  'Healthcare',
  'Financial Services',
  'Consumer Cyclical',
  'Energy',
  'Industrials',
  'Communication Services',
];

export function getCurrentBillingPeriod() {
  return new Date().toISOString().slice(0, 7);
}

export function getPlanMeta(planTier) {
  const key = String(planTier || '').toLowerCase();
  return PLAN_BY_ID[key] || PLAN_BY_ID.free;
}

const DEFAULT_PROFILE = {
  name: 'Stock Analyst',
  role: 'Research analyst',
  riskProfile: 'Balanced',
  email: 'analyst@aisna.io',
  organization: 'Independent Research',
  bio: 'Retail equity researcher focusing on AI-driven sentiment & valuation signals.',
  avatarColor: 'blue',
  defaultSymbol: 'AAPL',
  preferredSectors: ['Technology', 'Financial Services'],
  notificationsEnabled: true,
  planTier: 'free',
  planName: 'Free',
  billingCycle: 'monthly',
  monthlyLimit: 1,
  analysesUsed: 0,
  analysesRemaining: 1,
  billingPeriod: getCurrentBillingPeriod(),
  paymentBrand: 'Demo card',
  paymentLast4: '0000',
  renewsAt: '',
  invoices: [],
};

function readRawStoredProfile() {
  try {
    const storedValue = window.localStorage.getItem(PROFILE_KEY);
    if (!storedValue) return {};
    const parsed = JSON.parse(storedValue);
    return parsed && typeof parsed === 'object' ? parsed : {};
  } catch {
    return {};
  }
}

function writeProfileLocal(normalizedProfile) {
  window.localStorage.setItem(PROFILE_KEY, JSON.stringify(normalizedProfile));
  window.dispatchEvent(new Event(PROFILE_CHANGED_EVENT));
  return normalizedProfile;
}

export function getProfile() {
  try {
    const parsedValue = readRawStoredProfile();
    return normalizeProfile({ ...DEFAULT_PROFILE, ...parsedValue });
  } catch {
    return normalizeProfile(DEFAULT_PROFILE);
  }
}

export function saveProfile(profile) {
  const current = getProfile();
  const normalizedProfile = normalizeProfile({ ...current, ...profile });
  writeProfileLocal(normalizedProfile);
  window.localStorage.setItem(PROFILE_PENDING_SYNC_KEY, '1');
  void persistProfileToBackend(normalizedProfile);
  return normalizedProfile;
}

export function canRunAnalysis(profile = getProfile()) {
  const normalized = normalizeProfile(profile);
  return normalized.analysesUsed < normalized.monthlyLimit;
}

export function consumeLocalAnalysisQuota() {
  const current = getProfile();
  const next = normalizeProfile({
    ...current,
    analysesUsed: current.analysesUsed + 1,
    billingPeriod: getCurrentBillingPeriod(),
  });
  return writeProfileLocal(next);
}

export async function upgradeSubscriptionPlan({
  planTier,
  billingCycle = 'monthly',
  paymentBrand = 'Demo card',
  paymentLast4 = '0000',
  billingEmail,
}) {
  const current = getProfile();
  const planMeta = getPlanMeta(planTier);
  const cleanCycle = billingCycle === 'annual' ? 'annual' : 'monthly';
  const cleanBrand = String(paymentBrand || 'Demo card').trim() || 'Demo card';
  const cleanLast4 = String(paymentLast4 || '0000').replace(/\D/g, '').slice(-4).padStart(4, '0');
  const period = getCurrentBillingPeriod();
  const amountUsd =
    cleanCycle === 'annual'
      ? Number((planMeta.priceAnnual * 12).toFixed(2))
      : Number(planMeta.priceMonthly.toFixed(2));
  const nextEmail = String(billingEmail || current.email || DEFAULT_PROFILE.email).trim() || DEFAULT_PROFILE.email;
  const renewalDate =
    planMeta.id === 'free'
      ? ''
      : new Date(Date.now() + (cleanCycle === 'annual' ? 365 : 30) * 86400000).toISOString();

  const mockInvoice = {
    id: `INV-${Date.now().toString(36).toUpperCase()}`,
    planTier: planMeta.id,
    planName: planMeta.name,
    billingCycle: cleanCycle,
    amountUsd,
    status: 'paid',
    paymentMethod: `${cleanBrand} •••• ${cleanLast4}`,
    issuedAt: new Date().toISOString(),
    periodLabel: `${period} (${cleanCycle === 'annual' ? 'Annual' : 'Monthly'})`,
  };

  const localUpdated = normalizeProfile({
    ...current,
    email: nextEmail,
    planTier: planMeta.id,
    planName: planMeta.name,
    billingCycle: cleanCycle,
    monthlyLimit: planMeta.monthlyLimit,
    paymentBrand: cleanBrand,
    paymentLast4: cleanLast4,
    renewsAt: renewalDate,
    invoices: [mockInvoice, ...(Array.isArray(current.invoices) ? current.invoices : [])].slice(0, 20),
  });
  writeProfileLocal(localUpdated);

  try {
    const response = await fetch(`${PROFILE_API_BASE}/subscription`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        planTier: planMeta.id,
        billingCycle: cleanCycle,
        paymentBrand: cleanBrand,
        paymentLast4: cleanLast4,
        billingEmail: nextEmail,
      }),
    });
    if (response.ok) {
      const serverProfile = await response.json();
      window.localStorage.removeItem(PROFILE_PENDING_SYNC_KEY);
      return writeProfileLocal(normalizeProfile(serverProfile));
    }
  } catch {
    // Offline fallback keeps local subscription update immediately active.
  }

  return localUpdated;
}

export async function resetAnalysisUsage() {
  const current = getProfile();
  const localReset = normalizeProfile({
    ...current,
    analysesUsed: 0,
    billingPeriod: getCurrentBillingPeriod(),
  });
  writeProfileLocal(localReset);

  try {
    const response = await fetch(`${PROFILE_API_BASE}/usage/reset`, {
      method: 'POST',
    });
    if (response.ok) {
      const serverProfile = await response.json();
      return writeProfileLocal(normalizeProfile(serverProfile));
    }
  } catch {
    // Keep local reset when backend is unreachable.
  }

  return localReset;
}

export async function syncProfileFromBackend() {
  try {
    const pendingSync = window.localStorage.getItem(PROFILE_PENDING_SYNC_KEY) === '1';
    if (pendingSync) {
      const localProfile = getProfile();
      const putResp = await fetch(PROFILE_API_BASE, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(buildProfilePayload(localProfile)),
      });
      if (putResp.ok) {
        const synced = normalizeProfile(await putResp.json());
        window.localStorage.removeItem(PROFILE_PENDING_SYNC_KEY);
        return writeProfileLocalIfChanged(synced);
      }
      return localProfile;
    }

    const response = await fetch(PROFILE_API_BASE);
    if (!response.ok) {
      return getProfile();
    }
    const serverData = await response.json();
    const normalized = normalizeProfile(serverData);
    return writeProfileLocalIfChanged(normalized);
  } catch {
    return getProfile();
  }
}

async function persistProfileToBackend(profile) {
  try {
    const response = await fetch(PROFILE_API_BASE, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(buildProfilePayload(profile)),
    });
    if (response.ok) {
      const serverProfile = normalizeProfile(await response.json());
      window.localStorage.removeItem(PROFILE_PENDING_SYNC_KEY);
      writeProfileLocalIfChanged(serverProfile);
    }
  } catch {
    // Pending sync flag remains set for next syncProfileFromBackend().
  }
}

function buildProfilePayload(profile) {
  return {
    name: profile.name,
    email: profile.email,
    role: profile.role,
    organization: profile.organization,
    bio: profile.bio,
    riskProfile: profile.riskProfile,
    avatarColor: profile.avatarColor,
    defaultSymbol: profile.defaultSymbol,
    preferredSectors: profile.preferredSectors,
    notificationsEnabled: profile.notificationsEnabled,
    planTier: profile.planTier,
    billingCycle: profile.billingCycle,
    paymentBrand: profile.paymentBrand,
    paymentLast4: profile.paymentLast4,
  };
}

function writeProfileLocalIfChanged(profile) {
  const nextSerialized = JSON.stringify(profile);
  if (window.localStorage.getItem(PROFILE_KEY) !== nextSerialized) {
    window.localStorage.setItem(PROFILE_KEY, nextSerialized);
    window.dispatchEvent(new Event(PROFILE_CHANGED_EVENT));
  }
  return profile;
}

function normalizeProfile(profile) {
  const name = String(profile?.name || DEFAULT_PROFILE.name).trim().slice(0, 60);
  const role = String(profile?.role || DEFAULT_PROFILE.role).trim().slice(0, 80);
  const email = String(profile?.email || DEFAULT_PROFILE.email).trim().slice(0, 120);
  const organization = String(profile?.organization ?? DEFAULT_PROFILE.organization).trim().slice(0, 80);
  const bio = String(profile?.bio ?? DEFAULT_PROFILE.bio).trim().slice(0, 320);
  const riskProfile = RISK_PROFILES.includes(profile?.riskProfile)
    ? profile.riskProfile
    : DEFAULT_PROFILE.riskProfile;
  const avatarColor = Object.prototype.hasOwnProperty.call(AVATAR_COLORS, profile?.avatarColor)
    ? profile.avatarColor
    : DEFAULT_PROFILE.avatarColor;
  const rawSymbol = String(profile?.defaultSymbol || DEFAULT_PROFILE.defaultSymbol)
    .trim()
    .toUpperCase()
    .replace(/[^A-Z0-9.-]/g, '')
    .slice(0, 12);
  const defaultSymbol = rawSymbol || DEFAULT_PROFILE.defaultSymbol;
  const preferredSectors = Array.isArray(profile?.preferredSectors)
    ? Array.from(new Set(profile.preferredSectors.map((item) => String(item || '').trim()).filter(Boolean))).slice(0, 12)
    : [...DEFAULT_PROFILE.preferredSectors];
  const notificationsEnabled =
    typeof profile?.notificationsEnabled === 'boolean'
      ? profile.notificationsEnabled
      : DEFAULT_PROFILE.notificationsEnabled;

  const planMeta = getPlanMeta(profile?.planTier);
  const billingCycle = profile?.billingCycle === 'annual' ? 'annual' : 'monthly';
  const currentPeriod = getCurrentBillingPeriod();
  const storedPeriod = String(profile?.billingPeriod || currentPeriod).trim();
  const isSamePeriod = storedPeriod === currentPeriod;
  const rawUsed = Number(profile?.analysesUsed);
  const analysesUsed = isSamePeriod && Number.isFinite(rawUsed) && rawUsed >= 0 ? Math.floor(rawUsed) : 0;
  const monthlyLimit = planMeta.monthlyLimit;
  const analysesRemaining = Math.max(0, monthlyLimit - analysesUsed);
  const paymentBrand = String(profile?.paymentBrand || DEFAULT_PROFILE.paymentBrand).trim().slice(0, 32) || 'Demo card';
  const rawLast4 = String(profile?.paymentLast4 || DEFAULT_PROFILE.paymentLast4).replace(/\D/g, '').slice(-4);
  const paymentLast4 = rawLast4.length === 4 ? rawLast4 : DEFAULT_PROFILE.paymentLast4;
  const renewsAt = String(profile?.renewsAt || '').trim();
  const invoices = Array.isArray(profile?.invoices) ? profile.invoices : [];

  return {
    name: name || DEFAULT_PROFILE.name,
    role: role || DEFAULT_PROFILE.role,
    email: email || DEFAULT_PROFILE.email,
    organization: organization || DEFAULT_PROFILE.organization,
    bio,
    riskProfile,
    avatarColor,
    defaultSymbol,
    preferredSectors,
    notificationsEnabled,
    planTier: planMeta.id,
    planName: planMeta.name,
    billingCycle,
    monthlyLimit,
    analysesUsed,
    analysesRemaining,
    billingPeriod: currentPeriod,
    paymentBrand,
    paymentLast4,
    renewsAt,
    invoices,
  };
}

export {
  AVATAR_COLORS,
  AVATAR_COLOR_OPTIONS,
  DEFAULT_PROFILE,
  PREFERRED_SECTOR_OPTIONS,
  PROFILE_CHANGED_EVENT,
  RISK_PROFILES,
  SUBSCRIPTION_PLANS,
};
