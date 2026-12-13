<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { api, fmtTime } from './api'
import Dashboard from './views/Dashboard.vue'
import Devices from './views/Devices.vue'
import Speech from './views/Speech.vue'
import Evolution from './views/Evolution.vue'
import Timeline from './views/Timeline.vue'
import Logs from './views/Logs.vue'

const views = [
  { key: 'dashboard', label: '概览', hint: '服务、数据与最近活动', icon: 'M3 12h4l2-7 3 14 2-7h5' },
  { key: 'devices', label: '设备', hint: '耳机、麦克风、手机、网关', icon: 'M12 3v18M5 8v8M19 8v8M8.5 5.5v13M15.5 5.5v13' },
  { key: 'speech', label: '语音', hint: '声纹、断句、对话记录', icon: 'M4 6h16M4 12h10M4 18h13' },
  { key: 'evolution', label: '自进化', hint: '每轮复盘改了什么', icon: 'M12 3a9 9 0 1 0 9 9M12 7v5l3.5 2M21 3v6h-6' },
  { key: 'timeline', label: '时间线', hint: '所有事件一条流', icon: 'M4 6h16M4 12h10M4 18h13' },
  { key: 'logs', label: '日志', hint: '各服务尾部输出', icon: 'M4 5h16v14H4zM8 9h8M8 13h5' }
]

const active = ref('dashboard')
const paused = ref(false)
const overview = ref(null)
const error = ref('')
const lastTick = ref(0)

const current = computed(() => views.find((item) => item.key === active.value))

function select(key) {
  active.value = key
}

async function loadOverview() {
  try {
    overview.value = await api.overview()
    lastTick.value = Date.now()
    error.value = ''
  } catch (failed) {
    error.value = failed.message
  }
}

let timer = null
onMounted(() => {
  loadOverview()
  timer = setInterval(() => {
    if (!paused.value) loadOverview()
  }, 5000)
})
onBeforeUnmount(() => clearInterval(timer))

const services = computed(() => overview.value?.services?.services ?? [])
const watchdog = computed(() => overview.value?.services?.watchdog ?? {})
</script>

<template>
  <div class="flex min-h-screen">
    <aside class="sticky top-0 flex h-screen w-[228px] shrink-0 2xl:w-[252px] flex-col border-r border-ink-800 bg-ink-900/60 px-3 py-5">
      <div class="mb-7 flex items-center gap-2.5 px-2">
        <span class="flex h-8 w-8 items-center justify-center rounded-[10px] bg-indigo-500/90 text-[13px] font-semibold text-white shadow-lg shadow-indigo-500/20">DS</span>
        <div class="leading-tight">
          <div class="text-[13px] font-semibold text-zinc-100">DSH Voice</div>
          <div class="text-[11px] text-zinc-500">控制台</div>
        </div>
      </div>

      <nav class="flex flex-1 flex-col gap-0.5">
        <button
          v-for="view in views"
          :key="view.key"
          class="group flex items-center gap-2.5 rounded-lg px-2.5 py-2 text-left text-[13px] transition"
          :class="active === view.key ? 'bg-ink-800 text-zinc-100 shadow-inner' : 'text-zinc-400 hover:bg-ink-850 hover:text-zinc-200'"
          @click="select(view.key)"
        >
          <svg class="h-4 w-4 shrink-0" :class="active === view.key ? 'text-indigo-400' : 'text-zinc-500'" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round">
            <path :d="view.icon" />
          </svg>
          {{ view.label }}
        </button>
      </nav>

      <div class="mt-4 space-y-2 border-t border-ink-800 pt-4">
        <div v-for="service in services" :key="service.key" class="flex items-center gap-2 px-2.5 text-[11px]">
          <span class="dot" :class="service.up ? 'bg-emerald-400' : 'bg-zinc-600'"></span>
          <span class="flex-1 text-zinc-400">{{ service.label }}</span>
          <span class="text-zinc-600">{{ service.up ? (service.latencyMs + 'ms') : '离线' }}</span>
        </div>
        <div class="flex items-center gap-2 px-2.5 text-[11px]">
          <span class="dot" :class="watchdog.alive ? 'bg-emerald-400' : 'bg-rose-500'"></span>
          <span class="flex-1 text-zinc-400">常驻进程</span>
          <span class="text-zinc-600">{{ watchdog.alive ? watchdog.pid : '未运行' }}</span>
        </div>
      </div>
    </aside>

    <div class="min-w-0 flex-1">
      <header class="sticky top-0 z-10 flex items-center justify-between gap-4 border-b border-ink-800 bg-ink-950/85 px-8 py-4 backdrop-blur">
        <div>
          <h1 class="text-[15px] font-semibold tracking-tight text-zinc-100">{{ current.label }}</h1>
          <p class="mt-0.5 text-[12px] text-zinc-500">{{ current.hint }}</p>
        </div>
        <div class="flex items-center gap-2">
          <span v-if="error" class="text-[11px] text-rose-400">{{ error }}</span>
          <span class="hidden text-[11px] text-zinc-600 sm:inline">{{ fmtTime(lastTick, true) }}</span>
          <button class="btn" @click="paused = !paused">
            <span class="dot" :class="paused ? 'bg-amber-400' : 'bg-emerald-400'"></span>
            {{ paused ? '已暂停' : '实时' }}
          </button>
        </div>
      </header>

      <main class="px-7 py-5 2xl:px-9 2xl:py-6">
        <Dashboard v-if="active === 'dashboard'" :overview="overview" :paused="paused" />
        <Devices v-else-if="active === 'devices'" />
        <Speech v-else-if="active === 'speech'" />
        <Evolution v-else-if="active === 'evolution'" />
        <Timeline v-else-if="active === 'timeline'" :paused="paused" />
        <Logs v-else-if="active === 'logs'" />
      </main>
    </div>
  </div>
</template>
