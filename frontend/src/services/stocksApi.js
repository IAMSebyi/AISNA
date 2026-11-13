const API_BASE = '/api/v1/stocks';
const SYMBOL_PATTERN = /^[A-Z0-9.-]{1,12}$/;

export function normalizeStockSymbol(symbol) {
  return symbol.trim().toUpperCase();
}

export function isValidStockSymbol(symbol) {
  return SYMBOL_PATTERN.test(normalizeStockSymbol(symbol));
}

export async function fetchStockNews(symbol, limit = 5, options = {}) {
  const normalizedSymbol = normalizeStockSymbol(symbol);
  const { includeImportance = false } = options;
  const params = new URLSearchParams({ limit: String(limit) });
  if (includeImportance) {
    params.set('include_importance', 'true');
  }
  let response;

  try {
    response = await fetch(`${API_BASE}/${encodeURIComponent(normalizedSymbol)}/news?${params.toString()}`);
  } catch {
    throw new Error('News is currently unavailable. Please try again shortly.');
  }

  if (!response.ok) {
    const errorPayload = await response.json().catch(() => null);
    const detail = errorPayload?.detail || `Request failed with status ${response.status}`;
    throw new Error(detail);
  }
  return response.json();
}

export async function syncStockNews(symbols = null, limit = 5) {
  const normalizedSymbols = Array.isArray(symbols)
    ? symbols.map(normalizeStockSymbol).filter(Boolean)
    : null;
  const body = normalizedSymbols ? { symbols: normalizedSymbols } : {};
  let response;

  try {
    response = await fetch(`${API_BASE}/sync?limit=${encodeURIComponent(String(limit))}`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
      },
      body: JSON.stringify(body),
    });
  } catch {
    throw new Error('News sync is currently unavailable. Please try again shortly.');
  }

  if (!response.ok) {
    const errorPayload = await response.json().catch(() => null);
    const detail = errorPayload?.detail || `Request failed with status ${response.status}`;
    throw new Error(detail);
  }
  return response.json();
}

export async function fetchStockHistory(symbol, period = '1mo') {
  const normalizedSymbol = normalizeStockSymbol(symbol);
  let response;

  try {
    response = await fetch(`${API_BASE}/${encodeURIComponent(normalizedSymbol)}/history?period=${period}`);
  } catch {
    throw new Error('Price history is currently unavailable. Please try again shortly.');
  }

  if (!response.ok) {
    const errorPayload = await response.json().catch(() => null);
    const detail = errorPayload?.detail || `Request failed with status ${response.status}`;
    throw new Error(detail);
  }
  return response.json();
}

export async function fetchMarketSnapshot(symbolsArray) {
  if (!Array.isArray(symbolsArray) || symbolsArray.length === 0) return [];
  const symbolsQuery = symbolsArray.map(normalizeStockSymbol).join(',');
  let response;

  try {
    response = await fetch(`${API_BASE}/market/snapshot?symbols=${encodeURIComponent(symbolsQuery)}`);
  } catch {
    throw new Error('Market prices are currently unavailable. Please try again shortly.');
  }

  if (!response.ok) {
    const errorPayload = await response.json().catch(() => null);
    const detail = errorPayload?.detail || `Request failed with status ${response.status}`;
    throw new Error(detail);
  }
  return response.json();
}


