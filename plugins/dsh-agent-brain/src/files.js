import { createHash, randomUUID } from 'node:crypto'
import {
  existsSync,
  mkdirSync,
  readFileSync,
  readdirSync,
  renameSync,
  rmSync,
  statSync,
  writeFileSync,
} from 'node:fs'
import { dirname, join, relative, resolve, sep } from 'node:path'

export function ensureDirectory(path) {
  mkdirSync(path, { recursive: true })
}

export function readText(path, fallback = '') {
  try {
    return readFileSync(path, 'utf8')
  } catch {
    return fallback
  }
}

export function writeTextAtomic(path, content) {
  ensureDirectory(dirname(path))
  const temp = `${path}.${process.pid}.${randomUUID()}.tmp`
  writeFileSync(temp, content, 'utf8')
  try {
    renameSync(temp, path)
  } catch (error) {
    rmSync(temp, { force: true })
    throw error
  }
}

export function appendTextAtomic(path, content) {
  const previous = readText(path)
  writeTextAtomic(path, previous + content)
}

export function listMarkdown(root, excludeDirs = []) {
  const output = []
  if (!existsSync(root)) return output
  walk(root, output, new Set(excludeDirs), 0)
  return output.sort()
}

export function chunkMarkdown(content, maxChars = 5_000, overlapChars = 300) {
  const clean = content.replaceAll('\r\n', '\n')
  if (!clean.trim()) return []
  const lines = clean.split('\n')
  const chunks = []
  let current = []
  let currentChars = 0
  let startLine = 1

  const flush = endLine => {
    const text = current.join('\n').trim()
    if (text) {
      chunks.push({
        text,
        startLine,
        endLine,
        hash: hashText(text),
      })
    }
  }

  for (let index = 0; index < lines.length; index += 1) {
    const line = lines[index]
    const added = line.length + (current.length ? 1 : 0)
    if (current.length && currentChars + added > maxChars) {
      flush(index)
      const overlap = trailingOverlap(current, overlapChars)
      current = [...overlap, line]
      currentChars = current.reduce((sum, item, itemIndex) => (
        sum + item.length + (itemIndex ? 1 : 0)
      ), 0)
      startLine = Math.max(1, index + 1 - overlap.length)
    } else {
      current.push(line)
      currentChars += added
    }
  }
  flush(lines.length)
  return chunks
}

export function hashText(value) {
  return createHash('sha256').update(value).digest('hex')
}

export function resolveInside(root, relativePath) {
  const normalized = String(relativePath || '')
    .replaceAll('\\', '/')
    .replace(/^\/+/u, '')
  const candidate = resolve(root, normalized)
  const relativePathCheck = relative(resolve(root), candidate)
  if (
    relativePathCheck === '..'
    || relativePathCheck.startsWith(`..${sep}`)
    || resolve(root) === candidate
  ) {
    throw new Error(`Path escapes agent brain root: ${relativePath}`)
  }
  return candidate
}

export function relativePosix(root, path) {
  return relative(root, path).split(sep).join('/')
}

export function fileMetadata(path) {
  const stat = statSync(path)
  return { mtimeMs: stat.mtimeMs, size: stat.size }
}

function walk(directory, output, excluded, depth) {
  for (const entry of readdirSync(directory, { withFileTypes: true })) {
    if (entry.isDirectory()) {
      if (entry.name.startsWith('.')) continue
      // Only top-level directories can be excluded; a per-user brain lives in
      // users/<id>/ and must never be indexed into its parent.
      if (depth === 0 && excluded.has(entry.name)) continue
      walk(join(directory, entry.name), output, excluded, depth + 1)
    } else if (entry.isFile() && entry.name.toLowerCase().endsWith('.md')) {
      output.push(join(directory, entry.name))
    }
  }
}

function trailingOverlap(lines, maxChars) {
  const result = []
  let count = 0
  for (let index = lines.length - 1; index >= 0; index -= 1) {
    const line = lines[index]
    const added = line.length + (result.length ? 1 : 0)
    if (count + added > maxChars) break
    result.unshift(line)
    count += added
  }
  return result
}
