<script setup>
import { computed, onMounted, ref } from 'vue'
import { marked } from 'marked'
import { api, fmtAgo, fmtBytes, fmtTime } from '../api'

const data = ref(null)
const loading = ref(true)
const failed = ref('')
const tab = ref('rounds')
const selectedRound = ref(null)
const selectedFile = ref(null)

async function load() {
  try {
    data.value = await api.evolution()
    if (!selectedRound.value && data.value.rounds?.length) {
      selectedRound.value = data.value.rounds[0].id
      const first = data.value.rounds[0].files?.[0]
      if (first) selectedFile.value = first.path
    }
  } catch (error) {
    failed.value = error.message
  } finally {
    loading.value = false
  }
}

onMounted(load)

const stats = computed(() => data.value?.stats ?? {})
const rounds = computed(() => data.value?.rounds ?? [])
const round = computed(() => rounds.value.find((item) => item.id === selectedRound.value) ?? null)
const file = computed(() => round.value?.files?.find((item) => item.path === selectedFile.value) ?? null)

function pickRound(id) {
  selectedRound.value = id
  selectedFile.value = null
}

function renderMarkdown(text) {
  return marked.parse(text ?? '', { breaks: true })
}

const notes = computed(() =>
  (data.value?.records ?? []).map((item) => ({ ...item, html: renderMarkdown(item.text) }))
)
const dreams = computed(() =>
  (data.value?.dreams ?? []).map((item) => ({ ...item, html: renderMarkdown(item.text) }))
)

const statusTone = {
  added: 'text-emerald-300 border-emerald-400/30 bg-emerald-400/10',
  modified: 'text-sky-300 border-sky-400/30 bg-sky-400/10',
  removed: 'text-rose-300 border-rose-400/30 bg-rose-400/10'
}
const statusLabel = { added: '新增', modified: '修改', removed: '删除' }
</script>

