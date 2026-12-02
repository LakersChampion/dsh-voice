export class DeepSeekMessagesClient {
  constructor(options) {
    this.baseUrl = options.baseUrl.replace(/\/+$/u, '')
    this.apiKey = options.apiKey
    this.model = options.model
    this.timeoutMs = options.timeoutMs
  }

  get available() {
    return Boolean(this.apiKey)
  }

  async complete(system, prompt, options = {}) {
    if (!this.apiKey) throw new Error('DEEPSEEK_API_KEY is not configured')
    const response = await fetch(`${this.baseUrl}/v1/messages`, {
      method: 'POST',
      headers: {
        'content-type': 'application/json',
        'x-api-key': this.apiKey,
        'anthropic-version': '2023-06-01',
        'user-agent': 'dsh-agent-brain/0.1',
      },
      body: JSON.stringify({
        model: this.model,
        max_tokens: options.maxTokens ?? 4_096,
        temperature: options.temperature ?? 0,
        system,
        messages: [{ role: 'user', content: prompt }],
      }),
      signal: AbortSignal.timeout(this.timeoutMs),
    })
    if (response.status !== 200) {
      throw new Error(
        `DeepSeek messages HTTP ${response.status}: ${(await response.text()).slice(0, 500)}`,
      )
    }
    const payload = await response.json()
    const blocks = Array.isArray(payload.content) ? payload.content : []
    return blocks
      .filter(block => block?.type === 'text')
      .map(block => block.text ?? '')
      .join('')
      .trim()
  }

  async completeJson(system, prompt, options = {}) {
    const raw = await this.complete(system, prompt, options)
    return parseJsonObject(raw)
  }
}

export function parseJsonObject(raw) {
  const text = String(raw || '')
    .replace(/^```(?:json)?\s*/iu, '')
    .replace(/\s*```$/u, '')
    .trim()
  if (!text) return null
  try {
    const parsed = JSON.parse(text)
    return parsed && typeof parsed === 'object' ? parsed : null
  } catch {
    const start = text.indexOf('{')
    const end = text.lastIndexOf('}')
    if (start < 0 || end <= start) return null
    try {
      const parsed = JSON.parse(text.slice(start, end + 1))
      return parsed && typeof parsed === 'object' ? parsed : null
    } catch {
      return null
    }
  }
}
