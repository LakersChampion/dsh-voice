import assert from 'node:assert/strict'
import test from 'node:test'
import { apply } from '../index.js'

function fakeContext() {
  const tools = []
  let contextDefinition
  let dispose
  const ctx = {
    logger: {
      info() {},
      warn() {},
    },
    effect(callback) {
      dispose = callback()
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
    context: () => contextDefinition,
    dispose: () => dispose?.(),
  }
}

test('registers personal context and home-presence tools', async () => {
  const fixture = fakeContext()
  apply(fixture.ctx, {
    macAddress: 'AA:BB:CC:DD:EE:FF',
    databasePath: ':memory:',
    provider: 'command',
    command: [
      process.execPath,
      '-e',
      'console.log(JSON.stringify({present:true,ip:"192.168.1.10"}))',
    ],
    pollIntervalSeconds: 2,
    absenceGraceSeconds: 10,
    timeZone: 'Asia/Shanghai',
  })

  await new Promise(resolve => setTimeout(resolve, 250))
  assert.deepEqual(fixture.tools.map(tool => tool.name), [
    'home_presence_status',
    'home_presence_history',
    'home_presence_refresh',
  ])
  assert.equal(fixture.context().name, 'personal-context:phone-home')
  assert.equal(typeof fixture.context().text, 'function')

  const signal = new AbortController().signal
  const status = await fixture.tools[0].execute({}, { signal })
  assert.equal(status.presence, 'home')
  assert.equal(status.device_identity, 'mac:AA:BB:CC:DD:EE:FF')
  assert.equal(status.phone_mac, 'AA:BB:CC:DD:EE:FF')

  const history = await fixture.tools[1].execute({ days: 2 }, { signal })
  assert.equal(history.days.length, 2)

  await fixture.dispose()
})

test('supports a fixed IP identity without a stable MAC', async () => {
  const fixture = fakeContext()
  apply(fixture.ctx, {
    ipAddress: '192.168.1.10',
    databasePath: ':memory:',
    provider: 'command',
    command: [
      process.execPath,
      '-e',
      'console.log(JSON.stringify({present:true,ip:"192.168.1.10"}))',
    ],
    pollIntervalSeconds: 2,
    absenceGraceSeconds: 10,
    timeZone: 'Asia/Shanghai',
  })

  await new Promise(resolve => setTimeout(resolve, 250))
  const signal = new AbortController().signal
  const status = await fixture.tools[0].execute({}, { signal })
  assert.equal(status.presence, 'home')
  assert.equal(status.device_identity, 'ip:192.168.1.10')
  assert.equal(status.phone_mac, null)
  assert.equal(status.phone_ip, '192.168.1.10')
  await fixture.dispose()
})
