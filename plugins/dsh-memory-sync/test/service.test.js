import assert from 'node:assert/strict'
import {
  mkdirSync,
  mkdtempSync,
  readFileSync,
  rmSync,
  writeFileSync,
} from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import test from 'node:test'
import {
  contentHash,
  documentSnapshotHash,
} from '../src/documents.js'
import {
  emptyGraph,
  graphHash,
  readMemoryGraph,
  writeGraphAtomically,
} from '../src/graph.js'
import { MemorySyncService } from '../src/service.js'
import { MemorySyncStore } from '../src/sync-store.js'

class FakeCloud {
  constructor() {
    this.calls = []
    this.documentCalls = []
    this.documents = []
    this.result = {
      revision: 1,
      snapshot: {
        entities: [{
          name: 'Alice',
          entityType: 'person',
          observations: ['likes tea'],
        }],
        relations: [],
      },
      snapshot_hash: '',
      accepted_ops: 0,
      ignored_ops: 0,
    }
  }

  async sync(request) {
    this.calls.push(request)
    for (const operation of request.operations) {
      if (operation.kind === 'entity_upsert') {
        const existing = this.result.snapshot.entities.find(
          entity => entity.name === operation.payload.name,
        )
        if (existing === undefined) {
          this.result.snapshot.entities.push({
            name: operation.payload.name,
            entityType: operation.payload.entityType,
            observations: [],
          })
        } else {
          existing.entityType = operation.payload.entityType
        }
      } else if (operation.kind === 'observation_upsert') {
        const entity = this.result.snapshot.entities.find(
          item => item.name === operation.payload.entityName,
        )
        if (entity !== undefined && !entity.observations.includes(operation.payload.observation)) {
          entity.observations.push(operation.payload.observation)
        }
      }
    }
    return {
      ...this.result,
      accepted_ops: request.operations.length,
      snapshot_hash: graphHash(this.result.snapshot),
    }
  }

  async syncDocuments(request) {
    this.documentCalls.push(request)
    let accepted = 0
    for (const change of request.documents) {
      const existing = this.documents.find(document => document.path === change.path)
      if (change.deleted) {
        if (existing === undefined) continue
        this.documents = this.documents.filter(
          document => document.path !== change.path,
        )
        accepted += 1
        continue
      }
      if (existing === undefined) {
        this.documents.push({
          path: change.path,
          content: change.content,
          content_hash: contentHash(change.content),
          revision: this.documentCalls.length,
        })
        accepted += 1
      } else if (existing.content !== change.content) {
        existing.content = change.content
        existing.content_hash = contentHash(change.content)
        existing.revision = this.documentCalls.length
        accepted += 1
      }
    }
    this.documents.sort((left, right) => left.path.localeCompare(right.path, 'en'))
    return {
      revision: this.documentCalls.length,
      documents: this.documents,
      snapshot_hash: documentSnapshotHash(this.documents),
      accepted_documents: accepted,
      ignored_documents: request.documents.length - accepted,
      conflict_documents: 0,
      rebased: false,
    }
  }
}

function fixture(options = {}) {
  const directory = mkdtempSync(join(tmpdir(), 'dsh-memory-service-'))
  const memoryFile = join(directory, 'memory.jsonl')
  const store = new MemorySyncStore(options.stateDatabasePath ?? ':memory:')
  const cloud = new FakeCloud()
  const clock = { now: 0 }
  const service = new MemorySyncService({
    memoryFile,
    cloud,
    store,
    idleMs: 5 * 60_000,
    pollMs: 30_000,
    minObservationChars: 4,
    agentBrainDir: options.agentBrainDir,
    getAgents: () => options.agents ?? [],
    now: () => clock.now,
  })
  service.active = true
  service.controller = new AbortController()
  return { service, store, cloud, memoryFile, directory, clock }
}

test('waits for five minutes and applies the merged cloud snapshot', async () => {
  const { service, store, cloud, memoryFile, directory, clock } = fixture()
  try {
    await writeGraphAtomically(memoryFile, {
      entities: [{
        name: 'Alice',
        entityType: 'person',
        observations: ['likes tea'],
      }],
      relations: [],
    })
    clock.now = 299_999
    await service.poll()
    assert.equal(cloud.calls.length, 0)
    clock.now = 300_000
    await service.poll()
    assert.equal(cloud.calls.length, 1)
    assert.equal(cloud.calls[0].operations.length, 2)
    assert.deepEqual(await readMemoryGraph(memoryFile), cloud.result.snapshot)
  } finally {
    store.close()
    rmSync(directory, { recursive: true, force: true })
  }
})

