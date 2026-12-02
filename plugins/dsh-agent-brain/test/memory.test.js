import assert from 'node:assert/strict'
import { mkdtempSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import test from 'node:test'

import { AgentBrainIndex } from '../src/index-store.js'
import { AgentMemoryService } from '../src/memory-service.js'

test('stores daily and core memory and retrieves it through the hybrid index', async () => {
  const root = mkdtempSync(join(tmpdir(), 'dsh-brain-memory-'))
  const index = new AgentBrainIndex(join(root, 'index.sqlite'))
  const embedding = {
    lastError: null,
    embed: async texts => texts.map(text => [
      text.includes('茉莉') ? 1 : 0,
      text.includes('核心') ? 1 : 0,
      0.5,
    ]),
  }
  const memory = new AgentMemoryService({
    root,
    index,
    embedding,
    llm: { available: false },
    presenceDatabasePath: null,
  })
  try {
    await memory.remember('用户喜欢茉莉花茶。', 'daily')
    await memory.remember('用户偏好中文回答。', 'core')

    const results = await memory.search('茉莉花茶', 5)
    assert.ok(results.length > 0)
    assert.ok(results.some(result => result.text.includes('茉莉花茶')))

    const core = memory.get('MEMORY.md')
    assert.match(core.content, /用户偏好中文回答/u)
    assert.match(memory.systemPromptText(), /用户偏好中文回答/u)
    assert.ok(index.stats().vector_chunks >= 2)
  } finally {
    index.close()
    rmSync(root, { recursive: true, force: true })
  }
})
