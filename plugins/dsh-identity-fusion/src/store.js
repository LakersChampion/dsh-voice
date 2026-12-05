import { mkdirSync } from 'node:fs'
import { dirname } from 'node:path'
import { DatabaseSync } from 'node:sqlite'

export class IdentityStore {
  constructor(path) {
    if (path !== ':memory:') mkdirSync(dirname(path), { recursive: true })
    this.db = new DatabaseSync(path)
    this.db.exec(`
      PRAGMA journal_mode = WAL;
      PRAGMA foreign_keys = ON;
      PRAGMA busy_timeout = 5000;

      CREATE TABLE IF NOT EXISTS devices (
        device_id TEXT PRIMARY KEY,
        kind TEXT NOT NULL DEFAULT 'mobile',
        label TEXT,
        mac TEXT,
        ip TEXT,
        fingerprint TEXT,
        first_seen_ms INTEGER NOT NULL,
        last_seen_ms INTEGER NOT NULL,
        metadata_json TEXT NOT NULL DEFAULT '{}'
      );

      CREATE TABLE IF NOT EXISTS voice_profiles (
        profile_id TEXT PRIMARY KEY,
        display_name TEXT,
        first_seen_ms INTEGER NOT NULL,
        last_seen_ms INTEGER NOT NULL,
        metadata_json TEXT NOT NULL DEFAULT '{}'
      );

      CREATE TABLE IF NOT EXISTS device_events (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        device_id TEXT NOT NULL REFERENCES devices(device_id) ON DELETE CASCADE,
        event_type TEXT NOT NULL,
        at_ms INTEGER NOT NULL,
        source TEXT,
        metadata_json TEXT NOT NULL DEFAULT '{}'
      );

      CREATE INDEX IF NOT EXISTS device_events_time
        ON device_events (at_ms, device_id);

      CREATE TABLE IF NOT EXISTS voice_events (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        profile_id TEXT NOT NULL REFERENCES voice_profiles(profile_id) ON DELETE CASCADE,
        event_type TEXT NOT NULL,
        at_ms INTEGER NOT NULL,
        session_id TEXT,
        confidence REAL,
        metadata_json TEXT NOT NULL DEFAULT '{}'
      );

      CREATE INDEX IF NOT EXISTS voice_events_time
        ON voice_events (at_ms, profile_id);

      CREATE TABLE IF NOT EXISTS speaker_device_bindings (
        speaker_id TEXT NOT NULL,
        device_id TEXT NOT NULL REFERENCES devices(device_id) ON DELETE CASCADE,
        probability REAL NOT NULL DEFAULT 0,
        status TEXT NOT NULL DEFAULT 'candidate',
        support_reviews INTEGER NOT NULL DEFAULT 0,
        contradiction_reviews INTEGER NOT NULL DEFAULT 0,
        first_assessed_ms INTEGER NOT NULL,
        last_assessed_ms INTEGER NOT NULL,
        source TEXT NOT NULL DEFAULT 'llm',
        summary TEXT,
        evidence_json TEXT NOT NULL DEFAULT '{}',
        PRIMARY KEY (speaker_id, device_id)
      );

      CREATE INDEX IF NOT EXISTS bindings_device
        ON speaker_device_bindings (device_id, status, probability DESC);

      CREATE TABLE IF NOT EXISTS ownership_assessments (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        review_id TEXT NOT NULL,
        speaker_id TEXT NOT NULL,
        device_id TEXT NOT NULL,
        probability REAL NOT NULL,
        effective_probability REAL NOT NULL,
        evidence_json TEXT NOT NULL,
        counter_evidence_json TEXT NOT NULL,
        summary TEXT,
        model TEXT,
        created_at_ms INTEGER NOT NULL
      );

      CREATE INDEX IF NOT EXISTS assessments_pair_time
        ON ownership_assessments (speaker_id, device_id, created_at_ms DESC);

      CREATE TABLE IF NOT EXISTS review_runs (
        id TEXT PRIMARY KEY,
        started_at_ms INTEGER NOT NULL,
        finished_at_ms INTEGER,
        status TEXT NOT NULL,
        window_start_ms INTEGER NOT NULL,
        window_end_ms INTEGER NOT NULL,
        pair_count INTEGER NOT NULL DEFAULT 0,
        error TEXT
      );

      CREATE TABLE IF NOT EXISTS state (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL
      );
    `)
  }