test('does not sync while an agent is running', async () => {
  const agents = [{ status: 'running' }]
  const { service, store, cloud, directory, clock } = fixture({ agents })
  try {
    clock.now = 10 * 60_000
    await service.poll()
    assert.equal(cloud.calls.length, 0)
    agents[0].status = 'idle'
    await service.poll()
    assert.equal(cloud.calls.length, 1)
  } finally {
    store.close()
    rmSync(directory, { recursive: true, force: true })
  }
})

test('semantic no-op changes do not enqueue operations', async () => {
  const { service, store, cloud, memoryFile, directory, clock } = fixture()
  try {
    await writeGraphAtomically(memoryFile, emptyGraph())
    clock.now = 300_000
    await service.poll()
    assert.equal(cloud.calls.length, 1)
    assert.equal(cloud.calls[0].operations.length, 0)
    assert.equal(store.pendingOps().length, 0)
  } finally {
    store.close()
    rmSync(directory, { recursive: true, force: true })
  }
})

test('a running agent prevents an idle background sync', async () => {
  const agents = [{ status: 'idle' }]
  const { service, store, directory, clock } = fixture({ agents })
  try {
    clock.now = 300_000
    agents[0].status = 'running'
    await service.poll()
    assert.equal(service.lastActivityAt, 0)
  } finally {
    store.close()
    rmSync(directory, { recursive: true, force: true })
  }
})

test('a stale pending batch does not overwrite newer local changes', async () => {
  const { service, store, cloud, memoryFile, directory, clock } = fixture()
  try {
    await writeGraphAtomically(memoryFile, {
      entities: [{
        name: 'Alice',
        entityType: 'person',
        observations: ['old fact'],
      }],
      relations: [],
    })
    clock.now = 300_000
    cloud.sync = async () => {
      throw new Error('offline')
    }
    await assert.rejects(service.poll(), /offline/u)
    await writeGraphAtomically(memoryFile, {
      entities: [{
        name: 'Alice',
        entityType: 'person',
        observations: ['old fact', 'new local fact'],
      }],
      relations: [],
    })
    cloud.sync = FakeCloud.prototype.sync.bind(cloud)
    await service.syncNow({ writeLocal: true })
    assert.ok(
      (await readMemoryGraph(memoryFile)).entities[0].observations.includes('new local fact'),
    )
  } finally {
    store.close()
    rmSync(directory, { recursive: true, force: true })
  }
})

test('syncs Agent Brain Markdown and pulls remote document changes', async () => {
  const directory = mkdtempSync(join(tmpdir(), 'dsh-memory-documents-'))
  try {
    const brain = join(directory, 'agent-brain')
    const memory = join(brain, 'MEMORY.md')
    mkdirSync(brain, { recursive: true })
    writeFileSync(memory, '# Memory\n\n- likes tea\n', 'utf8')
    const fixture = fixtureWithDirectory(directory, { agentBrainDir: brain })
    const { service, store, cloud, clock } = fixture

    clock.now = 300_000
    await service.poll()
    assert.equal(cloud.documentCalls.length, 1)
    assert.equal(cloud.documents.length, 1)
    assert.equal(cloud.documents[0].path, 'MEMORY.md')
    assert.equal(store.documentBases()['MEMORY.md'].hash, contentHash(
      '# Memory\n\n- likes tea\n',
    ))

    cloud.documents[0].content = '# Memory\n\n- likes jasmine tea\n'
    cloud.documents[0].content_hash = contentHash(cloud.documents[0].content)
    cloud.documents[0].revision = 2
    await service.syncNow({ reason: 'test', writeLocal: true })
    assert.equal(readFileSync(memory, 'utf8'), '# Memory\n\n- likes jasmine tea\n')
    assert.equal(
      store.documentBases()['MEMORY.md'].hash,
      contentHash(cloud.documents[0].content),
    )

    cloud.documents = []
    await service.syncNow({ reason: 'test', writeLocal: true })
    assert.throws(() => readFileSync(memory, 'utf8'), /ENOENT/u)
  } finally {
    rmSync(directory, { recursive: true, force: true })
  }
})

function fixtureWithDirectory(directory, options = {}) {
  const memoryFile = join(directory, 'memory.jsonl')
  const store = new MemorySyncStore(options.stateDatabasePath ?? ':memory:')
  const cloud = new FakeCloud()
  const clock = { now: 0 }
  const service = new MemorySyncService({
    memoryFile,
    cloud,
    store,
    idleMs: 5 * 60_000,
    pollMs: 30_000,
    minObservationChars: 4,
    agentBrainDir: options.agentBrainDir,
    getAgents: () => options.agents ?? [],
    now: () => clock.now,
  })
  service.active = true
  service.controller = new AbortController()
  return { service, store, cloud, memoryFile, directory, clock }
}
