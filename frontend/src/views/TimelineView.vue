<script setup lang="ts">
/** The dates videos mention, on a timeline: a bar per century, decade or year (click one to zoom
 * in), and below it every entry in order, each linking to the moment in the video. */
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api, formatTime, formatWhen, formatYear, parseYear, type TagCount, type Timeline, type TimelineEntry } from '../api'

const route = useRoute()
const router = useRouter()

const data = ref<Timeline | null>(null)
const loading = ref(true)
const error = ref('')
const num = (v: unknown) => (v == null || v === '' || Number.isNaN(Number(v)) ? undefined : Number(v))
const from = ref<number | undefined>(num(route.query.from))
const to = ref<number | undefined>(num(route.query.to))
const tag = ref<string | null>((route.query.tag as string) || null)

// Quick ranges; "All" lets the server pick (from 3000 BC to the latest date).
const ERAS: { label: string; from?: number; to?: number }[] = [
  { label: 'All' },
  { label: 'Antiquity', from: -3000, to: 499 },
  { label: 'Middle Ages', from: 500, to: 1499 },
  { label: '1500–1799', from: 1500, to: 1799 },
  { label: '1800s', from: 1800, to: 1899 },
  { label: '1900–1945', from: 1900, to: 1945 },
  { label: 'Since 1945', from: 1945 },
]
const activeEra = computed(() => ERAS.findIndex((e) => e.from === from.value && e.to === to.value))

const tags = ref<TagCount[]>([])
async function loadTags() {
  try {
    tags.value = (await api.allTags()).filter((t) => t.video_count > 1)
  } catch {
    /* the tag filter just stays empty */
  }
}

async function load() {
  loading.value = true
  error.value = ''
  try {
    data.value = await api.timeline({ from: from.value, to: to.value, tag: tag.value ?? undefined })
  } catch (e) {
    error.value = String(e)
  } finally {
    loading.value = false
  }
}

// Zoom history, so "Back" returns to the wider view.
const zoomStack = ref<{ from?: number; to?: number }[]>([])
function setRange(f: number | undefined, t: number | undefined, remember = true) {
  if (remember) zoomStack.value.push({ from: from.value, to: to.value })
  from.value = f
  to.value = t
}
function back() {
  const prev = zoomStack.value.pop()
  if (prev) setRange(prev.from, prev.to, false)
}
function era(i: number) {
  zoomStack.value = []
  setRange(ERAS[i].from, ERAS[i].to, false)
}

watch([from, to, tag], () => {
  router.replace({
    query: {
      ...(from.value != null ? { from: String(from.value) } : {}),
      ...(to.value != null ? { to: String(to.value) } : {}),
      ...(tag.value ? { tag: tag.value } : {}),
    },
  })
  load()
})

// Typed range: "1300", "300 BC".
const fromText = ref('')
const toText = ref('')
watch(data, (d) => {
  if (!d) return
  fromText.value = formatYear(d.from)
  toText.value = formatYear(d.to)
})
const rangeError = ref('')
function applyTyped() {
  const f = parseYear(fromText.value), t = parseYear(toText.value)
  if (f == null || t == null) {
    rangeError.value = 'A year, like 1307 or 300 BC'
    return
  }
  rangeError.value = ''
  setRange(Math.min(f, t), Math.max(f, t))
}

// ---- chart -----------------------------------------------------------------------------
const maxCount = computed(() => Math.max(1, ...(data.value?.buckets ?? []).map((b) => b.count)))
// Every bucket of the range, also empty ones, so time runs evenly along the axis.
const bars = computed(() => {
  const d = data.value
  if (!d) return []
  const size = d.bucket_size
  const byStart = new Map(d.buckets.map((b) => [b.start, b.count]))
  const first = Math.floor(d.from / size) * size
  const out: { start: number; end: number; count: number }[] = []
  for (let s = first; s <= d.to && out.length < 200; s += size) out.push({ start: s, end: s + size - 1, count: byStart.get(s) ?? 0 })
  return out
})
const bucketLabel = (b: { start: number; end: number }) => {
  const size = data.value?.bucket_size ?? 1
  if (size === 1) return formatYear(b.start)
  if (size === 10 && b.start > 0) return `${b.start}s`
  return `${formatYear(Math.max(b.start, data.value!.from))}–${formatYear(Math.min(b.end, data.value!.to))}`
}
// About 8 axis labels, evenly spaced.
const labelEvery = computed(() => Math.max(1, Math.ceil(bars.value.length / 8)))
const hover = ref<number | null>(null)
function zoom(b: { start: number; end: number; count: number }) {
  if (!b.count || (data.value?.bucket_size ?? 1) === 1) return
  setRange(Math.max(b.start, data.value!.from), Math.min(b.end, data.value!.to))
}

