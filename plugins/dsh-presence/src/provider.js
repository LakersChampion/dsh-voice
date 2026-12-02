/** Pluggable phone-presence probes for local and router-backed deployments. */

import { execFile } from 'node:child_process'
import { promisify } from 'node:util'

const execFileAsync = promisify(execFile)
const ACTIVE_STATES = new Set(['reachable', 'delay', 'probe'])
const STALE_STATES = new Set(['stale'])

/** @param {string} value */
export function normalizeMac(value) {
  const compact = value.replace(/[^0-9a-f]/giu, '').toUpperCase()
  if (!/^[0-9A-F]{12}$/.test(compact)) {
    throw new Error(`Invalid MAC address: ${value}`)
  }
  return compact.match(/.{2}/g).join(':')
}

/** @param {string} value */
export function normalizeIpv4(value) {
  const parts = value.trim().split('.')
  if (
    parts.length !== 4
    || parts.some(part => !/^\d{1,3}$/.test(part) || Number(part) > 255)
  ) {
    throw new Error(`Invalid IPv4 address: ${value}`)
  }
  return parts.map(part => String(Number(part))).join('.')
}

/** Local Windows neighbor-table presence with an active IP confirmation. */
export class WindowsNeighborProvider {
  /** @param {{macAddress?: string, ipAddress?: string, staleCountsAsPresent?: boolean, timeoutMs?: number}} options */
  constructor(options) {
    this.macAddress = options.macAddress === undefined || options.macAddress === ''
      ? undefined
      : normalizeMac(options.macAddress)
    this.ipAddress = options.ipAddress === undefined || options.ipAddress === ''
      ? undefined
      : normalizeIpv4(options.ipAddress)
    if (this.macAddress === undefined && this.ipAddress === undefined) {
      throw new Error('Windows neighbor provider requires macAddress or ipAddress')
    }
    this.identity = this.macAddress === undefined
      ? `ip:${this.ipAddress}`
      : `mac:${this.macAddress}`
    this.staleCountsAsPresent = options.staleCountsAsPresent ?? false
    this.timeoutMs = options.timeoutMs ?? 5_000
    this.lastIp = this.ipAddress
  }

  async check(options = {}) {
    let rows = await this.#queryNeighbors(options.signal)
    const staleIp = rows.find(row => STALE_STATES.has(String(row.State).toLowerCase()))?.IPAddress
    const candidateIp = this.ipAddress ?? staleIp ?? this.lastIp
    if (candidateIp !== undefined) {
      await this.#ping(candidateIp, options.signal)
      rows = await this.#queryNeighbors(options.signal)
    }

    const active = rows.find(row => ACTIVE_STATES.has(String(row.State).toLowerCase()))
    if (active !== undefined) {
      this.lastIp = active.IPAddress
      return {
        present: true,
        source: 'windows-neighbor',
        detail: JSON.stringify({
          identity: this.identity,
          ip: active.IPAddress,
          mac: active.LinkLayerAddress,
          state: active.State,
        }),
      }
    }
    if (this.staleCountsAsPresent) {
      const stale = rows.find(row => STALE_STATES.has(String(row.State).toLowerCase()))
      if (stale !== undefined) {
        this.lastIp = stale.IPAddress
        return {
          present: true,
          source: 'windows-neighbor',
          detail: JSON.stringify({
            identity: this.identity,
            ip: stale.IPAddress,
            mac: stale.LinkLayerAddress,
            state: stale.State,
            stale: true,
          }),
        }
      }
    }
    return {
      present: false,
      source: 'windows-neighbor',
      detail: rows.length === 0
        ? `neighbor entry absent for ${this.identity}`
        : JSON.stringify(rows.slice(0, 5)),
    }
  }

  /** @param {AbortSignal|undefined} signal */
  async #queryNeighbors(signal) {
    const selector = this.macAddress === undefined
      ? `$_.IPAddress -eq '${this.ipAddress}'`
      : `$_.LinkLayerAddress -and $_.LinkLayerAddress.Replace('-',':').ToUpper() -eq '${this.macAddress}'`
    const script = [
      "$rows=Get-NetNeighbor -AddressFamily IPv4 -ErrorAction SilentlyContinue |",
      `Where-Object { ${selector} } |`,
      "Select-Object IPAddress,@{Name='State';Expression={$_.State.ToString()}},LinkLayerAddress;",
      "if ($rows) { @($rows) | ConvertTo-Json -Compress } else { '[]' }",
    ].join(' ')
    try {
      const { stdout } = await execFileAsync(
        'powershell.exe',
        ['-NoProfile', '-NonInteractive', '-Command', script],
        {
          timeout: this.timeoutMs,
          windowsHide: true,
          maxBuffer: 256 * 1024,
          signal,
        },
      )
      const text = stdout.trim()
      if (!text) return []
      const parsed = JSON.parse(text)
      return Array.isArray(parsed) ? parsed : [parsed]
    } catch (error) {
      if (signal?.aborted) throw signal.reason ?? error
      throw new Error(`Windows neighbor probe failed: ${error instanceof Error ? error.message : String(error)}`)
    }
  }

  /** @param {string} host @param {AbortSignal|undefined} signal */
  async #ping(host, signal) {
    try {
      await execFileAsync(
        'ping.exe',
        ['-n', '1', '-w', '800', host],
        {
          timeout: 2_000,
          windowsHide: true,
          maxBuffer: 64 * 1024,
          signal,
        },
      )
    } catch (error) {
      if (signal?.aborted) throw signal.reason ?? error
      // A phone may sleep while still associated. The neighbor re-read decides presence.
    }
  }
}

