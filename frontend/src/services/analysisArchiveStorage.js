const API_BASE = '/api/v1/analysis';
const ANALYSIS_ARCHIVE_KEY = 'aisna.savedAnalyses';
const ANALYSIS_PENDING_KEY = 'aisna.savedAnalyses.pendingOps';
const ANALYSIS_MIGRATED_KEY = 'aisna.savedAnalyses.migratedToBackend';
const ANALYSIS_ARCHIVE_CHANGED_EVENT = 'aisna:saved-analyses-changed';
const MAX_ANALYSIS_RECORDS = 12;

export function getSavedAnalyses() {
  try {
    const storedValue = window.localStorage.getItem(ANALYSIS_ARCHIVE_KEY);
    const parsedValue = JSON.parse(storedValue || '[]');
    return Array.isArray(parsedValue) ? parsedValue.filter(isValidRecord) : [];
  } catch {
    return [];
  }
}

export function findCachedAnalysis(symbol, articles, riskProfile = 'Balanced') {
  const signature = buildAnalysisSignature(symbol, articles, riskProfile);
  return getSavedAnalyses().find((record) => record.signature === signature) || null;
}

export function saveAnalysisRecord({ symbol, articles, report, riskProfile = 'Balanced' }) {
  const normalizedSymbol = String(symbol || '').trim().toUpperCase();
  const normalizedArticles = normalizeArticles(articles);
  const signature = buildAnalysisSignature(normalizedSymbol, normalizedArticles, riskProfile);
  const existingRecords = getSavedAnalyses().filter((record) => record.signature !== signature);
  const nextRecord = {
    id: `${normalizedSymbol}-${Date.now()}`,
    signature,
    symbol: normalizedSymbol,
    createdAt: new Date().toISOString(),
    articleCount: normalizedArticles.length,
    headlines: normalizedArticles.slice(0, 3).map((article) => article.title),
    articles: normalizedArticles,
    report,
    riskProfile,
  };

  const nextRecords = [nextRecord, ...existingRecords].slice(0, MAX_ANALYSIS_RECORDS);
  saveRecords(nextRecords);
  enqueuePendingUpsert(nextRecord);
  void persistAnalysisToBackend(nextRecord);
  return nextRecord;
}

export function removeSavedAnalysis(id) {
  saveRecords(getSavedAnalyses().filter((record) => record.id !== id));
  enqueuePendingDelete(id);
  void deleteAnalysisFromBackend(id);
}

export function clearSavedAnalyses() {
  saveRecords([]);
  enqueuePendingClear();
  void clearAnalysesOnBackend();
}

