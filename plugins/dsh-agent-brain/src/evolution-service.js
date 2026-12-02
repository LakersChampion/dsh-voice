import { randomUUID } from 'node:crypto'
import {
  cpSync,
  existsSync,
  mkdirSync,
  readdirSync,
  rmSync,
} from 'node:fs'
import { join } from 'node:path'
import { DatabaseSync } from 'node:sqlite'

import {
  appendTextAtomic,
  readText,
  resolveInside,
  writeTextAtomic,
} from './files.js'

const REVIEW_SYSTEM = `You are the guarded self-evolution reviewer for a
private voice assistant. Most conversations require NO evolution. Act only
when there is durable, reusable value.

Primary signals:
1. A reusable workflow justifies a new personal skill, or an existing personal
   skill has a structural error.
2. A promised task is unfinished and can be made actionable now.
3. A stable preference, person, relationship, commitment, rule, or decision
   should be remembered.
4. A conversation produced durable reference knowledge worth a Markdown page.

Do not capture greetings, small talk, one-off task narratives, transient
errors, missing credentials, or negative claims about tools. Never invent
facts. Never describe home presence as attendance or proof of work.

Return ONLY one JSON object:
{
  "silent": boolean,
  "summary": "short user-facing summary in the user's language",
  "daily_memory": ["short bullet"],
  "core_memory_append": ["short durable bullet"],
  "core_memory_remove": ["exact existing bullet text to remove"],
  "open_loops": ["actionable unfinished item"],
  "knowledge_pages": [
    {"path": "category/page.md", "title": "...", "content": "Markdown body"}
  ],
  "skills": [
    {"name": "kebab-case", "description": "...", "instructions": "..."}
  ]
}

Use empty arrays when no change is needed. Set silent=true when all arrays are
empty. Keep every array small.`

export class EvolutionService {
  constructor(options) {
    this.root = options.root
    this.memory = options.memory
    this.knowledge = options.knowledge
    this.llm = options.llm
    this.getAgents = options.getAgents
    this.logger = options.logger
    this.now = options.now ?? Date.now
    this.idleMs = options.idleMinutes * 60_000
    this.minTurns = options.minTurns
    this.pollMs = options.pollSeconds * 1_000
    this.deepDreamHour = options.deepDreamHour
    this.deepDreamMinute = options.deepDreamMinute
    this.maxReviewChars = options.maxReviewChars
    this.enabled = options.enabled
    this.timeZone = options.timeZone ?? 'Asia/Shanghai'
    this.backupsDir = join(this.root, 'backups')
    mkdirSync(this.backupsDir, { recursive: true })
    this.db = new DatabaseSync(join(this.root, 'evolution-state.sqlite'))
    this.db.exec(`
      PRAGMA journal_mode = WAL;
      CREATE TABLE IF NOT EXISTS sessions (
        session_id TEXT PRIMARY KEY,
        turns INTEGER NOT NULL DEFAULT 0,
        last_activity_ms INTEGER NOT NULL,
        processed_seq INTEGER NOT NULL DEFAULT -1
      );
      CREATE TABLE IF NOT EXISTS state (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL
      );
      CREATE TABLE IF NOT EXISTS backups (
        id TEXT PRIMARY KEY,
        created_at_ms INTEGER NOT NULL,
        summary TEXT NOT NULL,
        files TEXT NOT NULL
      );
    `)
    this.timer = undefined
    this.inFlight = undefined
    this.dreamInFlight = undefined
    this.forcedSessionId = undefined
    this.active = false
  }

  start() {
    if (this.active) return () => undefined
    this.active = true
    const tick = () => {
      void this.scan().catch(error => {
        this.logger?.warn(`dsh-agent-brain: evolution scan failed: ${String(error)}`)
      })
    }
    this.timer = setInterval(tick, this.pollMs)
    this.timer.unref?.()
    tick()
    return () => {
      this.active = false
      if (this.timer !== undefined) clearInterval(this.timer)
      this.timer = undefined
    }
  }

  onSessionEvent(session, event) {
    if (event?.type !== 'turn/end') return
    const sessionId = session.id ?? session.header?.id
    if (!sessionId) return
    const now = this.now()
    this.db.prepare(`
      INSERT INTO sessions (session_id, turns, last_activity_ms, processed_seq)
      VALUES (?, 1, ?, -1)
      ON CONFLICT(session_id) DO UPDATE SET
        turns = turns + 1,
        last_activity_ms = excluded.last_activity_ms
    `).run(sessionId, now)
  }

  noteActivity(sessionId) {
    if (!sessionId) return
    this.db.prepare(`
      UPDATE sessions SET last_activity_ms = ? WHERE session_id = ?
    `).run(this.now(), sessionId)
  }