// ---- entries, grouped by when they are ----------------------------------------------------
const groups = computed(() => {
  const out: { when: string; entries: TimelineEntry[] }[] = []
  for (const e of data.value?.entries ?? []) {
    const when = formatWhen(e)
    const last = out[out.length - 1]
    if (last && last.when === when) last.entries.push(e)
    else out.push({ when, entries: [e] })
  }
  return out
})

onMounted(() => {
  load()
  loadTags()
})
</script>

<template>
  <h1 class="page-title mb-2">Timeline</h1>
  <p class="text-body-1 text-medium-emphasis mb-4" style="max-width: 760px">
    Dates the videos mention, from antiquity to predictions. Click a bar to zoom in; each entry
    opens the video at the moment the date comes up.
  </p>

  <div class="d-flex flex-wrap align-center ga-3 mb-3">
    <div class="d-flex flex-wrap ga-2">
      <v-chip
        v-for="(e, i) in ERAS"
        :key="e.label"
        :color="activeEra === i ? 'primary' : undefined"
        :variant="activeEra === i ? 'tonal' : 'outlined'"
        size="small"
        @click="era(i)"
      >
        {{ e.label }}
      </v-chip>
    </div>
  </div>
  <div class="d-flex flex-wrap align-center ga-3 mb-4">
    <v-text-field
      v-model="fromText" label="From" variant="outlined" density="compact" hide-details max-width="130"
      @keyup.enter="applyTyped" @blur="applyTyped"
    />
    <v-text-field
      v-model="toText" label="To" variant="outlined" density="compact" hide-details max-width="130"
      @keyup.enter="applyTyped" @blur="applyTyped"
    />
    <v-autocomplete
      v-model="tag"
      :items="tags"
      item-title="name"
      item-value="slug"
      label="Only videos with topic"
      prepend-inner-icon="mdi-tag-outline"
      density="compact"
      hide-details
      clearable
      max-width="300"
      min-width="220"
    />
    <v-btn v-if="zoomStack.length" variant="text" prepend-icon="mdi-magnify-minus-outline" @click="back">Zoom out</v-btn>
    <v-spacer />
    <span v-if="data && !loading" class="text-body-2 text-medium-emphasis">
      {{ data.total.toLocaleString() }} dates in {{ data.videos.toLocaleString() }} videos
    </span>
  </div>
  <div v-if="rangeError" class="text-error text-body-2 mb-2">{{ rangeError }}</div>

  <v-alert v-if="error" type="error" variant="tonal" class="mb-4">{{ error }}</v-alert>

  <v-card variant="flat" border class="pa-4 mb-6">
    <div v-if="loading && !data" class="chart-empty"><v-progress-circular indeterminate color="primary" /></div>
    <div v-else-if="!data?.total" class="chart-empty text-medium-emphasis">
      No dates here yet.
      <template v-if="data && data.earliest == null">Videos get their dates when they are (re)analysed.</template>
    </div>
    <template v-else>
      <div class="chart" :class="{ busy: loading }" role="img" :aria-label="`Dates per ${data.bucket_size === 1 ? 'year' : data.bucket_size + ' years'}`">
        <div
          v-for="(b, i) in bars"
          :key="b.start"
          class="bar-slot"
          :class="{ clickable: b.count && data.bucket_size > 1 }"
          @mouseenter="hover = i"
          @mouseleave="hover = null"
          @click="zoom(b)"
        >
          <div class="bar" :style="{ height: b.count ? `${Math.max(2, (b.count / maxCount) * 100)}%` : '0' }" />
          <div v-if="hover === i" class="tip">
            <strong>{{ bucketLabel(b) }}</strong><br />
            {{ b.count }} {{ b.count === 1 ? 'date' : 'dates' }}<template v-if="b.count && data.bucket_size > 1"> · click to zoom in</template>
          </div>
        </div>
      </div>
      <div class="axis">
        <span v-for="(b, i) in bars" :key="b.start" class="tick">
          <template v-if="i % labelEvery === 0">{{ data.bucket_size === 10 && b.start > 0 ? `${b.start}s` : formatYear(Math.max(b.start, data.from)) }}</template>
        </span>
      </div>
      <div class="text-caption text-medium-emphasis mt-2">
        Each bar: {{ data.bucket_size === 1 ? 'one year' : `${data.bucket_size} years` }}.
      </div>
      <v-btn
        v-if="data.older && from == null"
        color="blue-darken-2"
        variant="flat"
        rounded="pill"
        prepend-icon="mdi-history"
        class="older-btn mt-3"
        @click="setRange(data.earliest!, data.to)"
      >
        Show {{ data.older.toLocaleString() }} older {{ data.older === 1 ? 'date' : 'dates' }}, back to about {{ formatYear(Math.round(data.earliest! / 100) * 100 || -100) }}
      </v-btn>
    </template>
  </v-card>

  <template v-if="data?.entries.length">
    <div v-for="g in groups" :key="g.when" class="group">
      <div class="when">{{ g.when }}</div>
      <div class="flex-grow-1">
        <router-link
          v-for="e in g.entries"
          :key="e.id"
          :to="{ path: `/videos/${e.video_id}`, query: e.t_s != null ? { t: Math.floor(e.t_s) } : {} }"
          class="entry"
        >
          <v-img v-if="e.thumbnail_url" :src="e.thumbnail_url" width="88" height="50" cover class="thumb" />
          <div v-else class="thumb thumb-empty"><v-icon icon="mdi-play-box-outline" /></div>
          <div class="min-w-0">
            <div class="text-body-1">{{ e.event }}</div>
            <div class="text-body-2 text-medium-emphasis text-truncate">
              {{ e.title }}<template v-if="e.t_s != null"> · {{ formatTime(e.t_s) }}</template>
              <template v-if="e.label !== g.when"> · “{{ e.label }}”</template>
            </div>
          </div>
        </router-link>
      </div>
    </div>
    <p v-if="data.total > data.entries.length" class="text-body-2 text-medium-emphasis mt-4">
      Showing the first {{ data.entries.length }} of {{ data.total.toLocaleString() }}. Click a bar or narrow the years to see the rest.
    </p>
  </template>
