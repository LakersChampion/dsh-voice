<script setup>
import { computed, onMounted, onBeforeUnmount, ref, watch } from 'vue'
import { api, fmtTime } from '../api'

const props = defineProps({ paused: Boolean })
const events = ref([])
const selected = ref(new Set(['voice', 'device_online', 'device_offline', 'arrived_home', 'left_home', 'turn_user', 'turn_assistant']))

const filters = [
  { key: 'voice', label: '声纹' },
  { key: 'device_online', label: '设备连上' },
  { key: 'device_offline', label: '设备离开' },
  { key: 'arrived_home', label: '到家' },
  { key: 'left_home', label: '离家' },
  { key: 'turn_user', label: '你' },
  { key: 'turn_assistant', label: '助手' },
  { key: 'endpoint', label: '断句' }
]

const style = {
  voice: 'text-violet-300 border-violet-400/25 bg-violet-400/10',
  device_online: 'text-sky-300 border-sky-400/25 bg-sky-400/10',
  device_offline: 'text-zinc-400 border-zinc-500/25 bg-zinc-500/10',
  arrived_home: 'text-teal-300 border-teal-400/25 bg-teal-400/10',
  left_home: 'text-teal-200/70 border-teal-400/20 bg-teal-400/[0.06]',
  turn_user: 'text-amber-300 border-amber-400/25 bg-amber-400/10',
  turn_assistant: 'text-emerald-300 border-emerald-400/25 bg-emerald-400/10',
  endpoint: 'text-zinc-500 border-zinc-600/30 bg-zinc-600/10'
}
const labels = Object.fromEntries(filters.map((item) => [item.key, item.label]))

async function load() {
  const payload = await api.timeline([...selected.value])
  events.value = payload.events ?? []
}

function toggle(key) {
  if (selected.value.has(key)) selected.value.delete(key)
  else selected.value.add(key)
  selected.value = new Set(selected.value)
  load()
}

watch(() => props.paused, (paused) => { if (!paused) load() })
let timer = null
onMounted(() => {
  load()
  timer = setInterval(() => { if (!props.paused) load() }, 6000)
})
onBeforeUnmount(() => clearInterval(timer))

const grouped = computed(() => events.value)
</script>

<template>
  <div class="space-y-4">
    <div class="flex flex-wrap items-center gap-1.5">
      <button
        v-for="item in filters"
        :key="item.key"
        class="rounded-full border px-2.5 py-1 text-[11.5px] transition"
        :class="selected.has(item.key) ? `${style[item.key]}` : 'border-ink-700 text-zinc-600 hover:text-zinc-400'"
        @click="toggle(item.key)"
      >{{ item.label }}</button>
      <span class="ml-auto text-[11px] text-zinc-600">{{ grouped.length }} 条事件</span>
    </div>

    <div class="panel overflow-hidden">
      <div v-if="!grouped.length" class="muted px-5 py-16 text-center">这个筛选下还没有事件。</div>
      <div v-else class="max-h-[calc(100vh-220px)] overflow-auto">
        <div
          v-for="(event, index) in grouped"
          :key="index"
          class="grid grid-cols-[92px_110px_1fr] items-start gap-3 border-b border-ink-700/40 px-4 py-2.5 transition hover:bg-ink-850/60"
        >
          <time class="mono pt-0.5 text-zinc-600">{{ fmtTime(event.atMs, true) }}</time>
          <span class="justify-self-start rounded-md border px-1.5 py-0.5 text-[10.5px]" :class="style[event.kind]">{{ labels[event.kind] ?? event.kind }}</span>
          <div class="min-w-0">
            <div class="text-[13px] text-zinc-200">
              {{ event.title }}
              <span v-if="event.subject" class="ml-1.5 text-zinc-500">{{ event.subject }}</span>
            </div>
            <p v-if="event.detail?.text" class="mt-0.5 line-clamp-2 text-[12px] leading-relaxed text-zinc-500">{{ event.detail.text }}</p>
            <p v-else-if="event.detail?.source" class="mt-0.5 text-[11px] text-zinc-600">{{ event.detail.source }}</p>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>
