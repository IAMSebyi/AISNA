import { describe, it, expect, vi, beforeEach } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';
import Landing from '../Landing';
import Billing from '../Billing';
import Settings from '../Settings';
import Analysis from '../Analysis';
import TopNavBar from '../../components/TopNavBar';

vi.mock('../../components/StockChart', () => ({
  default: ({ symbol }) => <div data-testid="mock-stock-chart">{symbol}</div>,
}));

function LocationSpy() {
  const location = useLocation();
  return <div data-testid="location-spy">{`${location.pathname}${location.search}`}</div>;
}

function buildBackendProfile(overrides = {}) {
  return {
    id: 'default',
    name: 'Stock Analyst',
    email: 'analyst@aisna.io',
    role: 'Research analyst',
    organization: 'Independent Research',
    bio: 'Retail equity researcher focusing on AI-driven sentiment & valuation signals.',
    riskProfile: 'Balanced',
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
    billingPeriod: new Date().toISOString().slice(0, 7),
    paymentBrand: 'Demo card',
    paymentLast4: '0000',
    renewsAt: '',
    updatedAt: new Date().toISOString(),
    invoices: [],
    ...overrides,
  };
}

describe('Landing page, Mock Billing, Extended Profile & Plan Quotas', () => {
  beforeEach(() => {
    window.localStorage.clear();
    vi.restoreAllMocks();
    Element.prototype.scrollIntoView = vi.fn();
  });

  it('renders Landing page hero, interactive preview, and 4 plan tiers with annual toggle', async () => {
    const fetchMock = vi.fn(async (url) => {
      if (url === '/api/v1/profile') {
        return { ok: true, json: async () => buildBackendProfile() };
      }
      throw new Error(`Unexpected fetch: ${url}`);
    });
    vi.stubGlobal('fetch', fetchMock);

    render(
      <MemoryRouter initialEntries={['/']}>
        <Routes>
          <Route path="/" element={<Landing />} />
          <Route path="/analysis" element={<LocationSpy />} />
        </Routes>
      </MemoryRouter>,
    );

    expect(
      screen.getByRole('heading', { name: /turn breaking financial news into/i }),
    ).toBeInTheDocument();

    // All 4 quota tiers render
    expect(screen.getByText('1 analysis / month')).toBeInTheDocument();
    expect(screen.getByText('5 analyses / month')).toBeInTheDocument();
    expect(screen.getByText('50 analyses / month')).toBeInTheDocument();
    expect(screen.getByText('200 analyses / month')).toBeInTheDocument();

    // Switch preview scenario from NVDA to JPM
    fireEvent.click(screen.getByRole('button', { name: 'JPM' }));
    expect(screen.getByText(/JPMorgan Chase & Co./i)).toBeInTheDocument();

    // Annual pricing toggle
    expect(screen.getByText('$29')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /annual/i }));
    expect(screen.getByText('$24')).toBeInTheDocument();
    expect(screen.getByText('$65')).toBeInTheDocument();

    // Quick ticker search navigates to /analysis?symbol=MSFT
    const input = screen.getByRole('combobox', { name: 'Landing ticker or company search' });
    fireEvent.change(input, { target: { value: 'MSFT' } });
    fireEvent.click(screen.getByRole('button', { name: /analyze ticker/i }));

    await waitFor(() => {
      expect(screen.getByTestId('location-spy')).toHaveTextContent('/analysis?symbol=MSFT');
    });
  });

  it('supports mock subscription checkout, invoice creation, and demo usage reset on Billing page', async () => {
    let serverProfile = buildBackendProfile({ analysesUsed: 1, analysesRemaining: 0 });

    const fetchMock = vi.fn(async (url, options) => {
      if (url === '/api/v1/profile' && !options?.method) {
        return { ok: true, json: async () => serverProfile };
      }
      if (url === '/api/v1/profile/subscription' && options?.method === 'POST') {
        const body = JSON.parse(options.body);
        expect(body.planTier).toBe('pro');
        expect(body.paymentLast4).toBe('9911');
        serverProfile = buildBackendProfile({
          planTier: 'pro',
          planName: 'Pro',
          billingCycle: body.billingCycle,
          monthlyLimit: 50,
          analysesUsed: 1,
          analysesRemaining: 49,
          paymentBrand: body.paymentBrand,
          paymentLast4: body.paymentLast4,
          email: body.billingEmail,
          renewsAt: '2026-12-15T00:00:00Z',
          invoices: [
            {
              id: 'INV-MOCK01',
              planTier: 'pro',
              planName: 'Pro',
              billingCycle: body.billingCycle,
              amountUsd: 29.0,
              status: 'paid',
              paymentMethod: `${body.paymentBrand} •••• ${body.paymentLast4}`,
              issuedAt: '2026-11-15T03:00:00Z',
              periodLabel: '2026-11 (Monthly)',
            },
          ],
        });
        return { ok: true, json: async () => serverProfile };
      }
      if (url === '/api/v1/profile/usage/reset' && options?.method === 'POST') {
        serverProfile = {
          ...serverProfile,
          analysesUsed: 0,
          analysesRemaining: serverProfile.monthlyLimit,
        };
        return { ok: true, json: async () => serverProfile };
      }
      throw new Error(`Unexpected fetch: ${url}`);
    });
    vi.stubGlobal('fetch', fetchMock);

    render(
      <MemoryRouter initialEntries={['/billing']}>
        <TopNavBar />
        <Billing />
      </MemoryRouter>,
    );

    await waitFor(() => {
      expect(screen.getByText(/1 \/ 1/i)).toBeInTheDocument();
    });

    // Billing is clearly marked as simulated and defaults to a neutral demo card
    expect(screen.getByRole('note', { name: /simulated billing notice/i })).toHaveTextContent(
      /no card is\s+charged/i,
    );
    expect(
      screen.getByRole('heading', { name: /billing history & invoices \(simulated\)/i }),
    ).toBeInTheDocument();
    expect(screen.queryByText(/4242/)).not.toBeInTheDocument();

    // Open Pro checkout modal
    fireEvent.click(screen.getByRole('button', { name: /select pro/i }));
    expect(screen.getByRole('dialog')).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText(/card brand/i), {
      target: { value: 'Mastercard' },
    });
    fireEvent.change(screen.getByLabelText(/card last 4 digits/i), {
      target: { value: '9911' },
    });
    fireEvent.click(screen.getByRole('button', { name: /confirm pro plan/i }));

    await waitFor(() => {
      expect(screen.getByRole('status')).toHaveTextContent(/switched to pro plan/i);
    });
    expect(screen.getByText(/1 \/ 50/i)).toBeInTheDocument();
    expect(screen.getByText('INV-MOCK01')).toBeInTheDocument();
    expect(screen.getAllByText('Mastercard •••• 9911').length).toBeGreaterThanOrEqual(1);

    // Reset demo usage
    fireEvent.click(screen.getByRole('button', { name: /reset monthly usage \(demo\)/i }));
    await waitFor(() => {
      expect(screen.getByText(/0 \/ 50/i)).toBeInTheDocument();
    });
  });

  it('persists extended user profile fields to backend on Settings page', async () => {
    let savedPayload = null;
    const fetchMock = vi.fn(async (url, options) => {
      if (url === '/api/v1/profile' && !options?.method) {
        return { ok: true, json: async () => buildBackendProfile() };
      }
      if (url === '/api/v1/profile' && options?.method === 'PUT') {
        savedPayload = JSON.parse(options.body);
        return {
          ok: true,
          json: async () => buildBackendProfile(savedPayload),
        };
      }
      throw new Error(`Unexpected fetch: ${url}`);
    });
    vi.stubGlobal('fetch', fetchMock);

    render(
      <MemoryRouter initialEntries={['/settings']}>
        <Settings />
      </MemoryRouter>,
    );

    await waitFor(() => {
      expect(screen.getByDisplayValue('analyst@aisna.io')).toBeInTheDocument();
    });

    fireEvent.change(screen.getByLabelText(/^name$/i), { target: { value: 'Elena Quant' } });
    fireEvent.change(screen.getByLabelText(/^email$/i), { target: { value: 'elena@quantdesk.io' } });
    fireEvent.change(screen.getByLabelText(/^organization$/i), { target: { value: 'Quant Desk' } });
    fireEvent.change(screen.getByLabelText(/default ticker/i), { target: { value: 'nvda' } });
    fireEvent.click(screen.getByRole('button', { name: /select emerald green avatar/i }));
    fireEvent.click(screen.getByRole('button', { name: 'Healthcare' }));
    fireEvent.click(screen.getByRole('button', { name: /aggressive/i }));
    fireEvent.click(screen.getByRole('button', { name: /save profile/i }));

    await waitFor(() => {
      expect(savedPayload).not.toBeNull();
    });
    expect(savedPayload).toMatchObject({
      name: 'Elena Quant',
      email: 'elena@quantdesk.io',
      organization: 'Quant Desk',
      defaultSymbol: 'NVDA',
      avatarColor: 'emerald',
      riskProfile: 'Aggressive',
    });
    expect(savedPayload.preferredSectors).toContain('Healthcare');
    expect(screen.getByRole('status')).toHaveTextContent(/profile updated/i);
  });

  it('enforces monthly plan analysis limits in Analysis page', async () => {
    window.localStorage.setItem(
      'aisna.profile',
      JSON.stringify({
        name: 'Stock Analyst',
        role: 'Research analyst',
        riskProfile: 'Balanced',
        planTier: 'free',
        analysesUsed: 1,
        billingPeriod: new Date().toISOString().slice(0, 7),
      }),
    );

    const fetchMock = vi.fn(async (url, options) => {
      if (url.startsWith('/api/v1/analysis/archive') && !options?.method) {
        return { ok: true, json: async () => [] };
      }
      throw new Error(`Unexpected fetch: ${url}`);
    });
    vi.stubGlobal('fetch', fetchMock);

    render(
      <MemoryRouter initialEntries={['/analysis']}>
        <Analysis />
      </MemoryRouter>,
    );

    expect(screen.getByText(/1\/1 analyses used this month/i)).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: /analyze news/i }));

    await waitFor(() => {
      expect(
        screen.getByText(/monthly analysis limit reached \(1\/1 on Free plan\)/i),
      ).toBeInTheDocument();
    });
    expect(fetchMock).not.toHaveBeenCalledWith(
      '/api/v1/analysis/news-report',
      expect.anything(),
    );
  });
});
