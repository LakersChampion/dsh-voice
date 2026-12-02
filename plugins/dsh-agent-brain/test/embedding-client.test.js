import assert from 'node:assert/strict'
import test from 'node:test'

import { EmbeddingClient } from '../src/embedding-client.js'

test('batches embedding requests and validates every response', async () => {
  const calls = []
  const originalFetch = globalThis.fetch
  globalThis.fetch = async (_url, options) => {
    const body = JSON.parse(options.body)
    calls.push(body.texts)
    return new Response(JSON.stringify({
      vectors: body.texts.map((_text, index) => [index, 1, 2]),
    }), {
      status: 200,
      headers: { 'content-type': 'application/json' },
    })
  }
  try {
    const client = new EmbeddingClient({
      baseUrl: 'http://127.0.0.1:8765',
      model: 'test-model',
    })
    const vectors = await client.embed(
      Array.from({ length: 65 }, (_value, index) => `text-${index}`),
    )
    assert.equal(vectors.length, 65)
    assert.deepEqual(calls.map(batch => batch.length), [32, 32, 1])
    assert.equal(client.lastError, null)
  } finally {
    globalThis.fetch = originalFetch
  }
})

test('returns no vectors and records the last embedding error', async () => {
  const originalFetch = globalThis.fetch
  globalThis.fetch = async () => new Response('offline', { status: 503 })
  try {
    const client = new EmbeddingClient({
      baseUrl: 'http://127.0.0.1:8765',
      model: 'test-model',
    })
    assert.deepEqual(await client.embed(['text']), [])
    assert.match(client.lastError, /503/u)
  } finally {
    globalThis.fetch = originalFetch
  }
})
