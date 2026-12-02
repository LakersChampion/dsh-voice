/** Idle-gated, conflict-safe memory synchronization. */

import { createHash } from 'node:crypto'
import {
  applyDocumentSnapshot,
  collectDocumentSnapshot,
  documentSnapshotHash,
  planDocumentChanges,
} from './documents.js'
import { emptyGraph, diffGraphs, graphHash, readMemoryGraph, writeGraphAtomically } from './graph.js'

export class MemorySyncService {
  /**
   * @param {{
   *   memoryFile: string,
   *   cloud: import('./cloud-client.js').MemoryCloudClient,
   *   store: import('./sync-store.js').MemorySyncStore,
   *   idleMs: number,
   *   pollMs: number,
   *   minObservationChars?: number,
   *   getAgents?: () => Array<{status: string}>,
   *   logger?: {info(message: string): void, warn(message: string): void},
   *   now?: () => number,
   * }} options
   */
  constructor(options) {
    this.memoryFile = options.memoryFile
    this.cloud = options.cloud
    this.store = options.store
    this.idleMs = options.idleMs
    this.pollMs = options.pollMs
    this.minObservationChars = options.minObservationChars ?? 4
    this.getAgents = options.getAgents ?? (() => [])
    this.agentBrainDir = options.agentBrainDir ?? null
    this.logger = options.logger
    this.now = options.now ?? Date.now
    this.lastActivityAt = this.now()
    this.timer = undefined
    this.inFlight = undefined
    this.active = false
    this.controller = undefined
  }

  start() {
    if (this.active) return () => undefined
    this.active = true
    this.controller = new AbortController()
    const tick = () => {
      void this.poll().catch(error => {
        this.logger?.warn(`dsh-memory-sync: idle poll failed: ${String(error)}`)
      })
    }
    this.timer = setInterval(tick, this.pollMs)
    this.timer.unref?.()
    return async () => {
      this.active = false
      if (this.timer !== undefined) clearInterval(this.timer)
      this.timer = undefined
      this.controller?.abort()
      this.controller = undefined
      if (this.inFlight !== undefined) {
        await this.inFlight.catch(() => undefined)
      }
    }
  }

  noteActivity() {
    this.lastActivityAt = this.now()
  }

  isAgentRunning() {
    return this.getAgents().some(agent => agent.status === 'running')
  }

  async poll() {
    if (!this.active || this.inFlight !== undefined || this.isAgentRunning()) return
    const now = this.now()
    if (now - this.lastActivityAt < this.idleMs) return
    const state = this.store.state()
    if (
      state.lastSyncedAtMs !== null
      && now - state.lastSyncedAtMs < this.idleMs
    ) {
      const current = await readMemoryGraph(this.memoryFile)
      const graphUnchanged = graphHash(current) === state.lastCloudHash
      const documentsUnchanged = this.agentBrainDir === null
        || documentSnapshotHash(
          await collectDocumentSnapshot(this.agentBrainDir),
        ) === state.lastDocumentHash
      if (graphUnchanged && documentsUnchanged) return
    }
    await this.syncNow({ reason: 'idle', writeLocal: true })
  }

