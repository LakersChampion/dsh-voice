import assert from 'node:assert/strict'
import test from 'node:test'
import {
  localDateKey,
  localDayRange,
  localDateTime,
  shiftDateKey,
} from '../src/time.js'

test('formats local calendar fields in the configured zone', () => {
  const at = Date.parse('2026-11-30T00:30:00.000Z')
  assert.equal(localDateKey(at, 'Asia/Shanghai'), '2026-11-30')
  assert.equal(localDateTime(at, 'Asia/Shanghai'), '2026-11-30 08:30:00')
  assert.equal(shiftDateKey('2026-11-30', -1), '2026-11-29')
})

test('local midnight and next day use the configured zone', () => {
  const at = Date.parse('2026-11-30T12:00:00.000Z')
  const range = localDayRange(at, 'Asia/Shanghai')
  assert.equal(range.date, '2026-11-30')
  assert.equal(new Date(range.startMs).toISOString(), '2026-11-29T16:00:00.000Z')
  assert.equal(new Date(range.endMs).toISOString(), '2026-11-30T16:00:00.000Z')
})
