const API_BASE = '/api/v1/portfolio';
const PORTFOLIO_KEY = 'aisna.portfolio.transactions';
const PORTFOLIO_PENDING_KEY = 'aisna.portfolio.pendingOps';
const PORTFOLIO_PENDING_CLEAR_KEY = 'aisna.portfolio.pendingClear';
const PORTFOLIO_MIGRATED_KEY = 'aisna.portfolio.migratedToBackend';
const PORTFOLIO_SETTINGS_KEY = 'aisna.portfolio.settings';
const PORTFOLIO_CHANGED_EVENT = 'aisna:portfolio-changed';

const DEFAULT_SETTINGS = {
  startingCash: 100000,
  trackCash: true,
};

const VALID_TX_TYPES = new Set(['BUY', 'SELL', 'DIVIDEND', 'DEPOSIT', 'WITHDRAW']);

export function getTodayIsoDate() {
  return new Date().toISOString().split('T')[0];
}

function emitPortfolioChanged() {
  window.dispatchEvent(new Event(PORTFOLIO_CHANGED_EVENT));
}

export function getPortfolioSettings() {
  try {
    const raw = window.localStorage.getItem(PORTFOLIO_SETTINGS_KEY);
    if (!raw) return { ...DEFAULT_SETTINGS };
    const parsed = JSON.parse(raw);
    const startingCash = Number(parsed?.startingCash);
    return {
      startingCash:
        Number.isFinite(startingCash) && startingCash >= 0
          ? startingCash
          : DEFAULT_SETTINGS.startingCash,
      trackCash:
        typeof parsed?.trackCash === 'boolean' ? parsed.trackCash : DEFAULT_SETTINGS.trackCash,
    };
  } catch {
    return { ...DEFAULT_SETTINGS };
  }
}

export function savePortfolioSettings(nextSettings) {
  const current = getPortfolioSettings();
  const startingCash = Number(nextSettings?.startingCash ?? current.startingCash);
  const normalized = {
    startingCash:
      Number.isFinite(startingCash) && startingCash >= 0 ? startingCash : current.startingCash,
    trackCash:
      typeof nextSettings?.trackCash === 'boolean' ? nextSettings.trackCash : current.trackCash,
  };
  window.localStorage.setItem(PORTFOLIO_SETTINGS_KEY, JSON.stringify(normalized));
  emitPortfolioChanged();
  return normalized;
}

function normalizeCreatedAt(rawCreatedAt) {
  if (typeof rawCreatedAt === 'number' && Number.isFinite(rawCreatedAt)) {
    const ms = Math.abs(rawCreatedAt) > 1e11 ? rawCreatedAt : rawCreatedAt * 1000;
    const parsed = new Date(ms);
    if (!Number.isNaN(parsed.getTime())) {
      return parsed.toISOString();
    }
  }
  if (typeof rawCreatedAt === 'string' && rawCreatedAt.trim()) {
    const trimmed = rawCreatedAt.trim();
    if (/^\d{10,13}$/.test(trimmed)) {
      const numeric = Number(trimmed);
      const ms = trimmed.length >= 13 ? numeric : numeric * 1000;
      const parsed = new Date(ms);
      if (!Number.isNaN(parsed.getTime())) {
        return parsed.toISOString();
      }
    }
    return trimmed;
  }
  return new Date().toISOString();
}

export function normalizeTransaction(tx) {
  const rawType = String(tx?.type || 'BUY').trim().toUpperCase();
  const type = VALID_TX_TYPES.has(rawType) ? rawType : 'BUY';
  const symbol =
    type === 'DEPOSIT' || type === 'WITHDRAW'
      ? 'CASH'
      : String(tx?.symbol || '').trim().toUpperCase();
  const shares = parseFloat(tx?.shares) || 0;
  const rawPrice = tx?.price !== undefined && tx?.price !== null ? tx.price : tx?.avgPrice;
  const price = parseFloat(rawPrice) || 0;
  const rawAmount = parseFloat(tx?.amount);
  const amount =
    Number.isFinite(rawAmount) && rawAmount > 0 ? rawAmount : shares * price;
  const date = tx?.date || tx?.buyDate || getTodayIsoDate();

  return {
    id: tx?.id || `tx-${Date.now()}-${Math.random().toString(36).substring(2, 9)}`,
    type,
    symbol,
    shares: type === 'BUY' || type === 'SELL' ? shares : 0,
    price: type === 'BUY' || type === 'SELL' ? price : 0,
    amount,
    date,
    notes: tx?.notes ? String(tx.notes).slice(0, 120) : '',
    createdAt: normalizeCreatedAt(tx?.createdAt),
  };
}

