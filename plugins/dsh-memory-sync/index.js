/** DSH plugin for idle-time, conflict-safe memory synchronization. */

import { defineTool } from '@deepseek-ai/dsh-tools'
import { MemoryCloudClient } from './src/cloud-client.js'
import { normalizeMemorySyncConfig } from './src/config.js'
import { MemorySyncService } from './src/service.js'
import { MemorySyncStore } from './src/sync-store.js'

export const name = 'dsh-memory-sync'
export const inject = ['agents', 'tools']

/**
 * @param {import('@deepseek-ai/cordis').Context} ctx
 * @param {Record<string, unknown>|undefined} rawConfig
 */
export function apply(ctx, rawConfig) {
  const config = normalizeMemorySyncConfig(rawConfig ?? {})
  const store = new MemorySyncStore(config.stateDatabasePath)
  const cloud = new MemoryCloudClient({
    baseUrl: config.cloudUrl,
    token: config.cloudToken,
    namespace: config.namespace,
    timeoutMs: config.requestTimeoutMs,
  })
  const service = new MemorySyncService({
    memoryFile: config.memoryFile,
    cloud,
    store,
    idleMs: config.idleMs,
    pollMs: config.pollMs,
    minObservationChars: config.minObservationChars,
    agentBrainDir: config.agentBrainDir,
    getAgents: () => ctx.agents.list(),
    logger: ctx.logger,
  })

  ctx.on('session/event', () => service.noteActivity())
  ctx.on('agent/status', () => service.noteActivity())
  ctx.on('agent/created', () => service.noteActivity())

  ctx.effect(() => {
    const stop = service.start()
    return async () => {
      try {
        await stop()
      } finally {
        store.close()
      }
    }
  }, 'dsh-memory-sync.runtime')

  const objectOutput = {
    schema: { type: 'object', additionalProperties: true },
    render: (_args, value) => [{ type: 'text', text: JSON.stringify(value) }],
  }

  ctx.tools.register(defineTool({
    name: 'memory_sync_status',
    description: 'Report cloud memory sync state: local/cloud hashes, revision, pending operations, idle time, and the last error.',
    parameters: {},
    output: objectOutput,
    isConcurrencySafe: () => true,
    execute: () => service.status(),
    presentCall: () => ({ card: 'generic', title: 'Memory sync status' }),
  }))

  ctx.tools.register(defineTool({
    name: 'memory_sync_now',
    description: 'Synchronize memory with the cloud immediately when no agent is running. If an agent is active, returns deferred and waits for the next idle sync so the live memory file is never rewritten mid-turn.',
    parameters: {},
    output: objectOutput,
    isConcurrencySafe: () => false,
    execute: async () => {
      if (service.isAgentRunning()) {
        return {
          deferred: true,
          reason: 'agent-running',
          status: await service.status(),
        }
      }
      return service.syncNow({ reason: 'tool', writeLocal: true })
    },
    presentCall: () => ({ card: 'generic', title: 'Sync memory' }),
  }))
}
