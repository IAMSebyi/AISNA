import { describe, it, expect, vi, beforeEach } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import {
  computePortfolioLedger,
  exportTransactionsCsv,
  normalizeTransaction,
} from '../../services/portfolioStorage';
import Portfolio from '../Portfolio';

describe('Portfolio Simulator ledger and UI workflows', () => {
  beforeEach(() => {
    window.localStorage.clear();
    vi.restoreAllMocks();
  });

  it('computes weighted-average realized P&L, dividends, cash flows, and CSV export accurately', () => {
    const txs = [
      normalizeTransaction({ id: '1', type: 'BUY', symbol: 'aapl', shares: 10, price: 100, date: '2026-05-01', createdAt: 1794683545119 }),
      normalizeTransaction({ id: '2', type: 'BUY', symbol: 'AAPL', shares: 10, price: 200, date: '2026-05-02' }),
      normalizeTransaction({ id: '3', type: 'SELL', symbol: 'AAPL', shares: 5, price: 220, date: '2026-05-10' }),
      normalizeTransaction({ id: '4', type: 'DIVIDEND', symbol: 'AAPL', amount: 45, date: '2026-05-15' }),
      normalizeTransaction({ id: '5', type: 'DEPOSIT', amount: 1000, date: '2026-05-20' }),
    ];

    const ledger = computePortfolioLedger(
      txs,
      { startingCash: 10000, trackCash: true },
      { AAPL: { price: 230, previous_close: 225, change: 5, change_percent: 2.22 } },
    );

    // 10k - 1k - 2k + 1.1k + 45 + 1k = 9145 cash
    expect(ledger.cashBalance).toBeCloseTo(9145, 2);
    expect(ledger.holdings).toHaveLength(1);
    expect(ledger.holdings[0].shares).toBe(15);
    expect(ledger.holdings[0].averagePrice).toBeCloseTo(150, 2);
    // Sold 5 shares at $220 vs $150 avg cost -> +$350 realized
    expect(ledger.totalRealizedPnL).toBeCloseTo(350, 2);
    expect(ledger.totalDividends).toBeCloseTo(45, 2);
    expect(ledger.totalUnrealizedPnL).toBeCloseTo(1200, 2);

    const csv = exportTransactionsCsv(txs);
    expect(csv).toContain('Date,Type,Symbol,Shares,Price,Amount,Notes');
    expect(csv).toContain('2026-05-15,DIVIDEND,AAPL,0,0,45.00');
    expect(txs[0].createdAt).toMatch(/Z$/);
  });

  it('auto-fetches live quotes via StockAutocompleteInput without manual price input and renders analytics', async () => {
    const fetchMock = vi.fn(async (url, options) => {
      if (url.startsWith('/api/v1/portfolio/transactions/bulk')) {
        return { ok: true, json: async () => ({ imported: 1, skipped: 0, transactions: [] }) };
      }
      if (url === '/api/v1/portfolio/transactions' && options?.method === 'POST') {
        const body = JSON.parse(options.body);
        return { ok: true, json: async () => body };
      }
      if (url.startsWith('/api/v1/portfolio/transactions')) {
        return { ok: true, json: async () => [] };
      }
      if (url.startsWith('/api/v1/analysis/archive')) {
        return { ok: true, json: async () => [] };
      }
      if (url.startsWith('/api/v1/stocks/search')) {
        return {
          ok: true,
          json: async () => [
            {
              symbol: 'NVDA',
              name: 'NVIDIA Corp.',
              aliases: ['Nvidia'],
              exchange: 'NASDAQ',
              sector: 'Technology',
              source: 'seed',
            },
          ],
        };
      }
      if (url.startsWith('/api/v1/stocks/market/snapshot')) {
        return {
          ok: true,
          json: async () => [{ symbol: 'NVDA', price: 145.5, change: 3.2, change_percent: 2.25 }],
        };
      }
      if (url.endsWith('/api/v1/analysis/portfolio-analytics')) {
        return {
          ok: true,
          json: async () => ({
            period: '3mo',
            benchmark: 'SPY',
            metrics: {
              total_equity_value: 1455,
              total_cost: 1455,
              cash_balance: 98545,
              total_account_value: 100000,
              day_change: 32,
              day_change_percent: 2.25,
              portfolio_beta: 1.65,
              annualized_volatility_percent: 42.1,
              sharpe_ratio: 1.35,
              max_drawdown_percent: 8.4,
              portfolio_period_return_percent: 12.5,
              benchmark_period_return_percent: 5.2,
              alpha_percent: 7.3,
              estimated_annual_dividend: 4,
              portfolio_dividend_yield_percent: 0.27,
              diversification_score: 12,
              position_hhi_score: 12,
              sector_hhi_score: 12,
              avg_pairwise_correlation: null,
            },
            assets: [
              {
                symbol: 'NVDA',
                name: 'NVIDIA Corp.',
                sector: 'Technology',
                shares: 10,
                average_price: 145.5,
                current_price: 145.5,
                previous_close: 142.3,
                day_change: 3.2,
                day_change_percent: 2.25,
                market_value: 1455,
                weight_percent: 100,
                beta: 1.65,
                dividend_yield_percent: 0.03,
                annual_dividend_per_share: 0.04,
                estimated_annual_income: 0.4,
                fifty_two_week_low: 90,
                fifty_two_week_high: 155,
              },
            ],
            sector_allocation: [
              { sector: 'Technology', market_value: 1455, weight_percent: 100, symbols: ['NVDA'] },
            ],
            performance_series: [
              { date: '2026-08-01', portfolio_value: 1300, portfolio_return_percent: 0, benchmark_return_percent: 0, benchmark_close: 540 },
              { date: '2026-09-01', portfolio_value: 1455, portfolio_return_percent: 11.92, benchmark_return_percent: 4.1, benchmark_close: 562 },
            ],
            correlations: { symbols: [], matrix: [] },
          }),
        };
      }
      throw new Error(`Unexpected fetch: ${url}`);
    });
    vi.stubGlobal('fetch', fetchMock);

    render(
      <MemoryRouter initialEntries={['/portfolio']}>
        <Portfolio />
      </MemoryRouter>,
    );

    // Search Nvidia using the shared StockAutocompleteInput
    const tickerInput = screen.getByRole('combobox', { name: 'Order ticker or company' });
    fireEvent.change(tickerInput, { target: { value: 'Nvidia' } });

    await waitFor(
      () => {
        expect(screen.getByRole('option', { name: /NVDA/i })).toBeInTheDocument();
      },
      { timeout: 1000 },
    );
    fireEvent.mouseDown(screen.getByRole('option', { name: /NVDA/i }));

    // Auto-fetched locked price renders without any manual price input box
    await waitFor(
      () => {
        expect(screen.getByText('$145.50')).toBeInTheDocument();
      },
      { timeout: 1500 },
    );
    expect(screen.queryByPlaceholderText('Price per share')).not.toBeInTheDocument();

    // Enter shares & submit buy order
    const sharesInput = screen.getByPlaceholderText('Quantity');
    fireEvent.change(sharesInput, { target: { value: '10' } });
    fireEvent.click(screen.getByRole('button', { name: /record buy/i }));

    // Analytics & single unified Diversification Score render
    await waitFor(() => {
      expect(screen.getByText('12/100')).toBeInTheDocument();
      expect(screen.getByText('Technology')).toBeInTheDocument();
    });
    expect(screen.getAllByText('Diversification Score')).toHaveLength(1);
  });
});
