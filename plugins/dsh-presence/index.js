/** DeepSeek Harness plugin for phone home-network presence context. */

import { resolve } from 'node:path'
import { defineTool } from '@deepseek-ai/dsh-tools'
import { createPresenceProvider, normalizeIpv4, normalizeMac } from './src/provider.js'
import { PresenceService } from './src/service.js'
import { PresenceStore } from './src/store.js'

export const name = 'dsh-presence'
export const inject = ['tools', 'systemPrompt']

/**
 * Register durable home-presence monitoring, personal context, and tools.
 * @param {import('@deepseek-ai/cordis').Context} ctx
 * @param {Record<string, unknown>|undefined} rawConfig
 */
export function apply(ctx, rawConfig) {
  const config = normalizeConfig(rawConfig ?? {})
  const store = new PresenceStore(config.databasePath)
  const provider = createPresenceProvider({
    provider: config.provider,
    macAddress: config.macAddress,
    ipAddress: config.ipAddress,
    command: config.command,
    commandCwd: config.commandCwd,
    staleCountsAsPresent: config.staleCountsAsPresent,
    commandTimeoutMs: config.commandTimeoutMs,
  })
  const service = new PresenceService({
    store,
    provider,
    identity: config.identity,
    macAddress: config.macAddress,
    ipAddress: config.ipAddress,
    absenceGraceMs: config.absenceGraceMs,
    pollIntervalMs: config.pollIntervalMs,
    timeZone: config.timeZone,
    logger: ctx.logger,
    onTransition: transition => {
      if (typeof ctx.emit !== 'function') return
      ctx.emit('dsh-identity/device-event', {
        deviceId: config.identity,
        kind: 'mobile',
        eventType: transition.kind === 'arrived_home'
          ? 'connected'
          : 'disconnected',
        atMs: transition.atMs,
        source: `presence:${transition.source}`,
        metadata: {
          phone_mac: config.macAddress ?? null,
          phone_ip: config.ipAddress ?? null,
          provider: config.provider,
        },
      })
    },
  })

  ctx.effect(() => {
    const stop = service.start()
    return async () => {
      try {
        await stop()
      } finally {
        store.close()
      }
    }
  }, 'dsh-presence.runtime')

  ctx.systemPrompt.context({
    name: 'personal-context:phone-home',
    order: 2_501,
    text: () => service.promptText(),
  })

  const objectOutput = {
    schema: { type: 'object', additionalProperties: true },
    render: (_args, value) => [{ type: 'text', text: JSON.stringify(value) }],
  }

  ctx.tools.register(defineTool({
    name: 'home_presence_status',
    description: 'Read the current phone home-network presence and today\'s home/away pattern. This is personal ambient context only. Never call it attendance or assume that leaving home means working.',
    parameters: {},
    output: objectOutput,
    isConcurrencySafe: () => true,
    execute: () => Promise.resolve(service.status()),
    presentCall: () => ({ card: 'generic', title: 'Home presence status' }),
  }))

  ctx.tools.register(defineTool({
    name: 'home_presence_history',
    description: 'Read recent home-network presence patterns: departures, returns home, away intervals, and durations. This is personal context, not attendance or proof of work.',
    parameters: {
      days: {
        type: 'integer',
        description: 'Number of recent local days to return, from 1 to 90. Defaults to 7.',
      },
    },
    output: objectOutput,
    isConcurrencySafe: () => true,
    execute: args => Promise.resolve(service.history(args.days ?? 7)),
    presentCall: args => ({
      card: 'generic',
      title: 'Home presence history',
      rawInput: args,
    }),
  }))

  ctx.tools.register(defineTool({
    name: 'home_presence_refresh',
    description: 'Probe the phone\'s home-network presence immediately and return the authoritative personal presence context.',
    parameters: {},
    output: objectOutput,
    isConcurrencySafe: () => false,
    execute: async () => {
      await service.pollNow()
      return service.status()
    },
    presentCall: () => ({ card: 'generic', title: 'Refresh home presence' }),
  }))
}

