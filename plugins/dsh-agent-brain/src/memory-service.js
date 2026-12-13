import { existsSync, readdirSync } from 'node:fs'
import { join, resolve } from 'node:path'
import { DatabaseSync } from 'node:sqlite'

import {
  appendTextAtomic,
  ensureDirectory,
  readText,
  resolveInside,
  writeTextAtomic,
} from './files.js'

const EMPTY_MEMORY = `# Long-Term Memory

This file is loaded into every conversation. Keep only stable, useful facts,
preferences, decisions, and lessons.
`

const EMPTY_OPEN_LOOPS = `# Open Loops

Only unfinished tasks with enough information to act on belong here.
`

const DAILY_PROMPT = `You summarize one voice-assistant conversation into a
daily memory note. Return only concise Markdown bullets starting with "- ".
Keep durable decisions, preferences, commitments, plans, and meaningful
personal context. Ignore greetings, filler, transient errors, and secrets.
Do not infer work status from home presence. If nothing is worth keeping,
return exactly: NONE`

const DREAM_PROMPT = `You curate an AI assistant's long-term memory.

Inputs:
1. Current MEMORY.md.
2. Today's daily memory.
3. Current open loops.
4. Recent home-presence observations.

Never invent or infer facts not present in the inputs. Merge duplicates,
resolve contradictions in favor of newer evidence, remove transient noise,
and preserve stable preferences and commitments. Home presence must never be
described as attendance, work hours, productivity, or proof of employment.

Output exactly:
[MEMORY]
- core memory item

[DREAM]
short narrative of what was merged, corrected, or learned

Keep [MEMORY] under 50 bullets.`

export class AgentMemoryService {
  constructor(options) {
    this.root = options.root
    this.index = options.index
    this.embedding = options.embedding
    this.llm = options.llm
    this.logger = options.logger
    this.timeZone = options.timeZone ?? 'Asia/Shanghai'
    this.presenceDatabasePath = options.presenceDatabasePath
    // Global identity lives outside the per-session memory so the agent keeps
    // its own name no matter which voiceprint is talking.
    this.globalDir = options.globalDir ? resolve(options.globalDir) : this.root
    // Per-user brains and snapshots must never leak into this session's index
    // or be readable through memory_get.
    this.excludeDirs = options.excludeDirs ?? ['users', 'backups']
    this.excludePrefixes = this.excludeDirs.map(name => `${name}/` )
    this.memoryFile = join(this.root, 'MEMORY.md')
    this.openLoopsFile = join(this.root, 'UNFINISHED.md')
    this.memoryDir = join(this.root, 'memory')
    this.skillsDir = join(this.root, 'skills')
    this.knowledgeDir = join(this.root, 'knowledge')
    this.ensureLayout()
  }

  ensureLayout() {
    for (const directory of [
      this.root,
      this.memoryDir,
      join(this.memoryDir, 'dreams'),
      join(this.memoryDir, 'evolution'),
      this.skillsDir,
      this.knowledgeDir,
    ]) {
      ensureDirectory(directory)
    }
    if (!existsSync(this.memoryFile)) writeTextAtomic(this.memoryFile, EMPTY_MEMORY)
    if (!existsSync(this.openLoopsFile)) {
      writeTextAtomic(this.openLoopsFile, EMPTY_OPEN_LOOPS)
    }
  }

  systemPromptText() {
    const memory = readText(this.memoryFile).slice(0, 8_000)
    const identity = readText(join(this.globalDir, 'IDENTITY.md')).slice(0, 4_000)
    const openLoops = readText(this.openLoopsFile).slice(0, 4_000)
    const skills = this.#skillIndex().slice(0, 4_000)
    const knowledge = readText(join(this.knowledgeDir, 'index.md')).slice(0, 5_000)
    return [
      '<agent-identity>',
      'The identity below is global: it is who you are, regardless of who is',
      'speaking right now. It does not change from session to session. Only the',
      'way you address the current person comes from this session memory.',
      identity || '(none)',
      '</agent-identity>',
      '',
      '<agent-brain>',
      'Use this as durable personal context. Never claim a memory or knowledge',
      'item that is not present in these sections or returned by a tool.',
      '',
      '## Core memory',
      memory,
      '',
      '## Unfinished items',
      openLoops,
      '',
      '## Personal skills',
      skills || '(none)',
      '',
      '## Knowledge index',
      knowledge || '(empty)',
      '',
      'Before answering questions that may depend on prior personal details, use',
      'memory_search. For reference knowledge, use knowledge_search. When the',
      'user reveals a durable preference, commitment, plan, or important fact,',
      'call memory_remember proactively without asking permission.',
      '</agent-brain>',
    ].join('\n')
  }