<template>
  <div class="space-y-5">
    <section class="grid gap-3 sm:grid-cols-2 lg:grid-cols-5">
      <div class="panel px-5 py-4">
        <div class="label">进化轮次</div>
        <div class="metric mt-2">{{ stats.rounds ?? 0 }}</div>
        <div class="muted mt-1 text-[12px]">{{ fmtAgo(stats.latestAtMs) }}</div>
      </div>
      <div class="panel px-5 py-4">
        <div class="label">备份占用</div>
        <div class="metric mt-2">{{ fmtBytes(stats.backupBytes) }}</div>
        <div class="muted mt-1 text-[12px]">每轮可撤销</div>
      </div>
      <div class="panel px-5 py-4">
        <div class="label">进化笔记</div>
        <div class="metric mt-2">{{ stats.records ?? 0 }}</div>
        <div class="muted mt-1 text-[12px]">memory/evolution</div>
      </div>
      <div class="panel px-5 py-4">
        <div class="label">梦境日记</div>
        <div class="metric mt-2">{{ stats.dreams ?? 0 }}</div>
        <div class="muted mt-1 text-[12px]">Deep Dream 蒸馏</div>
      </div>
      <div class="panel px-5 py-4">
        <div class="label">待复盘会话</div>
        <div class="metric mt-2">{{ stats.sessionsWithTurns ?? 0 }}</div>
        <div class="muted mt-1 text-[12px]">共 {{ stats.sessions ?? 0 }} 个会话</div>
      </div>
    </section>

    <section class="panel">
      <div class="panel-head">
        <div class="flex items-center gap-1">
          <button
            v-for="item in [
              { key: 'rounds', label: '每轮变更' },
              { key: 'notes', label: '进化笔记' },
              { key: 'dreams', label: '梦境' },
              { key: 'memory', label: '记忆现状' }
            ]"
            :key="item.key"
            class="rounded-lg px-3 py-1.5 text-[12.5px] transition"
            :class="tab === item.key ? 'bg-ink-800 text-zinc-100' : 'text-zinc-500 hover:text-zinc-300'"
            @click="tab = item.key"
          >{{ item.label }}</button>
        </div>
        <span class="chip">{{ data?.brainDir }}</span>
      </div>

      <div v-if="loading" class="panel-body muted">正在读取…</div>
      <div v-else-if="failed" class="panel-body text-rose-400">{{ failed }}</div>

      <div v-else-if="tab === 'rounds'" class="grid lg:grid-cols-[320px_1fr]">
        <div class="max-h-[620px] overflow-auto border-r border-ink-700/70 px-3 py-3">
          <div v-if="!rounds.length" class="muted px-2 py-6 text-center">还没有进化记录。</div>
          <button
            v-for="(item, index) in rounds"
            :key="item.id"
            class="group relative flex w-full gap-3 rounded-xl px-3 py-2.5 text-left transition"
            :class="selectedRound === item.id ? 'bg-ink-800' : 'hover:bg-ink-850'"
            @click="pickRound(item.id)"
          >
            <div class="relative flex w-3 shrink-0 justify-center">
              <span class="absolute top-2 h-[calc(100%+0.4rem)] w-px" :class="index === rounds.length - 1 ? 'bg-transparent' : 'bg-ink-700'"></span>
              <span class="mt-1.5 h-2 w-2 rounded-full ring-4" :class="selectedRound === item.id ? 'bg-indigo-400 ring-indigo-500/15' : 'bg-zinc-600 ring-ink-900'"></span>
            </div>
            <div class="min-w-0 flex-1">
              <div class="flex items-baseline justify-between gap-2">
                <span class="text-[12.5px] font-medium text-zinc-200">{{ fmtTime(item.atMs, true) }}</span>
                <span class="mono shrink-0 text-[11px]">
                  <span class="text-emerald-400">+{{ item.changes.linesAdded }}</span>
                  <span class="ml-1 text-rose-400">−{{ item.changes.linesRemoved }}</span>
                </span>
              </div>
              <p class="mt-0.5 line-clamp-2 text-[11.5px] leading-relaxed text-zinc-500">{{ item.summary }}</p>
            </div>
          </button>
        </div>

        <div class="min-w-0 px-5 py-4">
          <div v-if="!round" class="muted">选择左边一轮查看详情</div>
          <template v-else>
            <div class="mb-4 rounded-xl border border-ink-700/70 bg-ink-850/50 px-4 py-3">
              <div class="flex items-center justify-between text-[11px] text-zinc-500">
                <span>{{ fmtTime(round.atMs, true) }} · {{ round.id }}</span>
                <span>
                  新增 {{ round.changes.added }} · 修改 {{ round.changes.modified }} · 删除 {{ round.changes.removed }}
                </span>
              </div>
              <p class="mt-2 whitespace-pre-wrap text-[12.5px] leading-relaxed text-zinc-300">{{ round.summary }}</p>
            </div>

            <div v-if="!round.files.length" class="rounded-xl border border-dashed border-ink-700 px-4 py-8 text-center muted">
              这一轮没有改动记忆文件（可能只是复盘但没写入）。
            </div>

            <template v-else>
              <div class="mb-2 flex flex-wrap gap-1.5">
                <button
                  v-for="item in round.files"
                  :key="item.path"
                  class="chip transition hover:!text-zinc-200"
                  :class="selectedFile === item.path ? '!border-indigo-400/40 !bg-indigo-400/10 !text-indigo-200' : ''"
                  @click="selectedFile = selectedFile === item.path ? null : item.path"
                >
                  <span class="dot" :class="item.status === 'added' ? 'bg-emerald-400' : item.status === 'removed' ? 'bg-rose-400' : 'bg-sky-400'"></span>
                  {{ item.path }}
                  <span class="text-zinc-600">+{{ item.added }} −{{ item.removed }}</span>
                </button>
              </div>

              <div v-if="!file" class="rounded-xl border border-dashed border-ink-700 px-4 py-8 text-center muted">
                选择上面的文件查看具体改了哪几行
              </div>
              <div v-else class="overflow-hidden rounded-xl border border-ink-700/70">
                <div class="flex items-center justify-between border-b border-ink-700/70 bg-ink-850/60 px-3.5 py-2">
                  <span class="mono text-[12px] text-zinc-300">{{ file.path }}</span>
                  <span class="rounded-md border px-1.5 py-0.5 text-[10px]" :class="statusTone[file.status]">{{ statusLabel[file.status] }}</span>
                </div>
                <div class="max-h-[420px] overflow-auto py-1 font-mono text-[11.5px] leading-[1.7]">
                  <div
                    v-for="(line, index) in file.preview"
                    :key="index"
                    class="flex gap-2 px-2"
                    :class="line.type === 'add' ? 'bg-emerald-500/[0.09] text-emerald-200' : line.type === 'del' ? 'bg-rose-500/[0.09] text-rose-200' : line.type === 'skip' ? 'text-zinc-600' : 'text-zinc-500'"
                  >
                    <span class="w-8 shrink-0 select-none text-right text-zinc-700">{{ line.oldLine || '' }}</span>
                    <span class="w-8 shrink-0 select-none text-right text-zinc-700">{{ line.newLine || '' }}</span>
                    <span class="min-w-0 whitespace-pre-wrap break-words">{{ line.text || ' ' }}</span>
                  </div>
                </div>
              </div>
            </template>
          </template>
        </div>
      </div>

      <div v-else-if="tab === 'notes'" class="max-h-[640px] space-y-3 overflow-auto px-5 py-4">
        <div v-if="!notes.length" class="muted py-8 text-center">还没有进化笔记。</div>
        <article v-for="note in notes" :key="note.path" class="rounded-xl border border-ink-700/70 bg-ink-850/40 px-4 py-3">
          <div class="mb-2 flex items-center justify-between text-[11px] text-zinc-500">
            <span>{{ note.name }}</span>
            <span>{{ fmtTime(note.modifiedMs, true) }}</span>
          </div>
          <div class="markdown" v-html="note.html"></div>
        </article>
      </div>

      <div v-else-if="tab === 'dreams'" class="max-h-[640px] space-y-3 overflow-auto px-5 py-4">
        <div v-if="!dreams.length" class="muted py-8 text-center">还没有梦境日记。Deep Dream 会在夜间把当天记忆蒸馏到核心记忆。</div>
        <article v-for="dream in dreams" :key="dream.path" class="rounded-xl border border-ink-700/70 bg-ink-850/40 px-4 py-3">
          <div class="mb-2 flex items-center justify-between text-[11px] text-zinc-500">
            <span>{{ dream.name }}</span>
            <span>{{ fmtTime(dream.modifiedMs, true) }}</span>
          </div>
          <div class="markdown" v-html="dream.html"></div>
        </article>
      </div>

      <div v-else class="grid gap-4 px-5 py-4 lg:grid-cols-2">
        <div class="rounded-xl border border-ink-700/70 bg-ink-850/40 px-4 py-3">
          <div class="mb-2 flex items-center justify-between text-[11px] text-zinc-500">
            <span>MEMORY.md · {{ data?.memory?.lines ?? 0 }} 行</span>
            <span>{{ fmtTime(data?.memory?.modifiedMs, true) }}</span>
          </div>
          <pre class="max-h-[300px] overflow-auto whitespace-pre-wrap break-words font-mono text-[11.5px] leading-relaxed text-zinc-400">{{ data?.memory?.text }}</pre>
        </div>
        <div class="rounded-xl border border-ink-700/70 bg-ink-850/40 px-4 py-3">
          <div class="mb-2 flex items-center justify-between text-[11px] text-zinc-500">
            <span>UNFINISHED.md · {{ data?.unfinished?.lines ?? 0 }} 行</span>
            <span>{{ fmtTime(data?.unfinished?.modifiedMs, true) }}</span>
          </div>
          <pre class="max-h-[260px] overflow-auto whitespace-pre-wrap break-words font-mono text-[11.5px] leading-relaxed text-zinc-400">{{ data?.unfinished?.text }}</pre>
          <div class="mt-3 border-t border-ink-700/60 pt-3">
            <div class="label mb-1.5">复盘状态</div>
            <div v-for="session in data?.sessions ?? []" :key="session.session_id" class="flex items-center justify-between py-1 text-[11.5px] text-zinc-500">
              <span class="mono truncate">{{ session.session_id }}</span>
              <span class="shrink-0">{{ session.turns }} 轮 · {{ fmtAgo(session.last_activity_ms) }}</span>
            </div>
            <div v-if="!(data?.sessions ?? []).length" class="muted text-[12px]">还没有会话被记录。</div>
          </div>
        </div>
      </div>
    </section>
  </div>
</template>

<style scoped>
.markdown :deep(h1) { @apply mb-2 mt-1 text-[14px] font-semibold text-zinc-100; }
.markdown :deep(h2) { @apply mb-1.5 mt-3 text-[13px] font-semibold text-zinc-200; }
.markdown :deep(h3) { @apply mb-1 mt-2 text-[12.5px] font-medium text-zinc-300; }
.markdown :deep(p) { @apply my-1.5 text-[12.5px] leading-relaxed text-zinc-400; }
.markdown :deep(li) { @apply ml-4 list-disc text-[12.5px] leading-relaxed text-zinc-400; }
.markdown :deep(strong) { @apply font-medium text-zinc-200; }
.markdown :deep(code) { @apply rounded bg-ink-800 px-1 py-0.5 font-mono text-[11px] text-zinc-300; }
.markdown :deep(hr) { @apply my-3 border-ink-700; }
</style>
