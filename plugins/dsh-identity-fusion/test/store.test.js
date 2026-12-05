import assert from 'node:assert/strict'
import test from 'node:test'

import { IdentityStore } from '../src/store.js'

test('records mobile device and voice events and finds co-occurrence candidates', () => {
  const store = new IdentityStore(':memory:')
  try {
    store.recordDeviceEvent({
      deviceId: 'phone-a',
      eventType: 'connected',
      atMs: 1_000,
      label: 'Alice phone',
    })
    store.recordDeviceEvent({
      deviceId: 'phone-a',
      eventType: 'disconnected',
      atMs: 11_000,
    })
    store.recordVoiceEvent({
      speakerId: 'spk-a',
      eventType: 'observed',
      atMs: 2_000,
      sessionId: 'session-a',
    })
    store.recordVoiceEvent({
      speakerId: 'spk-a',
      eventType: 'observed',
      atMs: 20_000,
      sessionId: 'session-b',
    })

    assert.equal(store.getDevice('phone-a').label, 'Alice phone')
    assert.equal(store.getVoiceProfile('spk-a').profile_id, 'spk-a')
    assert.deepEqual(
      store.candidatePairs(0, 30_000, 5_000, 10).map(row => ({ ...row })),
      [{ speaker_id: 'spk-a', device_id: 'phone-a' }],
    )
  } finally {
    store.close()
  }
})

test('manual confirmation keeps one owner per mobile device', () => {
  const store = new IdentityStore(':memory:')
  try {
    store.recordDeviceEvent({
      deviceId: 'phone-a',
      eventType: 'connected',
      atMs: 1_000,
    })
    store.recordVoiceEvent({
      speakerId: 'spk-a',
      eventType: 'observed',
      atMs: 2_000,
    })
    store.recordVoiceEvent({
      speakerId: 'spk-b',
      eventType: 'observed',
      atMs: 3_000,
    })
    store.putBinding({
      speakerId: 'spk-a',
      deviceId: 'phone-a',
      probability: 0.8,
      status: 'probable',
      supportReviews: 3,
      contradictionReviews: 0,
      firstAssessedMs: 1_000,
      lastAssessedMs: 2_000,
      source: 'llm',
      summary: 'candidate',
      evidence: {},
    })
    store.putBinding({
      speakerId: 'spk-b',
      deviceId: 'phone-a',
      probability: 0.9,
      status: 'confirmed',
      supportReviews: 1,
      contradictionReviews: 0,
      firstAssessedMs: 1_000,
      lastAssessedMs: 3_000,
      source: 'manual',
      summary: 'old owner',
      evidence: {},
    })

    const confirmed = store.confirmBinding('spk-a', 'phone-a', 4_000)
    assert.equal(confirmed.status, 'confirmed')
    assert.equal(confirmed.probability, 1)
    assert.equal(store.getBinding('spk-b', 'phone-a').status, 'rejected')
  } finally {
    store.close()
  }
})
