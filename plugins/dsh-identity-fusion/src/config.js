import { resolve } from 'node:path'

export function normalizeIdentityConfig(value = {}) {
  const databasePath = requiredString(value.databasePath, 'databasePath')
  const timeZone = optionalString(value.timeZone, undefined, 'timeZone')
    ?? Intl.DateTimeFormat().resolvedOptions().timeZone
  try {
    new Intl.DateTimeFormat('en-GB', { timeZone }).format()
  } catch {
    throw new Error(`Invalid timeZone: ${timeZone}`)
  }
  return {
    databasePath: resolve(databasePath),
    timeZone,
    reviewHour: number(value.reviewHour, 2, 0, 23, 'reviewHour'),
    reviewMinute: number(value.reviewMinute, 0, 0, 59, 'reviewMinute'),
    pollSeconds: number(value.pollSeconds, 60, 10, 3_600, 'pollSeconds'),
    windowDays: number(value.windowDays, 30, 1, 365, 'windowDays'),
    coOccurrenceWindowMs: seconds(
      value.coOccurrenceWindowSeconds,
      600,
      10,
      86_400,
      'coOccurrenceWindowSeconds',
    ),
    arrivalWindowMs: seconds(
      value.arrivalWindowSeconds,
      900,
      10,
      86_400,
      'arrivalWindowSeconds',
    ),
    departureWindowMs: seconds(
      value.departureWindowSeconds,
      900,
      10,
      86_400,
      'departureWindowSeconds',
    ),
    bindThreshold: probability(value.bindThreshold, 0.82, 'bindThreshold'),
    rejectThreshold: probability(value.rejectThreshold, 0.25, 'rejectThreshold'),
    supportReviews: number(value.supportReviews, 3, 1, 30, 'supportReviews'),
    rejectReviews: number(value.rejectReviews, 2, 1, 30, 'rejectReviews'),
    probabilitySmoothing: probability(
      value.probabilitySmoothing,
      0.65,
      'probabilitySmoothing',
    ),
    maxPairsPerReview: number(
      value.maxPairsPerReview,
      40,
      1,
      500,
      'maxPairsPerReview',
    ),
    chatBaseUrl: optionalString(
      value.chatBaseUrl,
      'https://api.deepseek.com/anthropic',
      'chatBaseUrl',
    ).replace(/\/+$/u, ''),
    apiKey: optionalString(value.apiKey, undefined, 'apiKey'),
    model: optionalString(value.model, 'deepseek-flash', 'model'),
    requestTimeoutMs: seconds(
      value.requestTimeoutSeconds,
      60,
      5,
      300,
      'requestTimeoutSeconds',
    ),
  }
}

function requiredString(value, field) {
  if (typeof value !== 'string' || !value.trim()) {
    throw new Error(`dsh-identity-fusion requires ${field}`)
  }
  return value.trim()
}

function optionalString(value, fallback, field) {
  if (value === undefined || value === null || value === '') return fallback
  if (typeof value !== 'string') throw new Error(`${field} must be a string`)
  return value.trim()
}

function number(value, fallback, min, max, field) {
  if (value === undefined || value === null || value === '') return fallback
  const parsed = Number(value)
  if (!Number.isFinite(parsed) || parsed < min || parsed > max) {
    throw new Error(`${field} must be between ${min} and ${max}`)
  }
  return parsed
}

function probability(value, fallback, field) {
  const parsed = number(value, fallback, 0, 1, field)
  return parsed
}

function seconds(value, fallback, min, max, field) {
  return Math.round(number(value, fallback, min, max, field) * 1_000)
}