export function getTransactions() {
  try {
    const storedValue = window.localStorage.getItem(PORTFOLIO_KEY);
    const parsedValue = JSON.parse(storedValue || '[]');
    if (!Array.isArray(parsedValue)) return [];
    return parsedValue.map(normalizeTransaction);
  } catch {
    return [];
  }
}

export function addTransaction(transaction) {
  const transactions = getTransactions();
  const newTx = normalizeTransaction(transaction);

  if (newTx.type === 'BUY' || newTx.type === 'SELL') {
    if (!newTx.symbol || newTx.shares <= 0 || newTx.price < 0) {
      throw new Error('Enter a valid ticker, positive shares, and non-negative price.');
    }
  } else if (newTx.type === 'DIVIDEND') {
    if (!newTx.symbol || newTx.amount <= 0) {
      throw new Error('Enter a valid ticker and dividend amount greater than 0.');
    }
    newTx.shares = 0;
    newTx.price = 0;
  } else if (newTx.type === 'DEPOSIT' || newTx.type === 'WITHDRAW') {
    if (newTx.amount <= 0) {
      throw new Error('Cash amount must be greater than 0.');
    }
    newTx.shares = 0;
    newTx.price = 0;
  }

  const nextTransactions = [...transactions, newTx];
  writeTransactions(nextTransactions);
  enqueuePendingUpsert(newTx);
  void persistTransactionToBackend(newTx);
  return newTx;
}

export function addBatchTransactions(transactionsToAdd) {
  const existing = getTransactions();
  const normalized = transactionsToAdd.map((tx) => normalizeTransaction(tx));
  if (normalized.length === 0) return [];
  const nextTransactions = [...existing, ...normalized];
  writeTransactions(nextTransactions);
  const ops = readPendingOps();
  const normalizedIds = new Set(normalized.map((tx) => tx.id));
  writePendingOps({
    upserts: [...ops.upserts.filter((item) => !normalizedIds.has(item.id)), ...normalized],
    deletes: ops.deletes.filter((deletedId) => !normalizedIds.has(deletedId)),
  });
  void persistBatchToBackend(normalized);
  return normalized;
}

export function deleteTransaction(id) {
  const transactions = getTransactions();
  const nextTransactions = transactions.filter((tx) => tx.id !== id);
  writeTransactions(nextTransactions);
  enqueuePendingDelete(id);
  void deleteTransactionFromBackend(id);
}

export function resetPortfolio({ startingCash = 100000, trackCash = true, transactions = [] } = {}) {
  const normalizedTxs = transactions.map((tx) => normalizeTransaction(tx));
  window.localStorage.setItem(PORTFOLIO_KEY, JSON.stringify(normalizedTxs));
  window.localStorage.setItem(
    PORTFOLIO_SETTINGS_KEY,
    JSON.stringify({ startingCash, trackCash }),
  );
  window.localStorage.setItem(PORTFOLIO_MIGRATED_KEY, '1');
  window.localStorage.setItem(PORTFOLIO_PENDING_CLEAR_KEY, '1');
  writePendingOps({ upserts: normalizedTxs, deletes: [] });
  emitPortfolioChanged();
  void persistResetToBackend(normalizedTxs);
}

