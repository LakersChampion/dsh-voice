<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { api, fmtAgo, fmtDuration, fmtTime } from '../api'

const audio = ref(null)
const devices = ref({ devices: [], events: [], online: [] })
const xiaozhi = ref({ gatewayUp: false, online_count: 0, total_count: 0, devices: [], simulatorUrl: 'http://127.0.0.1:8780/xiaozhi/simulator' })
const presence = ref({ daily: [], transitions: [], state: {} })
const failed = ref('')

const STATE = {
  listening: { text: '监听中', tone: 'text-emerald-300', ring: 'bg-emerald-400' },
  transcribing: { text: '转写中', tone: 'text-sky-300', ring: 'bg-sky-400' },
  speaking: { text: '播报中', tone: 'text-violet-300', ring: 'bg-violet-400' },
  retrying: { text: '重试中', tone: 'text-rose-300', ring: 'bg-rose-400' },
  idle: { text: '空闲', tone: 'text-zinc-400', ring: 'bg-zinc-500' },
  starting: { text: '启动中', tone: 'text-amber-300', ring: 'bg-amber-400' }
}

async function load() {
  try {
    const [audioData, deviceData, presenceData, xiaozhiData] = await Promise.all([
      api.audio(),
      api.devices(),
      api.presence(7),
      api.xiaozhi().catch(() => ({ gatewayUp: false, devices: [] }))
    ])
    audio.value = audioData
    devices.value = deviceData
    presence.value = presenceData
    xiaozhi.value = xiaozhiData
    failed.value = ''
  } catch (error) {
    failed.value = error.message
  }
}

onMounted(() => {
  load()
  timer = setInterval(load, 3000)
})
let timer = null
onBeforeUnmount(() => clearInterval(timer))

const status = computed(() => audio.value?.status ?? {})
const state = computed(() => STATE[status.value.state] ?? { text: status.value.state ?? '未知', tone: 'text-zinc-400', ring: 'bg-zinc-500' })
const input = computed(() => status.value.input ?? null)
const output = computed(() => status.value.output ?? null)
const lastRecording = computed(() => status.value.lastRecording ?? null)
const error = computed(() => status.value.error ?? null)
const alive = computed(() => audio.value?.processAlive === true)
const fresh = computed(() => audio.value?.freshMs != null && audio.value.freshMs < 15000)
const uptime = computed(() => (status.value.startedMs ? Date.now() - Number(status.value.startedMs) : 0))

const onlineMap = computed(() => {
  const map = new Map()
  for (const item of devices.value.online ?? []) map.set(item.deviceId, item)
  return map
})

const presenceState = computed(() => {
  const value = presence.value.state?.presence
  if (value === 'present') return { text: '在家', tone: 'text-emerald-300' }
  if (value === 'away') return { text: '不在家', tone: 'text-amber-300' }
  return { text: '未知', tone: 'text-zinc-400' }
})
</script>