export async function syncAnalysisArchiveFromBackend() {
  try {
    const initialLocal = getSavedAnalyses();
    const initialPending = readPendingOps();
    const migrated = window.localStorage.getItem(ANALYSIS_MIGRATED_KEY) === '1';

    if (initialPending.clearAll) {
      const clearResp = await fetch(`${API_BASE}/archive`, { method: 'DELETE' });
      if (!clearResp.ok) {
        return getSavedAnalyses();
      }
      clearPendingClearFlag();
    }

    for (const deletedId of readPendingOps().deletes) {
      const delResp = await fetch(`${API_BASE}/archive/${encodeURIComponent(deletedId)}`, {
        method: 'DELETE',
      });
      if (delResp.ok || delResp.status === 404) {
        removePendingDelete(deletedId);
      } else {
        return getSavedAnalyses();
      }
    }

    const latestPending = readPendingOps();
    const deletedSet = new Set(latestPending.deletes);
    const upsertBySignature = new Map();

    if (!migrated && !initialPending.clearAll) {
      initialLocal.forEach((record) => {
        if (record?.signature && !deletedSet.has(record.id)) {
          upsertBySignature.set(record.signature, record);
        }
      });
    }
    latestPending.upserts.forEach((record) => {
      if (record?.signature && !deletedSet.has(record.id)) {
        upsertBySignature.set(record.signature, record);
      }
    });

    const toPush = Array.from(upsertBySignature.values());
    if (toPush.length > 0) {
      const bulkResp = await fetch(`${API_BASE}/archive/bulk`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ records: toPush }),
      });
      if (!bulkResp.ok) {
        return getSavedAnalyses();
      }
      toPush.forEach((record) => removePendingUpsert(record.id, record.signature));
    }

    const listResp = await fetch(`${API_BASE}/archive?limit=${MAX_ANALYSIS_RECORDS}`);
    if (!listResp.ok) {
      return getSavedAnalyses();
    }
    const serverRecords = await listResp.json();
    if (!Array.isArray(serverRecords)) {
      return getSavedAnalyses();
    }

    const remainingPending = readPendingOps();
    const remainingDeletes = new Set(remainingPending.deletes);
    const mergedBySignature = new Map();

    // Prepend still-pending offline upserts first so newest local saves stay on top.
    remainingPending.upserts.forEach((record) => {
      if (record?.signature && !remainingDeletes.has(record.id)) {
        mergedBySignature.set(record.signature, record);
      }
    });
    if (!remainingPending.clearAll) {
      serverRecords.forEach((record) => {
        if (
          record?.signature
          && !remainingDeletes.has(record.id)
          && !mergedBySignature.has(record.signature)
        ) {
          mergedBySignature.set(record.signature, record);
        }
      });
    }

    const mergedList = Array.from(mergedBySignature.values()).slice(0, MAX_ANALYSIS_RECORDS);
    window.localStorage.setItem(ANALYSIS_MIGRATED_KEY, '1');
    saveRecordsIfChanged(mergedList);
    return mergedList;
  } catch {
    return getSavedAnalyses();
  }
}

export function buildAnalysisSignature(symbol, articles, riskProfile = 'Balanced') {
  const normalizedPayload = JSON.stringify({
    symbol: String(symbol || '').trim().toUpperCase(),
    articles: normalizeArticlesForSignature(articles),
    riskProfile,
  });

  return `analysis-${simpleHash(normalizedPayload)}`;
}

async function persistAnalysisToBackend(record) {
  try {
    const response = await fetch(`${API_BASE}/archive`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(record),
    });
    if (response.ok) {
      removePendingUpsert(record.id, record.signature);
      window.localStorage.setItem(ANALYSIS_MIGRATED_KEY, '1');
    }
  } catch {
    // Keep pending upsert in localStorage for offline fallback & later sync.
  }
}

async function deleteAnalysisFromBackend(id) {
  try {
    const response = await fetch(`${API_BASE}/archive/${encodeURIComponent(id)}`, {
      method: 'DELETE',
    });
    if (response.ok || response.status === 404) {
      removePendingDelete(id);
    }
  } catch {
    // Keep pending delete in localStorage until backend reconnects.
  }
}

async function clearAnalysesOnBackend() {
  try {
    const response = await fetch(`${API_BASE}/archive`, { method: 'DELETE' });
    if (response.ok) {
      clearPendingClearFlag();
    }
  } catch {
    // Keep clearAll flag in localStorage until backend reconnects.
  }
}

function normalizeArticlesForSignature(articles) {
  return (Array.isArray(articles) ? articles : [])
    .map((article) => ({
      title: String(article?.title || '').trim(),
      source: String(article?.source || '').trim(),
      url: String(article?.url || '').trim(),
      published_at: String(article?.published_at || '').trim(),
      description: String(article?.description || '').trim(),
      content: String(article?.content || '').trim(),
      sentiment: article?.sentiment ? String(article.sentiment).trim() : null,
      category: article?.category ? String(article.category).trim() : null,
      relevance_score: typeof article?.relevance_score === 'number' ? article.relevance_score : null,
      sentiment_score: typeof article?.sentiment_score === 'number' ? article.sentiment_score : null,
    }))
    .filter((article) => article.title);
}

