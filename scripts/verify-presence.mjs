import { join } from 'node:path'
import { setTimeout as sleep } from 'node:timers/promises'

import { WindowsNeighborProvider } from '../plugins/dsh-presence/src/provider.js'
import { PresenceService } from '../plugins/dsh-presence/src/service.js'
import { AttendanceStore } from '../plugins/dsh-presence/src/store.js'

const options = parseArguments(process.argv.slice(2))
const stamp = new Date().toISOString().replaceAll(':', '-').replaceAll('.', '-')
const databasePath = options.databasePath ?? join(
  process.cwd(),
  'data',
  'presence',
  `verify-${stamp}.sqlite`,
)
const store = new AttendanceStore(databasePath)
const provider = new WindowsNeighborProvider({ ipAddress: options.ip })
const service = new PresenceService({
  store,
  provider,
  identity: `ip:${options.ip}`,
  ipAddress: options.ip,
  absenceGraceMs: options.graceSeconds * 1_000,
  pollIntervalMs: options.pollSeconds * 1_000,
  timeZone: options.timeZone,
  logger: {
    info: message => console.log(`EVENT ${message}`),
    warn: message => console.warn(`WARN ${message}`),
  },
})
service.active = true

let sawPending = false
let sawAway = false
let sawHome = false
const attempts = Math.ceil(options.maxSeconds / options.pollSeconds)

try {
  console.log(`DB=${databasePath}`)
  for (let index = 0; index < attempts; index += 1) {
    await service.pollNow()
    const status = service.status()
    if (status.absence_pending_since !== null) sawPending = true
    if (status.presence === 'away') sawAway = true
    if (sawAway && status.presence === 'home') sawHome = true
    console.log(JSON.stringify({
      index,
      presence: status.presence,
      lastSeen: status.last_seen_at_local,
      pendingSince: status.absence_pending_since,
      awaySince: status.current_away_session?.started_at_local ?? null,
      transitions: status.today.transitions.map(item => ({
        kind: item.kind,
        local: item.at_local,
      })),
      error: status.last_probe_error,
    }))
    if (sawAway && sawHome) {
      const departure = status.today.transitions.find(item => item.kind === 'left_home')
      const arrival = status.today.transitions.find(item => item.kind === 'arrived_home')
      console.log('E2E_RESULT=PASS')
      console.log(`PENDING_SEEN=${sawPending}`)
      console.log(`DEPARTED_HOME=${departure?.at_local ?? ''}`)
      console.log(`RETURNED_HOME=${arrival?.at_local ?? ''}`)
      break
    }
    await sleep(options.pollSeconds * 1_000)
  }
  if (!sawAway) {
    console.log('E2E_RESULT=NO_AWAY_DETECTED')
    process.exitCode = 2
  } else if (!sawHome) {
    console.log('E2E_RESULT=NO_RECONNECT_DETECTED')
    process.exitCode = 2
  }
} finally {
  store.close()
}

function parseArguments(argv) {
  const values = new Map()
  for (let index = 0; index < argv.length; index += 2) {
    const key = argv[index]
    const value = argv[index + 1]
    if (!key?.startsWith('--') || value === undefined) {
      throw new Error('Arguments must use --name value pairs')
    }
    values.set(key.slice(2), value)
  }
  return {
    ip: values.get('ip') ?? '192.168.1.10',
    databasePath: values.get('db'),
    graceSeconds: positiveNumber(values.get('grace'), 10),
    pollSeconds: positiveNumber(values.get('poll'), 2),
    maxSeconds: positiveNumber(values.get('max-seconds'), 300),
    timeZone: values.get('time-zone') ?? 'Asia/Shanghai',
  }
}

function positiveNumber(value, fallback) {
  if (value === undefined) return fallback
  const parsed = Number(value)
  if (!Number.isFinite(parsed) || parsed <= 0) {
    throw new Error(`Expected a positive number, received ${value}`)
  }
  return parsed
}
