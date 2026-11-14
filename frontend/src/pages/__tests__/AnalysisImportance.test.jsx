import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import Analysis from '../Analysis'
import { fetchStockNews, syncStockNews } from '../../services/stocksApi'

vi.mock('../../components/StockChart', () => ({
  default: ({ symbol }) => <div data-testid="mock-stock-chart">{symbol}</div>,
}))

describe('Analysis page importance & sync wiring', () => {
  beforeEach(() => {
    window.localStorage.clear()
    vi.restoreAllMocks()
    Element.prototype.scrollIntoView = vi.fn()
  })

  it('requests include_importance=true via fetchStockNews and posts syncStockNews payload', async () => {
    const fetchMock = vi.fn(async (url, options) => {
      if (url.includes('/api/v1/stocks/NVDA/news')) {
        return { ok: true, json: async () => [] }
      }
      if (url.includes('/api/v1/stocks/sync') && options?.method === 'POST') {
        return {
          ok: true,
          json: async () => ({
            symbols_processed: 1,
            new_articles_inserted: 2,
            articles_classified: 2,
            pruned_archived: 1,
            pruned_deleted: 0,
            outcomes: [],
          }),
        }
      }
      throw new Error(`Unexpected fetch: ${url}`)
    })
    vi.stubGlobal('fetch', fetchMock)

    await fetchStockNews('nvda', 5, { includeImportance: true })
    expect(fetchMock).toHaveBeenCalledWith('/api/v1/stocks/NVDA/news?limit=5&include_importance=true')

    const syncResult = await syncStockNews(['nvda'], 5)
    expect(syncResult.articles_classified).toBe(2)
    expect(fetchMock).toHaveBeenCalledWith(
      '/api/v1/stocks/sync?limit=5',
      expect.objectContaining({
        method: 'POST',
        body: JSON.stringify({ symbols: ['NVDA'] }),
      }),
    )
  })

  it('renders importance badges and forwards effective_weight/importance_tier to /news-report', async () => {
    const fetchedNews = [
      {
        title: 'Apple unveils multi-year AI silicon roadmap',
        source: 'Reuters',
        url: 'https://example.com/aapl-ai',
        published_at: '2026-11-12',
        description: 'Apple announced strategic custom silicon investments for AI services.',
        content: 'Apple announced strategic custom silicon investments for AI services across devices.',
        sentiment: 'Bullish',
        sentiment_score: 0.61,
        relevance_score: 0.94,
        category: 'Technology',
        importance_tier: 'structural',
        importance_score: 0.92,
        effective_weight: 0.88,
        importance_reason: 'Strategic multi-year platform investment.',
      },
    ]

    let capturedAnalysisPayload = null
    const fetchMock = vi.fn(async (url, options) => {
      if (url.startsWith('/api/v1/analysis/archive/bulk') && options?.method === 'POST') {
        return { ok: true, json: async () => ({ imported: 0, skipped: 0, records: [] }) }
      }
      if (url.startsWith('/api/v1/analysis/archive') && !options?.method) {
        return { ok: true, json: async () => [] }
      }
      if (url === '/api/v1/analysis/archive' && options?.method === 'POST') {
        return { ok: true, json: async () => JSON.parse(options.body) }
      }
      if (url === '/api/v1/stocks/AAPL/news?limit=5&include_importance=true') {
        return { ok: true, json: async () => fetchedNews }
      }
      if (url === '/api/v1/stocks/sync?limit=5' && options?.method === 'POST') {
        return {
          ok: true,
          json: async () => ({
            symbols_processed: 1,
            new_articles_inserted: 1,
            articles_classified: 1,
            pruned_archived: 2,
            pruned_deleted: 0,
            outcomes: [
              {
                symbol: 'AAPL',
                status: 'ok',
                provider: 'alpha_vantage',
                fetched_count: 1,
                new_articles_inserted: 1,
                articles_classified: 1,
                skipped_irrelevant: 0,
              },
            ],
          }),
        }
      }
      if (url === '/api/v1/analysis/news-report' && options?.method === 'POST') {
        capturedAnalysisPayload = JSON.parse(options.body)
        return {
          ok: true,
          json: async () => ({
            summary: {
              symbol: 'AAPL',
              short_summary: 'Apple announced strategic AI silicon investments.',
              detailed_summary: 'Apple announced strategic custom silicon investments for AI services.',
              key_points: ['Custom AI silicon roadmap'],
              risks: ['Execution timeline risk'],
              source_count: 1,
              citations: [
                {
                  article_index: 1,
                  title: fetchedNews[0].title,
                  url: fetchedNews[0].url,
                },
              ],
            },
            sentiment: {
              symbol: 'AAPL',
              overall_sentiment: 'positive',
              confidence: 0.85,
              source_count: 1,
              positive_count: 1,
              negative_count: 0,
              neutral_count: 0,
              key_drivers: ['Custom AI silicon investments'],
              article_sentiments: [
                {
                  article_index: 1,
                  title: fetchedNews[0].title,
                  sentiment: 'positive',
                  confidence: 0.85,
                  reason: 'Long-term product catalyst.',
                },
              ],
            },
            recommendation: {
              action: 'Buy',
              confidence: 0.72,
              score: 0.74,
              reasoning: 'Positive structural catalyst.',
              factors: ['Importance-weighted sentiment balance: 1.0.'],
            },
          }),
        }
      }
      throw new Error(`Unexpected fetch: ${url} (${options?.method || 'GET'})`)
    })
    vi.stubGlobal('fetch', fetchMock)

    render(
      <MemoryRouter>
        <Analysis />
      </MemoryRouter>,
    )

    fireEvent.click(screen.getByRole('button', { name: /search/i }))

    await waitFor(() => {
      expect(screen.getByText('Long-term')).toBeInTheDocument()
      expect(screen.getByText('Weight: 88%')).toBeInTheDocument()
    })

    fireEvent.click(screen.getByRole('button', { name: /analyze news/i }))

    await waitFor(() => {
      expect(capturedAnalysisPayload).not.toBeNull()
    })

    expect(capturedAnalysisPayload.articles[0]).toMatchObject({
      title: fetchedNews[0].title,
      effective_weight: 0.88,
      importance_tier: 'structural',
      importance_score: 0.92,
    })

    fireEvent.click(screen.getByRole('button', { name: /^sync$/i }))

    await waitFor(() => {
      expect(
        screen.getByText(/Synced AAPL \(ok\): 1 fetched, 1 new, 1 classified; 2 archived\./i),
      ).toBeInTheDocument()
    })
  })

  it('displays analyst target context and stale warning inside RecommendationPanel', async () => {
    const fetchMock = vi.fn(async (url, options) => {
      if (url.startsWith('/api/v1/analysis/archive/bulk') && options?.method === 'POST') {
        return { ok: true, json: async () => ({ imported: 0, skipped: 0, records: [] }) }
      }
      if (url.startsWith('/api/v1/analysis/archive') && !options?.method) {
        return { ok: true, json: async () => [] }
      }
      if (url === '/api/v1/analysis/archive' && options?.method === 'POST') {
        return { ok: true, json: async () => JSON.parse(options.body) }
      }
      if (url === '/api/v1/analysis/news-report' && options?.method === 'POST') {
        return {
          ok: true,
          json: async () => ({
            summary: {
              symbol: 'AAPL',
              short_summary: 'Regulatory pressure weighs on short-term margins.',
              detailed_summary: 'Margin pressure offsets earlier optimism.',
              key_points: ['Regulatory pressure on margins'],
              risks: ['Slower services growth'],
              source_count: 2,
              citations: [
                {
                  article_index: 1,
                  title: 'Apple reports stronger iPhone demand',
                  url: 'https://example.com/apple-demand',
                },
              ],
            },
            sentiment: {
              symbol: 'AAPL',
              overall_sentiment: 'negative',
              confidence: 0.8,
              source_count: 2,
              positive_count: 0,
              negative_count: 2,
              neutral_count: 0,
              key_drivers: ['Regulatory inquiry'],
              article_sentiments: [
                {
                  article_index: 1,
                  title: 'Apple reports stronger iPhone demand',
                  sentiment: 'negative',
                  confidence: 0.8,
                  reason: 'Negative risk pressure.',
                },
              ],
            },
            recommendation: {
              action: 'Hold',
              confidence: 0.56,
              score: -0.28,
              news_score: -0.68,
              valuation_score: 0.52,
              news_weight: 0.62,
              valuation_weight: 0.38,
              reasoning: 'Positive upside tempers negative news sentiment.',
              factors: ['Analyst mean target ($155.00) implies +24.0% vs. current price ($125.00).'],
              price_target_context: {
                current_price: 125.0,
                target_mean: 155.0,
                target_median: 154.0,
                target_low: 130.0,
                target_high: 185.0,
                upside_percent: 24.0,
                latest_rating_date: '2026-10-10',
                rating_age_days: 35.0,
                freshness_weight: 0.15,
                is_stale_vs_news: true,
                market_cap_tier: 'Mega',
                analyst_count: 34,
                weighted_recent_target: 168.0,
                recent_rating_count: 6,
              },
            },
          }),
        }
      }
      throw new Error(`Unexpected fetch: ${url} (${options?.method || 'GET'})`)
    })
    vi.stubGlobal('fetch', fetchMock)

    render(
      <MemoryRouter>
        <Analysis />
      </MemoryRouter>,
    )

    fireEvent.click(screen.getByRole('button', { name: /analyze news/i }))

    await waitFor(() => {
      expect(screen.getByRole('button', { name: /recommendation/i })).toBeEnabled()
    })

    fireEvent.click(screen.getByRole('button', { name: /recommendation/i }))

    await waitFor(() => {
      expect(screen.getByText('Analyst Target Context')).toBeInTheDocument()
      expect(screen.getByText('$125.00')).toBeInTheDocument()
      expect(screen.getByText('$155.00')).toBeInTheDocument()
      expect(screen.getByText('+24.0%')).toBeInTheDocument()
      expect(screen.getByText('Predates recent news - discounted')).toBeInTheDocument()
      expect(screen.getByText('Weight: 62%')).toBeInTheDocument()
      expect(screen.getByText('Weight: 38%')).toBeInTheDocument()
      expect(screen.getByText('Mega Cap')).toBeInTheDocument()
      expect(screen.getByText('34 analysts')).toBeInTheDocument()
      expect(screen.getByText('Recency-weighted: $168.00')).toBeInTheDocument()
      expect(screen.getByText('- 6 actions (90d)')).toBeInTheDocument()
      expect(screen.getByText('News Score')).toBeInTheDocument()
      expect(screen.getByText('Target Score')).toBeInTheDocument()
    })
  })
})
