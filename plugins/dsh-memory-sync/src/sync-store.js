/** Local durable sync cursor and pending operation queue. */

import { mkdirSync } from 'node:fs'
import { dirname } from 'node:path'
import { DatabaseSync } from 'node:sqlite'
import { emptyGraph } from './graph.js'

const SCHEMA = `
  PRAGMA journal_mode = WAL;
  PRAGMA synchronous = NORMAL;
  PRAGMA busy_timeout = 5000;

  CREATE TABLE IF NOT EXISTS sync_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
  );

  CREATE TABLE IF NOT EXISTS pending_ops (
    op_id TEXT PRIMARY KEY,
    op_json TEXT NOT NULL,
    created_at_ms INTEGER NOT NULL
  );

  CREATE TABLE IF NOT EXISTS document_base (
    path TEXT PRIMARY KEY,
    content TEXT NOT NULL,
    content_hash TEXT NOT NULL
  );
`

export class MemorySyncStore {
  /** @param {string} databasePath */
  constructor(databasePath) {
    if (databasePath !== ':memory:') {
      mkdirSync(dirname(databasePath), { recursive: true })
    }
    this.db = new DatabaseSync(databasePath)
    this.db.exec(SCHEMA)
  }

  close() {
    this.db.close()
  }

  state() {
    const values = Object.fromEntries(
      this.db.prepare('SELECT key, value FROM sync_meta').all()
        .map(row => [row.key, row.value]),
    )
    let baseSnapshot = emptyGraph()
    if (values.base_snapshot) {
      try {
        baseSnapshot = JSON.parse(values.base_snapshot)
      } catch {
        // A corrupt cursor is repaired on the next successful cloud response.
      }
    }
    return {
      baseSnapshot,
      baseRevision: number(values.base_revision, 0),
      lastSyncedAtMs: nullableNumber(values.last_synced_at_ms),
      lastCloudHash: values.last_cloud_hash ?? null,
      lastDocumentHash: values.last_document_hash ?? null,
      lastError: values.last_error ?? null,
    }
  }

  documentBases() {
    return Object.fromEntries(
      this.db.prepare(`
        SELECT path, content, content_hash
        FROM document_base
        ORDER BY path
      `).all().map(row => [
        row.path,
        { content: row.content, hash: row.content_hash },
      ]),
    )
  }

  pendingOps() {
    return this.db.prepare(`
      SELECT op_json
      FROM pending_ops
      ORDER BY created_at_ms ASC, op_id ASC
    `).all().map(row => JSON.parse(row.op_json))
  }

  replacePending(operations) {
    this.#transaction(() => {
      this.db.exec('DELETE FROM pending_ops')
      const insert = this.db.prepare(`
        INSERT INTO pending_ops (op_id, op_json, created_at_ms)
        VALUES (?, ?, ?)
      `)
      const now = Date.now()
      for (const operation of operations) {
        insert.run(operation.op_id, JSON.stringify(operation), now)
      }
    })
  }

  acknowledge(result) {
    this.#transaction(() => {
      this.db.exec('DELETE FROM pending_ops')
      this.#setMeta({
        base_snapshot: JSON.stringify(result.snapshot),
        base_revision: result.revision,
        last_synced_at_ms: Date.now(),
        last_cloud_hash: result.snapshot_hash,
        last_error: null,
      })
    })
  }

  replaceDocumentBases(documents) {
    this.#transaction(() => {
      this.db.exec('DELETE FROM document_base')
      const insert = this.db.prepare(`
        INSERT INTO document_base (path, content, content_hash)
        VALUES (?, ?, ?)
      `)
      for (const document of documents) {
        insert.run(document.path, document.content, document.content_hash)
      }
    })
  }

  acknowledgeDocuments(result) {
    this.#setMeta({
      base_revision: result.revision,
      last_document_hash: result.snapshot_hash,
      last_error: null,
    })
  }

  setError(error) {
    this.#setMeta({
      last_error: String(error instanceof Error ? error.message : error).slice(0, 2_000),
    })
  }

  #setMeta(values) {
    const statement = this.db.prepare(`
      INSERT INTO sync_meta (key, value) VALUES (?, ?)
      ON CONFLICT(key) DO UPDATE SET value = excluded.value
    `)
    for (const [key, value] of Object.entries(values)) {
      if (value === null || value === undefined) {
        this.db.prepare('DELETE FROM sync_meta WHERE key = ?').run(key)
      } else {
        statement.run(key, String(value))
      }
    }
  }

  #transaction(callback) {
    this.db.exec('BEGIN IMMEDIATE')
    try {
      const result = callback()
      this.db.exec('COMMIT')
      return result
    } catch (error) {
      this.db.exec('ROLLBACK')
      throw error
    }
  }
}

function number(value, fallback) {
  const parsed = Number(value)
  return Number.isFinite(parsed) ? parsed : fallback
}

function nullableNumber(value) {
  if (value === undefined || value === null || value === '') return null
  const parsed = Number(value)
  return Number.isFinite(parsed) ? parsed : null
}