<template>
  <div class="space-y-4 2xl:space-y-5">
    <div v-if="failed" class="panel px-5 py-3 text-[12.5px] text-rose-300">{{ failed }}</div>

    <section class="grid gap-4 lg:grid-cols-3">
      <div class="panel">
        <div class="panel-head">
          <span class="panel-title">耳机 · 麦克风</span>
          <span class="chip" :class="state.tone"><span class="dot" :class="state.ring"></span>{{ state.text }}</span>
        </div>
        <div class="panel-body space-y-3">
          <div v-if="input" class="rounded-xl border border-ink-700/70 bg-ink-850/50 px-3.5 py-3">
            <div class="text-[13px] text-zinc-200">{{ input.name }}</div>
            <div class="mt-1.5 flex gap-4 text-[11.5px] text-zinc-500">
              <span>索引 <span class="mono text-zinc-300">{{ input.index }}</span></span>
              <span>采样 <span class="mono text-zinc-300">{{ input.sampleRate }} Hz</span></span>
              <span>通道 <span class="mono text-zinc-300">1</span></span>
            </div>
          </div>
          <div v-else class="rounded-xl border border-dashed border-ink-700 px-4 py-6 text-center muted">
            还没有打开过麦克风。语音进程启动后这里会显示端点。
          </div>

          <div class="row">
            <span class="text-[12.5px] text-zinc-400">最近一次录音</span>
            <span class="text-[12.5px] text-zinc-300">
              {{ lastRecording ? `${lastRecording.durationSec}s · 静音 ${lastRecording.silenceMs}ms` : '—' }}
            </span>
          </div>
          <div class="row">
            <span class="text-[12.5px] text-zinc-400">端点概率</span>
            <span class="mono text-zinc-300">{{ lastRecording?.endpointProbability != null ? Number(lastRecording.endpointProbability).toFixed(2) : '—' }}</span>
          </div>
          <div v-if="error" class="rounded-xl border border-rose-400/25 bg-rose-400/[0.06] px-3.5 py-2.5">
            <div class="text-[11px] text-rose-300/80">最近一次失败 · {{ fmtAgo(error.atMs) }}</div>
            <p class="mt-1 text-[12px] leading-relaxed text-rose-200">{{ error.message }}</p>
          </div>
        </div>
      </div>

      <div class="panel">
        <div class="panel-head">
          <span class="panel-title">输出</span>
          <span class="chip">TTS 播放</span>
        </div>
        <div class="panel-body space-y-3">
          <div v-if="output" class="rounded-xl border border-ink-700/70 bg-ink-850/50 px-3.5 py-3">
            <div class="text-[13px] text-zinc-200">{{ output.name }}</div>
            <div class="mt-1.5 flex gap-4 text-[11.5px] text-zinc-500">
              <span>索引 <span class="mono text-zinc-300">{{ output.index }}</span></span>
              <span>采样 <span class="mono text-zinc-300">{{ output.sampleRate }} Hz</span></span>
            </div>
          </div>
          <div v-else class="rounded-xl border border-dashed border-ink-700 px-4 py-6 text-center muted">
            还没有解析到播放端点。
          </div>
          <div class="row">
            <span class="text-[12.5px] text-zinc-400">最近回复</span>
            <span class="text-[12.5px] text-zinc-300">{{ status.lastResponse ? '有' : '—' }}</span>
          </div>
          <div class="row">
            <span class="text-[12.5px] text-zinc-400">ASR / DSH 耗时</span>
            <span class="mono text-zinc-300">{{ status.asrMs ?? '—' }} / {{ status.dshMs ?? '—' }} ms</span>
          </div>
        </div>
      </div>

      <div class="panel">
        <div class="panel-head">
          <span class="panel-title">语音进程</span>
          <span class="chip" :class="alive && fresh ? '!text-emerald-300' : '!text-rose-300'">
            <span class="dot" :class="alive && fresh ? 'bg-emerald-400' : 'bg-rose-400'"></span>
            {{ alive ? (fresh ? '在线' : '心跳过期') : '未运行' }}
          </span>
        </div>
        <div class="panel-body space-y-1">
          <div class="row"><span class="text-[12.5px] text-zinc-400">PID</span><span class="mono text-zinc-300">{{ status.pid ?? '—' }}</span></div>
          <div class="row"><span class="text-[12.5px] text-zinc-400">已运行</span><span class="text-[12.5px] text-zinc-300">{{ fmtDuration(uptime) }}</span></div>
          <div class="row"><span class="text-[12.5px] text-zinc-400">累计轮次</span><span class="mono text-zinc-300">{{ status.turns ?? 0 }}</span></div>
          <div class="row"><span class="text-[12.5px] text-zinc-400">心跳</span><span class="text-[12.5px] text-zinc-300">{{ audio?.freshMs != null ? audio.freshMs + ' ms 前' : '—' }}</span></div>
          <div class="row"><span class="text-[12.5px] text-zinc-400">watchdog</span><span class="mono text-zinc-300">{{ audio?.watchdog?.alive ? audio.watchdog.pid : '未运行' }}</span></div>
        </div>
      </div>
    </section>

    <section class="panel">
      <div class="panel-head">
        <div class="flex items-center gap-2.5">
          <span class="panel-title">小智 AI 硬件终端 (xiaozhi-esp32)</span>
          <span class="chip" :class="xiaozhi.gatewayUp ? '!text-emerald-300' : ''">
            <span class="dot" :class="xiaozhi.gatewayUp ? 'bg-emerald-400' : 'bg-zinc-600'"></span>
            {{ xiaozhi.gatewayUp ? `在线 ${xiaozhi.online_count ?? 0} / ${xiaozhi.total_count ?? 0}` : '网关离线' }}
          </span>
        </div>
        <a
          :href="xiaozhi.simulatorUrl || 'http://127.0.0.1:8780/xiaozhi/simulator'"
          target="_blank"
          rel="noopener"
          class="btn !text-[12px]"
        >
          打开虚拟小智终端 ↗
        </a>
      </div>
      <div class="panel-body">
        <div v-if="!xiaozhi.devices?.length" class="rounded-xl border border-dashed border-ink-700 px-4 py-7 text-center muted">
          暂无小智终端接入。可点击右上角「打开虚拟小智终端」免硬件立即体验，或将任意小智 ESP32 盒子的 OTA 地址指向网关 `/xiaozhi/ota/`。
        </div>
        <div v-else class="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
          <div v-for="xz in xiaozhi.devices" :key="xz.device_id" class="rounded-xl border border-ink-700/70 bg-ink-850/50 px-3.5 py-3">
            <div class="flex items-center justify-between gap-2">
              <div class="truncate text-[13px] font-medium text-zinc-200">
                {{ xz.label || xz.device_id }}
                <span v-if="xz.room" class="ml-1 text-[11px] text-indigo-300">[{{ xz.room }}]</span>
              </div>
              <span class="chip" :class="xz.online ? '!text-emerald-300 !border-emerald-400/30' : ''">
                <span class="dot" :class="xz.online ? 'bg-emerald-400' : 'bg-zinc-600'"></span>
                {{ xz.online ? '在线' : '离线' }}
              </span>
            </div>
            <div class="mt-1.5 mono text-[11px] text-zinc-500">{{ xz.device_id }} · {{ xz.board_type || 'ESP32' }}</div>
            <div class="mt-2.5 flex flex-wrap gap-2 text-[11px] text-zinc-400">
              <span class="chip">MCP 工具 {{ Array.isArray(xz.tools) ? xz.tools.length : 0 }}</span>
              <span class="chip">表情 {{ xz.last_emotion || 'neutral' }}</span>
              <span v-if="!xz.approved && xz.activation_code" class="chip !text-amber-300">配对码 {{ xz.activation_code }}</span>
            </div>
          </div>
        </div>
      </div>
    </section>

    <section class="grid items-start gap-4 lg:grid-cols-2">
      <div class="panel">
        <div class="panel-head">
          <span class="panel-title">手机 · 家庭 Wi-Fi</span>
          <div class="flex items-center gap-3 text-[12px]">
            <span :class="presenceState.tone">{{ presenceState.text }}</span>
            <span class="chip">{{ devices.devices?.length ?? 0 }} 台</span>
          </div>
        </div>
        <div class="panel-body">
          <div v-if="!devices.devices?.length" class="rounded-xl border border-dashed border-ink-700 px-4 py-8 text-center muted">
            还没有设备记录。手机连上家里 Wi-Fi 后会出现。
          </div>
          <div v-else class="space-y-3">
            <div v-for="device in devices.devices" :key="device.device_id" class="rounded-xl border border-ink-700/70 bg-ink-850/50 px-3.5 py-3">
              <div class="flex items-center justify-between gap-2">
                <span class="mono truncate text-zinc-200">{{ device.device_id }}</span>
                <span class="chip" :class="onlineMap.get(device.device_id)?.online ? '!text-emerald-300 !border-emerald-400/30' : ''">
                  <span class="dot" :class="onlineMap.get(device.device_id)?.online ? 'bg-emerald-400' : 'bg-zinc-600'"></span>
                  {{ onlineMap.get(device.device_id)?.online ? '在线' : '离线' }}
                </span>
              </div>
              <div class="mt-2 grid grid-cols-3 gap-2 text-[11px] text-zinc-500">
                <div><div class="text-zinc-600">累计在线</div><div class="mt-0.5 text-[12.5px] text-zinc-300">{{ fmtDuration(onlineMap.get(device.device_id)?.totalMs) }}</div></div>
                <div><div class="text-zinc-600">连上次数</div><div class="mt-0.5 text-[12.5px] text-zinc-300">{{ onlineMap.get(device.device_id)?.sessions ?? 0 }}</div></div>
                <div><div class="text-zinc-600">最近出现</div><div class="mt-0.5 text-[12.5px] text-zinc-300">{{ fmtAgo(device.last_seen_ms) }}</div></div>
              </div>
            </div>
            <div class="space-y-1.5 border-t border-ink-700/60 pt-2">
              <div v-for="event in devices.events.slice(0, 5)" :key="event.id" class="flex items-center justify-between text-[11.5px] text-zinc-500">
                <span>{{ event.event_type === 'connected' ? '连上' : '断开' }}</span>
                <span class="mono text-zinc-600">{{ fmtTime(event.at_ms, true) }}</span>
              </div>
            </div>
          </div>
        </div>
      </div>

      <div class="panel">
        <div class="panel-head">
          <span class="panel-title">服务端点</span>
          <span class="chip">实时探测</span>
        </div>
        <div class="panel-body space-y-1">
          <div v-for="service in audio?.services ?? []" :key="service.key" class="row">
            <div class="flex items-center gap-2">
              <span class="dot" :class="service.up ? 'bg-emerald-400' : 'bg-zinc-600'"></span>
              <span class="text-[13px] text-zinc-300">{{ service.label }}</span>
              <span class="mono text-[11px] text-zinc-600">{{ service.url.replace('http://127.0.0.1:', ':') }}</span>
            </div>
            <span class="mono" :class="service.up ? 'text-emerald-300/90' : 'text-zinc-600'">{{ service.up ? service.latencyMs + ' ms' : '未启动' }}</span>
          </div>
          <div class="row">
            <span class="text-[12.5px] text-zinc-400">状态文件</span>
            <span class="mono truncate text-[11px] text-zinc-500">{{ audio?.statusPath }}</span>
          </div>
        </div>
      </div>
    </section>
  </div>
</template>
