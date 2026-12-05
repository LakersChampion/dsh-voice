import { randomUUID } from 'node:crypto'

const REVIEW_SYSTEM = `You estimate whether one mobile device and one voice
profile belong to the same owner.

Use only the supplied aggregated evidence. Do not infer identity from a single
co-occurrence. Repeated connection/voice alignment across distinct dates is
stronger than a large number of events on one day. A device connecting while a
different person speaks, a shared phone, and a guest connecting to Wi-Fi are
possible confounders. Absence of a device signal is not evidence that the
speaker is a guest.

Return ONLY one JSON object:
{
  "same_owner_probability": 0.0,
  "evidence_codes": ["short_code"],
  "counter_evidence_codes": ["short_code"],
  "summary": "short English explanation for the binding table"
}

The probability must be between 0 and 1. Use conservative probabilities when
evidence is sparse or contradictory.`

export class IdentityFusionService {
  constructor(options) {
    this.store = options.store
    this.llm = options.llm
    this.config = options.config
    this.logger = options.logger
    this.now = options.now ?? Date.now
    this.active = false
    this.inFlight = undefined
    this.timer = undefined
  }

  start() {
    if (this.active) return () => undefined
    this.active = true
    const tick = () => {
      void this.#scheduledTick().catch(error => {
        this.logger?.warn(`dsh-identity-fusion: review failed: ${String(error)}`)
      })
    }
    this.timer = setInterval(tick, this.config.pollSeconds * 1_000)
    this.timer.unref?.()
    tick()
    return () => {
      this.active = false
      if (this.timer !== undefined) clearInterval(this.timer)
      this.timer = undefined
    }
  }

  async #scheduledTick() {
    if (!this.active) return 0
    const parts = this.localParts()
    const target = this.config.reviewHour * 60 + this.config.reviewMinute
    const current = parts.hour * 60 + parts.minute
    if (current < target) return 0
    if (this.store.getState('last_review_date') === parts.date) return 0
    return this.runReview({ scheduledDate: parts.date })
  }

  async runReview(options = {}) {
    if (!this.config.enabled) {
      return { changed: false, skipped: true, reason: 'identity fusion is disabled' }
    }
    if (!this.llm.available) {
      return { changed: false, skipped: true, reason: 'DEEPSEEK_API_KEY is not configured' }
    }
    if (this.inFlight !== undefined) return this.inFlight
    this.inFlight = this.#runReview(options).finally(() => {
      this.inFlight = undefined
    })
    return this.inFlight
  }

  async #runReview(options) {
    const endedAtMs = this.now()
    const startedAtMs = endedAtMs - this.config.windowDays * 86_400_000
    const reviewId = randomUUID()
    this.store.createReviewRun({
      id: reviewId,
      startedAtMs: endedAtMs,
      windowStartMs: startedAtMs,
      windowEndMs: endedAtMs,
    })
    try {
      const pairs = this.store.candidatePairs(
        startedAtMs,
        endedAtMs,
        this.config.coOccurrenceWindowMs,
        this.config.maxPairsPerReview,
      )
      let assessed = 0
      for (const pair of pairs) {
        const events = this.store.eventsForPair(
          pair.speaker_id,
          pair.device_id,
          startedAtMs,
          endedAtMs,
        )
        const prior = this.store.getBinding(pair.speaker_id, pair.device_id)
        const features = buildPairFeatures(
          events,
          this.config,
          this.config.timeZone,
        )
        if (features.co_occurrence_count === 0 && prior === undefined) {
          continue
        }
        const review = await this.llm.completeJson(
          REVIEW_SYSTEM,
          buildPrompt({
            pair,
            events,
            features,
            prior,
            nowMs: endedAtMs,
            timeZone: this.config.timeZone,
          }),
          { maxTokens: 800 },
        )
        const assessment = normalizeAssessment(review)
        if (assessment === null) continue
        const effectiveProbability = blendProbability(
          prior?.probability,
          assessment.probability,
          this.config.probabilitySmoothing,
        )
        const binding = this.updateBinding({
          speakerId: pair.speaker_id,
          deviceId: pair.device_id,
          probability: effectiveProbability,
          prior,
          assessment,
          atMs: endedAtMs,
          reviewId,
        })
        this.store.recordAssessment({
          reviewId,
          speakerId: pair.speaker_id,
          deviceId: pair.device_id,
          probability: assessment.probability,
          effectiveProbability,
          evidence: assessment.evidenceCodes,
          counterEvidence: assessment.counterEvidenceCodes,
          summary: assessment.summary,
          model: this.config.model,
          createdAtMs: endedAtMs,
        })
        if (binding !== null) assessed += 1
      }
      this.store.finishReviewRun(reviewId, {
        finishedAtMs: this.now(),
        status: 'completed',
        pairCount: assessed,
      })
      if (options.scheduledDate) {
        this.store.setState('last_review_date', options.scheduledDate)
      }
      this.store.deleteState('last_error')
      return {
        changed: assessed > 0,
        review_id: reviewId,
        pairs_assessed: assessed,
        pairs_discovered: pairs.length,
        window_start_ms: startedAtMs,
        window_end_ms: endedAtMs,
      }
    } catch (error) {
      this.store.finishReviewRun(reviewId, {
        finishedAtMs: this.now(),
        status: 'failed',
        error: String(error),
      })
      this.store.setState('last_error', String(error))
      throw error
    }
  }

  updateBinding({
    speakerId,
    deviceId,
    probability,
    prior,
    assessment,
    atMs,
    reviewId,
  }) {
    if (prior?.status === 'confirmed' && prior.source === 'manual') {
      return prior
    }
    let supportReviews = Number(prior?.support_reviews ?? 0)
    let contradictionReviews = Number(prior?.contradiction_reviews ?? 0)
    let status = prior?.status ?? 'candidate'
    if (probability >= this.config.bindThreshold) {
      supportReviews += 1
      contradictionReviews = 0
      status = supportReviews >= this.config.supportReviews
        ? 'probable'
        : 'candidate'
    } else if (probability <= this.config.rejectThreshold) {
      contradictionReviews += 1
      supportReviews = 0
      status = contradictionReviews >= this.config.rejectReviews
        ? 'rejected'
        : 'candidate'
    } else if (status !== 'probable' && status !== 'confirmed') {
      status = 'candidate'
    }
    return this.store.putBinding({
      speakerId,
      deviceId,
      probability,
      status,
      supportReviews,
      contradictionReviews,
      firstAssessedMs: prior?.first_assessed_ms ?? atMs,
      lastAssessedMs: atMs,
      source: 'llm',
      summary: assessment.summary,
      evidence: {
        review_id: reviewId,
        evidence_codes: assessment.evidenceCodes,
        counter_evidence_codes: assessment.counterEvidenceCodes,
      },
    })
  }

  recordDeviceEvent(event) {
    return this.store.recordDeviceEvent({
      ...event,
      atMs: event.atMs ?? this.now(),
    })
  }

  recordVoiceEvent(event) {
    return this.store.recordVoiceEvent({
      ...event,
      atMs: event.atMs ?? this.now(),
    })
  }

  confirmBinding(speakerId, deviceId) {
    return this.store.confirmBinding(speakerId, deviceId, this.now())
  }

  rejectBinding(speakerId, deviceId) {
    return this.store.rejectBinding(speakerId, deviceId, this.now())
  }

  listBindings(options = {}) {
    return this.store.listBindings(options)
  }

  close() {
    this.active = false
    if (this.timer !== undefined) clearInterval(this.timer)
    this.timer = undefined
  }

  status() {
    const status = this.store.status(this.now())
    return {
      enabled: this.config.enabled,
      llm_available: this.llm.available,
      review_at: `${String(this.config.reviewHour).padStart(2, '0')}:${String(this.config.reviewMinute).padStart(2, '0')}`,
      window_days: this.config.windowDays,
      thresholds: {
        bind: this.config.bindThreshold,
        reject: this.config.rejectThreshold,
        support_reviews: this.config.supportReviews,
        reject_reviews: this.config.rejectReviews,
      },
      ...status,
    }
  }

  promptText() {
    const status = this.status()
    const bindings = this.listBindings({ limit: 10 })
    const lines = [
      '<identity-fusion:device-bindings>',
      `Mobile-device identity bindings: ${status.confirmed_bindings} confirmed, ${status.probable_bindings} probable.`,
      'These bindings are probabilistic ownership evidence, not authentication.',
    ]
    for (const row of bindings) {
      lines.push(
        `- ${row.speaker_id} <-> ${row.device_id}: ${row.probability.toFixed(2)} (${row.status})`,
      )
    }
    lines.push('</identity-fusion:device-bindings>')
    return lines.join('\n')
  }

  localParts() {
    const parts = Object.fromEntries(
      new Intl.DateTimeFormat('en-CA', {
        timeZone: this.config.timeZone,
        year: 'numeric',
        month: '2-digit',
        day: '2-digit',
        hour: '2-digit',
        minute: '2-digit',
        hour12: false,
      }).formatToParts(new Date(this.now())).map(part => [part.type, part.value]),
    )
    return {
      date: `${parts.year}-${parts.month}-${parts.day}`,
      hour: Number(parts.hour),
      minute: Number(parts.minute),
    }
  }
}