export async function syncPortfolioFromBackend() {
  try {
    const initialLocal = getTransactions();
    const pendingClear = window.localStorage.getItem(PORTFOLIO_PENDING_CLEAR_KEY) === '1';

    if (pendingClear) {
      const clearResp = await fetch(`${API_BASE}/transactions`, { method: 'DELETE' });
      if (!clearResp.ok) {
        return getTransactions();
      }
      window.localStorage.removeItem(PORTFOLIO_PENDING_CLEAR_KEY);
    }

    const pending = readPendingOps();
    const migrated = window.localStorage.getItem(PORTFOLIO_MIGRATED_KEY) === '1';

    for (const deletedId of pending.deletes) {
      const deleteResp = await fetch(`${API_BASE}/transactions/${encodeURIComponent(deletedId)}`, {
        method: 'DELETE',
      });
      if (deleteResp.ok || deleteResp.status === 404) {
        removePendingDelete(deletedId);
      } else {
        return getTransactions();
      }
    }

    const deleteSet = new Set(readPendingOps().deletes);
    const upsertMap = new Map();
    if (!migrated) {
      initialLocal.forEach((tx) => {
        if (tx?.id && !deleteSet.has(tx.id)) {
          upsertMap.set(tx.id, tx);
        }
      });
    }
    readPendingOps().upserts.forEach((tx) => {
      if (tx?.id && !deleteSet.has(tx.id)) {
        upsertMap.set(tx.id, tx);
      }
    });

    const toPush = Array.from(upsertMap.values());
    if (toPush.length > 0) {
      const bulkResp = await fetch(`${API_BASE}/transactions/bulk`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ transactions: toPush }),
      });
      if (!bulkResp.ok) {
        return getTransactions();
      }
      toPush.forEach((tx) => removePendingUpsert(tx.id));
    }

    const listResp = await fetch(`${API_BASE}/transactions`);
    if (!listResp.ok) {
      return getTransactions();
    }
    const serverTransactions = await listResp.json();
    if (!Array.isArray(serverTransactions)) {
      return getTransactions();
    }

    const remainingPending = readPendingOps();
    const remainingDeletes = new Set(remainingPending.deletes);
    const mergedById = new Map();
    serverTransactions.forEach((tx) => {
      if (tx?.id && !remainingDeletes.has(tx.id)) {
        mergedById.set(tx.id, normalizeTransaction(tx));
      }
    });
    remainingPending.upserts.forEach((tx) => {
      if (tx?.id && !remainingDeletes.has(tx.id)) {
        mergedById.set(tx.id, normalizeTransaction(tx));
      }
    });

    const mergedList = Array.from(mergedById.values());
    window.localStorage.setItem(PORTFOLIO_MIGRATED_KEY, '1');
    writeTransactionsIfChanged(mergedList);
    return mergedList;
  } catch {
    return getTransactions();
  }
}

async function persistTransactionToBackend(transaction) {
  try {
    const response = await fetch(`${API_BASE}/transactions`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(transaction),
    });
    if (response.ok) {
      removePendingUpsert(transaction.id);
      window.localStorage.setItem(PORTFOLIO_MIGRATED_KEY, '1');
    }
  } catch {
    // Keep pending upsert in localStorage for fallback & automatic retry on sync.
  }
}

async function persistBatchToBackend(transactions) {
  try {
    const response = await fetch(`${API_BASE}/transactions/bulk`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ transactions }),
    });
    if (response.ok) {
      transactions.forEach((tx) => removePendingUpsert(tx.id));
      window.localStorage.setItem(PORTFOLIO_MIGRATED_KEY, '1');
    }
  } catch {
    // Pending upserts stay queued for retry on sync.
  }
}

async function persistResetToBackend(transactions) {
  try {
    const clearResp = await fetch(`${API_BASE}/transactions`, { method: 'DELETE' });
    if (!clearResp.ok) return;
    window.localStorage.removeItem(PORTFOLIO_PENDING_CLEAR_KEY);
    if (transactions.length > 0) {
      const bulkResp = await fetch(`${API_BASE}/transactions/bulk`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ transactions }),
      });
      if (bulkResp.ok) {
        transactions.forEach((tx) => removePendingUpsert(tx.id));
      }
    }
  } catch {
    // Offline fallback keeps pendingClear + pendingOps for next reconnect.
  }
}