/** Run an operator-owned command that reports presence as JSON or plain text. */
export class CommandPresenceProvider {
  /** @param {{command: string[], cwd?: string, timeoutMs?: number}} options */
  constructor(options) {
    if (!Array.isArray(options.command) || options.command.length === 0) {
      throw new Error('presence.command must contain an executable and optional arguments')
    }
    this.command = options.command.map(String)
    this.cwd = options.cwd
    this.timeoutMs = options.timeoutMs ?? 10_000
  }

  async check(options = {}) {
    const [command, ...args] = this.command
    try {
      const { stdout } = await execFileAsync(command, args, {
        cwd: this.cwd,
        timeout: this.timeoutMs,
        windowsHide: true,
        maxBuffer: 1024 * 1024,
        signal: options.signal,
      })
      return parseCommandResult(stdout, 'command')
    } catch (error) {
      if (options.signal?.aborted) throw options.signal.reason ?? error
      throw new Error(`Presence command failed: ${error instanceof Error ? error.message : String(error)}`)
    }
  }
}

/** An in-memory provider used by unit tests and deterministic deployments. */
export class StaticPresenceProvider {
  /** @param {{present: boolean, detail?: string}} value */
  constructor(value) {
    this.value = value
  }

  async check() {
    return {
      present: this.value.present,
      source: 'static',
      detail: this.value.detail ?? null,
    }
  }
}

/**
 * @param {{
 *   provider: 'auto'|'windows-neighbor'|'command',
 *   macAddress?: string,
 *   ipAddress?: string,
 *   command?: string[],
 *   commandCwd?: string,
 *   staleCountsAsPresent?: boolean,
 *   commandTimeoutMs?: number,
 * }} config
 */
export function createPresenceProvider(config) {
  if (config.provider === 'windows-neighbor') {
    return new WindowsNeighborProvider({
      macAddress: config.macAddress,
      ipAddress: config.ipAddress,
      staleCountsAsPresent: config.staleCountsAsPresent,
      timeoutMs: config.commandTimeoutMs,
    })
  }
  if (config.provider === 'command') {
    return new CommandPresenceProvider({
      command: config.command ?? [],
      cwd: config.commandCwd,
      timeoutMs: config.commandTimeoutMs,
    })
  }
  if (config.provider === 'auto') {
    if (process.platform === 'win32') {
      return new WindowsNeighborProvider({
        macAddress: config.macAddress,
        ipAddress: config.ipAddress,
        staleCountsAsPresent: config.staleCountsAsPresent,
        timeoutMs: config.commandTimeoutMs,
      })
    }
    return new CommandPresenceProvider({
      command: config.command ?? [],
      cwd: config.commandCwd,
      timeoutMs: config.commandTimeoutMs,
    })
  }
  throw new Error(`Unknown presence provider: ${config.provider}`)
}

/** @param {string} stdout @param {string} source */
function parseCommandResult(stdout, source) {
  const text = stdout.trim()
  if (!text) throw new Error('Presence command returned no output')
  let parsed
  try {
    parsed = JSON.parse(text)
  } catch {
    parsed = undefined
  }
  if (parsed !== null && typeof parsed === 'object') {
    const value = parsed.present ?? parsed.online
    if (typeof value === 'boolean') {
      return {
        present: value,
        source,
        detail: JSON.stringify(parsed).slice(0, 2_000),
      }
    }
  }
  const normalized = text.toLowerCase()
  if (['present', 'online', 'true', '1'].includes(normalized)) {
    return { present: true, source, detail: text.slice(0, 2_000) }
  }
  if (['absent', 'offline', 'false', '0'].includes(normalized)) {
    return { present: false, source, detail: text.slice(0, 2_000) }
  }
  throw new Error(`Unrecognized presence output: ${text.slice(0, 200)}`)
}
