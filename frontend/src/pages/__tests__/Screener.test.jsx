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
})
