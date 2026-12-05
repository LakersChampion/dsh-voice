import assert from 'node:assert/strict'
import { mkdtempSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import test from 'node:test'

import { apply } from '../index.js'

function fakeContext() {
  const tools = []
  const handlers = new Map()
  let contextDefinition
  let dispose
  const ctx = {
    logger: { info() {}, warn() {} },
    effect(callback) {
      dispose = callback()
    },
    on(eventName, handler) {
      handlers.set(eventName, handler)
    },
    systemPrompt: {
      context(definition) {
        contextDefinition = definition
      },
    },
    tools: {
      register(definition) {
        tools.push(definition)
      },
    },
  }
  return {
    ctx,
    tools,
    handlers,
    context: () => contextDefinition,
    dispose: () => dispose?.(),
  }
}

test('registers identity fusion tools and context', async () => {
  const root = mkdtempSync(join(tmpdir(), 'dsh-identity-plugin-'))
  const fixture = fakeContext()
  apply(fixture.ctx, {
    databasePath: join(root, 'identity.sqlite'),
    reviewHour: 2,
    reviewMinute: 0,
  })
  try {
    assert.deepEqual(fixture.tools.map(tool => tool.name), [
      'identity_status',
      'identity_record_device_event',
      'identity_record_voice_event',
      'identity_bindings',
      'identity_run_review',
      'identity_confirm_binding',
      'identity_reject_binding',
      'identity_delete_device',
    ])
    assert.equal(fixture.context().name, 'identity-fusion:device-bindings')
    const signal = new AbortController().signal
    const result = await fixture.tools[1].execute({
      device_id: 'phone-a',
      event_type: 'connected',
    }, { signal })
    assert.equal(result.device.device_id, 'phone-a')
    const status = await fixture.tools[0].execute({}, { signal })
    assert.equal(status.devices, 1)
    fixture.handlers.get('dsh-identity/device-event')({
      deviceId: 'phone-b',
      eventType: 'connected',
      atMs: Date.now(),
      source: 'presence:test',
      metadata: {},
    })
    const afterEvent = await fixture.tools[0].execute({}, { signal })
    assert.equal(afterEvent.devices, 2)
  } finally {
    await fixture.dispose()
    rmSync(root, { recursive: true, force: true })
  }
})
