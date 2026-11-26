/**
 * Bereeze Central Dashboard — Offline Sync Client
 * ================================================
 * Drop this script into the POS/branch app.
 * It queues all data entries to IndexedDB when offline,
 * then automatically syncs them to the central server when back online.
 *
 * Usage:
 *   const sync = new BereezeSyncClient("https://your-server.com", "BRANCH_API_KEY");
 *   sync.queueBill(billData);     // call instead of direct server POST
 *   sync.queueStock(stockData);
 *   sync.queueCustomer(custData);
 */

class BereezeSyncClient {
  constructor(serverUrl, apiKey, options = {}) {
    this.serverUrl  = serverUrl.replace(/\/$/, "");
    this.apiKey     = apiKey;
    this.dbName     = "bereeze_sync_v1";
    this.storeName  = "queue";
    this.syncInterval = options.syncIntervalMs || 30_000;   // 30 s
    this.batchSize  = options.batchSize || 50;
    this.db         = null;
    this.syncing    = false;

    this._initDB().then(() => {
      this._startAutoSync();
      window.addEventListener("online", () => this._sync());
    });
  }

  /* ── IndexedDB init ──────────────────────────────────────────────────── */
  _initDB() {
    return new Promise((resolve, reject) => {
      const req = indexedDB.open(this.dbName, 1);
      req.onupgradeneeded = e => {
        const db    = e.target.result;
        const store = db.createObjectStore(this.storeName, { keyPath: "localId" });
        store.createIndex("status", "status");
        store.createIndex("createdAt", "createdAt");
      };
      req.onsuccess = e => { this.db = e.target.result; resolve(); };
      req.onerror   = e => reject(e.target.error);
    });
  }

  /* ── Queue helpers ───────────────────────────────────────────────────── */
  _makeLocalId() {
    return `${Date.now()}-${Math.random().toString(36).slice(2, 9)}`;
  }

  _enqueue(entityType, data) {
    return new Promise((resolve, reject) => {
      const record = {
        localId:    this._makeLocalId(),
        entityType,
        data:       { ...data, local_id: this._makeLocalId() },
        status:     "pending",
        createdAt:  new Date().toISOString(),
        attempts:   0,
      };
      const tx = this.db.transaction(this.storeName, "readwrite");
      tx.objectStore(this.storeName).add(record);
      tx.oncomplete = () => {
        this._sync();   // try immediately if online
        resolve(record.localId);
      };
      tx.onerror = e => reject(e.target.error);
    });
  }

  /** Queue a bill for sync */
  queueBill(billData)         { return this._enqueue("bill",     billData); }
  /** Queue a stock entry for sync */
  queueStock(stockData)       { return this._enqueue("stock",    stockData); }
  /** Queue a customer for sync */
  queueCustomer(customerData) { return this._enqueue("customer", customerData); }

  /* ── Auto sync ───────────────────────────────────────────────────────── */
  _startAutoSync() {
    setInterval(() => { if (navigator.onLine) this._sync(); }, this.syncInterval);
    if (navigator.onLine) this._sync();
  }

  async _sync() {
    if (this.syncing || !this.db) return;
    this.syncing = true;
    try {
      const pending = await this._getPending();
      if (pending.length === 0) return;

      // Batch
      for (let i = 0; i < pending.length; i += this.batchSize) {
        const batch = pending.slice(i, i + this.batchSize);
        await this._pushBatch(batch);
      }
    } catch (err) {
      console.warn("[BereezSync] Sync failed:", err.message || err);
    } finally {
      this.syncing = false;
    }
  }

  _getPending() {
    return new Promise((resolve, reject) => {
      const tx    = this.db.transaction(this.storeName, "readonly");
      const store = tx.objectStore(this.storeName);
      const idx   = store.index("status");
      const req   = idx.getAll("pending");
      req.onsuccess = () => resolve(req.result);
      req.onerror   = e => reject(e.target.error);
    });
  }

  async _pushBatch(batch) {
    const records = batch.map(r => ({
      local_id:    r.localId,
      entity_type: r.entityType,
      action:      "create",
      data:        r.data,
    }));

    const res = await fetch(`${this.serverUrl}/api/sync/push`, {
      method:  "POST",
      headers: {
        "Content-Type": "application/json",
        "X-API-Key":    this.apiKey,
      },
      body: JSON.stringify({ records }),
    });

    if (!res.ok) {
      // Mark all as failed
      await this._markBatch(batch, "error", `HTTP ${res.status}`);
      return;
    }

    const result = await res.json();
    for (const r of result.results) {
      const original = batch.find(b => b.localId === r.local_id);
      if (!original) continue;
      if (r.status === "ok") {
        await this._markRecord(original.localId, "done");
      } else {
        await this._incrementAttempts(original.localId, r.error);
      }
    }
  }

  _markRecord(localId, status, errorMsg = null) {
    return new Promise((resolve, reject) => {
      const tx    = this.db.transaction(this.storeName, "readwrite");
      const store = tx.objectStore(this.storeName);
      const req   = store.get(localId);
      req.onsuccess = () => {
        const r = req.result;
        if (!r) { resolve(); return; }
        r.status    = status;
        r.syncedAt  = new Date().toISOString();
        if (errorMsg) r.lastError = errorMsg;
        store.put(r);
      };
      tx.oncomplete = resolve;
      tx.onerror    = e => reject(e.target.error);
    });
  }

  _incrementAttempts(localId, errorMsg) {
    return new Promise((resolve, reject) => {
      const tx    = this.db.transaction(this.storeName, "readwrite");
      const store = tx.objectStore(this.storeName);
      const req   = store.get(localId);
      req.onsuccess = () => {
        const r = req.result;
        if (!r) { resolve(); return; }
        r.attempts++;
        r.lastError = errorMsg;
        // Give up after 5 attempts
        if (r.attempts >= 5) r.status = "failed";
        store.put(r);
      };
      tx.oncomplete = resolve;
      tx.onerror    = e => reject(e.target.error);
    });
  }

  async _markBatch(batch, status, errorMsg) {
    for (const r of batch) {
      await this._markRecord(r.localId, status, errorMsg);
    }
  }

  /* ── Status reporting ────────────────────────────────────────────────── */
  async getPendingCount() {
    const pending = await this._getPending();
    return pending.length;
  }

  async clearDone() {
    return new Promise((resolve, reject) => {
      const tx    = this.db.transaction(this.storeName, "readwrite");
      const store = tx.objectStore(this.storeName);
      const idx   = store.index("status");
      const req   = idx.openCursor(IDBKeyRange.only("done"));
      req.onsuccess = e => {
        const cursor = e.target.result;
        if (cursor) { cursor.delete(); cursor.continue(); }
      };
      tx.oncomplete = resolve;
      tx.onerror    = e => reject(e.target.error);
    });
  }
}

/* ── Export (CommonJS / ESM / Browser global) ──────────────────────────── */
if (typeof module !== "undefined" && module.exports) {
  module.exports = { BereezeSyncClient };
} else if (typeof window !== "undefined") {
  window.BereezeSyncClient = BereezeSyncClient;
}
