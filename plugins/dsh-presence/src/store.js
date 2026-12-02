/** Durable home-presence transitions and away intervals backed by Node's SQLite. */

import { mkdirSync } from 'node:fs'
import { dirname } from 'node:path'
import { DatabaseSync } from 'node:sqlite'

const SCHEMA = `
  PRAGMA journal_mode = WAL;
  PRAGMA synchronous = NORMAL;
  PRAGMA busy_timeout = 5000;

  CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
  );

  CREATE TABLE IF NOT EXISTS transitions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    at_ms INTEGER NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('arrived_home', 'left_home')),
    source TEXT NOT NULL,
    detail TEXT
  );
  CREATE INDEX IF NOT EXISTS transitions_at ON transitions (at_ms);

`

/** @param {string} value */
function boundedDetail(value) {
  if (value === undefined || value === null) return null
  return String(value).slice(0, 2_000)
}

/** Persistent personal home-presence state. */
export class PresenceStore {
  /** @param {string} databasePath */
  constructor(databasePath) {
    if (databasePath !== ':memory:') {
      mkdirSync(dirname(databasePath), { recursive: true })
    }
    this.databasePath = databasePath
    this.db = new DatabaseSync(databasePath)
    this.db.exec(SCHEMA)
    this.#ensureAwaySessions()
  }

  close() {
    this.db.close()
  }

  /** @param {string} identity */
  ensureDevice(identity) {
    const meta = this.meta()
    const existing = meta.device_identity ?? meta.phone_mac
    if (existing === undefined) {
      this.#setMeta({ device_identity: identity })
      return
    }
    if (meta.device_identity === undefined) {
      this.#setMeta({ device_identity: existing })
    }
    if (existing !== identity) {
      throw new Error(
        `Presence database belongs to ${existing}, not ${identity}; use a different databasePath`,
      )
    }
  }

  /** @param {string} identity */
  ensureMac(identity) {
    this.ensureDevice(identity)
  }

  /** @returns {Record<string, string>} */
  meta() {
    const rows = this.db.prepare('SELECT key, value FROM meta').all()
    return Object.fromEntries(rows.map(row => [row.key, row.value]))
  }

  /** @returns {{
   *   presence: 'present'|'absent'|null,
   *   baselineInitialized: boolean,
   *   lastSeenMs: number|null,
   *   absentSinceMs: number|null,
   *   lastProbeAtMs: number|null,
   *   lastProbeDetail: string|null,
   *   lastProbeError: string|null,
   * }} */
  state() {
    const meta = this.meta()
    const presence = meta.presence === 'present' || meta.presence === 'absent'
      ? meta.presence
      : null
    return {
      presence,
      baselineInitialized: meta.baseline_initialized === '1',
      lastSeenMs: numeric(meta.last_seen_ms),
      absentSinceMs: numeric(meta.absent_since_ms),
      lastProbeAtMs: numeric(meta.last_probe_at_ms),
      lastProbeDetail: meta.last_probe_detail ?? null,
      lastProbeError: meta.last_probe_error ?? null,
    }
  }

