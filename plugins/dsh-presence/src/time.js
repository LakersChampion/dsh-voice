/** Calendar helpers for a configured IANA time zone. */

const formatterCache = new Map()

function formatter(timeZone) {
  let value = formatterCache.get(timeZone)
  if (value === undefined) {
    value = new Intl.DateTimeFormat('en-GB', {
      timeZone,
      year: 'numeric',
      month: '2-digit',
      day: '2-digit',
      hour: '2-digit',
      minute: '2-digit',
      second: '2-digit',
      hourCycle: 'h23',
    })
    formatterCache.set(timeZone, value)
  }
  return value
}

/** @param {number} atMs @param {string} timeZone */
export function localParts(atMs, timeZone) {
  const values = {}
  for (const part of formatter(timeZone).formatToParts(new Date(atMs))) {
    if (part.type !== 'literal') values[part.type] = Number(part.value)
  }
  return {
    year: values.year,
    month: values.month,
    day: values.day,
    hour: values.hour % 24,
    minute: values.minute,
    second: values.second,
  }
}

/** @param {number} atMs @param {string} timeZone */
export function localDateKey(atMs, timeZone) {
  const value = localParts(atMs, timeZone)
  return `${String(value.year).padStart(4, '0')}-${String(value.month).padStart(2, '0')}-${String(value.day).padStart(2, '0')}`
}

/** @param {number} atMs @param {string} timeZone */
export function localDateTime(atMs, timeZone) {
  const value = localParts(atMs, timeZone)
  return `${String(value.year).padStart(4, '0')}-${String(value.month).padStart(2, '0')}-${String(value.day).padStart(2, '0')} ${String(value.hour).padStart(2, '0')}:${String(value.minute).padStart(2, '0')}:${String(value.second).padStart(2, '0')}`
}

/** @param {string} dateKey */
export function parseDateKey(dateKey) {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(dateKey)
  if (match === null) return undefined
  return {
    year: Number(match[1]),
    month: Number(match[2]),
    day: Number(match[3]),
  }
}

/** @param {number} year @param {number} month @param {number} day */
function formatDateKey(year, month, day) {
  return `${String(year).padStart(4, '0')}-${String(month).padStart(2, '0')}-${String(day).padStart(2, '0')}`
}

/** @param {string} dateKey @param {number} days */
export function shiftDateKey(dateKey, days) {
  const value = parseDateKey(dateKey)
  if (value === undefined) throw new Error(`Invalid date key: ${dateKey}`)
  const shifted = new Date(Date.UTC(value.year, value.month - 1, value.day + days))
  return formatDateKey(
    shifted.getUTCFullYear(),
    shifted.getUTCMonth() + 1,
    shifted.getUTCDate(),
  )
}

/** @param {string} dateKey @param {string} timeZone */
export function localMidnight(dateKey, timeZone) {
  const value = parseDateKey(dateKey)
  if (value === undefined) throw new Error(`Invalid date key: ${dateKey}`)
  const localClockAsUtc = Date.UTC(value.year, value.month - 1, value.day)
  let guess = localClockAsUtc
  for (let index = 0; index < 4; index += 1) {
    const local = localParts(guess, timeZone)
    const rendered = Date.UTC(
      local.year,
      local.month - 1,
      local.day,
      local.hour,
      local.minute,
      local.second,
    )
    const offset = rendered - guess
    const candidate = localClockAsUtc - offset
    if (Math.abs(candidate - guess) < 1_000) break
    guess = candidate
  }
  return guess
}

/** @param {number} atMs @param {string} timeZone */
export function localDayRange(atMs, timeZone) {
  const date = localDateKey(atMs, timeZone)
  return {
    date,
    startMs: localMidnight(date, timeZone),
    endMs: localMidnight(shiftDateKey(date, 1), timeZone),
  }
}

/** @param {number | null | undefined} atMs */
export function isoOrNull(atMs) {
  return atMs === null || atMs === undefined ? null : new Date(atMs).toISOString()
}