  async scan() {
    if (!this.active || !this.enabled || !this.llm.available) return 0
    if (this.inFlight !== undefined) return this.inFlight
    this.inFlight = (async () => {
      await this.#nightlyDream()
      return this.#scanSessions()
    })().finally(() => {
      this.inFlight = undefined
    })
    return this.inFlight
  }

  async deepDream(options = {}) {
    if (!this.enabled) throw new Error('Deep Dream is disabled')
    if (this.dreamInFlight !== undefined) return this.dreamInFlight
    this.dreamInFlight = (async () => {
      const date = options.date ?? this.localDate()
      const backupId = this.#createBackup(`Deep Dream ${date}`)
      try {
        const result = await this.memory.deepDream(date)
        if (!result.changed) {
          this.#deleteBackup(backupId)
          return result
        }
        return { ...result, date, backup_id: backupId }
      } catch (error) {
        await this.undo(backupId)
        throw error
      }
    })().finally(() => {
      this.dreamInFlight = undefined
    })
    return this.dreamInFlight
  }

  async runNow(sessionId) {
    if (!this.enabled) throw new Error('Self-evolution is disabled')
    const rows = sessionId
      ? this.db.prepare(`
        SELECT session_id AS sessionId, turns,
               last_activity_ms AS lastActivityMs,
               processed_seq AS processedSeq
        FROM sessions WHERE session_id = ?
      `).all(sessionId)
      : this.db.prepare(
        `SELECT session_id AS sessionId, turns,
                last_activity_ms AS lastActivityMs,
                processed_seq AS processedSeq
         FROM sessions ORDER BY last_activity_ms DESC LIMIT 1`,
      ).all()
    if (!rows.length) return { changed: false, reason: 'no eligible session' }
    const agent = this.getAgents().find(item => item.id === rows[0].sessionId)
    if (agent?.status === 'running') {
      this.forcedSessionId = rows[0].sessionId
      return {
        changed: false,
        queued: true,
        session_id: rows[0].sessionId,
        reason: 'agent is running; queued for the next idle scan',
      }
    }
    return this.#runReview(rows[0])
  }

  status() {
    const sessions = this.db.prepare(`
      SELECT session_id AS sessionId, turns, last_activity_ms AS lastActivityMs,
             processed_seq AS processedSeq
      FROM sessions
      ORDER BY last_activity_ms DESC
      LIMIT 20
    `).all()
    return {
      enabled: this.enabled,
      llm_available: this.llm.available,
      idle_minutes: this.idleMs / 60_000,
      min_turns: this.minTurns,
      active_scan: this.inFlight !== undefined,
      queued_session_id: this.forcedSessionId ?? null,
      sessions,
      stats: this.memory.index.stats(),
      embedding_error: this.memory.embedding.lastError,
    }
  }

  async undo(backupId) {
    const row = this.db.prepare(
      'SELECT id, files FROM backups WHERE id = ?',
    ).get(backupId)
    if (!row) throw new Error(`Unknown backup id: ${backupId}`)
    const backupRoot = resolveInside(this.backupsDir, row.id)
    if (!existsSync(backupRoot)) throw new Error(`Backup files are missing: ${backupId}`)
    for (const entry of readdirSync(backupRoot, { withFileTypes: true })) {
      const destination = resolveInside(this.root, entry.name)
      rmSync(destination, { recursive: true, force: true })
      cpSync(join(backupRoot, entry.name), join(this.root, entry.name), {
        recursive: true,
        force: true,
      })
    }
    await this.memory.rebuildIndex()
    return { restored: true, backup_id: backupId }
  }

  close() {
    this.active = false
    if (this.timer !== undefined) clearInterval(this.timer)
    this.timer = undefined
    this.db.close()
  }