/** @param {Record<string, unknown>} value */
function normalizeConfig(value) {
  const rawMac = optionalString(value.macAddress, 'macAddress')
  const rawIp = optionalString(value.ipAddress, 'ipAddress')
  if (rawMac === undefined && rawIp === undefined) {
    throw new Error('dsh-presence requires macAddress or ipAddress')
  }
  const macAddress = rawMac === undefined ? undefined : normalizeMac(rawMac)
  const ipAddress = rawIp === undefined ? undefined : normalizeIpv4(rawIp)
  const identity = macAddress === undefined ? `ip:${ipAddress}` : `mac:${macAddress}`
  const provider = optionalEnum(
    value.provider,
    ['auto', 'windows-neighbor', 'command'],
    'auto',
    'provider',
  )
  const command = value.command === undefined
    ? []
    : requiredStringArray(value.command, 'command')
  if (provider === 'command' && command.length === 0) {
    throw new Error('dsh-presence requires command when provider is "command"')
  }
  const dshHome = process.env.DSH_HOME?.trim() || process.cwd()
  const defaultDatabase = resolve(dshHome, 'presence', 'presence.sqlite')
  const timeZone = optionalString(value.timeZone, 'timeZone')
    ?? Intl.DateTimeFormat().resolvedOptions().timeZone
  try {
    new Intl.DateTimeFormat('en-GB', { timeZone }).format()
  } catch {
    throw new Error(`Invalid timeZone: ${timeZone}`)
  }
  return {
    identity,
    macAddress,
    ipAddress,
    databasePath: optionalString(value.databasePath, 'databasePath') ?? defaultDatabase,
    provider,
    command,
    commandCwd: optionalString(value.commandCwd, 'commandCwd'),
    pollIntervalMs: seconds(value.pollIntervalSeconds, 15, 2, 300, 'pollIntervalSeconds'),
    absenceGraceMs: seconds(value.absenceGraceSeconds, 180, 10, 3_600, 'absenceGraceSeconds'),
    commandTimeoutMs: seconds(value.commandTimeoutSeconds, 10, 1, 120, 'commandTimeoutSeconds'),
    staleCountsAsPresent: optionalBoolean(value.staleCountsAsPresent, false, 'staleCountsAsPresent'),
    timeZone,
  }
}

/** @param {unknown} value @param {string} field */
function requiredString(value, field) {
  if (typeof value !== 'string' || value.trim() === '') {
    throw new Error(`dsh-presence requires ${field}`)
  }
  return value.trim()
}

/** @param {unknown} value @param {string} field */
function optionalString(value, field) {
  if (value === undefined || value === null || value === '') return undefined
  if (typeof value !== 'string') throw new Error(`${field} must be a string`)
  return value.trim()
}

/** @param {unknown} value @param {string} field */
function requiredStringArray(value, field) {
  if (!Array.isArray(value) || value.some(item => typeof item !== 'string')) {
    throw new Error(`${field} must be an array of strings`)
  }
  return value.map(item => item.trim()).filter(Boolean)
}

/** @param {unknown} value @param {string[]} choices @param {string} fallback @param {string} field */
function optionalEnum(value, choices, fallback, field) {
  if (value === undefined || value === null) return fallback
  if (typeof value !== 'string' || !choices.includes(value)) {
    throw new Error(`${field} must be one of ${choices.join(', ')}`)
  }
  return value
}

/** @param {unknown} value @param {number} fallback @param {number} min @param {number} max @param {string} field */
function seconds(value, fallback, min, max, field) {
  if (value === undefined || value === null) return fallback * 1_000
  const parsed = Number(value)
  if (!Number.isFinite(parsed) || parsed < min || parsed > max) {
    throw new Error(`${field} must be between ${min} and ${max}`)
  }
  return Math.round(parsed * 1_000)
}

/** @param {unknown} value @param {boolean} fallback @param {string} field */
function optionalBoolean(value, fallback, field) {
  if (value === undefined || value === null) return fallback
  if (typeof value !== 'boolean') throw new Error(`${field} must be a boolean`)
  return value
}
