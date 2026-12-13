const BASE = ''

async function get(path) {
  const response = await fetch(BASE + path, { cache: 'no-store' })
  if (!response.ok) {
    throw new Error(`${path} → HTTP ${response.status}`)
  }
  return response.json()
}

export const api = {
  overview: () => get('/api/overview'),
  speakers: () => get('/api/speakers'),
  devices: () => get('/api/devices'),
  xiaozhi: () => get('/api/xiaozhi'),
  audio: () => get('/api/audio'),
  presence: (days = 14) => get(`/api/presence?days=${days}`),
  endpointing: () => get('/api/endpointing'),
  turns: (limit = 40) => get(`/api/turns?limit=${limit}`),
  timeline: (kinds) =>
    get('/api/timeline?limit=300' + (kinds && kinds.length ? `&kinds=${encodeURIComponent(kinds.join(','))}` : '')),
  evolution: () => get('/api/evolution'),
  logs: (name, lines = 200) => get(`/api/logs/${encodeURIComponent(name)}?lines=${lines}`),
  logNames: () => get('/api/log-names')
}

export function fmtTime(ms, withDate = false) {
  if (!ms) return '—'
  const date = new Date(Number(ms))
  const pad = (value) => String(value).padStart(2, '0')
  const time = `${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}`
  if (!withDate) return time
  return `${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${time}`
}

export function fmtDate(ms) {
  if (!ms) return '—'
  const date = new Date(Number(ms))
  const pad = (value) => String(value).padStart(2, '0')
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`
}

export function fmtAgo(ms) {
  if (!ms) return '—'
  const seconds = Math.max(0, (Date.now() - Number(ms)) / 1000)
  if (seconds < 60) return `${Math.floor(seconds)} 秒前`
  if (seconds < 3600) return `${Math.floor(seconds / 60)} 分钟前`
  if (seconds < 86400) return `${Math.floor(seconds / 3600)} 小时前`
  return `${Math.floor(seconds / 86400)} 天前`
}

export function fmtDuration(ms) {
  if (!ms || ms < 0) return '—'
  const minutes = Math.floor(Number(ms) / 60000)
  const hours = Math.floor(minutes / 60)
  const days = Math.floor(hours / 24)
  if (days > 0) return `${days} 天 ${hours % 24} 小时`
  if (hours > 0) return `${hours} 小时 ${minutes % 60} 分`
  return `${minutes} 分`
}

export function fmtBytes(bytes) {
  const value = Number(bytes) || 0
  if (value < 1024) return `${value} B`
  if (value < 1024 * 1024) return `${(value / 1024).toFixed(0)} KB`
  if (value < 1024 * 1024 * 1024) return `${(value / 1048576).toFixed(1)} MB`
  return `${(value / 1073741824).toFixed(2)} GB`
}