  async #scanSessions() {
    const now = this.now()
    const rows = this.db.prepare(`
      SELECT session_id AS sessionId, turns, last_activity_ms AS lastActivityMs,
             processed_seq AS processedSeq
      FROM sessions
      WHERE turns >= ?
      ORDER BY last_activity_ms ASC
    `).all(this.minTurns)
    let changed = 0
    for (const row of rows) {
      const forced = this.forcedSessionId === row.sessionId
      if (!forced && now - Number(row.lastActivityMs) < this.idleMs) continue
      const agent = this.getAgents().find(item => item.id === row.sessionId)
      if (!agent || agent.status === 'running') continue
      const result = await this.#runReview(row, agent)
      if (forced) this.forcedSessionId = undefined
      if (result.changed) changed += 1
    }
    return changed
  }

  async #runReview(row, suppliedAgent) {
    const agent = suppliedAgent
      ?? this.getAgents().find(item => item.id === row.sessionId)
    if (!agent) return { changed: false, reason: 'agent is not live' }
    if (agent.status === 'running') {
      return { changed: false, reason: 'agent is running' }
    }
    const events = agent.session.snapshotEvents()
    const newEvents = events.filter(event => Number(event.seq) > Number(row.processedSeq))
    const transcript = buildTranscript(newEvents).slice(-this.maxReviewChars)
    const lastSeq = events.length ? Number(events.at(-1).seq) : Number(row.processedSeq)
    if (!transcript.trim()) {
      this.#advanceSession(row.sessionId, lastSeq)
      return { changed: false, reason: 'no new transcript' }
    }
    const review = await this.llm.completeJson(
      REVIEW_SYSTEM,
      [
        'Review the following new conversation material.',
        `Current time: ${new Date(this.now()).toISOString()}`,
        '',
        '## Current core memory',
        readText(join(this.root, 'MEMORY.md')),
        '',
        '## Current open loops',
        readText(join(this.root, 'UNFINISHED.md')),
        '',
        '## Recent home presence evidence',
        this.memory.presenceSummary(),
        '',
        '## Conversation transcript',
        '<transcript>',
        transcript,
        '</transcript>',
      ].join('\n'),
      { maxTokens: 4_096, temperature: 0 },
    )
    if (!review) throw new Error('Self-evolution returned invalid JSON')
    const changes = normalizeReview(review)
    if (changes.silent || changes.empty) {
      this.#advanceSession(row.sessionId, lastSeq)
      return { changed: false, reason: 'silent' }
    }

    const backupId = this.#createBackup(changes.summary)
    try {
      let changed = this.memory.applyCoreUpdates(
        changes.coreMemoryAppend,
        changes.coreMemoryRemove,
      )
      changed = this.memory.writeOpenLoops(changes.openLoops) || changed
      changed = await this.memory.appendDailyBullets(changes.dailyMemory) || changed
      for (const page of changes.knowledgePages) {
        await this.knowledge.writePage(page.path, page.title, page.content)
        changed = true
      }
      for (const skill of changes.skills) {
        const path = resolveInside(this.root, join('skills', skill.name, 'SKILL.md'))
        writeTextAtomic(
          path,
          `# ${skill.name}\n\n${skill.description}\n\n${skill.instructions}\n`,
        )
        changed = true
      }
      await this.memory.rebuildIndex()
      if (!changed) {
        rmSync(resolveInside(this.backupsDir, backupId), {
          recursive: true,
          force: true,
        })
        this.db.prepare('DELETE FROM backups WHERE id = ?').run(backupId)
        this.#advanceSession(row.sessionId, lastSeq)
        return { changed: false, reason: 'review produced no effective changes' }
      }
      appendTextAtomic(
        join(this.root, 'memory', 'evolution', `${this.localDate()}.md`),
        `\n## ${this.localTime()}\n\n${changes.summary}\n\n_backup_id: ${backupId}_\n`,
      )
      this.#injectEvolutionRecord(agent, changes.summary, backupId)
      this.#advanceSession(row.sessionId, lastSeq)
      return {
        changed: true,
        backup_id: backupId,
        summary: changes.summary,
      }
    } catch (error) {
      await this.undo(backupId)
      throw error
    }
  }

  #advanceSession(sessionId, lastSeq) {
    this.db.prepare(`
      UPDATE sessions
      SET turns = 0, processed_seq = ?, last_activity_ms = ?
      WHERE session_id = ?
    `).run(lastSeq, this.now(), sessionId)
  }

  #injectEvolutionRecord(agent, summary, backupId) {
    try {
      agent.inject({
        id: `evolution-${randomUUID()}`,
        role: 'user',
        source: { kind: 'user' },
        content: [{
          type: 'text',
          text: `[EVOLUTION] ${summary}\n(backup_id: ${backupId})`,
        }],
      })
    } catch (error) {
      this.logger?.warn(`dsh-agent-brain: could not inject evolution record: ${String(error)}`)
    }
  }

  #createBackup(summary) {
    const id = `${this.localDate()}-${this.localTime().replaceAll(':', '')}-${randomUUID().slice(0, 8)}`
    const target = resolveInside(this.backupsDir, id)
    mkdirSync(target, { recursive: true })
    const entries = ['MEMORY.md', 'UNFINISHED.md', 'memory', 'skills', 'knowledge']
    const copied = []
    for (const entry of entries) {
      const source = join(this.root, entry)
      if (!existsSync(source)) continue
      cpSync(source, join(target, entry), { recursive: true, force: true })
      copied.push(entry)
    }
    this.db.prepare(`
      INSERT INTO backups (id, created_at_ms, summary, files)
      VALUES (?, ?, ?, ?)
    `).run(id, this.now(), summary, JSON.stringify(copied))
    return id
  }

  async #nightlyDream() {
    const parts = this.localParts()
    const targetMinute = this.deepDreamHour * 60 + this.deepDreamMinute
    const currentMinute = parts.hour * 60 + parts.minute
    const date = currentMinute >= targetMinute
      ? parts.date
      : shiftDate(parts.date, -1)
    const key = `deep_dream:${date}`
    const done = this.db.prepare('SELECT value FROM state WHERE key = ?').get(key)
    if (done) return 0
    this.db.prepare(
      'INSERT OR REPLACE INTO state (key, value) VALUES (?, ?)',
    ).run(key, 'started')
    try {
      const result = await this.deepDream({ date })
      return result.changed ? 1 : 0
    } catch (error) {
      this.db.prepare('DELETE FROM state WHERE key = ?').run(key)
      this.logger?.warn(`dsh-agent-brain: deep dream failed: ${String(error)}`)
      return 0
    }
  }

  localDate() {
    return this.localParts().date
  }

  localTime() {
    return `${String(this.localParts().hour).padStart(2, '0')}:${String(this.localParts().minute).padStart(2, '0')}`
  }

  localParts() {
    const parts = Object.fromEntries(
      new Intl.DateTimeFormat('en-CA', {
        timeZone: this.timeZone,
        year: 'numeric',
        month: '2-digit',
        day: '2-digit',
        hour: '2-digit',
        minute: '2-digit',
        hour12: false,
      }).formatToParts(new Date(this.now())).map(part => [part.type, part.value]),
    )
    return {
      date: `${parts.year}-${parts.month}-${parts.day}`,
      hour: Number(parts.hour),
      minute: Number(parts.minute),
    }
  }

  #deleteBackup(backupId) {
    rmSync(resolveInside(this.backupsDir, backupId), {
      recursive: true,
      force: true,
    })
    this.db.prepare('DELETE FROM backups WHERE id = ?').run(backupId)
  }
}

