const API_BASE = '/api/v1/portfolio';
const PORTFOLIO_KEY = 'aisna.portfolio.transactions';
const PORTFOLIO_PENDING_KEY = 'aisna.portfolio.pendingOps';
const PORTFOLIO_MIGRATED_KEY = 'aisna.portfolio.migratedToBackend';
const PORTFOLIO_CHANGED_EVENT = 'aisna:portfolio-changed';

export function getTransactions() {
  try {
    const storedValue = window.localStorage.getItem(PORTFOLIO_KEY);
    const parsedValue = JSON.parse(storedValue || '[]');
    return Array.isArray(parsedValue) ? parsedValue : [];
  } catch {
    return [];
  }
}

export function addTransaction(transaction) {
  const transactions = getTransactions();
  const newTx = {
    id: `tx-${Date.now()}-${Math.random().toString(36).substring(2, 9)}`,
    symbol: String(transaction.symbol || '').trim().toUpperCase(),
    shares: parseFloat(transaction.shares) || 0,
    price: parseFloat(transaction.price) || 0,
    date: transaction.date || new Date().toISOString().split('T')[0],
    createdAt: new Date().toISOString(),
  };

  if (!newTx.symbol || newTx.shares <= 0 || newTx.price < 0) {
    throw new Error('Invalid transaction data.');
  }

  const nextTransactions = [...transactions, newTx];
  writeTransactions(nextTransactions);
  enqueuePendingUpsert(newTx);
  void persistTransactionToBackend(newTx);
  return newTx;
}

export function deleteTransaction(id) {
  const transactions = getTransactions();
  const nextTransactions = transactions.filter((tx) => tx.id !== id);
  writeTransactions(nextTransactions);
  enqueuePendingDelete(id);
  void deleteTransactionFromBackend(id);
}

export async function syncPortfolioFromBackend() {
  try {
    const initialLocal = getTransactions();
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
        mergedById.set(tx.id, tx);
      }
    });
    remainingPending.upserts.forEach((tx) => {
      if (tx?.id && !remainingDeletes.has(tx.id)) {
        mergedById.set(tx.id, tx);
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
  window.dispatchEvent(new Event(PORTFOLIO_CHANGED_EVENT));
}

function writeTransactionsIfChanged(transactions) {
  const nextSerialized = JSON.stringify(transactions);
  if (window.localStorage.getItem(PORTFOLIO_KEY) !== nextSerialized) {
    window.localStorage.setItem(PORTFOLIO_KEY, nextSerialized);
    window.dispatchEvent(new Event(PORTFOLIO_CHANGED_EVENT));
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

export { PORTFOLIO_CHANGED_EVENT };
