import assert from 'node:assert/strict'
import { mkdtempSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { DatabaseSync } from 'node:sqlite'
import test from 'node:test'
import {
  CommandPresenceProvider,
  normalizeIpv4,
  normalizeMac,
  StaticPresenceProvider,
} from '../src/provider.js'
import { PresenceService } from '../src/service.js'
import { PresenceStore } from '../src/store.js'

function serviceFixture(options = {}) {
  const clock = { now: Date.UTC(2026, 10, 30, 0, 0, 0) }
  const store = new PresenceStore(options.databasePath ?? ':memory:')
  const provider = options.provider ?? new StaticPresenceProvider({ present: true })
  const service = new PresenceService({
    store,
    provider,
    identity: 'mac:AA:BB:CC:DD:EE:FF',
    macAddress: 'AA:BB:CC:DD:EE:FF',
    absenceGraceMs: options.absenceGraceMs ?? 180_000,
    pollIntervalMs: 15_000,
    timeZone: 'Asia/Shanghai',
    now: () => clock.now,
  })
  service.active = true
  return { service, store, provider, clock }
}

test('baseline presence does not fabricate an away event', async () => {
  const { service, store, clock } = serviceFixture()
  await service.pollNow()
  const status = service.status()
  assert.equal(status.presence, 'home')
  assert.equal(status.today.first_departure_at, null)
  assert.equal(store.transitionsBetween(clock.now - 1_000, clock.now + 1_000).length, 0)
  store.close()
})

test('confirmed disconnect starts an away interval and reconnect ends it', async () => {
  const provider = new StaticPresenceProvider({ present: true, detail: 'test' })
  const { service, store, clock } = serviceFixture({ provider })
  await service.pollNow()

  clock.now += 5_000
  provider.value = { present: false, detail: 'missing' }
  await service.pollNow()
  assert.equal(service.status().absence_pending_since !== null, true)

  clock.now += 181_000
  await service.pollNow()
  const startedAt = clock.now - 181_000
  assert.equal(service.status().current_away_session.started_at, new Date(startedAt).toISOString())
  const startedMs = Date.parse(service.status().current_away_session.started_at)

  clock.now += 3_600_000
  provider.value = { present: true, detail: 'back' }
  await service.pollNow()
  const status = service.status()
  assert.equal(status.presence, 'home')
  assert.equal(status.current_away_session, null)
  assert.equal(status.today.total_time_away_ms, clock.now - startedMs)
  assert.equal(status.today.transitions.length, 2)
  store.close()
})

test('brief disconnect inside the grace period is ignored', async () => {
  const provider = new StaticPresenceProvider({ present: true })
  const { service, store, clock } = serviceFixture({ provider })
  await service.pollNow()

  clock.now += 10_000
  provider.value = { present: false }
  await service.pollNow()
  clock.now += 30_000
  provider.value = { present: true }
  await service.pollNow()

  const status = service.status()
  assert.equal(status.presence, 'home')
  assert.equal(status.today.transitions.length, 0)
  store.close()
})

test('probe failures do not turn into a departure', async () => {
  const provider = {
    async check() {
      throw new Error('router unavailable')
    },
  }
  const { service, store } = serviceFixture({ provider })
  await service.pollNow()
  const status = service.status()
  assert.equal(status.presence, 'unknown')
  assert.match(status.last_probe_error, /router unavailable/u)
  assert.equal(status.today.transitions.length, 0)
  store.close()
})

test('state and away sessions survive reopening the database', async () => {
  const directory = mkdtempSync(join(tmpdir(), 'dsh-presence-'))
  const databasePath = join(directory, 'presence.sqlite')
  try {
    const provider = new StaticPresenceProvider({ present: true })
    const { service, store, clock } = serviceFixture({ provider, databasePath })
    await service.pollNow()
    clock.now += 5_000
    provider.value = { present: false }
    await service.pollNow()
    clock.now += 181_000
    await service.pollNow()
    store.close()

    const reopened = new PresenceStore(databasePath)
    assert.equal(reopened.state().presence, 'absent')
    assert.notEqual(reopened.openAwaySession(), undefined)
    reopened.close()
  } finally {
    rmSync(directory, { recursive: true, force: true })
  }
})

test('history groups away intervals by local day', async () => {
  const provider = new StaticPresenceProvider({ present: true })
  const { service, store, clock } = serviceFixture({ provider })
  await service.pollNow()
  clock.now += 5_000
  provider.value = { present: false }
  await service.pollNow()
  clock.now += 181_000
  await service.pollNow()
  clock.now += 30 * 60_000
  provider.value = { present: true }
  await service.pollNow()

  const history = service.history(2)
  assert.equal(history.days.length, 2)
  const startedMs = Date.parse(history.days.at(-1).first_departure_at)
  assert.equal(history.days.at(-1).total_time_away_ms, clock.now - startedMs)
  store.close()
})

test('normalizes MAC and understands command JSON', async () => {
  assert.equal(normalizeMac('aa-bb-cc-dd-ee-ff'), 'AA:BB:CC:DD:EE:FF')
  assert.equal(normalizeIpv4('192.168.001.101'), '192.168.1.101')
  assert.throws(() => normalizeIpv4('192.168.1.999'), /Invalid IPv4/u)
  const provider = new CommandPresenceProvider({
    command: [
      process.execPath,
      '-e',
      'console.log(JSON.stringify({present:true,ip:"192.168.1.10"}))',
    ],
  })
  const result = await provider.check()
  assert.equal(result.present, true)
  assert.match(result.detail, /192\.168\.1\.10/u)
})

test('refuses to reuse one database for a different device', () => {
  const store = new PresenceStore(':memory:')
  store.ensureDevice('mac:AA:BB:CC:DD:EE:FF')
  assert.throws(
    () => store.ensureDevice('mac:11:22:33:44:55:66'),
    /use a different databasePath/u,
  )
  store.close()
})

test('migrates legacy work sessions and device identity', () => {
  const directory = mkdtempSync(join(tmpdir(), 'dsh-presence-migrate-'))
  const databasePath = join(directory, 'presence.sqlite')
  try {
    const legacy = new DatabaseSync(databasePath)
    legacy.exec(`
      CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
      INSERT INTO meta (key, value) VALUES ('phone_mac', 'mac:AA:BB:CC:DD:EE:FF');
      CREATE TABLE work_sessions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        started_ms INTEGER NOT NULL,
        ended_ms INTEGER,
        start_source TEXT NOT NULL,
        end_source TEXT
      );
      INSERT INTO work_sessions (started_ms, start_source)
      VALUES (1234, 'legacy');
    `)
    legacy.close()

    const store = new PresenceStore(databasePath)
    store.ensureDevice('mac:AA:BB:CC:DD:EE:FF')
    assert.equal(store.openAwaySession().startedMs, 1234)
    assert.equal(store.meta().device_identity, 'mac:AA:BB:CC:DD:EE:FF')
    store.close()
  } finally {
    rmSync(directory, { recursive: true, force: true })
  }
})
