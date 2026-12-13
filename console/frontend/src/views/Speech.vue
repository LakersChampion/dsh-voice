<script setup>
import { computed, onMounted, ref } from 'vue'
import { api, fmtAgo, fmtTime } from '../api'
import Chart from '../components/Chart.vue'

const speakers = ref({ profiles: [], observations: [] })
const endpointing = ref({ events: [], stats: {}, profile: null, effective: {} })
const turns = ref([])

async function load() {
  const [speakerData, endpointData, conversation] = await Promise.all([
    api.speakers(),
    api.endpointing(),
    api.turns(40)
  ])
  speakers.value = speakerData
  endpointing.value = endpointData
  turns.value = conversation.turns.filter((turn) => ['you', 'assistant'].includes(String(turn.role).toLowerCase()))
}

onMounted(load)

const silenceChart = computed(() => {
  const buckets = [
    { label: '<600', min: 0, max: 600 },
    { label: '600-750', min: 600, max: 750 },
    { label: '750-900', min: 750, max: 900 },
    { label: '900-1200', min: 900, max: 1200 },
    { label: '1200-2000', min: 1200, max: 2000 },
    { label: '≥2000', min: 2000, max: Infinity }
  ]
  const counts = buckets.map((bucket) =>
    (endpointing.value.events ?? []).filter((event) => {
      const value = Number(event.silence_ms)
      return value >= bucket.min && value < bucket.max
    }).length
  )
  return {
    grid: { left: 4, right: 4, top: 10, bottom: 18, containLabel: true },
    tooltip: {
      trigger: 'axis',
      backgroundColor: '#16161b',
      borderColor: '#2a2a33',
      textStyle: { color: '#e4e4e7', fontSize: 11 },
      formatter: (items) => `${items[0].axisValue} ms：${items[0].value} 次`
    },
    xAxis: {
      type: 'category',
      data: buckets.map((bucket) => bucket.label),
      axisLine: { lineStyle: { color: '#27272a' } },
      axisTick: { show: false },
      axisLabel: { color: '#52525b', fontSize: 10 }
    },
    yAxis: { type: 'value', show: false },
    series: [
      {
        type: 'bar',
        data: counts,
        barMaxWidth: 26,
        itemStyle: { borderRadius: [4, 4, 0, 0], color: 'rgba(129,140,248,0.75)' }
      }
    ]
  }
})
</script>

<template>
  <div class="space-y-4 2xl:space-y-5">
    <section class="grid items-start gap-4 xl:grid-cols-2 2xl:grid-cols-3">
      <div class="panel">
        <div class="panel-head">
          <span class="panel-title">声纹</span>
          <span class="chip">{{ speakers.profiles?.length ?? 0 }} 个档案 · {{ speakers.observations?.length ?? 0 }} 次观察</span>
        </div>
        <div class="panel-body">
          <div v-if="!speakers.profiles?.length" class="rounded-xl border border-dashed border-ink-700 px-4 py-8 text-center">
            <p class="text-[13px] text-zinc-400">还没有声纹档案</p>
            <p class="muted mx-auto mt-1.5 max-w-[34ch] text-[12px]">声纹由本地 SenseVoice 产生。对着耳机说一句话，这里就会出现第一条 <span class="mono">spk-…</span> 记录。</p>
          </div>
          <table v-else class="w-full text-[13px]">
            <thead>
              <tr class="text-left text-[11px] uppercase tracking-wider text-zinc-600">
                <th class="pb-2 font-medium">档案</th>
                <th class="pb-2 font-medium">次数</th>
                <th class="pb-2 font-medium">活跃</th>
                <th class="pb-2 font-medium">相似度</th>
                <th class="pb-2 text-right font-medium">最近</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="profile in speakers.profiles" :key="profile.profile_id" class="border-t border-ink-700/60">
                <td class="py-2.5 mono text-zinc-300">{{ profile.profile_id }}</td>
                <td class="py-2.5 tabular-nums text-zinc-300">{{ profile.observations }}</td>
                <td class="py-2.5 tabular-nums text-zinc-400">{{ profile.distinct_days }} 天</td>
                <td class="py-2.5 tabular-nums" :class="Number(profile.avg_similarity) > 0.8 ? 'text-emerald-300' : 'text-zinc-400'">
                  {{ profile.avg_similarity != null ? Number(profile.avg_similarity).toFixed(2) : '—' }}
                </td>
                <td class="py-2.5 text-right text-zinc-500">{{ fmtAgo(profile.last_seen_ms) }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>

      <div class="panel">
        <div class="panel-head">
          <span class="panel-title">断句</span>
          <span class="chip">{{ endpointing.stats?.samples ?? 0 }} 个样本</span>
        </div>
        <div class="panel-body">
          <div class="mb-3 grid grid-cols-3 gap-3">
            <div><div class="label">平均静音</div><div class="mt-1 text-[18px] font-semibold tabular-nums text-zinc-100">{{ endpointing.stats?.avgSilenceMs ?? '—' }}<span class="ml-0.5 text-[11px] text-zinc-500">ms</span></div></div>
            <div><div class="label">P50 概率</div><div class="mt-1 text-[18px] font-semibold tabular-nums text-zinc-100">{{ endpointing.stats?.p50Probability ?? '—' }}</div></div>
            <div><div class="label">纠正</div><div class="mt-1 text-[18px] font-semibold tabular-nums text-zinc-100">{{ endpointing.stats?.corrections ?? 0 }}</div></div>
          </div>
          <Chart :option="silenceChart" height="120px" />
          <p class="mt-1 text-[11px] text-zinc-600">
            生效阈值 {{ endpointing.effective?.threshold ?? '—' }} · 最长等待 {{ endpointing.effective?.maxWaitMs ?? '—' }} ms（自学习 {{ endpointing.profile?.threshold ?? '—' }}）
          </p>
        </div>
      </div>

      <div class="panel xl:col-span-2 2xl:col-span-1">
        <div class="panel-head">
          <span class="panel-title">对话记录</span>
          <span class="chip">{{ turns.length }} 轮</span>
        </div>
        <div class="panel-body max-h-[520px] space-y-2.5 overflow-auto">
          <div v-if="!turns.length" class="muted py-8 text-center">还没有对话。</div>
          <div v-for="(turn, index) in turns.slice(-20)" :key="index" class="rounded-xl border px-3.5 py-2.5"
               :class="String(turn.role).toLowerCase() === 'you' ? 'border-amber-400/15 bg-amber-400/[0.04]' : 'border-emerald-400/15 bg-emerald-400/[0.04]'">
            <div class="mb-1 flex items-center justify-between text-[11px] text-zinc-500">
              <span>{{ String(turn.role).toLowerCase() === 'you' ? '你' : '助手' }} · {{ fmtTime(turn.atMs, true) }}</span>
              <span>{{ fmtAgo(turn.atMs) }}</span>
            </div>
            <p class="whitespace-pre-wrap text-[12.5px] leading-relaxed text-zinc-300">{{ turn.text }}</p>
          </div>
        </div>
      </div>
    </section>
  </div>
</template>
