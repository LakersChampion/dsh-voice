/** Configuration shared by the DSH plugin and its standalone preflight CLI. */

import { resolve } from 'node:path'

export function normalizeMemorySyncConfig(raw = {}, env = process.env) {
  const dshHome = env.DSH_HOME?.trim() || process.cwd()
  const memoryFile = required(
    raw.memoryFile ?? env.DSH_MEMORY_FILE_PATH,
    'memoryFile / DSH_MEMORY_FILE_PATH',
  )
  const cloudUrl = required(
    raw.cloudUrl ?? env.DSH_MEMORY_CLOUD_URL,
    'cloudUrl / DSH_MEMORY_CLOUD_URL',
  ).replace(/\/+$/u, '')
  const cloudToken = required(
    raw.cloudToken ?? env.DSH_MEMORY_CLOUD_TOKEN,
    'cloudToken / DSH_MEMORY_CLOUD_TOKEN',
  )
  const namespace = raw.namespace
    ?? env.DSH_MEMORY_CLOUD_NAMESPACE
    ?? env.DSH_VOICE_USER_ID
    ?? 'default'
  const deviceId = raw.deviceId
    ?? env.DSH_MEMORY_SYNC_DEVICE_ID
    ?? env.DSH_VOICE_DEVICE_ID
    ?? 'local-device'
  const stateDatabasePath = raw.stateDatabasePath
    ?? env.DSH_MEMORY_SYNC_STATE_DB
    ?? resolve(dshHome, 'memory-sync', 'state.sqlite')
  const agentBrainDirRaw = raw.agentBrainDir ?? env.DSH_AGENT_BRAIN_DIR
  const parsedUrl = new URL(cloudUrl)
  if (!['http:', 'https:'].includes(parsedUrl.protocol)) {
    throw new Error('Memory cloud URL must use http or https')
  }
  return {
    memoryFile: resolve(memoryFile),
    cloudUrl,
    cloudToken,
    namespace: clean(namespace) || 'default',
    deviceId: clean(deviceId) || 'local-device',
    stateDatabasePath: resolve(stateDatabasePath),
    agentBrainDir: clean(agentBrainDirRaw)
      ? resolve(agentBrainDirRaw)
      : null,
    idleMs: minutes(raw.idleMinutes, env.DSH_MEMORY_SYNC_IDLE_MINUTES, 5, 1, 120, 'idleMinutes'),
    pollMs: seconds(raw.pollSeconds, env.DSH_MEMORY_SYNC_POLL_SECONDS, 30, 5, 600, 'pollSeconds'),
    requestTimeoutMs: seconds(
      raw.requestTimeoutSeconds,
      env.DSH_MEMORY_SYNC_TIMEOUT_SECONDS,
      20,
      2,
      120,
      'requestTimeoutSeconds',
    ),
    minObservationChars: integer(
      raw.minObservationChars,
      env.DSH_MEMORY_SYNC_MIN_OBSERVATION_CHARS,
      4,
      0,
      200,
      'minObservationChars',
    ),
  }
}

function required(value, name) {
  if (typeof value !== 'string' || !value.trim()) {
    throw new Error(`dsh-memory-sync requires ${name}`)
  }
  return value.trim()
}

function clean(value) {
  return typeof value === 'string' ? value.trim() : ''
}

function seconds(value, environment, fallback, min, max, name) {
  const selected = value ?? environment
  const parsed = selected === undefined ? fallback : Number(selected)
  if (!Number.isFinite(parsed) || parsed < min || parsed > max) {
    throw new Error(`${name} must be between ${min} and ${max}`)
  }
  return Math.round(parsed * 1_000)
}

function minutes(value, environment, fallback, min, max, name) {
  const selected = value ?? environment
  const parsed = selected === undefined ? fallback : Number(selected)
  if (!Number.isFinite(parsed) || parsed < min || parsed > max) {
    throw new Error(`${name} must be between ${min} and ${max}`)
  }
  return Math.round(parsed * 60_000)
}

function integer(value, environment, fallback, min, max, name) {
  const selected = value ?? environment
  const parsed = selected === undefined ? fallback : Number(selected)
  if (!Number.isInteger(parsed) || parsed < min || parsed > max) {
    throw new Error(`${name} must be an integer between ${min} and ${max}`)
  }
  return parsed
}
