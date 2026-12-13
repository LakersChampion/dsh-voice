import { statSync } from 'node:fs'
import { dirname } from 'node:path'
import { DatabaseSync } from 'node:sqlite'

import {
  chunkMarkdown,
  ensureDirectory,
  hashText,
  listMarkdown,
  readText,
  relativePosix,
} from './files.js'

const RRF_K = 60

const SCHEMA = `
  PRAGMA journal_mode = WAL;
  PRAGMA synchronous = NORMAL;
  PRAGMA busy_timeout = 5000;

  CREATE TABLE IF NOT EXISTS files (
    path TEXT PRIMARY KEY,
    source TEXT NOT NULL,
    hash TEXT NOT NULL,
    mtime_ms REAL NOT NULL,
    size INTEGER NOT NULL
  );

  CREATE TABLE IF NOT EXISTS chunks (
    id TEXT PRIMARY KEY,
    path TEXT NOT NULL,
    source TEXT NOT NULL,
    start_line INTEGER NOT NULL,
    end_line INTEGER NOT NULL,
    text TEXT NOT NULL,
    hash TEXT NOT NULL,
    embedding TEXT
  );
  CREATE INDEX IF NOT EXISTS chunks_path ON chunks(path);

  CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
    path UNINDEXED,
    text,
    tokenize='trigram'
  );
`

export class AgentBrainIndex {
  constructor(databasePath) {
    this.databasePath = databasePath
    ensureDirectory(dirname(databasePath))
    this.db = new DatabaseSync(databasePath)
    this.db.exec(SCHEMA)
  }

  async sync(root, embeddingClient, options = {}) {
    const files = listMarkdown(root, options.excludeDirs ?? [])
    const pending = []
    const seen = new Set()

    for (const path of files) {
      const rel = relativePosix(root, path)
      seen.add(rel)
      const content = readText(path)
      const hash = hashText(content)
      const existing = this.db.prepare(
        'SELECT hash FROM files WHERE path = ?',
      ).get(rel)
      if (existing?.hash === hash) {
        const missingVector = this.db.prepare(`
          SELECT 1
          FROM chunks
          WHERE path = ? AND embedding IS NULL
          LIMIT 1
        `).get(rel)
        if (!missingVector) continue
      }
      const stat = statSync(path)
      const chunks = chunkMarkdown(content)
      pending.push({
        path,
        rel,
        source: classifySource(rel),
        hash,
        mtimeMs: stat.mtimeMs,
        size: stat.size,
        chunks,
      })
    }

    const deleted = this.db.prepare('SELECT path FROM files').all()
      .map(row => row.path)
      .filter(path => !seen.has(path))
    for (const path of deleted) this.#deleteFile(path)

    if (pending.length === 0) return { indexedFiles: 0, indexedChunks: 0 }

    const texts = pending.flatMap(file => file.chunks.map(chunk => chunk.text))
    const vectors = texts.length ? await embeddingClient.embed(texts) : []
    let cursor = 0
    let chunkCount = 0

    this.db.exec('BEGIN IMMEDIATE')
    try {
      for (const file of pending) {
        this.#deleteFile(file.rel)
        this.db.prepare(`
          INSERT INTO files (path, source, hash, mtime_ms, size)
          VALUES (?, ?, ?, ?, ?)
        `).run(file.rel, file.source, file.hash, file.mtimeMs, file.size)

        for (const chunk of file.chunks) {
          const id = `${file.rel}:${chunk.startLine}:${chunk.endLine}:${chunk.hash.slice(0, 8)}`
          const embedding = vectors.length
            ? JSON.stringify(vectors[cursor])
            : null
          cursor += 1
          this.db.prepare(`
            INSERT INTO chunks
              (id, path, source, start_line, end_line, text, hash, embedding)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
          `).run(
            id,
            file.rel,
            file.source,
            chunk.startLine,
            chunk.endLine,
            chunk.text,
            chunk.hash,
            embedding,
          )
          this.db.prepare(
            'INSERT INTO chunks_fts (path, text) VALUES (?, ?)',
          ).run(file.rel, chunk.text)
          chunkCount += 1
        }
      }
      this.db.exec('COMMIT')
    } catch (error) {
      this.db.exec('ROLLBACK')
      throw error
    }
    return { indexedFiles: pending.length, indexedChunks: chunkCount }
  }

  async search(query, embeddingClient, options = {}) {
    const limit = Math.max(1, Math.min(50, options.limit ?? 8))
    const keyword = this.#keywordResults(query, limit * 2)
    const vector = await this.#vectorResults(query, embeddingClient, limit * 2)
    const merged = weightedRrf(keyword, vector, options.vectorWeight ?? 0.7)
    return merged.slice(0, limit).map(result => ({
      path: result.path,
      source: result.source,
      start_line: result.startLine,
      end_line: result.endLine,
      score: result.score,
      text: result.text,
    }))
  }

