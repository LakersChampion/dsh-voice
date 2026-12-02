import assert from 'node:assert/strict'
import { mkdtempSync, readFileSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import test from 'node:test'
import {
  canonicalGraph,
  diffGraphs,
  graphHash,
  graphToJsonl,
  parseMemoryJsonl,
  writeGraphAtomically,
} from '../src/graph.js'

const base = {
  entities: [
    {
      name: 'Alice',
      entityType: 'person',
      observations: ['likes tea', 'lives in Shanghai'],
    },
    {
      name: 'Bob',
      entityType: 'person',
      observations: ['works with Alice'],
    },
  ],
  relations: [
    { from: 'Alice', to: 'Bob', relationType: 'knows' },
  ],
}

test('canonical parsing and JSONL round-trip ignore ordering', () => {
  const first = parseMemoryJsonl(graphToJsonl(base))
  const reordered = parseMemoryJsonl([
    JSON.stringify({
      type: 'entity',
      name: 'Bob',
      entityType: 'person',
      observations: ['works with Alice'],
    }),
    JSON.stringify({
      type: 'entity',
      name: 'Alice',
      entityType: 'person',
      observations: ['lives in Shanghai', 'likes tea'],
    }),
    JSON.stringify({
      type: 'relation',
      from: 'Alice',
      to: 'Bob',
      relationType: 'knows',
    }),
  ].join('\n'))
  assert.deepEqual(first, reordered)
  assert.equal(graphHash(first), graphHash(reordered))
  assert.deepEqual(canonicalGraph(first), first)
})

test('diff emits important entity and observation additions', () => {
  const current = {
    ...base,
    entities: [
      {
        ...base.entities[0],
        observations: [...base.entities[0].observations, 'prefers morning meetings'],
      },
      base.entities[1],
      {
        name: 'Acme',
        entityType: 'organization',
        observations: ['Alice works here'],
      },
    ],
    relations: [
      ...base.relations,
      { from: 'Alice', to: 'Acme', relationType: 'works_at' },
    ],
  }
  const diff = diffGraphs(
    base,
    current,
    { now: () => 123, randomId: () => crypto.randomUUID() },
  )
  assert.equal(diff.important, true)
  assert.equal(diff.counts.entity_upsert, 1)
  assert.equal(diff.counts.observation_upsert, 2)
  assert.equal(diff.counts.relation_upsert, 1)
})

test('short observations are not uploaded', () => {
  const current = {
    entities: [{
      name: 'Alice',
      entityType: 'person',
      observations: ['x', 'this is important'],
    }],
    relations: [],
  }
  const diff = diffGraphs(
    { entities: [], relations: [] },
    current,
    { minObservationChars: 4, now: () => 1, randomId: () => crypto.randomUUID() },
  )
  assert.equal(diff.counts.observation_upsert, 1)
  assert.equal(diff.operations.find(operation => operation.kind === 'observation_upsert').payload.observation, 'this is important')
})

test('deletes become tombstones', () => {
  const current = {
    entities: [{
      name: 'Alice',
      entityType: 'person',
      observations: ['likes tea'],
    }],
    relations: [],
  }
  const diff = diffGraphs(
    base,
    current,
    { now: () => 1, randomId: () => crypto.randomUUID() },
  )
  assert.ok(diff.operations.some(operation => (
    operation.kind === 'observation_delete'
    && operation.payload.observation === 'lives in Shanghai'
  )))
  assert.ok(diff.operations.some(operation => (
    operation.kind === 'entity_delete'
    && operation.payload.name === 'Bob'
  )))
})

test('atomic graph write replaces the local memory file', async () => {
  const directory = mkdtempSync(join(tmpdir(), 'dsh-memory-sync-'))
  const file = join(directory, 'memory.jsonl')
  try {
    await writeGraphAtomically(file, base)
    const first = readFileSync(file, 'utf8')
    await writeGraphAtomically(file, {
      entities: [{
        name: 'Alice',
        entityType: 'person',
        observations: ['prefers coffee'],
      }],
      relations: [],
    })
    const second = readFileSync(file, 'utf8')
    assert.notEqual(first, second)
    assert.equal(parseMemoryJsonl(second).entities[0].observations[0], 'prefers coffee')
  } finally {
    rmSync(directory, { recursive: true, force: true })
  }
})
