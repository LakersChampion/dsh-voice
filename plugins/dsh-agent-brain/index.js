import { join } from 'node:path'

import { defineTool } from '@deepseek-ai/dsh-tools'

import { normalizeAgentBrainConfig } from './src/config.js'
import { EmbeddingClient } from './src/embedding-client.js'
import { EvolutionService } from './src/evolution-service.js'
import { AgentBrainIndex } from './src/index-store.js'
import { KnowledgeService } from './src/knowledge-service.js'
import { DeepSeekMessagesClient } from './src/llm-client.js'
import { AgentMemoryService } from './src/memory-service.js'

export const name = 'dsh-agent-brain'
export const inject = ['agents', 'tools', 'systemPrompt']

export function apply(ctx, rawConfig) {
  const config = normalizeAgentBrainConfig(rawConfig ?? {})
  const embedding = new EmbeddingClient({
    baseUrl: config.embeddingServiceUrl,
    model: config.embeddingModel,
    logger: ctx.logger,
  })
  const index = new AgentBrainIndex(join(config.dataDir, 'index.sqlite'))
  const llm = new DeepSeekMessagesClient({
    baseUrl: config.chatBaseUrl,
    apiKey: config.apiKey,
    model: config.model,
    timeoutMs: config.requestTimeoutMs,
  })
  const memory = new AgentMemoryService({
    root: config.dataDir,
    globalDir: config.globalDir,
    index,
    embedding,
    llm,
    logger: ctx.logger,
    presenceDatabasePath: config.presenceDatabasePath,
  })
  const knowledge = new KnowledgeService({
    root: join(config.dataDir, 'knowledge'),
    brainRoot: config.dataDir,
    index,
    embedding,
  })
  const evolution = new EvolutionService({
    root: config.dataDir,
    memory,
    knowledge,
    llm,
    getAgents: () => ctx.agents.list(),
    logger: ctx.logger,
    enabled: config.evolutionEnabled,
    idleMinutes: config.evolutionIdleMinutes,
    minTurns: config.evolutionMinTurns,
    pollSeconds: config.evolutionPollSeconds,
    deepDreamHour: config.deepDreamHour,
    deepDreamMinute: config.deepDreamMinute,
    maxReviewChars: config.maxReviewChars,
  })

  ctx.on('session/event', (session, event) => evolution.onSessionEvent(session, event))
  ctx.on('agent/status', ({ agent }) => evolution.noteActivity(agent.id))

  ctx.effect(() => {
    void memory.rebuildIndex().catch(error => {
      ctx.logger.warn(`dsh-agent-brain: initial indexing failed: ${String(error)}`)
    })
    const stop = evolution.start()
    return () => {
      stop()
      evolution.close()
      index.close()
    }
  }, 'dsh-agent-brain.runtime')

  ctx.systemPrompt.context({
    name: 'agent-brain:durable-context',
    order: 2_400,
    text: () => memory.systemPromptText(),
  })

  registerTools(ctx, { memory, knowledge, evolution })
}