  getChunk(path, startLine, endLine) {
    const rows = this.db.prepare(`
      SELECT path, source, start_line AS startLine, end_line AS endLine, text
      FROM chunks
      WHERE path = ? AND start_line <= ? AND end_line >= ?
      ORDER BY start_line ASC
    `).all(path, endLine, startLine)
    return rows
  }

  stats() {
    const files = this.db.prepare('SELECT COUNT(*) AS count FROM files').get().count
    const chunks = this.db.prepare('SELECT COUNT(*) AS count FROM chunks').get().count
    const withVectors = this.db.prepare(
      'SELECT COUNT(*) AS count FROM chunks WHERE embedding IS NOT NULL',
    ).get().count
    return {
      files: Number(files),
      chunks: Number(chunks),
      vector_chunks: Number(withVectors),
    }
  }

  close() {
    this.db.close()
  }

  #keywordResults(query, limit) {
    const normalized = query.trim()
    if (!normalized) return []
    // The FTS table uses the trigram tokenizer, so one- and two-character
    // Chinese queries never match. Fall back to LIKE for those.
    if ([...normalized].length < 3) {
      const like = `%${normalized}%`
      return this.db.prepare(`
        SELECT path, source, start_line AS startLine, end_line AS endLine, text
        FROM chunks
        WHERE text LIKE ?
        ORDER BY path ASC
        LIMIT ?
      `).all(like, limit)
        .map(row => ({ ...row, keywordScore: 1 }))
    }
    try {
      const match = normalized.replaceAll('"', '""')
      return this.db.prepare(`
        SELECT
          c.path,
          c.source,
          c.start_line AS startLine,
          c.end_line AS endLine,
          c.text,
          bm25(chunks_fts) AS rank
        FROM chunks_fts
        JOIN chunks c
          ON c.path = chunks_fts.path
         AND c.text = chunks_fts.text
        WHERE chunks_fts MATCH ?
        ORDER BY rank ASC
        LIMIT ?
      `).all(`"${match}"`, limit)
        .map(row => ({ ...row, keywordScore: -Number(row.rank) }))
    } catch {
      const like = `%${normalized}%`
      return this.db.prepare(`
        SELECT path, source, start_line AS startLine, end_line AS endLine, text
        FROM chunks
        WHERE text LIKE ?
        LIMIT ?
      `).all(like, limit)
        .map(row => ({ ...row, keywordScore: 1 }))
    }
  }

  async #vectorResults(query, embeddingClient, limit) {
    const vectors = await embeddingClient.embed([query])
    if (!vectors.length) return []
    const queryVector = vectors[0]
    const rows = this.db.prepare(`
      SELECT
        path,
        source,
        start_line AS startLine,
        end_line AS endLine,
        text,
        embedding
      FROM chunks
      WHERE embedding IS NOT NULL
    `).all()
    return rows
      .map(row => ({
        ...row,
        vectorScore: cosine(queryVector, JSON.parse(row.embedding)),
      }))
      .sort((a, b) => b.vectorScore - a.vectorScore)
      .slice(0, limit)
  }

  #deleteFile(path) {
    this.db.prepare('DELETE FROM chunks WHERE path = ?').run(path)
    this.db.prepare('DELETE FROM chunks_fts WHERE path = ?').run(path)
    this.db.prepare('DELETE FROM files WHERE path = ?').run(path)
  }
}

function classifySource(path) {
  if (path === 'MEMORY.md') return 'memory-core'
  if (path === 'UNFINISHED.md') return 'memory-open-loop'
  if (path.startsWith('memory/')) return 'memory-daily'
  if (path.startsWith('knowledge/')) return 'knowledge'
  if (path.startsWith('skills/')) return 'skill'
  return 'workspace'
}

function weightedRrf(keyword, vector, vectorWeight) {
  const keywordWeight = 1 - vectorWeight
  const scores = new Map()
  const add = (rows, weight) => {
    rows.forEach((row, index) => {
      const key = `${row.path}:${row.startLine}:${row.endLine}`
      const current = scores.get(key) ?? {
        path: row.path,
        source: row.source,
        startLine: row.startLine,
        endLine: row.endLine,
        text: row.text,
        score: 0,
      }
      current.score += weight / (RRF_K + index + 1)
      scores.set(key, current)
    })
  }
  add(keyword, keywordWeight)
  add(vector, vectorWeight)
  return [...scores.values()].sort((a, b) => b.score - a.score)
}

function cosine(left, right) {
  if (!Array.isArray(left) || !Array.isArray(right) || left.length !== right.length) {
    return -1
  }
  let dot = 0
  let leftNorm = 0
  let rightNorm = 0
  for (let index = 0; index < left.length; index += 1) {
    dot += left[index] * right[index]
    leftNorm += left[index] * left[index]
    rightNorm += right[index] * right[index]
  }
  return dot / Math.sqrt((leftNorm || 1) * (rightNorm || 1))
}