  recordDeviceEvent(event) {
    const atMs = event.atMs
    this.db.prepare(`
      INSERT INTO devices
        (device_id, kind, label, mac, ip, fingerprint,
         first_seen_ms, last_seen_ms, metadata_json)
      VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
      ON CONFLICT(device_id) DO UPDATE SET
        kind = excluded.kind,
        label = COALESCE(excluded.label, devices.label),
        mac = COALESCE(excluded.mac, devices.mac),
        ip = COALESCE(excluded.ip, devices.ip),
        fingerprint = COALESCE(excluded.fingerprint, devices.fingerprint),
        last_seen_ms = MAX(devices.last_seen_ms, excluded.last_seen_ms),
        metadata_json = excluded.metadata_json
    `).run(
      event.deviceId,
      event.kind ?? 'mobile',
      event.label ?? null,
      event.mac ?? null,
      event.ip ?? null,
      event.fingerprint ?? null,
      atMs,
      atMs,
      JSON.stringify(event.metadata ?? {}),
    )
    const result = this.db.prepare(`
      INSERT INTO device_events
        (device_id, event_type, at_ms, source, metadata_json)
      VALUES (?, ?, ?, ?, ?)
    `).run(
      event.deviceId,
      event.eventType,
      atMs,
      event.source ?? null,
      JSON.stringify(event.metadata ?? {}),
    )
    return {
      event_id: Number(result.lastInsertRowid),
      device: this.getDevice(event.deviceId),
    }
  }

  recordVoiceEvent(event) {
    const atMs = event.atMs
    this.db.prepare(`
      INSERT INTO voice_profiles
        (profile_id, display_name, first_seen_ms, last_seen_ms, metadata_json)
      VALUES (?, ?, ?, ?, ?)
      ON CONFLICT(profile_id) DO UPDATE SET
        display_name = COALESCE(excluded.display_name, voice_profiles.display_name),
        last_seen_ms = MAX(voice_profiles.last_seen_ms, excluded.last_seen_ms),
        metadata_json = excluded.metadata_json
    `).run(
      event.speakerId,
      event.displayName ?? null,
      atMs,
      atMs,
      JSON.stringify(event.metadata ?? {}),
    )
    const result = this.db.prepare(`
      INSERT INTO voice_events
        (profile_id, event_type, at_ms, session_id, confidence, metadata_json)
      VALUES (?, ?, ?, ?, ?, ?)
    `).run(
      event.speakerId,
      event.eventType,
      atMs,
      event.sessionId ?? null,
      event.confidence ?? null,
      JSON.stringify(event.metadata ?? {}),
    )
    return {
      event_id: Number(result.lastInsertRowid),
      voice_profile: this.getVoiceProfile(event.speakerId),
    }
  }

  getDevice(deviceId) {
    return this.db.prepare(`
      SELECT device_id, kind, label, mac, ip, fingerprint,
             first_seen_ms, last_seen_ms, metadata_json
      FROM devices WHERE device_id = ?
    `).get(deviceId)
  }

  getVoiceProfile(profileId) {
    return this.db.prepare(`
      SELECT profile_id, display_name, first_seen_ms, last_seen_ms, metadata_json
      FROM voice_profiles WHERE profile_id = ?
    `).get(profileId)
  }

  candidatePairs(windowStartMs, windowEndMs, coOccurrenceWindowMs, limit) {
    return this.db.prepare(`
      SELECT DISTINCT
        v.profile_id AS speaker_id,
        d.device_id AS device_id
      FROM voice_events v
      JOIN device_events d
        ON ABS(v.at_ms - d.at_ms) <= ?
      WHERE v.at_ms >= ? AND v.at_ms < ?
      UNION
      SELECT speaker_id, device_id
      FROM speaker_device_bindings
      WHERE status != 'expired'
      LIMIT ?
    `).all(
      coOccurrenceWindowMs,
      windowStartMs,
      windowEndMs,
      limit,
    )
  }