function buildTranscript(events) {
  const lines = []
  for (const event of events) {
    if (event.type === 'user/message' && event.data?.source?.kind === 'user') {
      const text = contentText(event.data.content)
      if (text) lines.push(`User: ${text}`)
    } else if (event.type === 'assistant/message') {
      const text = contentText(event.data?.message?.content)
      if (text) lines.push(`Assistant: ${text}`)
    }
  }
  return lines.join('\n')
}

function contentText(content) {
  if (typeof content === 'string') return content.trim()
  if (!Array.isArray(content)) return ''
  return content
    .filter(block => block?.type === 'text')
    .map(block => block.text ?? '')
    .join('\n')
    .trim()
}

function normalizeReview(value) {
  const arrays = {
    dailyMemory: stringArray(value.daily_memory, 20, 1_000),
    coreMemoryAppend: stringArray(value.core_memory_append, 10, 1_000),
    coreMemoryRemove: stringArray(value.core_memory_remove, 10, 1_000),
    openLoops: stringArray(value.open_loops, 30, 1_000),
    knowledgePages: pageArray(value.knowledge_pages),
    skills: skillArray(value.skills),
  }
  return {
    silent: value.silent === true,
    summary: String(value.summary || '').trim().slice(0, 2_000),
    ...arrays,
    empty: Object.values(arrays).every(items => items.length === 0),
  }
}

function stringArray(value, maxItems, maxLength) {
  if (!Array.isArray(value)) return []
  return value
    .filter(item => typeof item === 'string' && item.trim())
    .map(item => item.trim().slice(0, maxLength))
    .slice(0, maxItems)
}

function pageArray(value) {
  if (!Array.isArray(value)) return []
  return value
    .filter(item => item && typeof item.path === 'string' && typeof item.content === 'string')
    .map(item => ({
      path: item.path.replaceAll('\\', '/').replace(/^\/+/u, '').slice(0, 240),
      title: String(item.title || '').trim().slice(0, 200),
      content: item.content.trim().slice(0, 20_000),
    }))
    .filter(item => item.path.endsWith('.md') && !item.path.startsWith('..'))
    .slice(0, 8)
}

function skillArray(value) {
  if (!Array.isArray(value)) return []
  return value
    .filter(item => item && /^[a-z0-9][a-z0-9-]{0,80}$/u.test(item.name))
    .map(item => ({
      name: item.name,
      description: String(item.description || '').trim().slice(0, 500),
      instructions: String(item.instructions || '').trim().slice(0, 12_000),
    }))
    .slice(0, 4)
}

function shiftDate(dateKey, days) {
  const value = new Date(`${dateKey}T12:00:00.000Z`)
  value.setUTCDate(value.getUTCDate() + days)
  return value.toISOString().slice(0, 10)
}
