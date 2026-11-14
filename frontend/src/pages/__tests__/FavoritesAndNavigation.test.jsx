import { describe, it, expect, vi, beforeEach } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';
import TopNavBar from '../../components/TopNavBar';
import Favorites from '../Favorites';
import Portfolio from '../Portfolio';

function PathIndicator() {
  const location = useLocation();
  return <div data-testid="current-path">{location.pathname}</div>;
}

describe('Favorites navigation fix & Portfolio Simulator separation', () => {
  beforeEach(() => {
    window.localStorage.clear();
    vi.restoreAllMocks();
  });

  it('routes Favorites tab strictly to /favorites and Portfolio tab to /portfolio', async () => {
    const fetchMock = vi.fn(async (url) => {
      if (url.startsWith('/api/v1/stocks/market/snapshot')) {
        return { ok: true, json: async () => [] };
      }
      if (url.startsWith('/api/v1/analysis/archive')) {
        return { ok: true, json: async () => [] };
      }
      if (url.startsWith('/api/v1/portfolio/transactions')) {
        return { ok: true, json: async () => [] };
      }
      throw new Error(`Unexpected fetch: ${url}`);
    });
    vi.stubGlobal('fetch', fetchMock);

    render(
      <MemoryRouter initialEntries={['/portfolio']}>
        <TopNavBar />
        <PathIndicator />
        <Routes>
          <Route path="/favorites" element={<Favorites />} />
          <Route path="/portfolio" element={<Portfolio />} />
        </Routes>
      </MemoryRouter>,
    );

    const favoritesNav = screen.getByRole('link', { name: 'Favorites' });
    const portfolioNav = screen.getByRole('link', { name: 'Portfolio' });
    expect(favoritesNav).toHaveAttribute('href', '/favorites');
    expect(portfolioNav).toHaveAttribute('href', '/portfolio');

    // On /portfolio, Portfolio Simulator renders without duplicate Watchlist Favorites CRUD
    expect(screen.getByRole('heading', { name: 'Portfolio Simulator' })).toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: 'Watchlist Favorites' })).not.toBeInTheDocument();

    // Clicking Favorites tab must take user to /favorites (NOT Portfolio Simulator)
    fireEvent.click(favoritesNav);
    await waitFor(() => {
      expect(screen.getByTestId('current-path')).toHaveTextContent('/favorites');
    });
    expect(screen.getByRole('heading', { name: 'Favorite Tickers' })).toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: 'Portfolio Simulator' })).not.toBeInTheDocument();

    // Clicking Portfolio tab navigates back to /portfolio cleanly
    fireEvent.click(portfolioNav);
    await waitFor(() => {
      expect(screen.getByTestId('current-path')).toHaveTextContent('/portfolio');
    });
    expect(screen.getByRole('heading', { name: 'Portfolio Simulator' })).toBeInTheDocument();
  });

  it('supports adding via company autocomplete, live quotes, removal, and error validation on Favorites page', async () => {
    window.localStorage.setItem('aisna.favoriteTickers', JSON.stringify(['AAPL', 'NVDA']));

    const fetchMock = vi.fn(async (url) => {
      if (url.startsWith('/api/v1/stocks/market/snapshot')) {
        return {
          ok: true,
          json: async () => [
            { symbol: 'AAPL', price: 225.5, change: 4.0, change_percent: 1.8 },
            { symbol: 'NVDA', price: 140.0, change: -1.35, change_percent: -0.95 },
          ],
        };
      }
      if (url.startsWith('/api/v1/analysis/archive')) {
        return { ok: true, json: async () => [] };
      }
      if (url.startsWith('/api/v1/stocks/search')) {
        if (url.includes('SpaceX')) {
          return {
            ok: true,
            json: async () => [
              {
                symbol: 'SPCX',
                name: 'Space Exploration Technologies Corp.',
                aliases: ['SpaceX', 'Starlink'],
                exchange: 'NASDAQ',
                sector: 'Industrials',
                source: 'seed',
              },
            ],
          };
        }
        return { ok: true, json: async () => [] };
      }
      throw new Error(`Unexpected fetch: ${url}`);
    });
    vi.stubGlobal('fetch', fetchMock);

    render(
      <MemoryRouter initialEntries={['/favorites']}>
        <Favorites />
      </MemoryRouter>,
    );

    await waitFor(() => {
      expect(screen.getByText('$225.50')).toBeInTheDocument();
      expect(screen.getByText('+1.80%')).toBeInTheDocument();
      expect(screen.getByText('-0.95%')).toBeInTheDocument();
    });

    // Reject duplicate symbol
    const input = screen.getByRole('combobox', { name: 'Favorite ticker or company name' });
    fireEvent.change(input, { target: { value: 'aapl' } });
    fireEvent.click(screen.getByRole('button', { name: /add favorite/i }));
    await waitFor(() => {
      expect(screen.getByRole('alert')).toHaveTextContent('AAPL is already in your favorites.');
    });

    // Reject invalid symbol
    fireEvent.change(input, { target: { value: 'BAD TICKER!' } });
    fireEvent.click(screen.getByRole('button', { name: /add favorite/i }));
    await waitFor(() => {
      expect(screen.getByRole('alert')).toHaveTextContent(/enter a valid ticker/i);
    });

    // Search SpaceX via autocomplete and pick from dropdown to add SPCX immediately
    fireEvent.change(input, { target: { value: 'SpaceX' } });
    await waitFor(
      () => {
        expect(screen.getByRole('option')).toHaveTextContent('SPCX');
      },
      { timeout: 1000 },
    );
    fireEvent.mouseDown(screen.getByRole('option'));

    await waitFor(() => {
      expect(screen.getByText('SPCX')).toBeInTheDocument();
    });
    expect(JSON.parse(window.localStorage.getItem('aisna.favoriteTickers'))).toEqual(['AAPL', 'NVDA', 'SPCX']);

    // Remove NVDA
    fireEvent.click(screen.getByRole('button', { name: 'Remove NVDA from favorites' }));
    expect(screen.queryByText('NVDA')).not.toBeInTheDocument();
    expect(JSON.parse(window.localStorage.getItem('aisna.favoriteTickers'))).toEqual(['AAPL', 'SPCX']);
  });
});