</template>

<style scoped>
.older-btn { text-transform: none; letter-spacing: normal; font-weight: 600; }
.chart-empty { height: 180px; display: flex; align-items: center; justify-content: center; gap: 4px; }
.chart { height: 180px; display: flex; align-items: flex-end; gap: 2px; transition: opacity 0.2s; }
.chart.busy { opacity: 0.5; }
.bar-slot { flex: 1 1 0; height: 100%; display: flex; align-items: flex-end; position: relative; min-width: 2px; }
.bar-slot.clickable { cursor: zoom-in; }
.bar { width: 100%; background: rgb(var(--v-theme-primary)); border-radius: 4px 4px 0 0; }
.bar-slot:hover .bar { filter: brightness(1.15); }
.bar-slot:hover { background: rgba(var(--v-theme-on-surface), 0.04); }
.tip {
  position: absolute; bottom: calc(100% + 6px); left: 50%; transform: translateX(-50%); z-index: 2;
  background: rgb(var(--v-theme-surface)); color: rgb(var(--v-theme-on-surface));
  border: 1px solid rgba(var(--v-border-color), var(--v-border-opacity)); border-radius: 6px;
  padding: 6px 10px; font-size: 0.8rem; white-space: nowrap; pointer-events: none;
  box-shadow: 0 2px 8px rgba(0, 0, 0, 0.12);
}
.axis { display: flex; gap: 2px; border-top: 1px solid rgba(var(--v-border-color), var(--v-border-opacity)); padding-top: 4px; }
.tick { flex: 1 1 0; min-width: 2px; font-size: 0.72rem; color: rgba(var(--v-theme-on-surface), 0.6); white-space: nowrap; overflow: visible; }
.group { display: flex; gap: 20px; padding: 12px 0; border-top: 1px solid rgba(var(--v-border-color), var(--v-border-opacity)); }
.when { width: 150px; flex-shrink: 0; font-weight: 600; padding-top: 4px; }
.entry { display: flex; gap: 12px; align-items: center; padding: 6px; border-radius: 6px; color: inherit; text-decoration: none; }
.entry:hover { background: rgba(var(--v-theme-on-surface), 0.05); }
.thumb { border-radius: 4px; flex: 0 0 88px; width: 88px; max-width: 88px; }
.thumb-empty { width: 88px; height: 50px; display: flex; align-items: center; justify-content: center; background: rgba(var(--v-theme-on-surface), 0.08); }
.min-w-0 { min-width: 0; }
@media (max-width: 600px) {
  .group { flex-direction: column; gap: 4px; }
  .when { width: auto; }
}
</style>