function normalizeArticles(articles) {
  return (Array.isArray(articles) ? articles : [])
    .map((article) => {
      const normalized = {
        title: String(article?.title || '').trim(),
        source: String(article?.source || '').trim(),
        url: String(article?.url || '').trim(),
        published_at: String(article?.published_at || '').trim(),
        description: String(article?.description || '').trim(),
        content: String(article?.content || '').trim(),
        sentiment: article?.sentiment ? String(article.sentiment).trim() : null,
        category: article?.category ? String(article.category).trim() : null,
        relevance_score: typeof article?.relevance_score === 'number' ? article.relevance_score : null,
        sentiment_score: typeof article?.sentiment_score === 'number' ? article.sentiment_score : null,
      };
      if (typeof article?.effective_weight === 'number') {
        normalized.effective_weight = article.effective_weight;
      }
      if (article?.importance_tier) {
        normalized.importance_tier = article.importance_tier;
      }
      if (typeof article?.importance_score === 'number') {
        normalized.importance_score = article.importance_score;
      }
      return normalized;
    })
    .filter((article) => article.title);
}

function saveRecords(records) {
  window.localStorage.setItem(ANALYSIS_ARCHIVE_KEY, JSON.stringify(records));
  window.dispatchEvent(new Event(ANALYSIS_ARCHIVE_CHANGED_EVENT));
}

function saveRecordsIfChanged(records) {
  const nextSerialized = JSON.stringify(records);
  if (window.localStorage.getItem(ANALYSIS_ARCHIVE_KEY) !== nextSerialized) {
    window.localStorage.setItem(ANALYSIS_ARCHIVE_KEY, nextSerialized);
    window.dispatchEvent(new Event(ANALYSIS_ARCHIVE_CHANGED_EVENT));
  }
}

function readPendingOps() {
  try {
    const raw = window.localStorage.getItem(ANALYSIS_PENDING_KEY);
    const parsed = JSON.parse(raw || '{}');
    return {
      clearAll: Boolean(parsed.clearAll),
      upserts: Array.isArray(parsed.upserts) ? parsed.upserts : [],
      deletes: Array.isArray(parsed.deletes) ? parsed.deletes : [],
    };
  } catch {
    return { clearAll: false, upserts: [], deletes: [] };
  }
}

function writePendingOps(ops) {
  window.localStorage.setItem(ANALYSIS_PENDING_KEY, JSON.stringify(ops));
}

function enqueuePendingUpsert(record) {
  const ops = readPendingOps();
  writePendingOps({
    clearAll: ops.clearAll,
    upserts: [
      record,
      ...ops.upserts.filter(
        (item) => item.signature !== record.signature && item.id !== record.id,
      ),
    ],
    deletes: ops.deletes.filter((deletedId) => deletedId !== record.id),
  });
}

function removePendingUpsert(id, signature) {
  const ops = readPendingOps();
  writePendingOps({
    clearAll: ops.clearAll,
    upserts: ops.upserts.filter(
      (item) => item.id !== id && item.signature !== signature,
    ),
    deletes: ops.deletes,
  });
}

function enqueuePendingDelete(id) {
  const ops = readPendingOps();
  writePendingOps({
    clearAll: ops.clearAll,
    upserts: ops.upserts.filter((item) => item.id !== id),
    deletes: ops.deletes.includes(id) ? ops.deletes : [...ops.deletes, id],
  });
}

function removePendingDelete(id) {
  const ops = readPendingOps();
  writePendingOps({
    clearAll: ops.clearAll,
    upserts: ops.upserts,
    deletes: ops.deletes.filter((deletedId) => deletedId !== id),
  });
}

function enqueuePendingClear() {
  writePendingOps({
    clearAll: true,
    upserts: [],
    deletes: [],
  });
}

function clearPendingClearFlag() {
  const ops = readPendingOps();
  writePendingOps({
    clearAll: false,
    upserts: ops.upserts,
    deletes: ops.deletes,
  });
}

function isValidRecord(record) {
  return Boolean(
    record
      && typeof record.id === 'string'
      && typeof record.symbol === 'string'
      && typeof record.createdAt === 'string'
      && record.report
      && Array.isArray(record.articles),
  );
}

function simpleHash(value) {
  let hash = 0;
  for (let index = 0; index < value.length; index += 1) {
    hash = (hash << 5) - hash + value.charCodeAt(index);
    hash |= 0;
  }
  return Math.abs(hash).toString(36);
}

export { ANALYSIS_ARCHIVE_CHANGED_EVENT };