function buildPairFeatures(events, config, timeZone) {
  const voiceEvents = events.voiceEvents
  const deviceEvents = events.deviceEvents
  const voiceDays = uniqueDays(voiceEvents, timeZone)
  const deviceDays = uniqueDays(deviceEvents, timeZone)
  const coVoiceIds = new Set()
  const coDays = new Set()
  const lags = []
  let arrivalCount = 0
  let departureCount = 0
  for (const voice of voiceEvents) {
    for (const device of deviceEvents) {
      const diff = voice.at_ms - device.at_ms
      const abs = Math.abs(diff)
      if (abs <= config.coOccurrenceWindowMs) {
        coVoiceIds.add(voice.id)
        coDays.add(localDayKey(voice.at_ms, timeZone))
        lags.push(abs)
      }
      if (
        device.event_type === 'connected'
        && diff >= 0
        && diff <= config.arrivalWindowMs
      ) {
        arrivalCount += 1
      }
      if (
        device.event_type === 'disconnected'
        && diff <= 0
        && -diff <= config.departureWindowMs
      ) {
        departureCount += 1
      }
    }
  }
  const sortedLags = [...lags].sort((a, b) => a - b)
  const allTimes = [
    ...voiceEvents.map(item => item.at_ms),
    ...deviceEvents.map(item => item.at_ms),
  ]
  return {
    voice_event_count: voiceEvents.length,
    device_event_count: deviceEvents.length,
    voice_distinct_days: voiceDays.size,
    device_distinct_days: deviceDays.size,
    voice_distinct_sessions: new Set(
      voiceEvents.map(item => item.session_id).filter(Boolean),
    ).size,
    co_occurrence_count: lags.length,
    co_occurrence_voice_count: coVoiceIds.size,
    co_occurrence_distinct_days: coDays.size,
    co_occurrence_ratio: voiceEvents.length
      ? round(coVoiceIds.size / voiceEvents.length)
      : 0,
    co_arrival_count: arrivalCount,
    co_departure_count: departureCount,
    device_connected_count: deviceEvents.filter(item => item.event_type === 'connected').length,
    device_disconnected_count: deviceEvents.filter(item => item.event_type === 'disconnected').length,
    mean_abs_lag_ms: sortedLags.length
      ? Math.round(sortedLags.reduce((sum, item) => sum + item, 0) / sortedLags.length)
      : null,
    median_abs_lag_ms: sortedLags.length
      ? sortedLags[Math.floor(sortedLags.length / 2)]
      : null,
    first_event_ms: allTimes.length ? Math.min(...allTimes) : null,
    last_event_ms: allTimes.length ? Math.max(...allTimes) : null,
  }
}

