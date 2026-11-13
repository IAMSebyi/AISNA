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
})
