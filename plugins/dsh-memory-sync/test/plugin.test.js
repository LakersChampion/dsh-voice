import assert from 'node:assert/strict'
import { mkdtempSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import test from 'node:test'
import { apply } from '../index.js'

function fakeContext() {
  const tools = []
  const listeners = new Map()
  let dispose
  const ctx = {
    logger: {
      info() {},
      warn() {},
    },
    agents: {
      list: () => [{ status: 'idle' }],
    },
    tools: {
      register(definition) {
        tools.push(definition)
      },
    },
    on(name, listener) {
      listeners.set(name, listener)
    },
    effect(callback) {
      dispose = callback()
    },
  }
  return {
    ctx,
    tools,
    listeners,
    dispose: () => dispose?.(),
  }
}

test('registers memory sync status and manual sync tools', async () => {
  const directory = mkdtempSync(join(tmpdir(), 'dsh-memory-sync-plugin-'))
  const memoryFile = join(directory, 'memory.jsonl')
  writeFileSync(memoryFile, '', 'utf8')
  const fixture = fakeContext()
  apply(fixture.ctx, {
    memoryFile,
    cloudUrl: 'http://127.0.0.1:9',
    cloudToken: 'test-token',
    namespace: 'user-one',
    deviceId: 'device-one',
    stateDatabasePath: join(directory, 'sync.sqlite'),
    idleMinutes: 5,
    pollSeconds: 30,
    requestTimeoutSeconds: 2,
    minObservationChars: 4,
  })

  assert.deepEqual(fixture.tools.map(tool => tool.name), [
    'memory_sync_status',
    'memory_sync_now',
  ])
  assert.deepEqual([...fixture.listeners.keys()].sort(), [
    'agent/created',
    'agent/status',
    'session/event',
  ])

  const status = await fixture.tools[0].execute(
    {},
    { signal: new AbortController().signal },
  )
  assert.equal(status.enabled, true)
  assert.equal(status.idle_threshold_seconds, 300)
  assert.equal(status.pending_ops, 0)

  await fixture.dispose()
})
