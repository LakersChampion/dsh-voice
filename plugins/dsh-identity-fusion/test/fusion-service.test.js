import assert from 'node:assert/strict'
import test from 'node:test'

import { IdentityFusionService } from '../src/fusion-service.js'
import { IdentityStore } from '../src/store.js'

function baseConfig(nowMs) {
  return {
    enabled: true,
    reviewHour: 2,
    reviewMinute: 0,
    pollSeconds: 60,
    windowDays: 30,
    coOccurrenceWindowMs: 5 * 60_000,
    arrivalWindowMs: 10 * 60_000,
    departureWindowMs: 10 * 60_000,
    bindThreshold: 0.82,
    rejectThreshold: 0.25,
    supportReviews: 3,
    rejectReviews: 2,
    probabilitySmoothing: 0,
    maxPairsPerReview: 20,
    chatBaseUrl: 'http://unused',
    apiKey: 'key',
    model: 'fake',
    requestTimeoutMs: 1_000,
    timeZone: 'Asia/Shanghai',
    nowMs,
  }
}

function seedPair(store, nowMs) {
  for (let day = 0; day < 3; day += 1) {
    const at = nowMs - day * 86_400_000
    store.recordDeviceEvent({
      deviceId: 'phone-a',
      eventType: 'connected',
      atMs: at,
    })
    store.recordVoiceEvent({
      speakerId: 'spk-a',
      eventType: 'observed',
      atMs: at + 60_000,
      sessionId: `session-${day}`,
    })
  }
}

test('nightly LLM review promotes a stable pair to probable', async () => {
  const store = new IdentityStore(':memory:')
  const nowMs = Date.parse('2026-12-05T12:00:00.000Z')
  seedPair(store, nowMs)
  const llm = {
    available: true,
    completeJson: async () => ({
      same_owner_probability: 0.9,
      evidence_codes: ['co_arrival', 'multi_day_repeat'],
      counter_evidence_codes: [],
      summary: 'The device and voice repeatedly arrive together.',
    }),
  }
  const service = new IdentityFusionService({
    store,
    llm,
    config: baseConfig(nowMs),
    now: () => nowMs,
    logger: { warn() {}, info() {} },
  })
  try {
    const first = await service.runReview()
    assert.equal(first.pairs_assessed, 1)
    assert.equal(store.getBinding('spk-a', 'phone-a').status, 'candidate')
    await service.runReview()
    const third = await service.runReview()
    assert.equal(third.pairs_assessed, 1)
    assert.equal(store.getBinding('spk-a', 'phone-a').status, 'probable')
    assert.match(store.getBinding('spk-a', 'phone-a').summary, /repeatedly/u)
  } finally {
    service.close()
    store.close()
  }
})

test('manual confirmation becomes the only confirmed owner', () => {
  const store = new IdentityStore(':memory:')
  const nowMs = Date.parse('2026-12-05T12:00:00.000Z')
  const config = baseConfig(nowMs)
  const service = new IdentityFusionService({
    store,
    llm: { available: false },
    config,
    now: () => nowMs,
  })
  try {
    store.recordDeviceEvent({
      deviceId: 'phone-a',
      eventType: 'connected',
      atMs: nowMs,
    })
    const binding = service.confirmBinding('spk-a', 'phone-a')
    assert.equal(binding.status, 'confirmed')
    assert.equal(binding.source, 'manual')
    assert.equal(service.listBindings({ deviceId: 'phone-a' }).length, 1)
  } finally {
    service.close()
    store.close()
  }
})