function registerTools(ctx, services) {
  const objectOutput = {
    schema: { type: 'object', additionalProperties: true },
    render: (_args, value) => [{ type: 'text', text: JSON.stringify(value) }],
  }

  ctx.tools.register(defineTool({
    name: 'memory_search',
    description: 'Search tiered personal memory and knowledge with hybrid vector and keyword retrieval. Use before answering questions that may depend on prior personal details.',
    parameters: {
      query: { type: 'string', description: 'What to retrieve.' },
      limit: { type: 'integer', description: 'Maximum results, 1 to 20. Defaults to 8.' },
    },
    output: objectOutput,
    isConcurrencySafe: () => true,
    execute: async args => ({
      rows: await services.memory.search(
        requiredArgument(args.query, 'query'),
        args.limit ?? 8,
      ),
    }),
    presentCall: args => ({ card: 'generic', title: 'Search personal memory', rawInput: args }),
  }))

  ctx.tools.register(defineTool({
    name: 'memory_get',
    description: 'Read a memory, skill, or knowledge file by path and optional line range.',
    parameters: {
      path: { type: 'string', description: 'Path relative to the agent-brain root.' },
      start_line: { type: 'integer', description: 'First line, defaults to 1.' },
      end_line: { type: 'integer', description: 'Last line, defaults to 200.' },
    },
    output: objectOutput,
    isConcurrencySafe: () => true,
    execute: args => {
      const result = services.memory.get(
        requiredArgument(args.path, 'path'),
        args.start_line ?? 1,
        args.end_line ?? 200,
      )
      return result ?? { error: 'not found', path: args.path }
    },
    presentCall: args => ({ card: 'generic', title: 'Read memory', rawInput: args }),
  }))

  ctx.tools.register(defineTool({
    name: 'memory_remember',
    description: 'Store a durable personal fact, preference, decision, or commitment without waiting for the user to ask. How this person must be addressed, and who they are, MUST go to core so it survives a new session; other details can use daily.',
    parameters: {
      text: { type: 'string', description: 'One concise memory statement.' },
      tier: {
        type: 'string',
        enum: ['daily', 'core'],
        description: 'Daily memory or core MEMORY.md.',
      },
    },
    output: objectOutput,
    isConcurrencySafe: () => false,
    execute: args => services.memory.remember(
      requiredArgument(args.text, 'text'),
      args.tier === 'core' ? 'core' : 'daily',
    ),
    presentCall: args => ({ card: 'generic', title: 'Remember', rawInput: args }),
  }))

  ctx.tools.register(defineTool({
    name: 'knowledge_search',
    description: 'Search only the Markdown knowledge base.',
    parameters: {
      query: { type: 'string', description: 'Knowledge topic or question.' },
      limit: { type: 'integer', description: 'Maximum results, defaults to 8.' },
    },
    output: objectOutput,
    isConcurrencySafe: () => true,
    execute: async args => {
      const rows = await services.memory.search(
        requiredArgument(args.query, 'query'),
        Math.max(8, Number(args.limit ?? 8)),
      )
      return {
        rows: rows
          .filter(row => row.source === 'knowledge')
          .slice(0, args.limit ?? 8),
      }
    },
    presentCall: args => ({ card: 'generic', title: 'Search knowledge', rawInput: args }),
  }))

  ctx.tools.register(defineTool({
    name: 'knowledge_get',
    description: 'Read one Markdown knowledge page.',
    parameters: {
      path: { type: 'string', description: 'Page path inside knowledge/.' },
      start_line: { type: 'integer', description: 'First line, defaults to 1.' },
      end_line: { type: 'integer', description: 'Last line, defaults to 400.' },
    },
    output: objectOutput,
    isConcurrencySafe: () => true,
    execute: args => {
      const result = services.knowledge.read(
        requiredArgument(args.path, 'path'),
        args.start_line ?? 1,
        args.end_line ?? 400,
      )
      return result ?? { error: 'not found', path: args.path }
    },
    presentCall: args => ({ card: 'generic', title: 'Read knowledge page', rawInput: args }),
  }))

  ctx.tools.register(defineTool({
    name: 'knowledge_write',
    description: 'Create or update a structured Markdown knowledge page. The index and log are maintained automatically.',
    parameters: {
      path: { type: 'string', description: 'Category/page.md below knowledge/.' },
      title: { type: 'string', description: 'Page title.' },
      content: { type: 'string', description: 'Markdown body without a duplicate H1.' },
    },
    output: objectOutput,
    isConcurrencySafe: () => false,
    execute: args => services.knowledge.writePage(
      requiredArgument(args.path, 'path'),
      String(args.title ?? ''),
      requiredArgument(args.content, 'content'),
    ),
    presentCall: args => ({ card: 'generic', title: 'Write knowledge page', rawInput: args }),
  }))

  ctx.tools.register(defineTool({
    name: 'knowledge_graph',
    description: 'Return the Markdown knowledge graph as nodes and links.',
    parameters: {},
    output: objectOutput,
    isConcurrencySafe: () => true,
    execute: () => services.knowledge.graph(),
    presentCall: () => ({ card: 'generic', title: 'Knowledge graph' }),
  }))

  ctx.tools.register(defineTool({
    name: 'agent_brain_status',
    description: 'Report memory, knowledge, embedding, and self-evolution status.',
    parameters: {},
    output: objectOutput,
    isConcurrencySafe: () => true,
    execute: () => services.evolution.status(),
    presentCall: () => ({ card: 'generic', title: 'Agent brain status' }),
  }))

  ctx.tools.register(defineTool({
    name: 'self_evolution_run',
    description: 'Run one guarded self-evolution review for one live session or the latest eligible session. If the Agent is still running, queue the review for its next idle scan.',
    parameters: {
      session_id: { type: 'string', description: 'Optional live DSH session id.' },
    },
    output: objectOutput,
    isConcurrencySafe: () => false,
    execute: args => services.evolution.runNow(args.session_id),
    presentCall: args => ({ card: 'generic', title: 'Run self-evolution', rawInput: args }),
  }))

  ctx.tools.register(defineTool({
    name: 'self_evolution_undo',
    description: 'Restore the files changed by one self-evolution pass using its backup id.',
    parameters: {
      backup_id: { type: 'string', description: 'Backup id recorded in memory/evolution/.' },
    },
    output: objectOutput,
    isConcurrencySafe: () => false,
    execute: args => services.evolution.undo(
      requiredArgument(args.backup_id, 'backup_id'),
    ),
    presentCall: args => ({ card: 'generic', title: 'Undo self-evolution', rawInput: args }),
  }))

  ctx.tools.register(defineTool({
    name: 'memory_deep_dream',
    description: 'Immediately distill one daily memory file into MEMORY.md and a dream diary, with a reversible backup.',
    parameters: {
      date: {
        type: 'string',
        description: 'Optional local date in YYYY-MM-DD. Defaults to today.',
      },
    },
    output: objectOutput,
    isConcurrencySafe: () => false,
    execute: args => services.evolution.deepDream({ date: args.date }),
    presentCall: args => ({
      card: 'generic',
      title: 'Deep Dream memory distillation',
      rawInput: args,
    }),
  }))
}

function requiredArgument(value, field) {
  if (typeof value !== 'string' || !value.trim()) {
    throw new Error(`${field} is required`)
  }
  return value.trim()
}