  /** @param {number} atMs @param {string} detail */
  setProbeSuccess(atMs, detail) {
    this.#setMeta({
      last_probe_at_ms: atMs,
      last_probe_detail: boundedDetail(detail),
      last_probe_error: null,
    })
  }

  /** @param {number} atMs @param {unknown} error */
  setProbeError(atMs, error) {
    this.#setMeta({
      last_probe_at_ms: atMs,
      last_probe_error: boundedDetail(error instanceof Error ? error.message : error),
    })
  }

  /** @param {number} absentSinceMs */
  setAbsencePending(absentSinceMs) {
    this.#setMeta({ absent_since_ms: absentSinceMs })
  }

  /**
   * @param {number} atMs
   * @param {string} source
   * @param {string|null} detail
   */
  markPresent(atMs, source, detail) {
    return this.#transaction(() => {
      const state = this.state()
      this.#setMeta({
        baseline_initialized: 1,
        presence: 'present',
        last_seen_ms: atMs,
        absent_since_ms: null,
      })
      if (!state.baselineInitialized || state.presence === 'present') return null

      const transition = this.#insertTransition(atMs, 'arrived_home', source, detail)
      this.db.prepare(`
        UPDATE away_sessions
        SET ended_ms = ?, end_source = ?
        WHERE id = (
          SELECT id FROM away_sessions WHERE ended_ms IS NULL ORDER BY id DESC LIMIT 1
        )
      `).run(atMs, source)
      return transition
    })
  }

  /**
   * @param {number} atMs
   * @param {string} source
   * @param {string|null} detail
   */
  markAbsent(atMs, source, detail) {
    return this.#transaction(() => {
      const state = this.state()
      this.#setMeta({
        baseline_initialized: 1,
        presence: 'absent',
        absent_since_ms: null,
      })
      if (!state.baselineInitialized || state.presence === 'absent') return null

      const transition = this.#insertTransition(atMs, 'left_home', source, detail)
      const open = this.openAwaySession()
      if (open === undefined) {
        this.db.prepare(`
          INSERT INTO away_sessions (started_ms, start_source)
          VALUES (?, ?)
        `).run(atMs, source)
      }
      return transition
    })
  }

  /** @param {number} startMs @param {number} endMs */
  transitionsBetween(startMs, endMs) {
    return this.db.prepare(`
      SELECT id, at_ms AS atMs, kind, source, detail
      FROM transitions
      WHERE at_ms >= ? AND at_ms < ?
      ORDER BY at_ms ASC, id ASC
    `).all(startMs, endMs)
  }

  /** @param {number} startMs @param {number} endMs */
  sessionsBetween(startMs, endMs) {
    return this.db.prepare(`
      SELECT id, started_ms AS startedMs, ended_ms AS endedMs,
             start_source AS startSource, end_source AS endSource
      FROM away_sessions
      WHERE started_ms < ? AND (ended_ms IS NULL OR ended_ms > ?)
      ORDER BY started_ms ASC, id ASC
    `).all(endMs, startMs)
  }

  openAwaySession() {
    return this.db.prepare(`
      SELECT id, started_ms AS startedMs, ended_ms AS endedMs,
             start_source AS startSource, end_source AS endSource
      FROM away_sessions
      WHERE ended_ms IS NULL
      ORDER BY id DESC
      LIMIT 1
    `).get()
  }

  openWorkSession() {
    return this.openAwaySession()
  }

  #ensureAwaySessions() {
    const tables = new Set(
      this.db.prepare(
        "SELECT name FROM sqlite_master WHERE type = 'table'",
      ).all().map(row => row.name),
    )
    if (tables.has('work_sessions') && !tables.has('away_sessions')) {
      this.db.exec('ALTER TABLE work_sessions RENAME TO away_sessions')
    }
    this.db.exec(`
      CREATE TABLE IF NOT EXISTS away_sessions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        started_ms INTEGER NOT NULL,
        ended_ms INTEGER,
        start_source TEXT NOT NULL,
        end_source TEXT
      );
      CREATE INDEX IF NOT EXISTS away_sessions_time
      ON away_sessions (started_ms, ended_ms);
    `)
  }

  /** @param {number} atMs @param {'arrived_home'|'left_home'} kind
   * @param {string} source @param {string|null} detail */
  #insertTransition(atMs, kind, source, detail) {
    const result = this.db.prepare(`
      INSERT INTO transitions (at_ms, kind, source, detail)
      VALUES (?, ?, ?, ?)
    `).run(atMs, kind, source, boundedDetail(detail))
    return {
      id: Number(result.lastInsertRowid),
      atMs,
      kind,
      source,
      detail: boundedDetail(detail),
    }
  }

  /** @param {Record<string, string|number|null|undefined>} values */
  #setMeta(values) {
    const statement = this.db.prepare(`
      INSERT INTO meta (key, value) VALUES (?, ?)
      ON CONFLICT(key) DO UPDATE SET value = excluded.value
    `)
    for (const [key, value] of Object.entries(values)) {
      if (value === null || value === undefined) {
        this.db.prepare('DELETE FROM meta WHERE key = ?').run(key)
      } else {
        statement.run(key, String(value))
      }
    }
  }

  /** @template T @param {() => T} callback @returns {T} */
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

/** Backward-compatible export for existing imports during upgrades. */
export const AttendanceStore = PresenceStore

/** @param {string|undefined} value */
function numeric(value) {
  if (value === undefined) return null
  const parsed = Number(value)
  return Number.isFinite(parsed) ? parsed : null
}
