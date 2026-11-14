import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import Screener from '../Screener'

const SAMPLE_SCREENER_RESPONSE = {
  items: [
    {
      symbol: 'RXRX',
      name: 'Recursion Pharmaceuticals',
      sector: 'Healthcare',
      market_cap: 1800000000,
      market_cap_tier: 'Small',
      current_price: 8.0,
      target_mean: 12.0,
      target_median: 12.0,
      target_low: 6.0,
      target_high: 18.0,
      upside_percent: 50.0,
      target_spread_percent: 100.0,
      analyst_count: 7,
      latest_rating_date: '2026-11-10',
      rating_age_days: 4.0,
      freshness_weight: 1.0,
      signal: 'speculative_upside',
      risk_note: 'Small-cap stock with steep +50.0% implied upside; higher execution risk.',
    },
    {
      symbol: 'NVDA',
      name: 'NVIDIA Corp.',
      sector: 'Technology',
      market_cap: 3200000000000,
      market_cap_tier: 'Mega',
      current_price: 120.0,
      target_mean: 150.0,
      target_median: 148.0,
      target_low: 110.0,
      target_high: 180.0,
      upside_percent: 25.0,
      target_spread_percent: 46.7,
      analyst_count: 42,
      latest_rating_date: '2026-11-12',
      rating_age_days: 2.0,
      freshness_weight: 1.0,
      signal: 'high_conviction',
      risk_note: 'Mega-cap leader with +25.0% analyst upside across 42 analysts.',
    },
    {
      symbol: 'JPM',
      name: 'JPMorgan Chase & Co.',
      sector: 'Financial Services',
      market_cap: 620000000000,
      market_cap_tier: 'Mega',
      current_price: 210.0,
      target_mean: 195.0,
      target_median: 195.0,
      target_low: 175.0,
      target_high: 230.0,
      upside_percent: -7.1,
      target_spread_percent: 28.2,
      analyst_count: 24,
      latest_rating_date: '2026-11-11',
      rating_age_days: 3.0,
      freshness_weight: 1.0,
      signal: 'overextended',
      risk_note: 'Current price already trades above the average analyst target price.',
    },
  ],
  available_sectors: ['Financial Services', 'Healthcare', 'Technology'],
  available_market_caps: ['Mega', 'Small'],
  generated_at: '2026-11-14T10:00:00Z',
  cached: false,
}