async function deleteTransactionFromBackend(id) {
  try {
    const response = await fetch(`${API_BASE}/transactions/${encodeURIComponent(id)}`, {
      method: 'DELETE',
    });
    if (response.ok || response.status === 404) {
      removePendingDelete(id);
    }
  } catch {
    // Keep pending delete in localStorage until backend reconnects.
  }
}

function writeTransactions(transactions) {
  window.localStorage.setItem(PORTFOLIO_KEY, JSON.stringify(transactions));
  emitPortfolioChanged();
}

function writeTransactionsIfChanged(transactions) {
  const nextSerialized = JSON.stringify(transactions);
  if (window.localStorage.getItem(PORTFOLIO_KEY) !== nextSerialized) {
    window.localStorage.setItem(PORTFOLIO_KEY, nextSerialized);
    emitPortfolioChanged();
  }
}

function readPendingOps() {
  try {
    const raw = window.localStorage.getItem(PORTFOLIO_PENDING_KEY);
    const parsed = JSON.parse(raw || '{}');
    return {
      upserts: Array.isArray(parsed.upserts) ? parsed.upserts : [],
      deletes: Array.isArray(parsed.deletes) ? parsed.deletes : [],
    };
  } catch {
    return { upserts: [], deletes: [] };
  }
}

function writePendingOps(ops) {
  window.localStorage.setItem(PORTFOLIO_PENDING_KEY, JSON.stringify(ops));
}

function enqueuePendingUpsert(tx) {
  const ops = readPendingOps();
  writePendingOps({
    upserts: [...ops.upserts.filter((item) => item.id !== tx.id), tx],
    deletes: ops.deletes.filter((deletedId) => deletedId !== tx.id),
  });
}

function removePendingUpsert(id) {
  const ops = readPendingOps();
  writePendingOps({
    upserts: ops.upserts.filter((item) => item.id !== id),
    deletes: ops.deletes,
  });
}

function enqueuePendingDelete(id) {
  const ops = readPendingOps();
  writePendingOps({
    upserts: ops.upserts.filter((item) => item.id !== id),
    deletes: ops.deletes.includes(id) ? ops.deletes : [...ops.deletes, id],
  });
}

function removePendingDelete(id) {
  const ops = readPendingOps();
  writePendingOps({
    upserts: ops.upserts,
    deletes: ops.deletes.filter((deletedId) => deletedId !== id),
  });
}

/**
 * Compute full portfolio ledger chronologically across BUY, SELL, DIVIDEND, DEPOSIT, WITHDRAW.
 */
