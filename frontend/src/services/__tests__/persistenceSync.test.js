import { describe, it, expect, vi, beforeEach } from 'vitest'
import {
  getTransactions,
  addTransaction,
  deleteTransaction,
  syncPortfolioFromBackend,
} from '../portfolioStorage'
import {
  getSavedAnalyses,
  findCachedAnalysis,
  saveAnalysisRecord,
  removeSavedAnalysis,
  syncAnalysisArchiveFromBackend,
} from '../analysisArchiveStorage'

const SAMPLE_REPORT = {
  symbol: 'AAPL',
  executive_summary: 'Apple delivered resilient services growth despite macro headwinds.',
  sentiment_summary: {
    overall_sentiment: 'Bullish',
    confidence_score: 0.86,
  },
  key_catalysts: ['Services margin expansion'],
  key_risks: ['China hardware competition'],
  sources_used: [{ index: 1, title: 'Apple beats services consensus' }],
}

const SAMPLE_ARTICLES = [
  {
    title: 'Apple beats services consensus',
    source: 'Reuters',
    published_at: '2026-10-05T14:30:00Z',
    url: 'https://example.com/aapl-1',
    sentiment: 'Bullish',
    sentiment_score: 0.72,
  },
]

describe('Frontend persistence gentle migration & offline sync (O3)', () => {
  beforeEach(() => {
    window.localStorage.clear()
    vi.restoreAllMocks()
  })

  it('migrates legacy localStorage portfolio transactions to backend once and refreshes cache', async () => {
    const legacyTx = {
      id: 'tx-legacy-1',
      symbol: 'AAPL',
      shares: 10,
      avgPrice: 190.5,
      buyDate: '2026-09-01',
      notes: 'Core holding',
    }
    window.localStorage.setItem('aisna.portfolio.transactions', JSON.stringify([legacyTx]))

    const fetchMock = vi.fn(async (url, options) => {
      if (url.endsWith('/api/v1/portfolio/transactions/bulk') && options?.method === 'POST') {
        const body = JSON.parse(options.body)
        expect(body.transactions).toHaveLength(1)
        expect(body.transactions[0].id).toBe('tx-legacy-1')
        return {
          ok: true,
          json: async () => ({ inserted: 1, transactions: [legacyTx] }),
        }
      }
      if (url.endsWith('/api/v1/portfolio/transactions')) {
        return {
          ok: true,
          json: async () => [legacyTx],
        }
      }
      throw new Error(`Unexpected fetch: ${url}`)
    })
    vi.stubGlobal('fetch', fetchMock)

    const synced = await syncPortfolioFromBackend()

    expect(synced).toHaveLength(1)
    expect(synced[0].symbol).toBe('AAPL')
    expect(window.localStorage.getItem('aisna.portfolio.migratedToBackend')).toBe('1')
    expect(fetchMock).toHaveBeenCalledTimes(2)
  })

  it('keeps portfolio writes locally offline and replays pending upserts and deletes on reconnect', async () => {
    const offlineFetch = vi.fn().mockRejectedValue(new Error('Network offline'))
    vi.stubGlobal('fetch', offlineFetch)

    window.localStorage.setItem('aisna.portfolio.migratedToBackend', '1')
    const created = addTransaction({
      symbol: 'NVDA',
      shares: 4,
      avgPrice: 120.25,
      buyDate: '2026-10-10',
      notes: 'Offline entry',
    })

    // Flush microtasks so the fire-and-forget POST catch handler updates pendingOps
    await vi.waitFor(() => {
      const pending = JSON.parse(window.localStorage.getItem('aisna.portfolio.pendingOps'))
      expect(pending.upserts).toHaveLength(1)
      expect(pending.upserts[0].id).toBe(created.id)
    })
    expect(getTransactions()).toHaveLength(1)

    const replayFetch = vi.fn(async (url, options) => {
      if (url.endsWith('/api/v1/portfolio/transactions/bulk') && options?.method === 'POST') {
        const body = JSON.parse(options.body)
        expect(body.transactions).toHaveLength(1)
        expect(body.transactions[0].id).toBe(created.id)
        return { ok: true, json: async () => ({ inserted: 1, transactions: [created] }) }
      }
      if (url.endsWith('/api/v1/portfolio/transactions')) {
        return { ok: true, json: async () => [created] }
      }
      if (url.includes(`/api/v1/portfolio/transactions/${created.id}`) && options?.method === 'DELETE') {
        return { ok: true, status: 200, json: async () => ({ deleted: true }) }
      }
      throw new Error(`Unexpected fetch: ${url}`)
    })
    vi.stubGlobal('fetch', replayFetch)

    const synced = await syncPortfolioFromBackend()
    expect(synced).toHaveLength(1)
    expect(synced[0].symbol).toBe('NVDA')
    expect(JSON.parse(window.localStorage.getItem('aisna.portfolio.pendingOps'))).toEqual({
      upserts: [],
      deletes: [],
    })

    deleteTransaction(created.id)
    await vi.waitFor(() => {
      expect(replayFetch).toHaveBeenCalledWith(
        expect.stringContaining(`/api/v1/portfolio/transactions/${created.id}`),
        expect.objectContaining({ method: 'DELETE' }),
      )
    })
    expect(getTransactions()).toHaveLength(0)
  })

  it('migrates legacy analysis archive records once and replays offline saves on reconnect', async () => {
    const offlineFetch = vi.fn().mockRejectedValue(new Error('Network offline'))
    vi.stubGlobal('fetch', offlineFetch)

    const saved = saveAnalysisRecord({
      symbol: 'AAPL',
      articles: SAMPLE_ARTICLES,
      report: SAMPLE_REPORT,
      riskProfile: 'Balanced',
    })

    await vi.waitFor(() => {
      const pending = JSON.parse(window.localStorage.getItem('aisna.savedAnalyses.pendingOps'))
      expect(pending.upserts).toHaveLength(1)
      expect(pending.upserts[0].id).toBe(saved.id)
    })
    expect(getSavedAnalyses()).toHaveLength(1)
    expect(findCachedAnalysis('AAPL', SAMPLE_ARTICLES, 'Balanced')?.id).toBe(saved.id)

    const onlineFetch = vi.fn(async (url, options) => {
      if (url.endsWith('/api/v1/analysis/archive/bulk') && options?.method === 'POST') {
        const body = JSON.parse(options.body)
        expect(body.records).toHaveLength(1)
        expect(body.records[0].signature).toBe(saved.signature)
        return { ok: true, json: async () => ({ inserted: 1, records: [saved] }) }
      }
      if (url.includes('/api/v1/analysis/archive?')) {
        return { ok: true, json: async () => [saved] }
      }
      if (url.includes(`/api/v1/analysis/archive/${saved.id}`) && options?.method === 'DELETE') {
        return { ok: true, status: 200, json: async () => ({ deleted: true }) }
      }
      throw new Error(`Unexpected fetch: ${url}`)
    })
    vi.stubGlobal('fetch', onlineFetch)

    const synced = await syncAnalysisArchiveFromBackend()
    expect(synced).toHaveLength(1)
    expect(synced[0].symbol).toBe('AAPL')
    expect(window.localStorage.getItem('aisna.savedAnalyses.migratedToBackend')).toBe('1')
    expect(JSON.parse(window.localStorage.getItem('aisna.savedAnalyses.pendingOps'))).toEqual({
      clearAll: false,
      upserts: [],
      deletes: [],
    })

    removeSavedAnalysis(saved.id)
    await vi.waitFor(() => {
      expect(onlineFetch).toHaveBeenCalledWith(
        expect.stringContaining(`/api/v1/analysis/archive/${saved.id}`),
        expect.objectContaining({ method: 'DELETE' }),
      )
    })
    expect(getSavedAnalyses()).toHaveLength(0)
  })
})
