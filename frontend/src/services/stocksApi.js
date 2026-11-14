const API_BASE = '/api/v1/stocks';
const SYMBOL_PATTERN = /^[A-Z0-9.-]{1,12}$/;

export function normalizeStockSymbol(symbol) {
  return symbol.trim().toUpperCase();
}

export function isValidStockSymbol(symbol) {
  return SYMBOL_PATTERN.test(normalizeStockSymbol(symbol));
}

async function requestStockJson(url, fetchOptions, unavailableMessage) {
  let response;
  try {
    response = fetchOptions ? await fetch(url, fetchOptions) : await fetch(url);
  } catch {
    throw new Error(unavailableMessage);
  }

  if (!response.ok) {
    const errorPayload = await response.json().catch(() => null);
    const detail = errorPayload?.detail || `Request failed with status ${response.status}`;
    throw new Error(detail);
  }
  return response.json();
}

export function fetchStockNews(symbol, limit = 5, options = {}) {
  const normalizedSymbol = normalizeStockSymbol(symbol);
  const { includeImportance = false } = options;
  const params = new URLSearchParams({ limit: String(limit) });
  if (includeImportance) {
    params.set('include_importance', 'true');
  }
  return requestStockJson(
    `${API_BASE}/${encodeURIComponent(normalizedSymbol)}/news?${params.toString()}`,
    null,
    'News is currently unavailable. Please try again shortly.',
  );
}

export function syncStockNews(symbols = null, limit = 5) {
  const normalizedSymbols = Array.isArray(symbols)
    ? symbols.map(normalizeStockSymbol).filter(Boolean)
    : null;
  const body = normalizedSymbols ? { symbols: normalizedSymbols } : {};
  return requestStockJson(
    `${API_BASE}/sync?limit=${encodeURIComponent(String(limit))}`,
    {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
      },
      body: JSON.stringify(body),
    },
    'News sync is currently unavailable. Please try again shortly.',
  );
}

export function fetchStockHistory(symbol, period = '1mo') {
  const normalizedSymbol = normalizeStockSymbol(symbol);
  return requestStockJson(
    `${API_BASE}/${encodeURIComponent(normalizedSymbol)}/history?period=${period}`,
    null,
    'Price history is currently unavailable. Please try again shortly.',
  );
}

export async function fetchMarketSnapshot(symbolsArray) {
  if (!Array.isArray(symbolsArray) || symbolsArray.length === 0) return [];
  const symbolsQuery = symbolsArray.map(normalizeStockSymbol).join(',');
  return requestStockJson(
    `${API_BASE}/market/snapshot?symbols=${encodeURIComponent(symbolsQuery)}`,
    null,
    'Market prices are currently unavailable. Please try again shortly.',
  );
}

export function fetchStockScreener(options = {}) {
  const {
    sector = '',
    marketCap = '',
    sortBy = 'upside_desc',
    symbols = [],
    extraSymbols = [],
    refresh = false,
  } = options;

  const params = new URLSearchParams();
  if (sector && sector !== 'All') {
    params.set('sector', sector);
  }
  if (marketCap && marketCap !== 'All') {
    params.set('market_cap', marketCap);
  }
  if (sortBy) {
    params.set('sort_by', sortBy);
  }
  const normalizedSymbols = Array.isArray(symbols)
    ? symbols.map(normalizeStockSymbol).filter(Boolean)
    : [];
  if (normalizedSymbols.length > 0) {
    params.set('symbols', normalizedSymbols.join(','));
  }
  const normalizedExtra = Array.isArray(extraSymbols)
    ? extraSymbols.map(normalizeStockSymbol).filter(Boolean)
    : [];
  if (normalizedExtra.length > 0) {
    params.set('extra_symbols', normalizedExtra.join(','));
  }
  if (refresh) {
    params.set('refresh', 'true');
  }

  return requestStockJson(
    `${API_BASE}/screener?${params.toString()}`,
    null,
    'Screener data is currently unavailable. Please try again shortly.',
  );
}