export function computePortfolioLedger(transactions, settings, marketDataBySymbol = {}) {
  const sorted = [...transactions].sort((a, b) => {
    const dateDiff = String(a.date || '').localeCompare(String(b.date || ''));
    if (dateDiff !== 0) return dateDiff;
    return String(a.createdAt || '').localeCompare(String(b.createdAt || ''));
  });

  let cashBalance = settings?.trackCash ? Number(settings?.startingCash || 0) : 0;
  const positions = {};

  const ensurePosition = (symbol) => {
    if (!positions[symbol]) {
      positions[symbol] = {
        symbol,
        shares: 0,
        totalCost: 0,
        realizedPnL: 0,
        dividendsReceived: 0,
        buyCount: 0,
        sellCount: 0,
        transactionsList: [],
      };
    }
    return positions[symbol];
  };

  sorted.forEach((tx) => {
    if (tx.type === 'DEPOSIT') {
      if (settings?.trackCash) cashBalance += tx.amount;
      return;
    }
    if (tx.type === 'WITHDRAW') {
      if (settings?.trackCash) cashBalance -= tx.amount;
      return;
    }

    const pos = ensurePosition(tx.symbol);
    pos.transactionsList.push(tx);

    if (tx.type === 'BUY') {
      const tradeCost = tx.shares * tx.price;
      pos.shares += tx.shares;
      pos.totalCost += tradeCost;
      pos.buyCount += 1;
      if (settings?.trackCash) cashBalance -= tradeCost;
    } else if (tx.type === 'SELL') {
      if (pos.shares > 0) {
        const sellShares = Math.min(tx.shares, pos.shares);
        const avgCost = pos.totalCost / pos.shares;
        const costBasisSold = avgCost * sellShares;
        const proceeds = sellShares * tx.price;
        pos.realizedPnL += proceeds - costBasisSold;
        pos.totalCost = Math.max(0, pos.totalCost - costBasisSold);
        pos.shares = Math.max(0, pos.shares - sellShares);
        pos.sellCount += 1;
        if (settings?.trackCash) cashBalance += proceeds;
      }
    } else if (tx.type === 'DIVIDEND') {
      pos.dividendsReceived += tx.amount;
      if (settings?.trackCash) cashBalance += tx.amount;
    }
  });

  const holdings = [];
  const closedPositions = [];
  let totalHoldingsValue = 0;
  let totalCost = 0;
  let totalRealizedPnL = 0;
  let totalDividends = 0;
  let totalDayChange = 0;
  let totalPrevValue = 0;

  Object.values(positions).forEach((pos) => {
    totalRealizedPnL += pos.realizedPnL;
    totalDividends += pos.dividendsReceived;

    if (pos.shares > 1e-6) {
      const averagePrice = pos.totalCost / pos.shares;
      const marketInfo = marketDataBySymbol[pos.symbol] || {};
      const currentPrice = Number(marketInfo.price) > 0 ? Number(marketInfo.price) : averagePrice;
      const prevClose = Number(marketInfo.previous_close) > 0
        ? Number(marketInfo.previous_close)
        : currentPrice - (Number(marketInfo.change) || 0);
      const dayChangePerShare = Number.isFinite(Number(marketInfo.change))
        ? Number(marketInfo.change)
        : currentPrice - prevClose;
      const dayChangePercent = Number.isFinite(Number(marketInfo.change_percent))
        ? Number(marketInfo.change_percent)
        : prevClose > 0
          ? (dayChangePerShare / prevClose) * 100
          : 0;

      const marketValue = pos.shares * currentPrice;
      const gainLoss = marketValue - pos.totalCost;
      const gainLossPercent = pos.totalCost > 0 ? (gainLoss / pos.totalCost) * 100 : 0;

      totalHoldingsValue += marketValue;
      totalCost += pos.totalCost;
      totalDayChange += pos.shares * dayChangePerShare;
      totalPrevValue += pos.shares * (prevClose > 0 ? prevClose : currentPrice);

      holdings.push({
        symbol: pos.symbol,
        shares: Number(pos.shares.toFixed(6)),
        averagePrice,
        totalCost: pos.totalCost,
        currentPrice,
        dayChangePerShare,
        dayChangePercent,
        dayChangeTotal: pos.shares * dayChangePerShare,
        marketValue,
        gainLoss,
        gainLossPercent,
        realizedPnL: pos.realizedPnL,
        dividendsReceived: pos.dividendsReceived,
        transactionsList: pos.transactionsList,
      });
    } else if (pos.buyCount > 0 || pos.dividendsReceived > 0) {
      closedPositions.push({
        symbol: pos.symbol,
        realizedPnL: pos.realizedPnL,
        dividendsReceived: pos.dividendsReceived,
      });
    }
  });

  const denomEquity = totalHoldingsValue > 0 ? totalHoldingsValue : 1;
  const holdingsWithWeights = holdings
    .map((h) => ({
      ...h,
      weightPercent: totalHoldingsValue > 0 ? (h.marketValue / denomEquity) * 100 : 0,
    }))
    .sort((a, b) => b.marketValue - a.marketValue);

  const totalUnrealizedPnL = totalHoldingsValue - totalCost;
  const totalUnrealizedPercent = totalCost > 0 ? (totalUnrealizedPnL / totalCost) * 100 : 0;
  const totalDayChangePercent = totalPrevValue > 0 ? (totalDayChange / totalPrevValue) * 100 : 0;
  const totalAccountValue = settings?.trackCash
    ? totalHoldingsValue + cashBalance
    : totalHoldingsValue;
  const totalNetProfit = totalUnrealizedPnL + totalRealizedPnL + totalDividends;

  return {
    holdings: holdingsWithWeights,
    closedPositions,
    cashBalance,
    startingCash: settings?.startingCash ?? DEFAULT_SETTINGS.startingCash,
    trackCash: Boolean(settings?.trackCash),
    totalHoldingsValue,
    totalCost,
    totalAccountValue,
    totalUnrealizedPnL,
    totalUnrealizedPercent,
    totalRealizedPnL,
    totalDividends,
    totalNetProfit,
    totalDayChange,
    totalDayChangePercent,
  };
}

