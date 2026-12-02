import assert from 'node:assert/strict'
import { mkdtempSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import test from 'node:test'

import { AgentBrainIndex } from '../src/index-store.js'
import { KnowledgeService } from '../src/knowledge-service.js'

test('writes pages, maintains the index, and builds a link graph', async () => {
  const root = mkdtempSync(join(tmpdir(), 'dsh-brain-knowledge-'))
  const knowledgeRoot = join(root, 'knowledge')
  const index = new AgentBrainIndex(join(root, 'index.sqlite'))
  const embedding = { embed: async texts => texts.map(() => [1, 0, 0]) }
  const service = new KnowledgeService({
    root: knowledgeRoot,
    brainRoot: root,
    index,
    embedding,
  })
  try {
    await service.writePage(
      'concepts/memory.md',
      'Memory',
      'See [Knowledge](./knowledge.md).',
    )
    await service.writePage(
      'concepts/knowledge.md',
      'Knowledge',
      'Back to [Memory](./memory.md).',
    )
    const graph = service.graph()
    assert.equal(graph.nodes.length, 2)
    assert.equal(graph.links.length, 2)
    assert.match(service.read('index.md').content, /Memory/u)
  } finally {
    index.close()
    rmSync(root, { recursive: true, force: true })
  }
})
