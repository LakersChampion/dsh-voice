import { defineTool } from '@deepseek-ai/dsh-tools'

import { normalizeIdentityConfig } from './src/config.js'
import { IdentityFusionService } from './src/fusion-service.js'
import { DeepSeekMessagesClient } from './src/llm-client.js'
import { IdentityStore } from './src/store.js'

export const name = 'dsh-identity-fusion'
export const inject = ['tools', 'systemPrompt']

const objectOutput = {
  schema: { type: 'object', additionalProperties: true },
  render: (_args, value) => [{ type: 'text', text: JSON.stringify(value) }],
}

export function apply(ctx, rawConfig) {
  const config = normalizeIdentityConfig(rawConfig ?? {})
  const store = new IdentityStore(config.databasePath)
  const llm = new DeepSeekMessagesClient({
    baseUrl: config.chatBaseUrl,
    apiKey: config.apiKey,
    model: config.model,
    timeoutMs: config.requestTimeoutMs,
    logger: ctx.logger,
  })
  const service = new IdentityFusionService({
    store,
    llm,
    config,
    logger: ctx.logger,
  })

  if (typeof ctx.on === 'function') {
    ctx.on('dsh-identity/device-event', event => {
      try {
        service.recordDeviceEvent({
          deviceId: String(event.deviceId),
          eventType: event.eventType,
          atMs: Number(event.atMs),
          kind: event.kind ?? 'mobile',
          source: event.source,
          metadata: event.metadata ?? {},
        })
      } catch (error) {
        ctx.logger?.warn(`dsh-identity-fusion: device event rejected: ${String(error)}`)
      }
    })
  }

  ctx.effect(() => {
    const stop = service.start()
    return () => {
      stop()
      store.close()
    }
  }, 'dsh-identity-fusion.runtime')

  ctx.systemPrompt.context({
    name: 'identity-fusion:device-bindings',
    order: 2_450,
    text: () => service.promptText(),
  })

  ctx.tools.register(defineTool({
    name: 'identity_status',
    description: 'Show mobile-device/voice-profile identity-fusion counts, last nightly review, thresholds, and recent binding error.',
    parameters: {},
    output: objectOutput,
    isConcurrencySafe: () => true,
    execute: () => Promise.resolve(service.status()),
    presentCall: () => ({ card: 'generic', title: 'Identity fusion status' }),
  }))

  ctx.tools.register(defineTool({
    name: 'identity_record_device_event',
    description: 'Record a mobile-device event for later nightly device-to-speaker ownership inference. Use a stable device_id. Never store raw audio.',
    parameters: {
      device_id: {
        type: 'string',
        description: 'Stable mobile device ID, for example phone-3c2d.',
      },
      event_type: {
        type: 'string',
        enum: ['connected', 'disconnected', 'seen'],
        description: 'Device network/presence event type.',
      },
      at_ms: {
        type: 'integer',
        description: 'Optional event time in Unix milliseconds. Defaults to now.',
      },
      label: {
        type: 'string',
        description: 'Optional human label, such as "Alice phone".',
      },
      kind: {
        type: 'string',
        enum: ['mobile', 'tablet', 'watch', 'headphones', 'other'],
        description: 'Mobile device kind. Defaults to mobile.',
      },
      mac: { type: 'string' },
      ip: { type: 'string' },
      fingerprint: { type: 'string' },
      metadata: { type: 'object', additionalProperties: true },
    },
    output: objectOutput,
    isConcurrencySafe: () => false,
    execute: args => Promise.resolve(service.recordDeviceEvent({
      deviceId: requiredArgument(args.device_id, 'device_id'),
      eventType: requiredEnum(args.event_type, ['connected', 'disconnected', 'seen'], 'event_type'),
      atMs: optionalTime(args.at_ms),
      label: optionalString(args.label, 'label'),
      kind: optionalEnum(args.kind, ['mobile', 'tablet', 'watch', 'headphones', 'other'], 'kind'),
      mac: optionalString(args.mac, 'mac'),
      ip: optionalString(args.ip, 'ip'),
      fingerprint: optionalString(args.fingerprint, 'fingerprint'),
      metadata: args.metadata ?? {},
    })),
    presentCall: args => ({
      card: 'generic',
      title: 'Record mobile device event',
      rawInput: args,
    }),
  }))

  ctx.tools.register(defineTool({
    name: 'identity_record_voice_event',
    description: 'Record a voice-profile observation for later nightly device-to-speaker ownership inference. Store only metadata and profile IDs, not raw audio or embeddings here.',
    parameters: {
      speaker_id: {
        type: 'string',
        description: 'Stable voice profile ID, for example spk-a91f.',
      },
      event_type: {
        type: 'string',
        enum: ['observed', 'session_start', 'session_end'],
        description: 'Voice-profile event type.',
      },
      at_ms: {
        type: 'integer',
        description: 'Optional event time in Unix milliseconds. Defaults to now.',
      },
      session_id: { type: 'string' },
      display_name: { type: 'string' },
      confidence: {
        type: 'number',
        description: 'Optional speaker-match confidence.',
      },
      metadata: { type: 'object', additionalProperties: true },
    },
    output: objectOutput,
    isConcurrencySafe: () => false,
    execute: args => Promise.resolve(service.recordVoiceEvent({
      speakerId: requiredArgument(args.speaker_id, 'speaker_id'),
      eventType: requiredEnum(
        args.event_type,
        ['observed', 'session_start', 'session_end'],
        'event_type',
      ),
      atMs: optionalTime(args.at_ms),
      sessionId: optionalString(args.session_id, 'session_id'),
      displayName: optionalString(args.display_name, 'display_name'),
      confidence: optionalConfidence(args.confidence),
      metadata: args.metadata ?? {},
    })),
    presentCall: args => ({
      card: 'generic',
      title: 'Record voice profile event',
      rawInput: args,
    }),
  }))

  ctx.tools.register(defineTool({
    name: 'identity_bindings',
    description: 'List probabilistic mobile-device to voice-profile bindings. A binding is evidence for identity routing, not authentication.',
    parameters: {
      status: {
        type: 'string',
        enum: ['candidate', 'probable', 'confirmed', 'rejected'],
      },
      device_id: { type: 'string' },
      speaker_id: { type: 'string' },
      limit: {
        type: 'integer',
      },
    },
    output: objectOutput,
    isConcurrencySafe: () => true,
    execute: args => Promise.resolve(service.listBindings({
      status: args.status,
      deviceId: optionalString(args.device_id, 'device_id'),
      speakerId: optionalString(args.speaker_id, 'speaker_id'),
      limit: optionalLimit(args.limit),
    })),
    presentCall: args => ({
      card: 'generic',
      title: 'Identity bindings',
      rawInput: args,
    }),
  }))

  ctx.tools.register(defineTool({
    name: 'identity_run_review',
    description: 'Run the nightly LLM ownership review now. The LLM returns one probability per candidate device/speaker pair; deterministic rules update the binding states.',
    parameters: {},
    output: objectOutput,
    isConcurrencySafe: () => false,
    execute: () => service.runReview(),
    presentCall: () => ({ card: 'generic', title: 'Run identity review' }),
  }))

  ctx.tools.register(defineTool({
    name: 'identity_confirm_binding',
    description: 'Explicitly confirm that a mobile device belongs to a voice profile. This is the only path that creates a confirmed binding, and it rejects other confirmed owners for the same mobile device.',
    parameters: {
      speaker_id: { type: 'string' },
      device_id: { type: 'string' },
    },
    output: objectOutput,
    isConcurrencySafe: () => false,
    execute: args => Promise.resolve(service.confirmBinding(
      requiredArgument(args.speaker_id, 'speaker_id'),
      requiredArgument(args.device_id, 'device_id'),
    )),
    presentCall: args => ({
      card: 'generic',
      title: 'Confirm device owner',
      rawInput: args,
    }),
  }))

  ctx.tools.register(defineTool({
    name: 'identity_reject_binding',
    description: 'Reject a candidate mobile-device to voice-profile binding.',
    parameters: {
      speaker_id: { type: 'string' },
      device_id: { type: 'string' },
    },
    output: objectOutput,
    isConcurrencySafe: () => false,
    execute: args => Promise.resolve(service.rejectBinding(
      requiredArgument(args.speaker_id, 'speaker_id'),
      requiredArgument(args.device_id, 'device_id'),
    )),
    presentCall: args => ({
      card: 'generic',
      title: 'Reject device binding',
      rawInput: args,
    }),
  }))

  ctx.tools.register(defineTool({
    name: 'identity_delete_device',
    description: 'Delete a mobile device and all of its stored event/binding data.',
    parameters: {
      device_id: { type: 'string' },
    },
    output: objectOutput,
    isConcurrencySafe: () => false,
    execute: args => Promise.resolve(
      service.store.deleteDevice(requiredArgument(args.device_id, 'device_id')),
    ),
    presentCall: args => ({
      card: 'generic',
      title: 'Delete mobile device data',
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

function requiredEnum(value, choices, field) {
  if (typeof value !== 'string' || !choices.includes(value)) {
    throw new Error(`${field} must be one of ${choices.join(', ')}`)
  }
  return value
}

function optionalEnum(value, choices, field) {
  if (value === undefined || value === null || value === '') return undefined
  return requiredEnum(value, choices, field)
}

function optionalString(value, field) {
  if (value === undefined || value === null || value === '') return undefined
  if (typeof value !== 'string') throw new Error(`${field} must be a string`)
  return value.trim()
}

function optionalTime(value) {
  if (value === undefined || value === null) return undefined
  const parsed = Number(value)
  if (!Number.isFinite(parsed) || parsed < 0) {
    throw new Error('at_ms must be a non-negative Unix millisecond timestamp')
  }
  return Math.trunc(parsed)
}

function optionalConfidence(value) {
  if (value === undefined || value === null) return undefined
  const parsed = Number(value)
  if (!Number.isFinite(parsed) || parsed < 0 || parsed > 1) {
    throw new Error('confidence must be between 0 and 1')
  }
  return parsed
}

function optionalLimit(value) {
  if (value === undefined || value === null) return undefined
  const parsed = Number(value)
  if (!Number.isInteger(parsed) || parsed < 1 || parsed > 100) {
    throw new Error('limit must be an integer between 1 and 100')
  }
  return parsed
}
