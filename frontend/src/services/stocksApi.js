const API_BASE = '/api/v1/stocks';
const SYMBOL_PATTERN = /^[A-Z0-9.-]{1,12}$/;

export function normalizeStockSymbol(symbol) {
  return symbol.trim().toUpperCase();
}

export function isValidStockSymbol(symbol) {
  return SYMBOL_PATTERN.test(normalizeStockSymbol(symbol));
}

export function isFallbackArticle(article) {
  return Boolean(article?.fallback)
    || article?.source === 'Alpha Vantage Fallback'
    || String(article?.title || '').toLowerCase().includes('news temporarily unavailable');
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

export function fetchStockPriceOnDate(symbol, date) {
  const normalizedSymbol = normalizeStockSymbol(symbol);
  return requestStockJson(
    `${API_BASE}/${encodeURIComponent(normalizedSymbol)}/price-on-date?date=${encodeURIComponent(date)}`,
    null,
    'Historical price lookup is currently unavailable.',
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
    batchSize = null,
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
  if (typeof batchSize === 'number' && batchSize > 0) {
    params.set('batch_size', String(batchSize));
  }

  return requestStockJson(
    `${API_BASE}/screener?${params.toString()}`,
    null,
    'Screener data is currently unavailable. Please try again shortly.',
  );
}

export async function discoverScreenerStocks(options = {}) {
  const {
    targetSector = '',
    targetMarketCap = '',
    sortBy = 'upside_desc',
    extraSymbols = [],
    batchSize = 25,
  } = options;

  const params = new URLSearchParams();
  if (targetSector && targetSector !== 'All') {
    params.set('target_sector', targetSector);
  }
  if (targetMarketCap && targetMarketCap !== 'All') {
    params.set('target_market_cap', targetMarketCap);
  }
  if (sortBy) {
    params.set('sort_by', sortBy);
  }
  const normalizedExtra = Array.isArray(extraSymbols)
    ? extraSymbols.map(normalizeStockSymbol).filter(Boolean)
    : [];
  if (normalizedExtra.length > 0) {
    params.set('extra_symbols', normalizedExtra.join(','));
  }
  if (typeof batchSize === 'number' && batchSize > 0) {
    params.set('batch_size', String(batchSize));
  }

  return requestStockJson(
    `${API_BASE}/screener/discover?${params.toString()}`,
    { method: 'POST' },
    'Screener discovery is currently unavailable. Please try again shortly.',
  );
}

const EXPLICIT_UPPERCASE_TICKER_RE = /^[A-Z0-9]{1,5}(?:[.-][A-Z0-9]{1,3})?$/;

function normalizeCompareText(value) {
  return String(value ?? '')
    .toLowerCase()
    .replace(/['’]/g, '')
    .replace(/[^a-z0-9]+/g, ' ')
    .trim();
}

function findBestSuggestionMatch(rawInput, suggestions = []) {
  if (!Array.isArray(suggestions) || suggestions.length === 0) {
    return '';
  }

  const upper = String(rawInput ?? '').trim().toUpperCase();
  const exactSymbol = suggestions.find((item) => item?.symbol?.toUpperCase() === upper);
  if (exactSymbol) {
    return exactSymbol.symbol.toUpperCase();
  }

  const normalizedInput = normalizeCompareText(rawInput);
  if (normalizedInput) {
    const exactNameOrAlias = suggestions.find((item) => {
      if (normalizeCompareText(item?.name) === normalizedInput) {
        return true;
      }
      return (
        Array.isArray(item?.aliases)
        && item.aliases.some((alias) => normalizeCompareText(alias) === normalizedInput)
      );
    });
    if (exactNameOrAlias) {
      return exactNameOrAlias.symbol.toUpperCase();
    }
  }

  return suggestions[0]?.symbol ? suggestions[0].symbol.toUpperCase() : '';
}

export async function searchStocks(query = '', { limit = 8, live = true, signal } = {}) {
  const params = new URLSearchParams();
  params.set('q', String(query ?? '').trim());
  params.set('limit', String(limit));
  if (!live) {
    params.set('live', 'false');
  }

  const fetchOptions = signal ? { signal } : null;
  const payload = await requestStockJson(
    `${API_BASE}/search?${params.toString()}`,
    fetchOptions,
    'Stock search is currently unavailable. Please try again shortly.',
  );
  return Array.isArray(payload) ? payload : [];
}

export async function resolveStockSymbolInput(rawInput, cachedSuggestions = []) {
  const trimmed = String(rawInput ?? '').trim();
  if (!trimmed) {
    return '';
  }

  const cachedMatch = findBestSuggestionMatch(trimmed, cachedSuggestions);
  if (cachedMatch) {
    return cachedMatch;
  }

  const normalizedTicker = normalizeStockSymbol(trimmed);
  const hasWhitespace = /\s/.test(trimmed);
  if (!hasWhitespace && EXPLICIT_UPPERCASE_TICKER_RE.test(trimmed)) {
    return normalizedTicker;
  }

  try {
    const results = await searchStocks(trimmed, { limit: 5 });
    const fetchedMatch = findBestSuggestionMatch(trimmed, results);
    if (fetchedMatch) {
      return fetchedMatch;
    }
  } catch {
    // Fall back to explicit ticker validation when directory lookup is unavailable.
  }

  if (!hasWhitespace && isValidStockSymbol(normalizedTicker)) {
    return normalizedTicker;
  }

  return '';
}
