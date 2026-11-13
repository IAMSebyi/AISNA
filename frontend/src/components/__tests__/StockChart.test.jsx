import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, waitFor, fireEvent } from '@testing-library/react'
import StockChart from '../StockChart'
import { fetchStockHistory } from '../../services/stocksApi'

vi.mock('../../services/stocksApi', () => ({
  fetchStockHistory: vi.fn(),
}))

const SAMPLE_HISTORY = [
  { date: '2026-10-01', open: 220, high: 224, low: 219, close: 222.5, volume: 41000000 },
  { date: '2026-10-05', open: 224, high: 229, low: 223, close: 228.4, volume: 45000000 },
  { date: '2026-10-08', open: 226, high: 227, low: 218, close: 219.1, volume: 52000000 },
  { date: '2026-10-12', open: 220, high: 223, low: 219, close: 221.0, volume: 39000000 },
]

const SAMPLE_ARTICLES = [
  {
    title: 'Apple Beats Q4 Estimates',
    source: 'Reuters',
    published_at: '2026-10-05T14:30:00Z',
    sentiment: 'Bullish',
  },
  {
    title: 'Supply Chain Bottleneck Hits Apple',
    source: 'Bloomberg',
    published_at: '2026-10-08T09:15:00Z',
    sentiment: 'Bearish',
  },
  {
    title: 'Apple Schedules Routine Supplier Audit',
    source: 'CNBC',
    published_at: '2026-10-12T16:00:00Z',
    sentiment: 'Neutral',
  },
  {
    title: 'Old Rumor Outside Chart Window',
    source: 'Blog',
    published_at: '2026-09-15T10:00:00Z',
    sentiment: 'Bullish',
  },
]

describe('StockChart news-price correlation (C5)', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  it('renders sentiment markers only for articles whose date matches price history', async () => {
    fetchStockHistory.mockResolvedValue({
      symbol: 'AAPL',
      period: '1mo',
      history: SAMPLE_HISTORY,
    })

    const { container } = render(<StockChart symbol="AAPL" articles={SAMPLE_ARTICLES} />)

    await waitFor(() => {
      expect(fetchStockHistory).toHaveBeenCalledWith('AAPL', '1mo')
      expect(container.querySelectorAll('circle[r="6"]')).toHaveLength(3)
    })

    const markerFills = Array.from(container.querySelectorAll('circle[r="6"]')).map((node) =>
      node.getAttribute('fill'),
    )
    expect(markerFills).toEqual(['#10b981', '#ef4444', '#38bdf8'])
  })

  it('shows correlated headline, source, sentiment, and close price when hovering a marker', async () => {
    fetchStockHistory.mockResolvedValue({
      symbol: 'AAPL',
      period: '1mo',
      history: SAMPLE_HISTORY,
    })

    const { container } = render(<StockChart symbol="AAPL" articles={SAMPLE_ARTICLES} />)

    await waitFor(() => {
      expect(container.querySelectorAll('circle[r="6"]')).toHaveLength(3)
    })

    const markers = container.querySelectorAll('circle[r="6"]')

    fireEvent.mouseEnter(markers[0].closest('g'))
    expect(screen.getByText('Apple Beats Q4 Estimates')).toBeInTheDocument()
    expect(screen.getByText(/2026-10-05\s*•\s*Reuters/)).toBeInTheDocument()
    expect(screen.getByText('Bullish')).toBeInTheDocument()
    expect(screen.getByText('$228.40')).toBeInTheDocument()

    fireEvent.mouseLeave(markers[0].closest('g'))
    expect(screen.queryByText('Apple Beats Q4 Estimates')).not.toBeInTheDocument()

    fireEvent.mouseEnter(markers[1].closest('g'))
    expect(screen.getByText('Supply Chain Bottleneck Hits Apple')).toBeInTheDocument()
    expect(screen.getByText(/2026-10-08\s*•\s*Bloomberg/)).toBeInTheDocument()
    expect(screen.getByText('Bearish')).toBeInTheDocument()
    expect(screen.getByText('$219.10')).toBeInTheDocument()
  })

  it('renders price line without markers when articles list is empty and switches periods', async () => {
    fetchStockHistory.mockResolvedValue({
      symbol: 'AAPL',
      period: '1mo',
      history: SAMPLE_HISTORY,
    })

    const { container } = render(<StockChart symbol="AAPL" articles={[]} />)

    await waitFor(() => {
      expect(container.querySelector('svg')).toBeInTheDocument()
    })
    expect(container.querySelectorAll('circle[r="6"]')).toHaveLength(0)

    fireEvent.click(screen.getByRole('button', { name: '3M' }))
    await waitFor(() => {
      expect(fetchStockHistory).toHaveBeenCalledWith('AAPL', '3mo')
    })
  })

  it('renders empty and error states gracefully when history is missing or fails', async () => {
    fetchStockHistory.mockResolvedValueOnce({
      symbol: 'MSFT',
      period: '1mo',
      history: [],
    })

    render(<StockChart symbol="MSFT" articles={SAMPLE_ARTICLES} />)
    expect(
      await screen.findByText('No historical price data available for MSFT.'),
    ).toBeInTheDocument()

    fetchStockHistory.mockRejectedValueOnce(new Error('History backend unavailable'))
    render(<StockChart symbol="NVDA" articles={SAMPLE_ARTICLES} />)
    expect(await screen.findByText('History backend unavailable')).toBeInTheDocument()
  })
})
