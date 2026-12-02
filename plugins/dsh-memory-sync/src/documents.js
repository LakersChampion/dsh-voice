/** Conflict-safe synchronization for durable Agent Brain Markdown files. */

import { createHash, randomUUID } from 'node:crypto'
import { promises as fs } from 'node:fs'
import { dirname, relative, resolve, sep } from 'node:path'

const MAX_DOCUMENTS = 256
const MAX_DOCUMENT_CHARS = 262_144
const MAX_TOTAL_CHARS = 8_000_000

export async function collectDocumentSnapshot(root) {
  const documents = []
  if (!root) return documents
  for (const path of await listMarkdown(root)) {
    const content = await fs.readFile(path, 'utf8')
    if (content.length > MAX_DOCUMENT_CHARS) {
      throw new Error(`Agent Brain document is too large: ${path}`)
    }
    documents.push({
      path: relative(root, path).split(sep).join('/'),
      content,
      content_hash: contentHash(content),
    })
  }
  documents.sort((left, right) => left.path.localeCompare(right.path, 'en'))
  if (documents.length > MAX_DOCUMENTS) {
    throw new Error(`Agent Brain contains more than ${MAX_DOCUMENTS} Markdown files`)
  }
  const totalChars = documents.reduce((sum, document) => sum + document.content.length, 0)
  if (totalChars > MAX_TOTAL_CHARS) {
    throw new Error(`Agent Brain Markdown exceeds ${MAX_TOTAL_CHARS} characters`)
  }
  return documents
}

export function documentSnapshotHash(documents) {
  const canonical = documents
    .map(document => ({
      path: document.path,
      hash: document.content_hash ?? contentHash(document.content),
    }))
    .sort((left, right) => left.path.localeCompare(right.path, 'en'))
  return createHash('sha256').update(JSON.stringify(canonical)).digest('hex')
}

export function planDocumentChanges(currentDocuments, bases) {
  const current = new Map(currentDocuments.map(document => [document.path, document]))
  const changes = []
  for (const document of currentDocuments) {
    const base = bases[document.path]
    if (base?.hash === document.content_hash) continue
    changes.push(documentChange({
      path: document.path,
      base,
      content: document.content,
      deleted: false,
    }))
  }
  for (const [path, base] of Object.entries(bases)) {
    if (current.has(path)) continue
    changes.push(documentChange({
      path,
      base,
      content: '',
      deleted: true,
    }))
  }
  changes.sort((left, right) => left.path.localeCompare(right.path, 'en'))
  return changes
}

export async function applyDocumentSnapshot(options) {
  const {
    root,
    remoteDocuments,
    expectedAtSend,
    bases,
    writeLocal,
  } = options
  const remote = new Map(remoteDocuments.map(document => [document.path, document]))
  const applied = []
  const deleted = []
  const skipped = []

  for (const document of remoteDocuments) {
    validatePath(document.path)
    if (document.content.length > MAX_DOCUMENT_CHARS) {
      throw new Error(`Cloud document is too large: ${document.path}`)
    }
    const path = safePath(root, document.path)
    const current = await readOptional(path)
    const currentHash = current === null ? null : contentHash(current)
    if (currentHash === document.content_hash) continue

    const expected = expectedAtSend.get(document.path)
    const expectedHash = expected?.content_hash ?? null
    if (currentHash !== expectedHash) {
      skipped.push({ path: document.path, reason: 'local-changed-during-sync' })
      continue
    }
    if (!writeLocal) {
      throw new Error(`Merged cloud document was not applied locally: ${document.path}`)
    }
    await writeAtomically(path, document.content)
    applied.push(document.path)
  }

  for (const [path, base] of Object.entries(bases)) {
    if (remote.has(path)) continue
    const expected = expectedAtSend.get(path)
    const current = await readOptional(safePath(root, path))
    const currentHash = current === null ? null : contentHash(current)
    if (current === null) continue
    if (currentHash !== (expected?.content_hash ?? base.hash)) {
      skipped.push({ path, reason: 'local-changed-during-sync' })
      continue
    }
    if (!writeLocal) {
      throw new Error(`Cloud document deletion was not applied locally: ${path}`)
    }
    await fs.rm(safePath(root, path), { force: true })
    deleted.push(path)
  }

  return { applied, deleted, skipped }
}

export function contentHash(content) {
  return createHash('sha256').update(String(content), 'utf8').digest('hex')
}

function documentChange({ path, base, content, deleted }) {
  const baseContent = base?.content ?? ''
  const baseHash = base?.hash ?? null
  const opId = `doc-${createHash('sha256')
    .update(`${path}|${baseHash ?? ''}|${contentHash(content)}|${deleted}`)
    .digest('hex')
    .slice(0, 48)}`
  return {
    op_id: opId,
    path,
    base_hash: baseHash,
    base_content: baseContent,
    content,
    deleted,
  }
}

async function listMarkdown(root) {
  const output = []
  async function walk(directory) {
    let entries
    try {
      entries = await fs.readdir(directory, { withFileTypes: true })
    } catch (error) {
      if (error?.code === 'ENOENT') return
      throw error
    }
    for (const entry of entries) {
      if (entry.name.startsWith('.')) continue
      if (directory === root && entry.name === 'backups') continue
      const path = resolve(directory, entry.name)
      if (entry.isDirectory()) await walk(path)
      else if (entry.isFile() && entry.name.toLowerCase().endsWith('.md')) {
        output.push(path)
      }
    }
  }
  await walk(root)
  return output.sort()
}

function safePath(root, documentPath) {
  validatePath(documentPath)
  const base = resolve(root)
  const target = resolve(base, documentPath)
  const relativePath = relative(base, target)
  if (
    !relativePath
    || relativePath === '..'
    || relativePath.startsWith(`..${sep}`)
    || resolve(base, relativePath) !== target
  ) {
    throw new Error(`Unsafe Agent Brain document path: ${documentPath}`)
  }
  return target
}

function validatePath(path) {
  const value = String(path || '').replaceAll('\\', '/').trim()
  const parts = value.split('/')
  if (
    value.startsWith('/')
    || !value.endsWith('.md')
    || parts.some(part => !part || part === '.' || part === '..')
  ) {
    throw new Error(`Invalid Agent Brain document path: ${path}`)
  }
}

async function readOptional(path) {
  try {
    return await fs.readFile(path, 'utf8')
  } catch (error) {
    if (error?.code === 'ENOENT') return null
    throw error
  }
}

async function writeAtomically(path, content) {
  await fs.mkdir(dirname(path), { recursive: true })
  const temporary = `${path}.${process.pid}.${randomUUID()}.tmp`
  await fs.writeFile(temporary, content, 'utf8')
  try {
    await fs.rename(temporary, path)
  } catch (error) {
    await fs.rm(temporary, { force: true }).catch(() => undefined)
    throw error
  }
}