  async syncNow(options = {}) {
    if (!this.active) throw new Error('Memory sync service is not active')
    if (this.isAgentRunning()) {
      throw new Error('Memory sync waits until the agent is idle')
    }
    if (this.inFlight !== undefined) return this.inFlight
    this.inFlight = this.#sync(options).finally(() => {
      this.inFlight = undefined
    })
    return this.inFlight
  }

  async status() {
    const state = this.store.state()
    const current = await readMemoryGraph(this.memoryFile)
    const currentDocuments = this.agentBrainDir === null
      ? null
      : await collectDocumentSnapshot(this.agentBrainDir)
    const documentChanges = currentDocuments === null
      ? []
      : planDocumentChanges(currentDocuments, this.store.documentBases())
    const currentDocumentHash = currentDocuments === null
      ? null
      : documentSnapshotHash(currentDocuments)
    return {
      enabled: true,
      memory_file: this.memoryFile,
      base_revision: state.baseRevision,
      pending_ops: this.store.pendingOps().length,
      local_hash: graphHash(current),
      cloud_hash: state.lastCloudHash,
      in_sync: state.lastCloudHash === graphHash(current)
        && (
          this.agentBrainDir === null
          || state.lastDocumentHash === currentDocumentHash
        ),
      agent_brain_dir: this.agentBrainDir,
      document_count: currentDocuments?.length ?? 0,
      pending_documents: documentChanges.length,
      local_document_hash: currentDocumentHash,
      cloud_document_hash: state.lastDocumentHash,
      last_synced_at: state.lastSyncedAtMs === null
        ? null
        : new Date(state.lastSyncedAtMs).toISOString(),
      idle_seconds: Math.max(0, Math.floor((this.now() - this.lastActivityAt) / 1_000)),
      idle_threshold_seconds: Math.floor(this.idleMs / 1_000),
      agent_running: this.isAgentRunning(),
      last_error: state.lastError,
    }
  }

  async #sync(options) {
    const currentBefore = await readMemoryGraph(this.memoryFile)
    const currentHashBefore = graphHash(currentBefore)
    let state = this.store.state()
    const baseGraph = state.baseSnapshot ?? emptyGraph()
    const baseHash = graphHash(baseGraph)
    const diff = diffGraphs(baseGraph, currentBefore, {
      minObservationChars: this.minObservationChars,
      now: this.now,
      idFor: (kind, payload) => (
        `sync-${createHash('sha256')
          .update(`${baseHash}|${kind}|${JSON.stringify(payload)}`)
          .digest('hex')
          .slice(0, 48)}`
      ),
    })
    const pending = diff.operations
    this.store.replacePending(pending)
    if (pending.length > 0) {
      this.logger?.info(
        `dsh-memory-sync: queued ${pending.length} important memory operations`,
      )
    }

    try {
      const result = await this.cloud.sync({
        baseRevision: state.baseRevision,
        operations: pending,
        signal: this.controller?.signal,
      })
      if (this.isAgentRunning()) {
        throw new Error('An agent became active during memory sync; retrying later')
      }
      const currentAfter = await readMemoryGraph(this.memoryFile)
      if (graphHash(currentAfter) !== currentHashBefore) {
        throw new Error('Local memory changed during sync; retrying later')
      }
      let localApplied = false
      if (
        options.writeLocal !== false
        && graphHash(currentAfter) !== result.snapshot_hash
      ) {
        await writeGraphAtomically(this.memoryFile, result.snapshot)
        localApplied = true
      }
      if (
        options.writeLocal === false
        && graphHash(currentAfter) !== result.snapshot_hash
      ) {
        throw new Error('Merged cloud memory was not applied locally')
      }
      this.store.acknowledge(result)
      state = this.store.state()
      if (localApplied) {
        this.logger?.info('dsh-memory-sync: applied merged cloud memory snapshot')
      }
      this.logger?.info(
        `dsh-memory-sync: synchronized revision ${result.revision}, `
        + `${result.accepted_ops} accepted, ${result.ignored_ops} ignored`,
      )
      const documents = await this.#syncDocuments(options)
      return {
        reason: options.reason ?? 'manual',
        revision: result.revision,
        accepted_ops: result.accepted_ops,
        ignored_ops: result.ignored_ops,
        local_applied: localApplied,
        pending_ops: 0,
        cloud_hash: result.snapshot_hash,
        current_hash: localApplied ? result.snapshot_hash : currentHashBefore,
        documents,
      }
    } catch (error) {
      this.store.setError(error)
      throw error
    }
  }

  async #syncDocuments(options) {
    if (this.agentBrainDir === null) {
      return {
        enabled: false,
        documents: 0,
        accepted_documents: 0,
        ignored_documents: 0,
        conflict_documents: 0,
      }
    }
    const currentBefore = await collectDocumentSnapshot(this.agentBrainDir)
    const hashBefore = documentSnapshotHash(currentBefore)
    const expectedAtSend = new Map(
      currentBefore.map(document => [document.path, document]),
    )
    const bases = this.store.documentBases()
    const changes = planDocumentChanges(currentBefore, bases)
    const state = this.store.state()
    const result = await this.cloud.syncDocuments({
      baseRevision: state.baseRevision,
      documents: changes,
      signal: this.controller?.signal,
    })
    if (this.isAgentRunning()) {
      throw new Error('An agent became active during document sync; retrying later')
    }
    const currentAfter = await collectDocumentSnapshot(this.agentBrainDir)
    if (documentSnapshotHash(currentAfter) !== hashBefore) {
      throw new Error('Local Agent Brain changed during sync; retrying later')
    }
    const applied = await applyDocumentSnapshot({
      root: this.agentBrainDir,
      remoteDocuments: result.documents,
      expectedAtSend,
      bases,
      writeLocal: options.writeLocal !== false,
    })
    this.store.replaceDocumentBases(result.documents)
    this.store.acknowledgeDocuments(result)
    if (applied.applied.length || applied.deleted.length) {
      this.logger?.info(
        `dsh-memory-sync: applied ${applied.applied.length} remote Agent Brain `
        + `documents and deleted ${applied.deleted.length}`,
      )
    }
    if (result.conflict_documents > 0) {
      this.logger?.warn(
        `dsh-memory-sync: ${result.conflict_documents} Agent Brain documents `
        + 'contain merge conflict markers',
      )
    }
    return {
      enabled: true,
      documents: result.documents.length,
      pending_before: changes.length,
      accepted_documents: result.accepted_documents,
      ignored_documents: result.ignored_documents,
      conflict_documents: result.conflict_documents,
      applied: applied.applied.length,
      deleted: applied.deleted.length,
      skipped: applied.skipped.length,
    }
  }
}
