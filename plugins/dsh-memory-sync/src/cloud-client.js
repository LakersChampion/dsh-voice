/** Authenticated client for the DSH memory cloud sync API. */

export class MemoryCloudError extends Error {
  constructor(message, status, body) {
    super(message)
    this.name = 'MemoryCloudError'
    this.status = status
    this.body = body
  }
}

export class MemoryCloudClient {
  /** @param {{baseUrl: string, token: string, namespace: string, timeoutMs?: number}} options */
  constructor(options) {
    this.baseUrl = options.baseUrl.replace(/\/+$/u, '')
    this.token = options.token
    this.namespace = options.namespace
    this.timeoutMs = options.timeoutMs ?? 20_000
  }

  /** @param {{baseRevision: number, operations: Array<object>, signal?: AbortSignal}} request */
  async sync(request) {
    const timeout = AbortSignal.timeout(this.timeoutMs)
    const signal = request.signal === undefined
      ? timeout
      : AbortSignal.any([request.signal, timeout])
    const response = await fetch(this.#url('/sync'), {
      method: 'POST',
      signal,
      headers: {
        authorization: `Bearer ${this.token}`,
        'content-type': 'application/json',
        'user-agent': 'dsh-memory-sync/0.1',
      },
      body: JSON.stringify({
        base_revision: request.baseRevision,
        ops: request.operations,
      }),
    })
    return parseResponse(response)
  }

  async snapshot(options = {}) {
    const timeout = AbortSignal.timeout(this.timeoutMs)
    const signal = options.signal === undefined
      ? timeout
      : AbortSignal.any([options.signal, timeout])
    const response = await fetch(this.#url('/snapshot'), {
      method: 'GET',
      signal,
      headers: {
        authorization: `Bearer ${this.token}`,
        'user-agent': 'dsh-memory-sync/0.1',
      },
    })
    return parseResponse(response)
  }

  /** @param {{baseRevision: number, documents: Array<object>, signal?: AbortSignal}} request */
  async syncDocuments(request) {
    const timeout = AbortSignal.timeout(this.timeoutMs)
    const signal = request.signal === undefined
      ? timeout
      : AbortSignal.any([request.signal, timeout])
    const response = await fetch(this.#url('/documents/sync'), {
      method: 'POST',
      signal,
      headers: {
        authorization: `Bearer ${this.token}`,
        'content-type': 'application/json',
        'user-agent': 'dsh-memory-sync/0.1',
      },
      body: JSON.stringify({
        base_revision: request.baseRevision,
        documents: request.documents,
      }),
    })
    return parseResponse(response)
  }

  #url(suffix) {
    return `${this.baseUrl}/v1/namespaces/${encodeURIComponent(this.namespace)}${suffix}`
  }
}

async function parseResponse(response) {
  const text = await response.text()
  let value
  try {
    value = text ? JSON.parse(text) : {}
  } catch {
    value = { detail: text.slice(0, 500) }
  }
  if (!response.ok) {
    const detail = typeof value?.detail === 'string'
      ? value.detail
      : JSON.stringify(value)
    throw new MemoryCloudError(
      `Memory cloud HTTP ${response.status}: ${detail}`,
      response.status,
      value,
    )
  }
  return value
}
