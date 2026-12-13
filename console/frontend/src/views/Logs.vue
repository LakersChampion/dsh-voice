<script setup>
import { onMounted, ref, watch } from 'vue'
import { api } from '../api'

const names = ref([])
const current = ref('dsh-voice.log')
const lines = ref([])
const paused = ref(false)

async function loadNames() {
  const payload = await api.logNames()
  names.value = payload.names ?? []
  if (!names.value.includes(current.value) && names.value.length) current.value = names.value[0]
}

async function load() {
  const payload = await api.logs(current.value, 260)
  lines.value = payload.lines ?? []
}

function pick(name) {
  current.value = name
  load()
}

watch(paused, (value) => { if (!value) load() })
let timer = null
onMounted(async () => {
  await loadNames()
  await load()
  timer = setInterval(() => { if (!paused.value) load() }, 4000)
})
</script>

<template>
  <div class="space-y-4">
    <div class="flex flex-wrap items-center gap-1.5">
      <button
        v-for="name in names"
        :key="name"
        class="rounded-lg border px-2.5 py-1 text-[11.5px] transition"
        :class="current === name ? 'border-indigo-400/40 bg-indigo-400/10 text-indigo-200' : 'border-ink-700 text-zinc-500 hover:text-zinc-300'"
        @click="pick(name)"
      >{{ name }}</button>
      <button class="btn ml-auto" @click="paused = !paused">
        <span class="dot" :class="paused ? 'bg-amber-400' : 'bg-emerald-400'"></span>
        {{ paused ? '已暂停' : '跟随' }}
      </button>
    </div>

    <div class="panel overflow-hidden">
      <div class="panel-head">
        <span class="panel-title mono">{{ current }}</span>
        <span class="chip">{{ lines.length }} 行</span>
      </div>
      <pre class="max-h-[calc(100vh-230px)] overflow-auto bg-ink-950/60 px-4 py-3 font-mono text-[11.5px] leading-[1.65] text-zinc-400">{{ lines.join('\n') || '（空）' }}</pre>
    </div>
  </div>
</template>
