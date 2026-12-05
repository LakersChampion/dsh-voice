/** Home-presence confirmation, transition persistence, and daily summaries. */

import {
  isoOrNull,
  localDateKey,
  localDateTime,
  localDayRange,
  localMidnight,
  shiftDateKey,
} from './time.js'

/** Stateful observer shared by plugin timers and model-facing tools. */
export class PresenceService {
  /**
   * @param {{
   *   store: import('./store.js').PresenceStore,
   *   provider: {check(options?: {signal?: AbortSignal}): Promise<{present: boolean, source: string, detail?: string|null}>},
   *   identity: string,
   *   macAddress?: string,
   *   ipAddress?: string,
   *   absenceGraceMs: number,
   *   pollIntervalMs: number,
   *   timeZone: string,
   *   logger?: {info(message: string): void, warn(message: string): void},
   *   now?: () => number,
   * }} options
   */
  constructor(options) {
    this.store = options.store
    this.provider = options.provider
    this.identity = options.identity
    this.macAddress = options.macAddress
    this.ipAddress = options.ipAddress
    this.store.ensureDevice(this.identity)
    this.absenceGraceMs = options.absenceGraceMs
    this.pollIntervalMs = options.pollIntervalMs
    this.timeZone = options.timeZone
    this.logger = options.logger
    this.onTransition = options.onTransition
    this.now = options.now ?? Date.now
    this.timer = undefined
    this.inFlight = undefined
    this.active = false
    this.controller = undefined
  }

  start() {
    if (this.active) return () => undefined
    this.active = true
    this.controller = new AbortController()
    const tick = () => {
      void this.pollNow().catch(error => {
        this.logger?.warn(`dsh-presence: poll failed: ${String(error)}`)
      })
    }
    tick()
    this.timer = setInterval(tick, this.pollIntervalMs)
    this.timer.unref?.()
    return async () => {
      this.active = false
      if (this.timer !== undefined) clearInterval(this.timer)
      this.timer = undefined
      this.controller?.abort()
      this.controller = undefined
      if (this.inFlight !== undefined) {
        await this.inFlight.catch(() => undefined)
      }
    }
  }

  async pollNow() {
    if (!this.active) return
    if (this.inFlight !== undefined) return this.inFlight
    this.inFlight = this.#poll().finally(() => {
      this.inFlight = undefined
    })
    return this.inFlight
  }

  status() {
    const now = this.now()
    const state = this.store.state()
    const range = localDayRange(now, this.timeZone)
    const transitions = this.store.transitionsBetween(range.startMs, range.endMs)
    const sessions = this.store.sessionsBetween(range.startMs, range.endMs)
    const today = summarizeDay(
      range,
      transitions,
      sessions,
      this.timeZone,
      now,
    )
    const open = this.store.openAwaySession()
    return {
      generated_at: new Date(now).toISOString(),
      device_identity: this.identity,
      phone_mac: this.macAddress ?? null,
      phone_ip: this.ipAddress ?? null,
      time_zone: this.timeZone,
      presence: state.presence === 'present'
        ? 'home'
        : state.presence === 'absent'
          ? 'away'
          : 'unknown',
      absence_pending_since: isoOrNull(
        state.presence === 'present' ? state.absentSinceMs : null,
      ),
      last_seen_at: isoOrNull(state.lastSeenMs),
      last_seen_at_local: state.lastSeenMs === null
        ? null
        : localDateTime(state.lastSeenMs, this.timeZone),
      last_probe_at: isoOrNull(state.lastProbeAtMs),
      last_probe_detail: state.lastProbeDetail,
      last_probe_error: state.lastProbeError,
      today,
      current_away_session: open === undefined
        ? null
        : {
            id: open.id,
            started_at: isoOrNull(open.startedMs),
            started_at_local: localDateTime(open.startedMs, this.timeZone),
            elapsed_ms: Math.max(0, now - open.startedMs),
          },
    }
  }

  /**
   * Return one local-day summary per requested calendar day, oldest first.
   * @param {number} days
   */
  history(days = 7) {
    const count = Math.max(1, Math.min(90, Math.trunc(days)))
    const now = this.now()
    const todayRange = localDayRange(now, this.timeZone)
    const firstDate = shiftDateKey(todayRange.date, -(count - 1))
    const startMs = localMidnight(firstDate, this.timeZone)
    const transitions = this.store.transitionsBetween(startMs, todayRange.endMs)
    const sessions = this.store.sessionsBetween(startMs, todayRange.endMs)
    const summaries = []
    for (let offset = 0; offset < count; offset += 1) {
      const date = shiftDateKey(firstDate, offset)
      const start = localMidnight(date, this.timeZone)
      const end = localMidnight(shiftDateKey(date, 1), this.timeZone)
      summaries.push(summarizeDay(
        { date, startMs: start, endMs: end },
        transitions.filter(item => item.atMs >= start && item.atMs < end),
        sessions.filter(item => item.startedMs < end && (item.endedMs === null || item.endedMs > start)),
        this.timeZone,
        now,
      ))
    }
    return {
      generated_at: new Date(now).toISOString(),
      device_identity: this.identity,
      phone_mac: this.macAddress ?? null,
      phone_ip: this.ipAddress ?? null,
      days: summaries,
    }
  }

  promptText() {
    const status = this.status()
    const today = status.today
    const first = today.first_departure_at_local ?? 'not recorded today'
    const last = today.latest_home_arrival_at_local ?? 'not recorded today'
    const active = status.current_away_session === null
      ? 'currently at home or home presence is unknown'
      : `away from home since ${status.current_away_session.started_at_local}`
    return [
      '<personal-context:phone-home>',
      `Phone Wi-Fi presence: ${status.presence}.`,
      `Today's first departure from home: ${first}.`,
      `Today's latest return home: ${last}.`,
      `Current away state: ${active}.`,
      'Use this only as ambient personal context.',
      'Do not describe it as attendance, work hours, punctuality, productivity, or employer monitoring.',
      'Never assume that leaving home means going to work.',
      'Use home_presence_status for the authoritative current record and home_presence_history for recent patterns.',
      '</personal-context:phone-home>',
    ].join('\n')
  }

  async #poll() {
    const at = this.now()
    let result
    try {
      result = await this.provider.check({ signal: this.controller?.signal })
    } catch (error) {
      this.store.setProbeError(at, error)
      this.logger?.warn(`dsh-presence: probe error: ${String(error)}`)
      return
    }

    const previous = this.store.state()
    const source = `provider:${result.source}`
    this.store.setProbeSuccess(at, result.detail ?? null)
    if (result.present) {
      const transition = this.store.markPresent(at, source, result.detail ?? null)
      this.#reportTransition(transition)
      return
    }

    if (!previous.baselineInitialized) {
      this.store.markAbsent(at, source, result.detail ?? null)
      return
    }
    if (previous.presence !== 'present') return

    const previousProbeIsRecent = previous.lastProbeAtMs !== null
      && at - previous.lastProbeAtMs <= Math.max(this.pollIntervalMs * 2, 10_000)
    const absentSince = previous.absentSinceMs
      ?? (previousProbeIsRecent ? at : previous.lastSeenMs ?? at)
    if (at - absentSince >= this.absenceGraceMs) {
      const transition = this.store.markAbsent(
        absentSince,
        source,
        result.detail ?? null,
      )
      this.#reportTransition(transition)
    } else {
      this.store.setAbsencePending(absentSince)
    }
  }

  /** @param {null|{atMs: number, kind: string, source: string}|undefined} transition */
  #reportTransition(transition) {
    if (transition === null || transition === undefined) return
    const meaning = transition.kind === 'left_home' ? 'departed home' : 'returned home'
    this.logger?.info(
      `dsh-presence: ${transition.kind} at ${localDateTime(transition.atMs, this.timeZone)} (${meaning}, ${transition.source})`,
    )
    this.onTransition?.(transition)
  }
}

