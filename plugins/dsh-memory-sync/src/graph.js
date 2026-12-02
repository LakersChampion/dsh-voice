/** Knowledge-graph parsing, semantic diffing, hashing, and atomic JSONL writes. */

import { createHash, randomUUID } from 'node:crypto'
import { promises as fs } from 'node:fs'
import { dirname, join } from 'node:path'

/** @typedef {{name: string, entityType: string, observations: string[]}} Entity */
/** @typedef {{from: string, to: string, relationType: string}} Relation */
/** @typedef {{entities: Entity[], relations: Relation[]}} MemoryGraph */

/** @returns {MemoryGraph} */
export function emptyGraph() {
  return { entities: [], relations: [] }
}

/** @param {string} text @returns {MemoryGraph} */
export function parseMemoryJsonl(text) {
  const entities = new Map()
  const relations = new Map()
  for (const [index, rawLine] of text.split(/\r?\n/u).entries()) {
    const line = rawLine.trim()
    if (!line) continue
    let value
    try {
      value = JSON.parse(line)
    } catch (error) {
      throw new Error(`Invalid memory JSONL at line ${index + 1}: ${String(error)}`)
    }
    if (value?.type === 'entity') {
      const name = cleanText(value.name)
      const entityType = cleanText(value.entityType) || 'unknown'
      if (!name) continue
      const observations = Array.isArray(value.observations)
        ? value.observations.map(cleanText).filter(Boolean)
        : []
      const existing = entities.get(name)
      if (existing === undefined) {
        entities.set(name, {
          name,
          entityType,
          observations: new Set(observations),
        })
      } else {
        existing.entityType = entityType
        for (const observation of observations) existing.observations.add(observation)
      }
      continue
    }
    if (value?.type === 'relation') {
      const from = cleanText(value.from)
      const to = cleanText(value.to)
      const relationType = cleanText(value.relationType)
      if (!from || !to || !relationType) continue
      relations.set(relationKey(from, to, relationType), {
        from,
        to,
        relationType,
      })
    }
  }
  return canonicalGraph({
    entities: [...entities.values()].map(entity => ({
      name: entity.name,
      entityType: entity.entityType,
      observations: [...entity.observations],
    })),
    relations: [...relations.values()],
  })
}

/** @param {string} filePath @returns {Promise<MemoryGraph>} */
export async function readMemoryGraph(filePath) {
  try {
    return parseMemoryJsonl(await fs.readFile(filePath, 'utf8'))
  } catch (error) {
    if (error?.code === 'ENOENT') return emptyGraph()
    throw error
  }
}

/** @param {MemoryGraph} graph @returns {MemoryGraph} */
export function canonicalGraph(graph) {
  const entities = graph.entities
    .map(entity => ({
      name: cleanText(entity.name),
      entityType: cleanText(entity.entityType) || 'unknown',
      observations: [...new Set(entity.observations.map(cleanText).filter(Boolean))].sort(),
    }))
    .filter(entity => entity.name)
    .sort((left, right) => compare(left.name, right.name))
  const entityNames = new Set(entities.map(entity => entity.name))
  const relations = graph.relations
    .map(relation => ({
      from: cleanText(relation.from),
      to: cleanText(relation.to),
      relationType: cleanText(relation.relationType),
    }))
    .filter(relation => (
      relation.from
      && relation.to
      && relation.relationType
      && entityNames.has(relation.from)
      && entityNames.has(relation.to)
    ))
    .sort((left, right) => (
      compare(left.from, right.from)
      || compare(left.to, right.to)
      || compare(left.relationType, right.relationType)
    ))
  return {
    entities,
    relations: dedupeRelations(relations),
  }
}

/** @param {MemoryGraph} graph @returns {string} */
export function graphJson(graph) {
  return JSON.stringify(canonicalGraph(graph), null, 2)
}

/** @param {MemoryGraph} graph @returns {string} */
export function graphHash(graph) {
  return createHash('sha256').update(graphJson(graph)).digest('hex')
}

/** @param {MemoryGraph} graph @returns {string} */
export function graphToJsonl(graph) {
  const canonical = canonicalGraph(graph)
  const lines = []
  for (const entity of canonical.entities) {
    lines.push(JSON.stringify({
      type: 'entity',
      name: entity.name,
      entityType: entity.entityType,
      observations: entity.observations,
    }))
  }
  for (const relation of canonical.relations) {
    lines.push(JSON.stringify({
      type: 'relation',
      from: relation.from,
      to: relation.to,
      relationType: relation.relationType,
    }))
  }
  return lines.length === 0 ? '' : `${lines.join('\n')}\n`
}

