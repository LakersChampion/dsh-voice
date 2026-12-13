<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { api, fmtAgo, fmtBytes, fmtTime } from '../api'

const props = defineProps({ overview: Object, paused: Boolean })

const events = ref([])
const turns = ref([])
const loading = ref(true)

const counts = computed(() => props.overview?.counts ?? {})
const databases = computed(() => props.overview?.databases ?? {})
const services = computed(() => props.overview?.services?.services ?? [])

const KIND_LABEL = {
  voice: '声纹',
  device_online: '设备连上',
  device_offline: '设备离开',
  arrived_home: '到家',
  left_home: '离家',
  turn_user: '你',
  turn_assistant: '助手',
  endpoint: '断句'
}

const KIND_STYLE = {
  voice: 'text-violet-300 border-violet-400/25 bg-violet-400/10',
  device_online: 'text-sky-300 border-sky-400/25 bg-sky-400/10',
  device_offline: 'text-zinc-400 border-zinc-500/25 bg-zinc-500/10',
  arrived_home: 'text-teal-300 border-teal-400/25 bg-teal-400/10',
  left_home: 'text-teal-200/70 border-teal-400/20 bg-teal-400/[0.06]',
  turn_user: 'text-amber-300 border-amber-400/25 bg-amber-400/10',
  turn_assistant: 'text-emerald-300 border-emerald-400/25 bg-emerald-400/10',
  endpoint: 'text-zinc-500 border-zinc-600/30 bg-zinc-600/10'
}

async function load() {
  try {
    const [timeline, conversation] = await Promise.all([
      api.timeline(['voice', 'device_online', 'device_offline', 'arrived_home', 'left_home', 'turn_user', 'turn_assistant']),
      api.turns(6)
    ])
    events.value = fold(timeline.events).slice(0, 8)
    turns.value = conversation.turns.filter((turn) => ['you', 'assistant'].includes(String(turn.role).toLowerCase()))
  } catch (failed) {
    events.value = []
  } finally {
    loading.value = false
  }
}

/** Collapse runs of the same kind so one noisy source cannot fill the list. */
function fold(list) {
  const folded = []
  for (const event of list) {
    const last = folded[folded.length - 1]
    if (last && last.kind === event.kind && last.subject === event.subject) {
      last.count += 1
      continue
    }
    folded.push({ ...event, count: 1 })
  }
  return folded
}

onMounted(load)
watch(() => props.paused, (paused) => { if (!paused) load() })
let timer = null
onMounted(() => { timer = setInterval(() => { if (!props.paused) load() }, 8000) })
</script>