  async rebuildIndex() {
    return this.index.sync(this.root, this.embedding, {
      excludeDirs: this.excludeDirs,
    })
  }

  async search(query, limit = 8) {
    return this.index.search(query, this.embedding, { limit })
  }

  get(path, startLine = 1, endLine = 200) {
    const normalized = String(path).replaceAll('\\', '/').replace(/^\/+/u, '')
    if (this.excludePrefixes.some(prefix => normalized.startsWith(prefix))) {
      throw new Error(`Path is outside this session: ${path}`)
    }
    if (!normalized.toLowerCase().endsWith('.md')) {
      throw new Error(`Only Markdown files can be read: ${path}`)
    }
    const fullPath = resolveInside(this.root, normalized)
    const content = readText(fullPath)
    if (!content) return null
    const lines = content.replaceAll('\r\n', '\n').split('\n')
    const start = Math.max(1, startLine)
    const end = Math.min(lines.length, Math.max(start, endLine))
    return {
      path,
      start_line: start,
      end_line: end,
      content: lines.slice(start - 1, end).join('\n'),
    }
  }

  async remember(text, tier = 'daily') {
    const normalized = String(text || '').trim()
    if (!normalized) throw new Error('memory_remember requires non-empty text')
    if (tier === 'core') {
      const current = readText(this.memoryFile)
      if (!current.includes(normalized)) {
        writeTextAtomic(this.memoryFile, `${current.trimEnd()}\n- ${normalized}\n`)
      }
    } else {
      const file = this.dailyFile()
      appendTextAtomic(file, `- ${this.localTime()} ${normalized}\n`)
    }
    await this.rebuildIndex()
    return { stored: true, tier, text: normalized }
  }

  applyCoreUpdates(append = [], remove = []) {
    let content = readText(this.memoryFile)
    for (const item of remove) {
      const target = String(item || '').trim()
      if (!target) continue
      content = content
        .split('\n')
        .filter(line => line.trim() !== `- ${target}` && line.trim() !== target)
        .join('\n')
    }
    const existing = content
    for (const item of append) {
      const target = String(item || '').trim().replace(/^-\s*/u, '')
      if (!target || existing.includes(target)) continue
      content = `${content.trimEnd()}\n- ${target}\n`
    }
    if (content !== readText(this.memoryFile)) {
      writeTextAtomic(this.memoryFile, content)
      return true
    }
    return false
  }

  writeOpenLoops(items) {
    const lines = [
      '# Open Loops',
      '',
      ...items
        .map(item => String(item || '').trim().replace(/^-\s*/u, ''))
        .filter(Boolean)
        .slice(0, 30)
        .map(item => `- ${item}`),
      '',
    ]
    const content = `${lines.join('\n').trimEnd()}\n`
    if (content === readText(this.openLoopsFile)) return false
    writeTextAtomic(this.openLoopsFile, content)
    return true
  }

  async summarizeTranscript(transcript) {
    if (!this.llm.available) return []
    const raw = await this.llm.complete(DAILY_PROMPT, transcript, {
      maxTokens: 700,
      temperature: 0,
    })
    if (!raw || raw.trim().toUpperCase() === 'NONE') return []
    return raw.split('\n')
      .map(line => line.trim())
      .filter(line => line.startsWith('- '))
      .slice(0, 20)
  }

  async appendDailyBullets(bullets) {
    const clean = bullets.filter(item => typeof item === 'string' && item.trim())
    if (!clean.length) return false
    const file = this.dailyFile()
    const existing = readText(file)
    const additions = clean
      .filter(item => !existing.includes(item.replace(/^-\s*/u, '')))
      .map(item => `- ${item.replace(/^-\s*/u, '').trim()}`)
    if (!additions.length) return false
    const prefix = existing ? '' : `# Daily Memory: ${this.localDate()}\n\n`
    appendTextAtomic(file, prefix + additions.join('\n') + '\n')
    await this.rebuildIndex()
    return true
  }

