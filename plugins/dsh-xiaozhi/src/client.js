/** HTTP bridge client between DSH Agent runtime and the local Xiaozhi ESP32 Gateway. */

const VALID_EMOTIONS = [
  'neutral', 'happy', 'laughing', 'funny', 'sad', 'angry', 'crying',
  'loving', 'embarrassed', 'surprised', 'shocked', 'thinking', 'winking',
  'cool', 'relaxed', 'delicious', 'kissy', 'confident', 'sleepy', 'silly', 'confused',
]

export { VALID_EMOTIONS }

export function normalizeXiaozhiConfig(raw = {}) {
  const gatewayUrl = String(raw.gatewayUrl ?? 'http://127.0.0.1:8780').trim().replace(/\/+$/, '')
  const token = String(raw.token ?? '').trim()
  const pollSeconds = Math.max(5, Math.min(300, Number(raw.pollSeconds ?? 20) || 20))
  const timeoutMs = Math.max(1000, Math.min(120_000, Number(raw.timeoutMs ?? 20_000) || 20_000))
  return { gatewayUrl, token, pollSeconds, timeoutMs }
}

export class XiaozhiGatewayClient {
  constructor({ gatewayUrl, token = '', pollSeconds = 20, timeoutMs = 20_000, fetchImpl = fetch, logger = null }) {
    this.gatewayUrl = gatewayUrl.replace(/\/+$/, '')
    this.token = token
    this.pollMs = pollSeconds * 1000
    this.timeoutMs = timeoutMs
    this.fetchImpl = fetchImpl
    this.logger = logger
    this._cachedFleet = null
    this._timer = null
  }

  start() {
    void this.refreshSnapshot()
    this._timer = setInterval(() => {
      void this.refreshSnapshot()
    }, this.pollMs)
    if (typeof this._timer.unref === 'function') {
      this._timer.unref()
    }
    return () => {
      if (this._timer) {
        clearInterval(this._timer)
        this._timer = null
      }
    }
  }

  _headers(extra = {}) {
    const headers = { 'Content-Type': 'application/json', ...extra }
    if (this.token) {
      headers.Authorization = `Bearer ${this.token}`
    }
    return headers
  }

  async _request(path, { method = 'GET', body, timeoutMs } = {}) {
    const controller = new AbortController()
    const deadline = setTimeout(() => controller.abort(), timeoutMs ?? this.timeoutMs)
    try {
      const response = await this.fetchImpl(`${this.gatewayUrl}${path}`, {
        method,
        headers: this._headers(),
        body: body !== undefined ? JSON.stringify(body) : undefined,
        signal: controller.signal,
      })
      const text = await response.text()
      let data = {}
      if (text) {
        try {
          data = JSON.parse(text)
        } catch {
          data = { raw: text }
        }
      }
      if (!response.ok) {
        const detail = data?.detail ?? data?.message ?? `HTTP ${response.status}`
        throw new Error(`Xiaozhi gateway ${method} ${path} failed: ${detail}`)
      }
      return data
    } finally {
      clearTimeout(deadline)
    }
  }

  async refreshSnapshot() {
    try {
      const fleet = await this._request('/v1/xiaozhi/devices', { timeoutMs: 2000 })
      this._cachedFleet = fleet
      return fleet
    } catch {
      return null
    }
  }

  async listDevices() {
    const fleet = await this._request('/v1/xiaozhi/devices')
    this._cachedFleet = fleet
    return fleet
  }

  async callTool({ deviceId = 'default', toolName, args = {}, timeoutSeconds = 20 }) {
    if (!toolName || typeof toolName !== 'string') {
      throw new Error('tool_name is required')
    }
    const target = encodeURIComponent(String(deviceId || 'default').trim() || 'default')
    return await this._request(`/v1/xiaozhi/devices/${target}/mcp/call`, {
      method: 'POST',
      body: {
        name: toolName.trim(),
        arguments: args ?? {},
        timeout_seconds: timeoutSeconds,
      },
    })
  }

  async takePhoto({ deviceId = 'default', question = '请描述画面里有什么' }) {
    return await this.callTool({
      deviceId,
      toolName: 'self.camera.take_photo',
      args: { question: String(question || '请描述画面里有什么') },
      timeoutSeconds: 30,
    })
  }

  async notifyDevice({ deviceId = 'default', message = '', emotion = 'happy', title = '', speak = true }) {
    const target = encodeURIComponent(String(deviceId || 'default').trim() || 'default')
    return await this._request(`/v1/xiaozhi/devices/${target}/notify`, {
      method: 'POST',
      body: {
        message: String(message ?? ''),
        emotion: VALID_EMOTIONS.includes(emotion) ? emotion : 'happy',
        status: title ? String(title) : undefined,
        speak: Boolean(speak),
      },
    })
  }

  async approveDevice({ identifier, label, room }) {
    if (!identifier || !String(identifier).trim()) {
      throw new Error('identifier (6-digit code or device MAC) is required')
    }
    const res = await this._request('/v1/xiaozhi/approve', {
      method: 'POST',
      body: {
        identifier: String(identifier).trim(),
        label: label ? String(label).trim() : undefined,
        room: room ? String(room).trim() : undefined,
      },
    })
    void this.refreshSnapshot()
    return res
  }

  promptText() {
    const fleet = this._cachedFleet
    if (!fleet || !Array.isArray(fleet.devices) || fleet.devices.length === 0) {
      return ''
    }
    const online = fleet.devices.filter(d => d.online)
    const pending = Array.isArray(fleet.pending_activations) ? fleet.pending_activations : []
    if (online.length === 0 && pending.length === 0) {
      return ''
    }
    const lines = ['[Xiaozhi ESP32 Hardware Terminals]']
    for (const dev of online) {
      const toolNames = Array.isArray(dev.tools)
        ? dev.tools.map(t => t?.name).filter(Boolean)
        : []
      const label = dev.room || dev.label || dev.device_id
      lines.push(
        `- Online: ${label} (device_id=${dev.device_id}${
          toolNames.length ? `, hardware MCP tools: ${toolNames.join(', ')}` : ''
        })`
      )
    }
    for (const item of pending) {
      lines.push(`- Pending pairing: device_id=${item.device_id}, code=${item.code}`)
    }
    lines.push(
      'When the user asks to adjust device volume, screen brightness/theme, lights/GPIO/IoT, take a camera photo ("看看这是什么"), broadcast a room reminder, or bind a pairing code, call the xiaozhi_* tools directly.'
    )
    return lines.join('\n')
  }
}
