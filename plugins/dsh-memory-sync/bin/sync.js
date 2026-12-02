#!/usr/bin/env node
/** Standalone preflight/manual memory sync command. */

import { MemoryCloudClient } from '../src/cloud-client.js'
import { normalizeMemorySyncConfig } from '../src/config.js'
import { MemorySyncService } from '../src/service.js'
import { MemorySyncStore } from '../src/sync-store.js'

async function main() {
  const args = new Set(process.argv.slice(2))
  if (args.has('--help')) {
    process.stdout.write(
      'Usage: dsh-memory-sync [--once] [--apply]\n'
      + '  --once   synchronize once (default)\n'
      + '  --apply  atomically write the merged cloud snapshot to local memory\n',
    )
    return
  }
  const config = normalizeMemorySyncConfig()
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
  })
  service.active = true
  service.controller = new AbortController()
  try {
    const result = await service.syncNow({
      reason: 'cli',
      writeLocal: args.has('--apply'),
    })
    process.stdout.write(`${JSON.stringify(result)}\n`)
  } finally {
    store.close()
  }
}

main().catch(error => {
  process.stderr.write(`dsh-memory-sync: ${error instanceof Error ? error.message : String(error)}\n`)
  process.exitCode = 1
})
