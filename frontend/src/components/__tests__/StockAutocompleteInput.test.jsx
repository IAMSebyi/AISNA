import { useState } from 'react';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';
import StockAutocompleteInput from '../StockAutocompleteInput';
import Terminal from '../../pages/Terminal';
import { resolveStockSymbolInput } from '../../services/stocksApi';

const SAMPLE_RESULTS = [
  {
    symbol: 'AAPL',
    name: 'Apple Inc.',
    aliases: ['Apple', 'iPhone'],
    exchange: 'NASDAQ',
    sector: 'Technology',
    source: 'seed',
  },
  {
    symbol: 'AMAT',
    name: 'Applied Materials, Inc.',
    aliases: ['Applied Materials'],
    exchange: 'NASDAQ',
    sector: 'Technology',
    source: 'seed',
  },
];

function ControlledAutocompleteHarness({ onSelect }) {
  const [value, setValue] = useState('');
  return (
    <StockAutocompleteInput
      ariaLabel="Company or ticker"
      onChange={setValue}
      onSelect={onSelect}
      value={value}
    />
  );
}

function LocationSpy() {
  const location = useLocation();
  return <div data-testid="navigated-location">{`${location.pathname}${location.search}`}</div>;
}

describe('StockAutocompleteInput and company resolution', () => {
  beforeEach(() => {
    window.localStorage.clear();
    vi.restoreAllMocks();
  });

  it('does not fetch on mount, searches on input, and supports keyboard + click selection', async () => {
    const fetchMock = vi.fn(async (url) => {
      if (url.startsWith('/api/v1/stocks/search')) {
        return {
          ok: true,
          json: async () => SAMPLE_RESULTS,
        };
      }
      throw new Error(`Unexpected fetch: ${url}`);
    });
    vi.stubGlobal('fetch', fetchMock);

    const onSelect = vi.fn();
    render(<ControlledAutocompleteHarness onSelect={onSelect} />);

    expect(fetchMock).not.toHaveBeenCalled();

    const input = screen.getByRole('combobox', { name: 'Company or ticker' });
    fireEvent.change(input, { target: { value: 'app' } });

    await waitFor(
      () => {
        expect(fetchMock).toHaveBeenCalledWith(
          '/api/v1/stocks/search?q=app&limit=8',
          expect.objectContaining({ signal: expect.any(AbortSignal) }),
        );
        expect(screen.getByRole('listbox')).toBeInTheDocument();
      },
      { timeout: 1000 },
    );

    const options = screen.getAllByRole('option');
    expect(options).toHaveLength(2);
    expect(options[0]).toHaveTextContent('AAPL');
    expect(options[0]).toHaveTextContent('Apple Inc.');
    expect(options[0]).toHaveTextContent('Also: Apple, iPhone');

    // Keyboard ArrowDown selects second item (AMAT), Enter commits it.
    fireEvent.keyDown(input, { key: 'ArrowDown' });
    fireEvent.keyDown(input, { key: 'Enter' });

    expect(input).toHaveValue('AMAT');
    expect(onSelect).toHaveBeenCalledWith(SAMPLE_RESULTS[1]);
    expect(screen.queryByRole('listbox')).not.toBeInTheDocument();

    // Typing again opens suggestions and mousedown selects Apple cleanly.
    fireEvent.change(input, { target: { value: 'Apple' } });
    await waitFor(() => {
      expect(screen.getByRole('listbox')).toBeInTheDocument();
    }, { timeout: 1000 });

    fireEvent.mouseDown(screen.getAllByRole('option')[0]);
    expect(input).toHaveValue('AAPL');
    expect(onSelect).toHaveBeenLastCalledWith(SAMPLE_RESULTS[0]);
  });

  it('resolves company names, aliases, and explicit tickers via resolveStockSymbolInput', async () => {
    const fetchMock = vi.fn(async (url) => {
      if (url.includes('q=Nvidia')) {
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
      throw new Error(`Unexpected fetch: ${url}`);
    });
    vi.stubGlobal('fetch', fetchMock);

    // Explicit uppercase symbol resolves directly without redundant lookup.
    await expect(resolveStockSymbolInput('AAPL')).resolves.toBe('AAPL');
    expect(fetchMock).not.toHaveBeenCalled();

    // Cached alias matches without fetching.
    await expect(
      resolveStockSymbolInput('facebook', [
        { symbol: 'META', name: 'Meta Platforms, Inc.', aliases: ['Facebook', 'Meta'] },
      ]),
    ).resolves.toBe('META');
    expect(fetchMock).not.toHaveBeenCalled();

    // Partial or full company name queries the backend search endpoint.
    await expect(resolveStockSymbolInput('Nvidia')).resolves.toBe('NVDA');
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it('shows an informative message when a search returns no public ticker', async () => {
    const fetchMock = vi.fn(async (url) => {
      if (url.startsWith('/api/v1/stocks/search')) {
        return { ok: true, json: async () => [] };
      }
      throw new Error(`Unexpected fetch: ${url}`);
    });
    vi.stubGlobal('fetch', fetchMock);

    render(<ControlledAutocompleteHarness />);
    const input = screen.getByRole('combobox', { name: 'Company or ticker' });
    fireEvent.change(input, { target: { value: 'UnknownPrivateCo' } });

    await waitFor(
      () => {
        expect(screen.getByRole('status')).toHaveTextContent('No public ticker found for UnknownPrivateCo');
      },
      { timeout: 1000 },
    );
  });

  it('navigates from Terminal when submitting a company name', async () => {
    const fetchMock = vi.fn(async (url) => {
      if (url.startsWith('/api/v1/stocks/search')) {
        return {
          ok: true,
          json: async () => [SAMPLE_RESULTS[0]],
        };
      }
      if (url.startsWith('/api/v1/analysis/archive')) {
        return { ok: true, json: async () => [] };
      }
      if (url.includes('/news?')) {
        return { ok: true, json: async () => [] };
      }
      throw new Error(`Unexpected fetch: ${url}`);
    });
    vi.stubGlobal('fetch', fetchMock);

    render(
      <MemoryRouter initialEntries={['/']}>
        <Routes>
          <Route path="/" element={<Terminal />} />
          <Route path="/analysis" element={<LocationSpy />} />
        </Routes>
      </MemoryRouter>,
    );

    const searchInput = screen.getByRole('combobox', { name: 'Search stock ticker or company name' });
    fireEvent.change(searchInput, { target: { value: 'Apple' } });

    const form = searchInput.closest('form');
    fireEvent.submit(form);

    await waitFor(() => {
      expect(screen.getByTestId('navigated-location')).toHaveTextContent('/analysis?symbol=AAPL');
    });
  });
});