/**
 * Build granular operations from one semantic graph change.
 * @param {MemoryGraph} base
 * @param {MemoryGraph} current
 * @param {{
 *   minObservationChars?: number,
 *   now?: () => number,
 *   randomId?: () => string,
 *   idFor?: (kind: string, payload: object) => string,
 * }} [options]
 */
export function diffGraphs(base, current, options = {}) {
  const minObservationChars = options.minObservationChars ?? 4
  const now = options.now ?? Date.now
  const randomId = options.randomId ?? randomUUID
  const idFor = options.idFor ?? (() => randomId())
  const baseGraph = canonicalGraph(base)
  const currentGraph = canonicalGraph(current)
  const baseEntities = new Map(baseGraph.entities.map(entity => [entity.name, entity]))
  const currentEntities = new Map(currentGraph.entities.map(entity => [entity.name, entity]))
  const baseRelations = new Map(baseGraph.relations.map(relation => [
    relationKey(relation.from, relation.to, relation.relationType),
    relation,
  ]))
  const currentRelations = new Map(currentGraph.relations.map(relation => [
    relationKey(relation.from, relation.to, relation.relationType),
    relation,
  ]))
  const operations = []
  const counts = {
    entity_upsert: 0,
    entity_delete: 0,
    observation_upsert: 0,
    observation_delete: 0,
    relation_upsert: 0,
    relation_delete: 0,
  }

  function push(kind, payload) {
    operations.push({
      op_id: idFor(kind, payload),
      kind,
      logical_time: now(),
      payload,
    })
    counts[kind] += 1
  }

  for (const entity of currentGraph.entities) {
    const previous = baseEntities.get(entity.name)
    if (previous === undefined || previous.entityType !== entity.entityType) {
      push('entity_upsert', {
        name: entity.name,
        entityType: entity.entityType,
      })
    }
    const previousObservations = new Set(previous?.observations ?? [])
    const currentObservations = new Set(entity.observations)
    for (const observation of entity.observations) {
      if (
        observation.length >= minObservationChars
        && !previousObservations.has(observation)
      ) {
        push('observation_upsert', {
          entityName: entity.name,
          observation,
        })
      }
    }
    if (previous !== undefined) {
      for (const observation of previous.observations) {
        if (
          observation.length >= minObservationChars
          && !currentObservations.has(observation)
        ) {
          push('observation_delete', {
            entityName: entity.name,
            observation,
          })
        }
      }
    }
  }

  for (const relation of currentGraph.relations) {
    if (!baseRelations.has(relationKey(relation.from, relation.to, relation.relationType))) {
      push('relation_upsert', relation)
    }
  }
  for (const relation of baseGraph.relations) {
    if (
      currentEntities.has(relation.from)
      && currentEntities.has(relation.to)
      && !currentRelations.has(relationKey(relation.from, relation.to, relation.relationType))
    ) {
      push('relation_delete', relation)
    }
  }
  for (const entity of baseGraph.entities) {
    if (!currentEntities.has(entity.name)) {
      push('entity_delete', { name: entity.name })
    }
  }

  return {
    operations,
    counts,
    important: operations.length > 0,
  }
}

/** @param {string} filePath @param {MemoryGraph} graph */
export async function writeGraphAtomically(filePath, graph) {
  await fs.mkdir(dirname(filePath), { recursive: true })
  const temporary = join(dirname(filePath), `.${randomUUID()}.memory.tmp`)
  const backup = join(dirname(filePath), `.${randomUUID()}.memory.bak`)
  await fs.writeFile(temporary, graphToJsonl(graph), 'utf8')
  let movedExisting = false
  try {
    try {
      await fs.rename(filePath, backup)
      movedExisting = true
    } catch (error) {
      if (error?.code !== 'ENOENT') throw error
    }
    await fs.rename(temporary, filePath)
    if (movedExisting) await fs.rm(backup, { force: true })
  } catch (error) {
    if (movedExisting) {
      await fs.rm(filePath, { force: true }).catch(() => undefined)
      await fs.rename(backup, filePath).catch(() => undefined)
    }
    await fs.rm(temporary, { force: true }).catch(() => undefined)
    throw error
  }
}

/** @param {string} value @returns {string} */
function cleanText(value) {
  return typeof value === 'string' ? value.trim() : ''
}

/** @param {string} from @param {string} to @param {string} relationType */
function relationKey(from, to, relationType) {
  return `${from}\u0000${to}\u0000${relationType}`
}

/** @param {Relation[]} relations */
function dedupeRelations(relations) {
  const seen = new Set()
  return relations.filter(relation => {
    const key = relationKey(relation.from, relation.to, relation.relationType)
    if (seen.has(key)) return false
    seen.add(key)
    return true
  })
}

/** @param {string} left @param {string} right */
function compare(left, right) {
  return left.localeCompare(right, 'en')
}
