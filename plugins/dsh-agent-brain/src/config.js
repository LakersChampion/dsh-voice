import { resolve } from 'node:path'

export function normalizeAgentBrainConfig(value = {}) {
  const dataDir = requiredString(value.dataDir, 'dataDir')
  return {
    dataDir: resolve(dataDir),
    globalDir: value.globalDir ? resolve(value.globalDir) : undefined,
    evolutionEnabled: optionalBoolean(value.evolutionEnabled, true, 'evolutionEnabled'),
    evolutionIdleMinutes: number(value.evolutionIdleMinutes, 10, 1, 1440, 'evolutionIdleMinutes'),
    evolutionMinTurns: number(value.evolutionMinTurns, 6, 1, 200, 'evolutionMinTurns'),
    evolutionPollSeconds: number(value.evolutionPollSeconds, 30, 5, 3600, 'evolutionPollSeconds'),
    deepDreamHour: number(value.deepDreamHour, 23, 0, 23, 'deepDreamHour'),
    deepDreamMinute: number(value.deepDreamMinute, 55, 0, 59, 'deepDreamMinute'),
    embeddingServiceUrl: optionalString(
      value.embeddingServiceUrl,
      'http://127.0.0.1:8765',
      'embeddingServiceUrl',
    ).replace(/\/+$/u, ''),
    embeddingModel: optionalString(
      value.embeddingModel,
      'BAAI/bge-small-zh-v1.5',
      'embeddingModel',
    ),
    presenceDatabasePath: optionalString(
      value.presenceDatabasePath,
      undefined,
      'presenceDatabasePath',
    ),
    chatBaseUrl: optionalString(
      value.chatBaseUrl,
      'https://api.deepseek.com/anthropic',
      'chatBaseUrl',
    ).replace(/\/+$/u, ''),
    apiKey: optionalString(value.apiKey, undefined, 'apiKey'),
    model: optionalString(value.model, 'deepseek-flash', 'model'),
    requestTimeoutMs: number(value.requestTimeoutMs, 60_000, 5_000, 300_000, 'requestTimeoutMs'),
    maxReviewChars: number(value.maxReviewChars, 16_000, 2_000, 100_000, 'maxReviewChars'),
  }
}

function requiredString(value, field) {
  if (typeof value !== 'string' || !value.trim()) {
    throw new Error(`dsh-agent-brain requires ${field}`)
  }
  return value.trim()
}

function optionalString(value, fallback, field) {
  if (value === undefined || value === null || value === '') return fallback
  if (typeof value !== 'string') throw new Error(`${field} must be a string`)
  return value.trim()
}

function optionalBoolean(value, fallback, field) {
  if (value === undefined || value === null) return fallback
  if (typeof value !== 'boolean') throw new Error(`${field} must be a boolean`)
  return value
}

function number(value, fallback, min, max, field) {
  if (value === undefined || value === null || value === '') return fallback
  const parsed = Number(value)
  if (!Number.isFinite(parsed) || parsed < min || parsed > max) {
    throw new Error(`${field} must be between ${min} and ${max}`)
  }
  return parsed
}