export function exportTransactionsCsv(transactions) {
  const headers = ['Date', 'Type', 'Symbol', 'Shares', 'Price', 'Amount', 'Notes'];
  const rows = transactions.map((tx) => [
    tx.date,
    tx.type,
    tx.symbol,
    tx.shares,
    tx.price,
    (tx.type === 'BUY' || tx.type === 'SELL' ? tx.shares * tx.price : tx.amount).toFixed(2),
    `"${String(tx.notes || '').replace(/"/g, '""')}"`,
  ]);
  return [headers.join(','), ...rows.map((r) => r.join(','))].join('\n');
}

export const PORTFOLIO_PRESETS = [
  {
    id: 'ai-growth',
    name: 'AI & Mega-Cap Tech',
    description: 'High-conviction technology growth portfolio with $100k paper capital.',
    startingCash: 100000,
    transactions: [
      { type: 'BUY', symbol: 'NVDA', shares: 140, price: 118.5, date: '2026-06-10' },
      { type: 'BUY', symbol: 'MSFT', shares: 45, price: 415.0, date: '2026-06-12' },
      { type: 'BUY', symbol: 'AAPL', shares: 80, price: 210.0, date: '2026-07-02' },
      { type: 'BUY', symbol: 'GOOGL', shares: 95, price: 172.0, date: '2026-07-18' },
      { type: 'BUY', symbol: 'META', shares: 25, price: 510.0, date: '2026-08-05' },
    ],
  },
  {
    id: 'balanced-core',
    name: 'Balanced Core (60/40 + Blue Chip)',
    description: 'Diversified ETF core with defensive healthcare and tech leaders.',
    startingCash: 100000,
    transactions: [
      { type: 'BUY', symbol: 'SPY', shares: 70, price: 540.0, date: '2026-05-15' },
      { type: 'BUY', symbol: 'BND', shares: 280, price: 72.5, date: '2026-05-15' },
      { type: 'BUY', symbol: 'QQQ', shares: 35, price: 470.0, date: '2026-06-20' },
      { type: 'BUY', symbol: 'JNJ', shares: 65, price: 154.0, date: '2026-07-10' },
      { type: 'BUY', symbol: 'AAPL', shares: 45, price: 215.0, date: '2026-08-01' },
    ],
  },
  {
    id: 'dividend-income',
    name: 'Dividend & Value Shield',
    description: 'Cash-flow focused portfolio across energy, financials, staples, and ETFs.',
    startingCash: 100000,
    transactions: [
      { type: 'BUY', symbol: 'SCHD', shares: 320, price: 81.0, date: '2026-05-10' },
      { type: 'BUY', symbol: 'JPM', shares: 85, price: 205.0, date: '2026-06-03' },
      { type: 'BUY', symbol: 'PG', shares: 95, price: 166.0, date: '2026-06-18' },
      { type: 'BUY', symbol: 'XOM', shares: 130, price: 114.0, date: '2026-07-08' },
      { type: 'DIVIDEND', symbol: 'SCHD', amount: 245.5, date: '2026-09-28' },
    ],
  },
];

export { DEFAULT_SETTINGS, PORTFOLIO_CHANGED_EVENT };