  eventsForPair(speakerId, deviceId, windowStartMs, windowEndMs) {
    const voiceEvents = this.db.prepare(`
      SELECT id, event_type, at_ms, session_id, confidence
      FROM voice_events
      WHERE profile_id = ? AND at_ms >= ? AND at_ms < ?
      ORDER BY at_ms ASC
    `).all(speakerId, windowStartMs, windowEndMs)
    const deviceEvents = this.db.prepare(`
      SELECT id, event_type, at_ms, source
      FROM device_events
      WHERE device_id = ? AND at_ms >= ? AND at_ms < ?
      ORDER BY at_ms ASC
    `).all(deviceId, windowStartMs, windowEndMs)
    return { voiceEvents, deviceEvents }
  }

  getBinding(speakerId, deviceId) {
    return this.db.prepare(`
      SELECT speaker_id, device_id, probability, status,
             support_reviews, contradiction_reviews,
             first_assessed_ms, last_assessed_ms,
             source, summary, evidence_json
      FROM speaker_device_bindings
      WHERE speaker_id = ? AND device_id = ?
    `).get(speakerId, deviceId)
  }

  putBinding(binding) {
    this.db.prepare(`
      INSERT INTO speaker_device_bindings
        (speaker_id, device_id, probability, status,
         support_reviews, contradiction_reviews,
         first_assessed_ms, last_assessed_ms,
         source, summary, evidence_json)
      VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
      ON CONFLICT(speaker_id, device_id) DO UPDATE SET
        probability = excluded.probability,
        status = excluded.status,
        support_reviews = excluded.support_reviews,
        contradiction_reviews = excluded.contradiction_reviews,
        last_assessed_ms = excluded.last_assessed_ms,
        source = excluded.source,
        summary = excluded.summary,
        evidence_json = excluded.evidence_json
    `).run(
      binding.speakerId,
      binding.deviceId,
      binding.probability,
      binding.status,
      binding.supportReviews,
      binding.contradictionReviews,
      binding.firstAssessedMs,
      binding.lastAssessedMs,
      binding.source,
      binding.summary ?? null,
      JSON.stringify(binding.evidence ?? {}),
    )
    return this.getBinding(binding.speakerId, binding.deviceId)
  }

  listBindings(options = {}) {
    const where = []
    const params = []
    if (options.status) {
      where.push('status = ?')
      params.push(options.status)
    }
    if (options.deviceId) {
      where.push('device_id = ?')
      params.push(options.deviceId)
    }
    if (options.speakerId) {
      where.push('speaker_id = ?')
      params.push(options.speakerId)
    }
    const sql = `
      SELECT speaker_id, device_id, probability, status,
             support_reviews, contradiction_reviews,
             first_assessed_ms, last_assessed_ms,
             source, summary, evidence_json
      FROM speaker_device_bindings
      ${where.length ? `WHERE ${where.join(' AND ')}` : ''}
      ORDER BY probability DESC, last_assessed_ms DESC
      LIMIT ?
    `
    return this.db.prepare(sql).all(...params, options.limit ?? 50)
  }

  confirmBinding(speakerId, deviceId, atMs) {
    this.db.exec('BEGIN IMMEDIATE')
    try {
      this.db.prepare(`
        UPDATE speaker_device_bindings
        SET status = 'rejected',
            probability = MIN(probability, 0.01),
            source = 'manual',
            last_assessed_ms = ?
        WHERE device_id = ? AND speaker_id != ? AND status = 'confirmed'
      `).run(atMs, deviceId, speakerId)
      const existing = this.getBinding(speakerId, deviceId)
      this.putBinding({
        speakerId,
        deviceId,
        probability: 1,
        status: 'confirmed',
        supportReviews: Math.max(existing?.support_reviews ?? 0, 1),
        contradictionReviews: 0,
        firstAssessedMs: existing?.first_assessed_ms ?? atMs,
        lastAssessedMs: atMs,
        source: 'manual',
        summary: 'Manually confirmed by the owner.',
        evidence: safeJson(existing?.evidence_json),
      })
      this.db.exec('COMMIT')
      return this.getBinding(speakerId, deviceId)
    } catch (error) {
      this.db.exec('ROLLBACK')
      throw error
    }
  }

