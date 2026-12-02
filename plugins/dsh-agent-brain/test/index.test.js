import assert from 'node:assert/strict'
import { mkdtempSync, mkdirSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import test from 'node:test'

import { AgentBrainIndex } from '../src/index-store.js'

test('indexes memory and knowledge and combines keyword with vector search', async () => {
  const root = mkdtempSync(join(tmpdir(), 'dsh-brain-index-'))
  const index = new AgentBrainIndex(join(root, 'index.sqlite'))
  const embedding = {
    embed: async texts => texts.map(text => [
      text.includes('茶') || text.includes('tea') ? 1 : 0,
      text.includes('晚上') ? 1 : 0,
      0.5,
    ]),
  }
  try {
    writeFileSync(join(root, 'MEMORY.md'), '# Memory\n\n- 用户喜欢茉莉花茶。\n')
    mkdirSync(join(root, 'knowledge', 'life'), { recursive: true })
    writeFileSync(
      join(root, 'knowledge', 'life', 'evening.md'),
      '# Evening\n\n用户通常在晚上询问第二天的安排。\n',
    )

    const synced = await index.sync(root, embedding)
    assert.equal(synced.indexedFiles, 2)
    assert.equal(index.stats().vector_chunks, 2)

    const results = await index.search('晚上安排', embedding, { limit: 5 })
    assert.equal(results[0].source, 'knowledge')
    assert.match(results[0].path, /evening\.md/u)
  } finally {
    index.close()
    rmSync(root, { recursive: true, force: true })
  }
})

test('creates the database parent directory on first startup', () => {
  const root = mkdtempSync(join(tmpdir(), 'dsh-brain-index-layout-'))
  const databasePath = join(root, 'nested', 'brain', 'index.sqlite')
  let index
  try {
    index = new AgentBrainIndex(databasePath)
    assert.equal(index.stats().files, 0)
  } finally {
    index?.close()
    rmSync(root, { recursive: true, force: true })
  }
})

test('re-embeds unchanged files after the embedding service recovers', async () => {
  const root = mkdtempSync(join(tmpdir(), 'dsh-brain-index-recovery-'))
  const index = new AgentBrainIndex(join(root, 'index.sqlite'))
  const unavailable = { embed: async () => [] }
  const available = { embed: async texts => texts.map(() => [1, 0, 0]) }
  try {
    writeFileSync(join(root, 'MEMORY.md'), '# Memory\n\n- 用户偏好中文回答。\n')

    await index.sync(root, unavailable)
    assert.equal(index.stats().vector_chunks, 0)

    await index.sync(root, available)
    assert.equal(index.stats().vector_chunks, 1)
  } finally {
    index.close()
    rmSync(root, { recursive: true, force: true })
  }
})
