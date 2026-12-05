import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import Analysis from '../Analysis';
import Terminal from '../Terminal';

vi.mock('../../components/StockChart', () => ({
  default: ({ symbol }) => <div data-testid="mock-stock-chart">{symbol}</div>,
}));

describe('Fallback placeholder article handling (F6)', () => {
  beforeEach(() => {
    window.localStorage.clear();
    vi.restoreAllMocks();
    Element.prototype.scrollIntoView = vi.fn();
  });

  it('disables Analyze News button when fetched news is a fallback placeholder', async () => {
    const fallbackArticle = {
      source: 'Alpha Vantage Fallback',
      time: '',
      title: 'AAPL news temporarily unavailable',
      sentiment: 'Neutral',
      sentiment_score: null,
      relevance_score: null,
      overall_sentiment: 'Neutral',
      category: 'Fallback',
      url: '',
      published_at: '',
      description: 'No external news feed was returned for this ticker.',
      content: 'No external news feed was returned for this ticker.',
      fallback: true,
    };

    const fetchMock = vi.fn(async (url, options) => {
      if (url.startsWith('/api/v1/analysis/archive/bulk') && options?.method === 'POST') {
        return { ok: true, json: async () => ({ imported: 0, skipped: 0, records: [] }) };
      }
      if (url.startsWith('/api/v1/analysis/archive') && !options?.method) {
        return { ok: true, json: async () => [] };
      }
      if (url === '/api/v1/stocks/AAPL/news?limit=5&include_importance=true') {
        return { ok: true, json: async () => [fallbackArticle] };
      }
      throw new Error(`Unexpected fetch: ${url} (${options?.method || 'GET'})`);
    });
    vi.stubGlobal('fetch', fetchMock);

    render(
      <MemoryRouter>
        <Analysis />
      </MemoryRouter>,
    );

    const analyzeButton = screen.getByRole('button', { name: /analyze news/i });
    expect(analyzeButton).toBeEnabled();

    fireEvent.click(screen.getByRole('button', { name: /search/i }));

    await waitFor(() => {
      expect(
        screen.getByText(/fallback placeholder is shown and analysis is disabled/i),
      ).toBeInTheDocument();
    });

    expect(screen.getByRole('button', { name: /analyze news/i })).toBeDisabled();
    expect(
      fetchMock.mock.calls.some(([url]) => url === '/api/v1/analysis/news-report'),
    ).toBe(false);
  });

  it('skips fallback placeholder articles flagged with fallback: true on Terminal', async () => {
    const fetchMock = vi.fn(async (url) => {
      if (url.startsWith('/api/v1/analysis/archive')) {
        return { ok: true, json: async () => [] };
      }
      if (url.includes('/news')) {
        return {
          ok: true,
          json: async () => [
            {
              source: 'Custom Fallback Provider',
              title: 'Placeholder headline',
              description: 'No external news feed was returned for this ticker.',
              content: 'No external news feed was returned for this ticker.',
              fallback: true,
            },
          ],
        };
      }
      throw new Error(`Unexpected fetch: ${url}`);
    });
    vi.stubGlobal('fetch', fetchMock);

    render(
      <MemoryRouter>
        <Terminal />
      </MemoryRouter>,
    );

    await waitFor(() => {
      expect(screen.getByText('No recent financial articles found.')).toBeInTheDocument();
    });

    expect(screen.queryByRole('link', { name: /^Analyze /i })).not.toBeInTheDocument();
  });
});
