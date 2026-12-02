export class EmbeddingClient {
  constructor(options) {
    this.baseUrl = options.baseUrl.replace(/\/+$/u, '')
    this.model = options.model
    this.timeoutMs = options.timeoutMs ?? 20_000
    this.logger = options.logger
    this.lastError = null
  }

  async embed(texts) {
    if (!Array.isArray(texts) || texts.length === 0) return []
    const vectors = []
    try {
      for (let offset = 0; offset < texts.length; offset += 32) {
        const batch = texts.slice(offset, offset + 32)
        const response = await fetch(`${this.baseUrl}/embed`, {
          method: 'POST',
          headers: { 'content-type': 'application/json' },
          body: JSON.stringify({ texts: batch, model: this.model }),
          signal: AbortSignal.timeout(this.timeoutMs),
        })
        if (!response.ok) {
          throw new Error(`embedding HTTP ${response.status}: ${(await response.text()).slice(0, 300)}`)
        }
        const payload = await response.json()
        if (!Array.isArray(payload.vectors) || payload.vectors.length !== batch.length) {
          throw new Error('embedding service returned an invalid vector count')
        }
        vectors.push(...payload.vectors)
      }
      this.lastError = null
      return vectors
    } catch (error) {
      this.lastError = String(error)
      this.logger?.warn(`dsh-agent-brain: embedding unavailable: ${this.lastError}`)
      return []
    }
  }
}