<template>
  <div class="space-y-4 2xl:space-y-5">
    <section class="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
      <div v-for="card in [
        { label: '声纹档案', value: counts.speakerProfiles ?? 0, hint: `${counts.speakerObservations ?? 0} 次观察` },
        { label: '移动设备', value: counts.devices ?? 0, hint: `${counts.deviceEvents ?? 0} 次连接事件` },
        { label: '断句样本', value: counts.endpointEvents ?? 0, hint: '来自真实对话' },
        { label: '自进化轮次', value: counts.evolutionRounds ?? 0, hint: '每轮都有可撤销备份' }
      ]" :key="card.label" class="panel px-4 py-3.5 2xl:px-5 2xl:py-4">
        <div class="label">{{ card.label }}</div>
        <div class="metric mt-1.5 2xl:text-[32px]">{{ card.value }}</div>
        <div class="muted mt-1 text-[12px]">{{ card.hint }}</div>
      </div>
    </section>

    <section class="grid items-start gap-4 xl:grid-cols-2 2xl:grid-cols-3">
      <div class="space-y-4">
        <div class="panel">
          <div class="panel-head">
            <span class="panel-title">服务</span>
            <span class="chip">{{ services.filter((item) => item.up).length }} / {{ services.length }} 在线</span>
          </div>
          <div class="panel-body space-y-1">
            <div v-for="service in services" :key="service.key" class="row">
              <div class="flex min-w-0 items-center gap-2">
                <span class="dot" :class="service.up ? 'bg-emerald-400' : 'bg-zinc-600'"></span>
                <span class="text-[13px] text-zinc-300">{{ service.label }}</span>
                <span class="mono truncate text-[11px] text-zinc-600">{{ service.url.replace('http://127.0.0.1:', ':') }}</span>
              </div>
              <span class="mono shrink-0" :class="service.up ? 'text-emerald-300/90' : 'text-zinc-600'">{{ service.up ? service.latencyMs + ' ms' : '未启动' }}</span>
            </div>
          </div>
        </div>

        <div class="panel">
          <div class="panel-head">
            <span class="panel-title">数据文件</span>
            <span class="chip">只读</span>
          </div>
          <div class="panel-body space-y-0.5">
            <div v-for="(item, key) in databases" :key="key" class="row">
              <div class="flex items-center gap-2">
                <span class="dot" :class="item.readable ? 'bg-emerald-400' : item.exists ? 'bg-amber-400' : 'bg-zinc-700'"></span>
                <span class="text-[13px] text-zinc-300">{{ { presence: '手机在家', identity: '身份融合', speakers: '声纹', endpointing: '断句', memorySync: '记忆同步', evolution: '自进化' }[key] ?? key }}</span>
              </div>
              <span class="mono text-zinc-500">{{ item.exists ? fmtBytes(item.bytes) : '未创建' }}</span>
            </div>
          </div>
        </div>
      </div>

      <div class="panel">
        <div class="panel-head">
          <span class="panel-title">最近事件</span>
          <span class="chip">{{ events.length }} 条</span>
        </div>
        <div class="panel-body space-y-3">
          <div v-if="!events.length" class="muted py-8 text-center">还没有事件。设备连上网络或说一句话就会出现在这里。</div>
          <div v-for="(event, index) in events" :key="index" class="flex items-start gap-3">
            <span class="mt-0.5 shrink-0 rounded-md border px-1.5 py-0.5 text-[10px] font-medium" :class="KIND_STYLE[event.kind]">{{ KIND_LABEL[event.kind] }}</span>
            <div class="min-w-0 flex-1">
              <div class="text-[13px] text-zinc-200">
                {{ event.title }}<span v-if="event.subject" class="ml-1.5 text-zinc-500">{{ event.subject }}</span>
                <span v-if="event.count > 1" class="ml-1.5 text-[11px] text-zinc-600">×{{ event.count }}</span>
              </div>
              <p v-if="event.detail?.text" class="mt-0.5 line-clamp-1 text-[11.5px] text-zinc-400">{{ event.detail.text }}</p>
            </div>
            <span class="mono shrink-0 text-zinc-600">{{ fmtTime(event.atMs, true) }}</span>
          </div>
        </div>
      </div>

      <div class="panel">
        <div class="panel-head">
          <span class="panel-title">最近对话</span>
          <span class="chip" v-if="turns.length">{{ turns.length }} 轮</span>
        </div>
        <div class="panel-body space-y-3">
          <div v-if="!turns.length" class="muted py-8 text-center">还没有对话记录。</div>
          <div v-for="(turn, index) in turns.slice(-6)" :key="index" class="rounded-xl border px-3.5 py-2.5"
               :class="String(turn.role).toLowerCase() === 'you' ? 'border-amber-400/15 bg-amber-400/[0.04]' : 'border-emerald-400/15 bg-emerald-400/[0.04]'">
            <div class="mb-1 flex items-center justify-between text-[11px] text-zinc-500">
              <span>{{ String(turn.role).toLowerCase() === 'you' ? '你' : '助手' }}</span>
              <span>{{ fmtAgo(turn.atMs) }}</span>
            </div>
            <p class="line-clamp-3 text-[12.5px] leading-relaxed text-zinc-300">{{ turn.text }}</p>
          </div>
        </div>
      </div>
    </section>
  </div>
</template>
