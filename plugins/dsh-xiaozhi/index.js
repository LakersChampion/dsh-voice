import { defineTool } from '@deepseek-ai/dsh-tools'
import { VALID_EMOTIONS, XiaozhiGatewayClient, normalizeXiaozhiConfig } from './src/client.js'

export const name = 'dsh-xiaozhi'
export const inject = ['tools', 'systemPrompt']

const objectOutput = {
  schema: { type: 'object', additionalProperties: true },
  render: (_args, value) => [{ type: 'text', text: JSON.stringify(value) }],
}

export function apply(ctx, rawConfig) {
  const config = normalizeXiaozhiConfig(rawConfig ?? {})
  const client = new XiaozhiGatewayClient({
    ...config,
    logger: ctx.logger,
  })

  ctx.effect(() => {
    const stop = client.start()
    return () => stop()
  }, 'dsh-xiaozhi.runtime')

  ctx.systemPrompt.context({
    name: 'hardware-context:xiaozhi-esp32',
    order: 2_480,
    text: () => client.promptText(),
  })

  ctx.tools.register(defineTool({
    name: 'xiaozhi_devices',
    description: 'List all online and registered Xiaozhi AI (xiaozhi-esp32) hardware terminals, rooms, pending 6-digit pairing codes, and each device\'s discovered hardware MCP tools (volume, screen, RGB light, camera, GPIO/IoT).',
    parameters: {},
    output: objectOutput,
    isConcurrencySafe: () => true,
    execute: () => client.listDevices(),
    presentCall: () => ({ card: 'generic', title: 'List Xiaozhi ESP32 terminals' }),
  }))

  ctx.tools.register(defineTool({
    name: 'xiaozhi_call_tool',
    description: 'Invoke a device-side hardware MCP tool on a connected Xiaozhi ESP32 terminal (for example self.audio_speaker.set_volume, self.screen.set_brightness, self.screen.set_theme, self.light.set_rgb, self.get_device_status, or custom GPIO/robot/HomeAssistant tools).',
    parameters: {
      device_id: {
        type: 'string',
        description: 'Target Xiaozhi device_id, room, or label. Omit or pass "default" to target the active terminal.',
      },
      tool_name: {
        type: 'string',
        description: 'Exact MCP tool name reported by the Xiaozhi device, e.g. self.audio_speaker.set_volume.',
      },
      arguments: {
        type: 'object',
        additionalProperties: true,
        description: 'JSON object matching the device MCP tool inputSchema, e.g. {"volume": 60}.',
      },
    },
    output: objectOutput,
    isConcurrencySafe: () => false,
    execute: args => client.callTool({
      deviceId: args.device_id ?? 'default',
      toolName: args.tool_name,
      args: args.arguments ?? {},
    }),
    presentCall: args => ({
      card: 'generic',
      title: `Xiaozhi hardware call: ${args?.tool_name ?? ''}`,
      rawInput: args,
    }),
  }))

  ctx.tools.register(defineTool({
    name: 'xiaozhi_take_photo',
    description: 'Trigger the camera on a connected Xiaozhi ESP32-S3 terminal (self.camera.take_photo) and visually analyze what is in front of the device.',
    parameters: {
      question: {
        type: 'string',
        description: 'Question to answer about the captured camera photo.',
      },
      device_id: {
        type: 'string',
        description: 'Optional target Xiaozhi device_id or room name. Defaults to "default".',
      },
    },
    output: objectOutput,
    isConcurrencySafe: () => false,
    execute: args => client.takePhoto({
      deviceId: args.device_id ?? 'default',
      question: args.question ?? '请描述画面里有什么',
    }),
    presentCall: args => ({
      card: 'generic',
      title: 'Xiaozhi camera snapshot',
      rawInput: args,
    }),
  }))

  ctx.tools.register(defineTool({
    name: 'xiaozhi_notify',
    description: 'Push a proactive screen alert, 21-emotion LCD facial expression, and optional spoken TTS voice announcement to an online Xiaozhi ESP32 terminal.',
    parameters: {
      device_id: {
        type: 'string',
        description: 'Target Xiaozhi device_id, room, or "default".',
      },
      message: {
        type: 'string',
        description: 'Spoken and displayed notification text.',
      },
      title: {
        type: 'string',
        description: 'Optional short alert banner title on the ESP32 LCD screen.',
      },
      emotion: {
        type: 'string',
        enum: VALID_EMOTIONS,
        description: 'Xiaozhi 21-emotion LCD face expression.',
      },
      speak: {
        type: 'boolean',
        description: 'Whether to synthesize and play TTS audio on the device speaker (default true).',
      },
    },
    output: objectOutput,
    isConcurrencySafe: () => false,
    execute: args => client.notifyDevice({
      deviceId: args.device_id ?? 'default',
      message: args.message ?? '',
      title: args.title ?? '',
      emotion: args.emotion ?? 'happy',
      speak: args.speak ?? true,
    }),
    presentCall: args => ({
      card: 'generic',
      title: 'Push notification to Xiaozhi terminal',
      rawInput: args,
    }),
  }))

  ctx.tools.register(defineTool({
    name: 'xiaozhi_approve_device',
    description: 'Approve a 6-digit Xiaozhi ESP32 pairing code (or MAC address) and assign a room/friendly name.',
    parameters: {
      identifier: {
        type: 'string',
        description: '6-digit activation code shown on the Xiaozhi screen, or device MAC/ID.',
      },
      label: {
        type: 'string',
        description: 'Optional friendly name, e.g. "书房小智".',
      },
      room: {
        type: 'string',
        description: 'Optional room name, e.g. "客厅" or "卧室".',
      },
    },
    output: objectOutput,
    isConcurrencySafe: () => false,
    execute: args => client.approveDevice({
      identifier: args.identifier,
      label: args.label,
      room: args.room,
    }),
    presentCall: args => ({
      card: 'generic',
      title: 'Approve Xiaozhi device pairing',
      rawInput: args,
    }),
  }))
}