describe('Screener page', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
  })

  it('renders analyst upside items sorted descending and supports sector, market cap, and custom ticker filtering', async () => {
    const fetchMock = vi.fn(async (url) => {
      if (url.startsWith('/api/v1/stocks/screener')) {
        if (url.includes('extra_symbols=AMD')) {
          return {
            ok: true,
            json: async () => ({
              ...SAMPLE_SCREENER_RESPONSE,
              items: [
                ...SAMPLE_SCREENER_RESPONSE.items,
                {
                  symbol: 'AMD',
                  name: 'Advanced Micro Devices',
                  sector: 'Technology',
                  market_cap: 240000000000,
                  market_cap_tier: 'Mega',
                  current_price: 140.0,
                  target_mean: 185.0,
                  target_median: 185.0,
                  target_low: 150.0,
                  target_high: 220.0,
                  upside_percent: 32.1,
                  target_spread_percent: 37.8,
                  analyst_count: 35,
                  latest_rating_date: '2026-11-13',
                  rating_age_days: 1.0,
                  freshness_weight: 1.0,
                  signal: 'high_conviction',
                  risk_note: 'Mega-cap leader with +32.1% analyst upside.',
                },
              ],
            }),
          }
        }
        return { ok: true, json: async () => SAMPLE_SCREENER_RESPONSE }
      }
      throw new Error(`Unexpected fetch: ${url}`)
    })
    vi.stubGlobal('fetch', fetchMock)

    render(
      <MemoryRouter>
        <Screener />
      </MemoryRouter>,
    )

    await waitFor(() => {
      expect(screen.getByText('RXRX')).toBeInTheDocument()
      expect(screen.getByText('NVDA')).toBeInTheDocument()
      expect(screen.getByText('JPM')).toBeInTheDocument()
    })

    // Default sort order: RXRX (+50.0%) before NVDA (+25.0%) before JPM (-7.1%)
    const rows = screen.getAllByRole('row')
    expect(rows[1]).toHaveTextContent('RXRX')
    expect(rows[1]).toHaveTextContent('Speculative / High Risk')
    expect(rows[2]).toHaveTextContent('NVDA')
    expect(rows[2]).toHaveTextContent('High Conviction')
    expect(rows[3]).toHaveTextContent('JPM')
    expect(rows[3]).toHaveTextContent('Above Target')

    // Analyze link points directly to /analysis?symbol=...
    const analyzeLinks = screen.getAllByRole('link', { name: /analyze/i })
    expect(analyzeLinks[1]).toHaveAttribute('href', '/analysis?symbol=NVDA')

    // Filter by Technology sector
    fireEvent.click(screen.getByRole('button', { name: 'Technology' }))
    expect(screen.getByText('NVDA')).toBeInTheDocument()
    expect(screen.queryByText('RXRX')).not.toBeInTheDocument()

    // Reset to All and filter by Mega market cap
    fireEvent.click(screen.getByRole('button', { name: 'All' }))
    fireEvent.change(screen.getByLabelText('Market Cap Filter'), { target: { value: 'Mega' } })
    expect(screen.getByText('NVDA')).toBeInTheDocument()
    expect(screen.getByText('JPM')).toBeInTheDocument()
    expect(screen.queryByText('RXRX')).not.toBeInTheDocument()

    // Add custom ticker AMD and verify backend call
    fireEvent.change(screen.getByLabelText('Add custom ticker'), { target: { value: 'amd' } })
    fireEvent.click(screen.getByRole('button', { name: /^add$/i }))

    await waitFor(() => {
      expect(screen.getByText('AMD')).toBeInTheDocument()
    })
  })

  it('triggers priority-queue discovery via Discover (+25) and shows universe progress', async () => {
    const expandedResponse = {
      ...SAMPLE_SCREENER_RESPONSE,
      items: [
        ...SAMPLE_SCREENER_RESPONSE.items,
        {
          symbol: 'ANET',
          name: 'Arista Networks',
          sector: 'Technology',
          market_cap: 130000000000,
          market_cap_tier: 'Large',
          current_price: 95.0,
          target_mean: 118.0,
          target_median: 118.0,
          target_low: 100.0,
          target_high: 135.0,
          upside_percent: 24.21,
          target_spread_percent: 29.7,
          analyst_count: 26,
          latest_rating_date: '2026-11-12',
          rating_age_days: 2.0,
          freshness_weight: 1.0,
          signal: 'high_conviction',
          risk_note: 'Large-cap leader with +24.2% analyst upside.',
        },
      ],
      universe_total: 120,
      evaluated_count: 50,
      pending_in_queue: 70,
      batch_processed: 25,
      discovered_count: 18,
    }

    const fetchMock = vi.fn(async (url, options) => {
      if (url.startsWith('/api/v1/stocks/screener/discover') && options?.method === 'POST') {
        expect(url).toContain('target_sector=Technology')
        expect(url).toContain('batch_size=25')
        return { ok: true, json: async () => expandedResponse }
      }
      if (url.startsWith('/api/v1/stocks/screener')) {
        return {
          ok: true,
          json: async () => ({
            ...SAMPLE_SCREENER_RESPONSE,
            universe_total: 102,
            evaluated_count: 25,
            pending_in_queue: 77,
          }),
        }
      }
      throw new Error(`Unexpected fetch: ${url}`)
    })
    vi.stubGlobal('fetch', fetchMock)

    render(
      <MemoryRouter>
        <Screener />
      </MemoryRouter>,
    )

    await waitFor(() => {
      expect(screen.getByText('25/102 evaluated · 77 queued')).toBeInTheDocument()
    })

    fireEvent.click(screen.getByRole('button', { name: 'Technology' }))
    fireEvent.click(screen.getByRole('button', { name: /discover \(\+25\)/i }))

    await waitFor(() => {
      expect(screen.getByText('ANET')).toBeInTheDocument()
      expect(screen.getByRole('status')).toHaveTextContent('Evaluated +25 queued stocks (18 new from Yahoo Finance)')
      expect(screen.getByText('50/120 evaluated · 70 queued')).toBeInTheDocument()
    })
  })

  it('sorts rows by all sort modes, handles Discover error without losing rows, and triggers Refresh', async () => {
    const refreshedResponse = {
      ...SAMPLE_SCREENER_RESPONSE,
      universe_total: 90,
      evaluated_count: 30,
      pending_in_queue: 60,
      batch_processed: 25,
    }

    const fetchMock = vi.fn(async (url, options) => {
      if (url.startsWith('/api/v1/stocks/screener/discover') && options?.method === 'POST') {
        return {
          ok: false,
          status: 503,
          json: async () => ({ detail: 'Yahoo Finance rate-limited' }),
        }
      }
      if (url.startsWith('/api/v1/stocks/screener') && url.includes('refresh=true')) {
        return { ok: true, json: async () => refreshedResponse }
      }
      if (url.startsWith('/api/v1/stocks/screener')) {
        return { ok: true, json: async () => SAMPLE_SCREENER_RESPONSE }
      }
      if (url.startsWith('/api/v1/stocks/search')) {
        return { ok: true, json: async () => [] }
      }
      throw new Error(`Unexpected fetch: ${url}`)
    })
    vi.stubGlobal('fetch', fetchMock)

    render(
      <MemoryRouter>
        <Screener />
      </MemoryRouter>,
    )

    await waitFor(() => {
      expect(screen.getByText('NVDA')).toBeInTheDocument()
    })

    const getOrderedSymbols = () => {
      const rows = screen.getAllByRole('row').slice(1)
      return rows.map((row) => decodeURIComponent(row.querySelector('a')?.getAttribute('href')?.split('symbol=')[1] || ''))
    }

    // Default upside_desc: RXRX (50.0%) -> NVDA (25.0%) -> JPM (-7.1%)
    expect(getOrderedSymbols()).toEqual(['RXRX', 'NVDA', 'JPM'])

    const sortSelect = screen.getByLabelText('Sort Screener')
    fireEvent.change(sortSelect, { target: { value: 'upside_asc' } })
    expect(getOrderedSymbols()).toEqual(['JPM', 'NVDA', 'RXRX'])

    fireEvent.change(sortSelect, { target: { value: 'market_cap_desc' } })
    expect(getOrderedSymbols()).toEqual(['NVDA', 'JPM', 'RXRX'])

    fireEvent.change(sortSelect, { target: { value: 'symbol_asc' } })
    expect(getOrderedSymbols()).toEqual(['JPM', 'NVDA', 'RXRX'])

    fireEvent.change(sortSelect, { target: { value: 'freshness_desc' } })
    expect(getOrderedSymbols()).toEqual(['RXRX', 'NVDA', 'JPM'])

    // Discover error preserves existing table rows and shows inline error alert
    fireEvent.click(screen.getByRole('button', { name: /discover \(\+25\)/i }))
    await waitFor(() => {
      expect(screen.getByRole('alert')).toHaveTextContent('Yahoo Finance rate-limited')
    })
    expect(screen.getByText('NVDA')).toBeInTheDocument()
    expect(screen.getByText('RXRX')).toBeInTheDocument()

    // Refresh button triggers refresh=true and updates status notice
    fireEvent.click(screen.getByRole('button', { name: /refresh/i }))
    await waitFor(() => {
      expect(screen.getByRole('status')).toHaveTextContent('Refreshed top 25 priority stocks')
    })

    // Invalid custom ticker shows validation alert without crashing
    fireEvent.change(screen.getByLabelText('Add custom ticker'), { target: { value: 'BAD TICKER!' } })
    fireEvent.click(screen.getByRole('button', { name: /^add$/i }))
    await waitFor(() => {
      expect(screen.getByRole('alert')).toHaveTextContent(/valid ticker or company name/i)
    })
  })

  it('triggers targeted discovery from the empty-state Discover Matching Stocks (+25) CTA', async () => {
    const smallTechResponse = {
      ...SAMPLE_SCREENER_RESPONSE,
      items: [
        {
          symbol: 'DOCN',
          name: 'DigitalOcean Holdings',
          sector: 'Technology',
          market_cap: 1500000000,
          market_cap_tier: 'Small',
          current_price: 30.0,
          target_mean: 39.0,
          target_median: 39.0,
          target_low: 32.0,
          target_high: 45.0,
          upside_percent: 30.0,
          target_spread_percent: 33.3,
          analyst_count: 11,
          latest_rating_date: '2026-11-12',
          rating_age_days: 2.0,
          freshness_weight: 1.0,
          signal: 'speculative_upside',
          risk_note: 'Small-cap stock with +30.0% implied upside.',
        },
      ],
      universe_total: 95,
      evaluated_count: 35,
      pending_in_queue: 60,
      batch_processed: 25,
      discovered_count: 14,
    }

    const fetchMock = vi.fn(async (url, options) => {
      if (url.startsWith('/api/v1/stocks/screener/discover') && options?.method === 'POST') {
        expect(url).toContain('target_sector=Technology')
        expect(url).toContain('target_market_cap=Small')
        return { ok: true, json: async () => smallTechResponse }
      }
      if (url.startsWith('/api/v1/stocks/screener')) {
        return { ok: true, json: async () => SAMPLE_SCREENER_RESPONSE }
      }
      throw new Error(`Unexpected fetch: ${url}`)
    })
    vi.stubGlobal('fetch', fetchMock)

    render(
      <MemoryRouter>
        <Screener />
      </MemoryRouter>,
    )

    await waitFor(() => {
      expect(screen.getByText('NVDA')).toBeInTheDocument()
    })

    // Filter to Technology + Small cap (0 items in SAMPLE_SCREENER_RESPONSE) -> empty state CTA appears
    fireEvent.click(screen.getByRole('button', { name: 'Technology' }))
    fireEvent.change(screen.getByLabelText('Market Cap Filter'), { target: { value: 'Small' } })
    const emptyDiscoverBtn = screen.getByRole('button', { name: /discover matching stocks \(\+25\)/i })
    expect(emptyDiscoverBtn).toBeInTheDocument()

    fireEvent.click(emptyDiscoverBtn)
    await waitFor(() => {
      expect(screen.getByText('DOCN')).toBeInTheDocument()
      expect(screen.getByRole('status')).toHaveTextContent('14 new from Yahoo Finance')
    })
  })
})