/**
 * @param {{date: string, startMs: number, endMs: number}} range
 * @param {Array<{atMs: number, kind: string, source: string}>} transitions
 * @param {Array<{id: number, startedMs: number, endedMs: number|null, startSource: string, endSource: string|null}>} sessions
 * @param {string} timeZone
 * @param {number} now
 */
function summarizeDay(range, transitions, sessions, timeZone, now) {
  const awayIntervals = sessions.map(session => {
    const visibleStart = Math.max(session.startedMs, range.startMs)
    const visibleEnd = Math.min(session.endedMs ?? now, range.endMs)
    const durationMs = Math.max(0, visibleEnd - visibleStart)
    return {
      id: session.id,
      started_at: isoOrNull(session.startedMs),
      ended_at: isoOrNull(session.endedMs),
      started_at_local: localDateTime(session.startedMs, timeZone),
      ended_at_local: session.endedMs === null
        ? null
        : localDateTime(session.endedMs, timeZone),
      duration_ms: durationMs,
      active: session.endedMs === null,
    }
  })
  const departures = transitions.filter(item => item.kind === 'left_home')
  const arrivals = transitions.filter(item => item.kind === 'arrived_home')
  const completedMs = awayIntervals
    .filter(item => !item.active)
    .reduce((sum, item) => sum + item.duration_ms, 0)
  const activeMs = awayIntervals
    .filter(item => item.active)
    .reduce((sum, item) => sum + item.duration_ms, 0)
  return {
    date: range.date,
    first_departure_at: isoOrNull(departures[0]?.atMs),
    first_departure_at_local: departures[0] === undefined
      ? null
      : localDateTime(departures[0].atMs, timeZone),
    latest_home_arrival_at: isoOrNull(arrivals.at(-1)?.atMs),
    latest_home_arrival_at_local: arrivals.length === 0
      ? null
      : localDateTime(arrivals.at(-1).atMs, timeZone),
    completed_time_away_ms: completedMs,
    active_time_away_ms: activeMs,
    total_time_away_ms: completedMs + activeMs,
    transitions: transitions.map(item => ({
      at: isoOrNull(item.atMs),
      at_local: localDateTime(item.atMs, timeZone),
      kind: item.kind,
      source: item.source,
    })),
    away_intervals: awayIntervals,
  }
}
