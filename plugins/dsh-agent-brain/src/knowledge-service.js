import { existsSync, readdirSync } from 'node:fs'
import { join, relative, sep } from 'node:path'

import {
  ensureDirectory,
  readText,
  resolveInside,
  writeTextAtomic,
} from './files.js'

const LINK_RE = /\[[^\]]*\]\(\s*<?([^)#<>]+?\.md)>?(?:#[^)]*)?\s*\)/giu

export class KnowledgeService {
  constructor(options) {
    this.root = options.root
    this.brainRoot = options.brainRoot
    this.index = options.index
    this.embedding = options.embedding
    this.ensureLayout()
  }

  ensureLayout() {
    ensureDirectory(this.root)
    if (!existsSync(join(this.root, 'index.md'))) {
      writeTextAtomic(join(this.root, 'index.md'), '# Knowledge Index\n')
    }
    if (!existsSync(join(this.root, 'log.md'))) {
      writeTextAtomic(join(this.root, 'log.md'), '# Knowledge Log\n')
    }
  }

  async writePage(path, title, content) {
    const rel = normalizePagePath(path)
    const fullPath = resolveInside(this.root, rel)
    const h1 = `# ${String(title || pageTitle(rel)).trim()}`
    const body = `${h1}\n\n${String(content || '').trim()}\n`
    writeTextAtomic(fullPath, body)
    this.rebuildIndex()
    const log = readText(join(this.root, 'log.md'))
    writeTextAtomic(
      join(this.root, 'log.md'),
      `${log.trimEnd()}\n## [${localDate()}] upsert | ${title || pageTitle(rel)}\n`,
    )
    await this.index.sync(this.brainRoot, this.embedding)
    return { path: rel, title, updated: true }
  }

  read(path, startLine = 1, endLine = 400) {
    const rel = normalizePagePath(path, { allowProtected: true })
    const fullPath = resolveInside(this.root, rel)
    const content = readText(fullPath)
    if (!content) return null
    const lines = content.replaceAll('\r\n', '\n').split('\n')
    const start = Math.max(1, startLine)
    const end = Math.min(lines.length, Math.max(start, endLine))
    return {
      path: rel,
      start_line: start,
      end_line: end,
      content: lines.slice(start - 1, end).join('\n'),
    }
  }

  tree() {
    return walk(this.root).map(path => ({
      path: relative(this.root, path).split(sep).join('/'),
      title: firstHeading(path) || pageTitle(path),
    }))
  }

  graph() {
    const pages = walk(this.root)
      .filter(path => !['index.md', 'log.md'].includes(relative(this.root, path)))
    const nodes = pages.map(path => {
      const rel = relative(this.root, path).split(sep).join('/')
      return {
        id: rel,
        label: firstHeading(path) || pageTitle(rel),
        category: rel.includes('/') ? rel.split('/')[0] : 'root',
      }
    })
    const ids = new Set(nodes.map(node => node.id))
    const links = []
    for (const page of pages) {
      const source = relative(this.root, page).split(sep).join('/')
      for (const target of markdownLinks(readText(page))) {
        const normalized = normalizeLink(source, target)
        if (!normalized || !ids.has(normalized) || normalized === source) continue
        links.push({ source, target: normalized })
      }
    }
    return { nodes, links }
  }

  rebuildIndex() {
    const pages = walk(this.root)
      .filter(path => !['index.md', 'log.md'].includes(relative(this.root, path)))
    const groups = new Map()
    for (const path of pages) {
      const rel = relative(this.root, path).split(sep).join('/')
      const category = rel.includes('/') ? rel.split('/')[0] : 'root'
      const rows = groups.get(category) ?? []
      rows.push(`- [${firstHeading(path) || pageTitle(rel)}](./${encodePath(rel)})`)
      groups.set(category, rows)
    }
    const lines = ['# Knowledge Index', '']
    for (const category of [...groups.keys()].sort()) {
      lines.push(`## ${category}`)
      lines.push(...groups.get(category).sort())
      lines.push('')
    }
    writeTextAtomic(join(this.root, 'index.md'), lines.join('\n').trimEnd() + '\n')
    return true
  }
}

function normalizePagePath(value, options = {}) {
  const rel = String(value || '')
    .replaceAll('\\', '/')
    .replace(/^\/+/u, '')
    .trim()
  if (!rel.toLowerCase().endsWith('.md')) {
    throw new Error('knowledge path must end with .md')
  }
  if (!options.allowProtected && ['index.md', 'log.md'].includes(rel)) {
    throw new Error('index.md and log.md are managed automatically')
  }
  if (rel.split('/').some(part => !part || part === '.' || part === '..')) {
    throw new Error('invalid knowledge path')
  }
  return rel
}

function walk(root) {
  const output = []
  if (!existsSync(root)) return output
  for (const entry of readdirSync(root, { withFileTypes: true })) {
    if (entry.name.startsWith('.')) continue
    const path = join(root, entry.name)
    if (entry.isDirectory()) output.push(...walk(path))
    else if (entry.isFile() && entry.name.toLowerCase().endsWith('.md')) {
      output.push(path)
    }
  }
  return output.sort()
}

function firstHeading(path) {
  const content = readText(path)
  const line = content.split('\n').find(item => item.startsWith('# '))
  return line?.slice(2).trim() || null
}

function pageTitle(path) {
  return path.split('/').at(-1).replace(/\.md$/iu, '').replaceAll('-', ' ')
}

function markdownLinks(content) {
  return [...String(content).matchAll(LINK_RE)].map(match => match[1])
}

function normalizeLink(source, target) {
  if (/^[a-z]+:\/\//iu.test(target)) return null
  const base = source.includes('/') ? source.slice(0, source.lastIndexOf('/')) : ''
  const parts = []
  for (const part of `${base}/${decodeURIComponent(target)}`.replaceAll('\\', '/').split('/')) {
    if (!part || part === '.') continue
    if (part === '..') parts.pop()
    else parts.push(part)
  }
  return parts.join('/')
}

function encodePath(path) {
  return path.split('/').map(encodeURIComponent).join('/')
}

function localDate() {
  return new Intl.DateTimeFormat('en-CA').format(new Date())
}