  async deepDream(dateKey = this.localDate()) {
    if (!this.llm.available) throw new Error('Deep Dream requires a configured API key')
    if (!/^\d{4}-\d{2}-\d{2}$/u.test(dateKey)) {
      throw new Error('Deep Dream date must use YYYY-MM-DD')
    }
    const daily = readText(join(this.memoryDir, `${dateKey}.md`)).trim()
    if (!daily) return { changed: false, reason: 'no daily memory' }
    const prompt = [
      '## Current MEMORY.md',
      readText(this.memoryFile).trim(),
      '',
      '## Today daily memory',
      daily,
      '',
      '## Open loops',
      readText(this.openLoopsFile).trim(),
      '',
      '## Recent home presence',
      this.presenceSummary(),
    ].join('\n')
    const raw = await this.llm.complete(DREAM_PROMPT, prompt, {
      maxTokens: 4_000,
      temperature: 0,
    })
    const memoryMatch = /\[MEMORY\]\s*([\s\S]*?)(?=\[DREAM\]|$)/u.exec(raw)
    const dreamMatch = /\[DREAM\]\s*([\s\S]*)$/u.exec(raw)
    if (!memoryMatch || !memoryMatch[1].trim()) {
      throw new Error('Deep Dream returned no [MEMORY] section')
    }
    writeTextAtomic(
      this.memoryFile,
      `# Long-Term Memory\n\n${memoryMatch[1].trim()}\n`,
    )
    if (dreamMatch?.[1]?.trim()) {
      writeTextAtomic(
        join(this.memoryDir, 'dreams', `${dateKey}.md`),
        `# Dream Diary: ${dateKey}\n\n${dreamMatch[1].trim()}\n`,
      )
    }
    await this.rebuildIndex()
    return { changed: true }
  }

  readDaily(days = 7) {
    const output = []
    let date = this.localDate()
    for (let offset = 0; offset < days; offset += 1) {
      const content = readText(join(this.memoryDir, `${date}.md`))
      if (content) output.push(`### ${date}\n${content}`)
      date = shiftDate(date, -1)
    }
    return output.join('\n\n')
  }

  presenceSummary(days = 14) {
    const path = this.presenceDatabasePath
    if (!path || !existsSync(path)) return '(not configured)'
    try {
      const db = new DatabaseSync(path)
      const since = Date.now() - days * 24 * 60 * 60 * 1_000
      const rows = db.prepare(`
        SELECT at_ms AS atMs, kind
        FROM transitions
        WHERE at_ms >= ?
        ORDER BY at_ms ASC
      `).all(since)
      db.close()
      if (!rows.length) return '(no recently recorded transitions)'
      return rows.slice(-80).map(row => (
        `${this.formatTimestamp(Number(row.atMs))} ${row.kind}`
      )).join('\n')
    } catch (error) {
      return `(presence data unavailable: ${String(error)})`
    }
  }

  dailyFile() {
    return join(this.memoryDir, `${this.localDate()}.md`)
  }

  localDate() {
    return this.formatParts(Date.now(), {
      year: 'numeric',
      month: '2-digit',
      day: '2-digit',
    }).replaceAll('/', '-')
  }

  localTime() {
    return this.formatParts(Date.now(), {
      hour: '2-digit',
      minute: '2-digit',
      hour12: false,
    })
  }

  formatTimestamp(timestamp) {
    return this.formatParts(timestamp, {
      year: 'numeric',
      month: '2-digit',
      day: '2-digit',
      hour: '2-digit',
      minute: '2-digit',
      hour12: false,
    })
  }

  formatParts(timestamp, options) {
    return new Intl.DateTimeFormat('en-CA', {
      timeZone: this.timeZone,
      ...options,
    }).format(new Date(timestamp))
  }

  #skillIndex() {
    if (!existsSync(this.skillsDir)) return ''
    const lines = []
    for (const name of readdirSync(this.skillsDir, { withFileTypes: true })
      .filter(entry => entry.isDirectory())
      .map(entry => entry.name)) {
      const path = join(this.skillsDir, name, 'SKILL.md')
      const content = readText(path)
      if (!content) continue
      const first = content.split('\n').find(line => line.trim())
      lines.push(`- ${name}: ${first?.replace(/^#+\s*/u, '') ?? ''}`)
    }
    return lines.join('\n')
  }
}

function shiftDate(dateKey, days) {
  const value = new Date(`${dateKey}T12:00:00.000Z`)
  value.setUTCDate(value.getUTCDate() + days)
  return value.toISOString().slice(0, 10)
}