  rejectBinding(speakerId, deviceId, atMs) {
    const existing = this.getBinding(speakerId, deviceId)
    return this.putBinding({
      speakerId,
      deviceId,
      probability: 0,
      status: 'rejected',
      supportReviews: 0,
      contradictionReviews: Math.max(existing?.contradiction_reviews ?? 0, 1),
      firstAssessedMs: existing?.first_assessed_ms ?? atMs,
      lastAssessedMs: atMs,
      source: 'manual',
      summary: 'Manually rejected by the owner.',
      evidence: {},
    })
  }

  deleteDevice(deviceId) {
    return this.db.prepare('DELETE FROM devices WHERE device_id = ?').run(deviceId)
  }

  createReviewRun(review) {
    this.db.prepare(`
      INSERT INTO review_runs
        (id, started_at_ms, status, window_start_ms, window_end_ms, pair_count)
      VALUES (?, ?, 'running', ?, ?, 0)
    `).run(review.id, review.startedAtMs, review.windowStartMs, review.windowEndMs)
  }

  finishReviewRun(id, result) {
    this.db.prepare(`
      UPDATE review_runs
      SET finished_at_ms = ?, status = ?, pair_count = ?, error = ?
      WHERE id = ?
    `).run(
      result.finishedAtMs,
      result.status,
      result.pairCount ?? 0,
      result.error ?? null,
      id,
    )
  }

  recordAssessment(assessment) {
    this.db.prepare(`
      INSERT INTO ownership_assessments
        (review_id, speaker_id, device_id, probability,
         effective_probability, evidence_json, counter_evidence_json,
         summary, model, created_at_ms)
      VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    `).run(
      assessment.reviewId,
      assessment.speakerId,
      assessment.deviceId,
      assessment.probability,
      assessment.effectiveProbability,
      JSON.stringify(assessment.evidence ?? []),
      JSON.stringify(assessment.counterEvidence ?? []),
      assessment.summary ?? null,
      assessment.model ?? null,
      assessment.createdAtMs,
    )
  }

  status(nowMs) {
    const counts = this.db.prepare(`
      SELECT
        (SELECT COUNT(*) FROM devices) AS devices,
        (SELECT COUNT(*) FROM voice_profiles) AS voice_profiles,
        (SELECT COUNT(*) FROM device_events) AS device_events,
        (SELECT COUNT(*) FROM voice_events) AS voice_events,
        (SELECT COUNT(*) FROM speaker_device_bindings
          WHERE status = 'confirmed') AS confirmed_bindings,
        (SELECT COUNT(*) FROM speaker_device_bindings
          WHERE status = 'probable') AS probable_bindings,
        (SELECT COUNT(*) FROM speaker_device_bindings
          WHERE status = 'candidate') AS candidate_bindings
    `).get()
    const lastReview = this.db.prepare(`
      SELECT id, started_at_ms, finished_at_ms, status,
             window_start_ms, window_end_ms, pair_count, error
      FROM review_runs
      ORDER BY started_at_ms DESC LIMIT 1
    `).get()
    return {
      generated_at: new Date(nowMs).toISOString(),
      ...counts,
      last_review: lastReview ?? null,
      last_review_date: this.getState('last_review_date'),
      last_error: this.getState('last_error'),
    }
  }

  getState(key) {
    return this.db.prepare('SELECT value FROM state WHERE key = ?').get(key)?.value
  }

  setState(key, value) {
    this.db.prepare(`
      INSERT INTO state (key, value) VALUES (?, ?)
      ON CONFLICT(key) DO UPDATE SET value = excluded.value
    `).run(key, String(value))
  }

  deleteState(key) {
    this.db.prepare('DELETE FROM state WHERE key = ?').run(key)
  }

  close() {
    this.db.close()
  }
}

function safeJson(value) {
  if (!value) return {}
  try {
    return JSON.parse(value)
  } catch {
    return {}
  }
}
