import assert from 'node:assert/strict'
import {
  existsSync,
  mkdirSync,
  mkdtempSync,
  readFileSync,
  rmSync,
  writeFileSync,
} from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import test from 'node:test'

import { EvolutionService } from '../src/evolution-service.js'
import { AgentBrainIndex } from '../src/index-store.js'
import { KnowledgeService } from '../src/knowledge-service.js'
import { AgentMemoryService } from '../src/memory-service.js'

test('self-evolution applies a guarded review and can undo it', async () => {
  const root = mkdtempSync(join(tmpdir(), 'dsh-brain-evolution-'))
  const index = new AgentBrainIndex(join(root, 'index.sqlite'))
  const embedding = {
    lastError: null,
    embed: async texts => texts.map(() => [1, 0, 0]),
  }
  const llm = {
    available: true,
    completeJson: async () => ({
      silent: false,
      summary: '记住用户喜欢简短回答，并保存一条语音偏好知识。',
      daily_memory: ['用户明确表示偏好简短回答。'],
      core_memory_append: ['用户偏好简短、直接的回答。'],
      core_memory_remove: [],
      open_loops: [],
      knowledge_pages: [{
        path: 'profile/preferences.md',
        title: '回答偏好',
        content: '用户希望默认回答简短、直接。',
      }],
      skills: [],
    }),
  }
  const memory = new AgentMemoryService({
    root,
    index,
    embedding,
    llm,
    presenceDatabasePath: null,
  })
  const knowledge = new KnowledgeService({
    root: join(root, 'knowledge'),
    brainRoot: root,
    index,
    embedding,
  })
  const injected = []
  const agent = {
    id: 'session-1',
    status: 'idle',
    session: {
      id: 'session-1',
      header: { id: 'session-1' },
      snapshotEvents: () => [
        {
          seq: 1,
          type: 'user/message',
          data: {
            role: 'user',
            source: { kind: 'user' },
            content: [{ type: 'text', text: '以后回答简短一点。' }],
          },
        },
        {
          seq: 2,
          type: 'assistant/message',
          data: {
            message: {
              role: 'assistant',
              content: [{ type: 'text', text: '明白。' }],
            },
          },
        },
      ],
    },
    inject: message => injected.push(message),
  }
  const service = new EvolutionService({
    root,
    memory,
    knowledge,
    llm,
    getAgents: () => [agent],
    enabled: true,
    idleMinutes: 10,
    minTurns: 1,
    pollSeconds: 30,
    deepDreamHour: 23,
    deepDreamMinute: 55,
    maxReviewChars: 16_000,
    now: () => Date.now(),
  })
  try {
    service.onSessionEvent(agent.session, { type: 'turn/end' })
    agent.status = 'running'
    const queued = await service.runNow('session-1')
    assert.equal(queued.queued, true)
    agent.status = 'idle'
    service.active = true
    assert.equal(await service.scan(), 1)
    assert.match(readFileSync(join(root, 'MEMORY.md'), 'utf8'), /简短、直接/u)
    assert.equal(injected.length, 1)
    assert.ok(existsSync(join(root, 'knowledge', 'profile', 'preferences.md')))

    const backup = service.db.prepare(
      'SELECT id FROM backups ORDER BY created_at_ms DESC LIMIT 1',
    ).get()
    await service.undo(backup.id)
    assert.doesNotMatch(readFileSync(join(root, 'MEMORY.md'), 'utf8'), /简短、直接/u)
    assert.equal(
      existsSync(join(root, 'knowledge', 'profile', 'preferences.md')),
      false,
    )
  } finally {
    service.close()
    index.close()
    rmSync(root, { recursive: true, force: true })
  }
})

test('Deep Dream catches up the previous day, backs up, and can undo', async () => {
  const root = mkdtempSync(join(tmpdir(), 'dsh-brain-dream-'))
  const index = new AgentBrainIndex(join(root, 'index.sqlite'))
  const embedding = {
    lastError: null,
    embed: async texts => texts.map(() => [1, 0, 0]),
  }
  const llm = {
    available: true,
    complete: async () => [
      '[MEMORY]',
      '- 用户喜欢简短回答。',
      '',
      '[DREAM]',
      '合并了语音偏好。',
    ].join('\n'),
  }
  const memory = new AgentMemoryService({
    root,
    index,
    embedding,
    llm,
    presenceDatabasePath: null,
  })
  const knowledge = new KnowledgeService({
    root: join(root, 'knowledge'),
    brainRoot: root,
    index,
    embedding,
  })
  const now = Date.parse('2026-12-01T16:10:00.000Z')
  const service = new EvolutionService({
    root,
    memory,
    knowledge,
    llm,
    getAgents: () => [],
    enabled: true,
    idleMinutes: 10,
    minTurns: 1,
    pollSeconds: 30,
    deepDreamHour: 23,
    deepDreamMinute: 55,
    maxReviewChars: 16_000,
    now: () => now,
    timeZone: 'Asia/Shanghai',
  })
  try {
    mkdirSync(join(root, 'memory'), { recursive: true })
    writeFileSync(
      join(root, 'memory', '2026-12-01.md'),
      '# Daily Memory\n\n- 用户希望回答简洁。\n',
      'utf8',
    )
    service.active = true
    assert.equal(await service.scan(), 0)
    assert.match(readFileSync(join(root, 'MEMORY.md'), 'utf8'), /简短回答/u)
    assert.ok(existsSync(join(root, 'memory', 'dreams', '2026-12-01.md')))
    const row = service.db.prepare(
      'SELECT key FROM state WHERE key = ?',
    ).get('deep_dream:2026-12-01')
    assert.ok(row)

    const backup = service.db.prepare(
      'SELECT id FROM backups ORDER BY created_at_ms DESC LIMIT 1',
    ).get()
    await service.undo(backup.id)
    assert.doesNotMatch(readFileSync(join(root, 'MEMORY.md'), 'utf8'), /简短回答/u)
  } finally {
    service.close()
    index.close()
    rmSync(root, { recursive: true, force: true })
  }
})