function buildPrompt({ pair, events, features, prior, nowMs, timeZone }) {
  const recentVoice = events.voiceEvents.slice(-12).map(item => ({
    at: new Date(item.at_ms).toISOString(),
    local_day: localDayKey(item.at_ms, timeZone),
    type: item.event_type,
    session_id: item.session_id,
    confidence: item.confidence,
  }))
  const recentDevice = events.deviceEvents.slice(-12).map(item => ({
    at: new Date(item.at_ms).toISOString(),
    local_day: localDayKey(item.at_ms, timeZone),
    type: item.event_type,
  }))
  return JSON.stringify({
    speaker_id: pair.speaker_id,
    device_id: pair.device_id,
    now: new Date(nowMs).toISOString(),
    features,
    previous_binding: prior
      ? {
          probability: prior.probability,
          status: prior.status,
          support_reviews: prior.support_reviews,
          contradiction_reviews: prior.contradiction_reviews,
        }
      : null,
    recent_voice_events: recentVoice,
    recent_device_events: recentDevice,
  })
}

function normalizeAssessment(value) {
  if (!value || typeof value !== 'object') return null
  const probability = Number(value.same_owner_probability)
  if (!Number.isFinite(probability) || probability < 0 || probability > 1) {
    return null
  }
  return {
    probability,
    evidenceCodes: stringArray(value.evidence_codes),
    counterEvidenceCodes: stringArray(value.counter_evidence_codes),
    summary: String(value.summary ?? '').trim().slice(0, 1_000),
  }
}

function stringArray(value) {
  if (!Array.isArray(value)) return []
  return value
    .filter(item => typeof item === 'string' && item.trim())
    .map(item => item.trim().slice(0, 80))
    .slice(0, 20)
}

function blendProbability(prior, current, smoothing) {
  if (!Number.isFinite(prior)) return current
  return round(prior * smoothing + current * (1 - smoothing))
}

function uniqueDays(events, timeZone) {
  return new Set(events.map(item => localDayKey(item.at_ms, timeZone)))
}

function localDayKey(ms, timeZone) {
  return new Intl.DateTimeFormat('en-CA', {
    timeZone,
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
  }).format(new Date(ms))
}

function round(value) {
  return Math.round(value * 1_000) / 1_000
}
