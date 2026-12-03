<script setup lang="ts">
/**
 * Connections: tags as a network. Two tags are linked when they appear on the same videos;
 * the more videos they share, the thicker the line. Click a tag to see its links and videos.
 * Layout by d3-force; drawing, panning and zooming are plain SVG + Vue.
 */
import { computed, markRaw, nextTick, onBeforeUnmount, onMounted, ref, shallowRef, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import {
  forceCenter, forceCollide, forceLink, forceManyBody, forceSimulation, forceX, forceY,
  type Simulation, type SimulationLinkDatum, type SimulationNodeDatum,
} from 'd3-force'
import { api, type Connections, type TagNode, type VideoSummary } from '../api'

interface GNode extends SimulationNodeDatum, TagNode { r: number }
interface GLink extends SimulationLinkDatum<GNode> { shared: number }

const route = useRoute()
const router = useRouter()

const KINDS: Record<string, { label: string; color: string }> = {
  topic: { label: 'Topics', color: '#42a5f6' },
  person: { label: 'People', color: '#ab47bc' },
  place: { label: 'Places', color: '#26a69a' },
  landmark: { label: 'Landmarks', color: '#ff7043' },
  event: { label: 'Events', color: '#ef5350' },
  period: { label: 'Periods', color: '#a1887f' },
  other: { label: 'Other', color: '#78909c' },
}
const color = (kind: string) => KINDS[kind]?.color ?? KINDS.other.color

const data = shallowRef<Connections | null>(null)
const loading = ref(true)
const error = ref('')
const hideSingles = ref(false)          // leave out tags that are on only one video
const activeKinds = ref<string[]>(Object.keys(KINDS))

// Graph state: plain objects (not reactive) moved by the simulation; `tick` triggers a redraw.
const nodes = shallowRef<GNode[]>([])
const links = shallowRef<GLink[]>([])
const tick = ref(0)
let sim: Simulation<GNode, GLink> | null = null

const selectedId = ref<number | null>(null)
const hoverId = ref<number | null>(null)
const selected = computed(() => nodes.value.find((n) => n.id === selectedId.value) ?? null)

// Neighbours of the selected tag, strongest first.
const neighbours = computed(() => {
  const id = selectedId.value
  if (id == null) return []
  return links.value
    .filter((l) => (l.source as GNode).id === id || (l.target as GNode).id === id)
    .map((l) => ({ node: ((l.source as GNode).id === id ? l.target : l.source) as GNode, shared: l.shared }))
    .sort((a, b) => b.shared - a.shared || b.node.video_count - a.node.video_count)
})
const neighbourIds = computed(() => new Set(neighbours.value.map((n) => n.node.id)))

// Labels: the biggest tags always, plus whatever is selected, hovered or linked to the selection.
const labelMin = computed(() => {
  const counts = nodes.value.map((n) => n.video_count).sort((a, b) => b - a)
  return counts[Math.min(25, counts.length - 1)] ?? 1
})
function showLabel(n: GNode) {
  return n.id === selectedId.value || n.id === hoverId.value || neighbourIds.value.has(n.id)
    || (selectedId.value == null && n.video_count >= Math.max(2, labelMin.value))
}
function dimmed(n: GNode) {
  return selectedId.value != null && n.id !== selectedId.value && !neighbourIds.value.has(n.id)
}
function linkActive(l: GLink) {
  const id = selectedId.value
  return id != null && ((l.source as GNode).id === id || (l.target as GNode).id === id)
}

// ---- data ------------------------------------------------------------------------------
async function load() {
  loading.value = true
  error.value = ''
  try {
    data.value = await api.connections(hideSingles.value ? 2 : 1)
    build()
  } catch (e) {
    error.value = String(e)
  } finally {
    loading.value = false
  }
}

function build() {
  sim?.stop()
  const d = data.value
  if (!d) return
  const kinds = new Set(activeKinds.value)
  const old = new Map(nodes.value.map((n) => [n.id, n]))  // keep positions when filtering
  const ns: GNode[] = d.nodes
    .filter((n) => kinds.has(n.kind in KINDS ? n.kind : 'other'))
    .map((n) => markRaw({ ...n, r: 4 + Math.sqrt(n.video_count) * 3.2, x: old.get(n.id)?.x, y: old.get(n.id)?.y }))
  const ids = new Set(ns.map((n) => n.id))
  const ls: GLink[] = d.links
    .filter((l) => ids.has(l.source) && ids.has(l.target))
    .map((l) => markRaw({ source: l.source, target: l.target, shared: l.shared }) as GLink)
  nodes.value = ns
  links.value = ls
  if (selectedId.value != null && !ids.has(selectedId.value)) selectedId.value = null

  sim = forceSimulation<GNode, GLink>(ns)
    .force('link', forceLink<GNode, GLink>(ls).id((n) => n.id).distance(70)
      .strength((l) => Math.min(1, 0.08 + l.shared * 0.12)))
    .force('charge', forceManyBody<GNode>().strength(-140).distanceMax(500))
    .force('collide', forceCollide<GNode>((n) => n.r + 3))
    .force('center', forceCenter(0, 0))
    // Pull loose tags gently inwards so unconnected ones don't drift off.
    .force('x', forceX<GNode>(0).strength(0.05))
    .force('y', forceY<GNode>(0).strength(0.05))
    .on('tick', () => tick.value++)
    .on('end', () => { if (!fitted) fit() })
  fitted = false
}

watch(hideSingles, load)
watch(activeKinds, build)

function toggleKind(k: string) {
  activeKinds.value = activeKinds.value.includes(k)
    ? activeKinds.value.filter((x) => x !== k)
    : [...activeKinds.value, k]
}
const kindCounts = computed(() => {
  const c: Record<string, number> = {}
  for (const n of data.value?.nodes ?? []) {
    const k = n.kind in KINDS ? n.kind : 'other'
    c[k] = (c[k] ?? 0) + 1
  }
  return c
})

// ---- the selected tag's videos -------------------------------------------------------------
const videos = ref<VideoSummary[]>([])
const videoTotal = ref(0)
const videosLoading = ref(false)

watch(selected, async (n) => {
  router.replace({ query: n ? { tag: n.slug } : {} })
  videos.value = []
  if (!n) return
  videosLoading.value = true
  try {
    const r = await api.videos({ tag: n.slug })
    if (selectedId.value === n.id) {
      videos.value = r.items.slice(0, 12)
      videoTotal.value = r.total
    }
  } finally {
    videosLoading.value = false
  }
})

function select(n: GNode | null) {
  selectedId.value = n && n.id !== selectedId.value ? n.id : null
}

// ---- panning, zooming, dragging ----------------------------------------------------------------
const box = ref<HTMLElement | null>(null)
const size = ref({ w: 800, h: 600 })
const view = ref({ x: 0, y: 0, k: 1 })   // screen = graph * k + (w/2 + x, h/2 + y)
let fitted = false
let resize: ResizeObserver | null = null

const transform = computed(() => `translate(${size.value.w / 2 + view.value.x},${size.value.h / 2 + view.value.y}) scale(${view.value.k})`)

function fit() {
  const ns = nodes.value
  if (!ns.length) return
  const xs = ns.map((n) => n.x ?? 0), ys = ns.map((n) => n.y ?? 0)
  const [x0, x1, y0, y1] = [Math.min(...xs), Math.max(...xs), Math.min(...ys), Math.max(...ys)]
  const k = Math.min(2, 0.9 * Math.min(size.value.w / (x1 - x0 + 80), size.value.h / (y1 - y0 + 80)))
  view.value = { k, x: -((x0 + x1) / 2) * k, y: -((y0 + y1) / 2) * k }
  fitted = true
}

function zoomBy(f: number, cx = size.value.w / 2, cy = size.value.h / 2) {
  const v = view.value
  const k = Math.min(6, Math.max(0.15, v.k * f))
  // Keep the point under the cursor where it is.
  const ox = cx - size.value.w / 2, oy = cy - size.value.h / 2
  view.value = { k, x: ox - ((ox - v.x) * k) / v.k, y: oy - ((oy - v.y) * k) / v.k }
}

function onWheel(e: WheelEvent) {
  const rect = box.value!.getBoundingClientRect()
  zoomBy(Math.exp(-e.deltaY * 0.0015), e.clientX - rect.left, e.clientY - rect.top)
}

type Drag = { kind: 'pan'; x: number; y: number; vx: number; vy: number; moved: boolean }
  | { kind: 'node'; node: GNode; moved: boolean }
let drag: Drag | null = null

function toGraph(e: PointerEvent) {
  const rect = box.value!.getBoundingClientRect()
  const v = view.value
  return {
    x: (e.clientX - rect.left - size.value.w / 2 - v.x) / v.k,
    y: (e.clientY - rect.top - size.value.h / 2 - v.y) / v.k,
  }
}

function startPan(e: PointerEvent) {
  drag = { kind: 'pan', x: e.clientX, y: e.clientY, vx: view.value.x, vy: view.value.y, moved: false }
  ;(e.currentTarget as Element).setPointerCapture(e.pointerId)
}
function startNode(e: PointerEvent, n: GNode) {
  e.stopPropagation()
  drag = { kind: 'node', node: n, moved: false }
  n.fx = n.x
  n.fy = n.y
  box.value!.querySelector('svg')!.setPointerCapture(e.pointerId)
}
function onMove(e: PointerEvent) {
  if (!drag) return
  if (drag.kind === 'pan') {
    const dx = e.clientX - drag.x, dy = e.clientY - drag.y
    if (Math.abs(dx) + Math.abs(dy) > 3) drag.moved = true
    view.value = { ...view.value, x: drag.vx + dx, y: drag.vy + dy }
  } else {
    const p = toGraph(e)
    drag.node.fx = p.x
    drag.node.fy = p.y
    if (!drag.moved) sim?.alphaTarget(0.3).restart()
    drag.moved = true
  }
}
function onUp() {
  if (!drag) return
  if (drag.kind === 'node') {
    drag.node.fx = null
    drag.node.fy = null
    sim?.alphaTarget(0)
    if (!drag.moved) select(drag.node)
  } else if (!drag.moved) {
    select(null)   // a click on the background clears the selection
  }
  drag = null
}

function focus(id: number | null) {
  const n = nodes.value.find((x) => x.id === id)
  if (!n) return
  selectedId.value = n.id
  const k = Math.max(view.value.k, 1.2)
  view.value = { k, x: -(n.x ?? 0) * k, y: -(n.y ?? 0) * k }
}

onMounted(async () => {
  resize = new ResizeObserver(([e]) => {
    size.value = { w: e.contentRect.width, h: e.contentRect.height }
  })
  if (box.value) resize.observe(box.value)
  await load()
  const slug = route.query.tag as string | undefined
  if (slug) {
    await nextTick()
    const n = nodes.value.find((x) => x.slug === slug)
    if (n) selectedId.value = n.id
  }
})
onBeforeUnmount(() => {
  sim?.stop()
  resize?.disconnect()
})
</script>

<template>
  <h1 class="page-title mb-2">Connections</h1>
  <p class="text-body-1 text-medium-emphasis mb-6" style="max-width: 760px">
    Tags that appear on the same videos are linked; the more videos they share, the thicker the line.
    Click a tag to see what it connects to and which videos have it.
  </p>

  <v-alert v-if="error" type="error" variant="tonal" class="mb-4">{{ error }}</v-alert>

  <div class="d-flex flex-wrap align-center ga-3 mb-3">
    <v-autocomplete
      :items="nodes"
      item-title="name"
      item-value="id"
      :model-value="selectedId"
      placeholder="Find a tag"
      prepend-inner-icon="mdi-magnify"
      density="compact"
      hide-details
      clearable
      max-width="300"
      min-width="220"
      @update:model-value="(id: number | null) => (id == null ? select(null) : focus(id))"
    />
    <v-switch v-model="hideSingles" label="Only tags on 2+ videos" color="primary" density="compact" hide-details inset />
    <v-spacer />
    <span v-if="data" class="text-body-2 text-medium-emphasis">
      {{ nodes.length }} tags · {{ links.length }} links · {{ data.tagged_videos }} videos
    </span>
  </div>

  <div class="d-flex flex-wrap ga-2 mb-3">
    <v-chip
      v-for="(k, key) in KINDS"
      :key="key"
      :variant="activeKinds.includes(key) ? 'tonal' : 'outlined'"
      :disabled="!kindCounts[key]"
      size="small"
      @click="toggleKind(key)"
    >
      <span class="kind-dot mr-2" :style="{ background: activeKinds.includes(key) ? k.color : 'transparent', borderColor: k.color }" />
      {{ k.label }} <span class="text-medium-emphasis ml-1">{{ kindCounts[key] ?? 0 }}</span>
    </v-chip>
  </div>

  <v-row>
    <v-col cols="12" :lg="selected ? 8 : 12">
      <v-card variant="flat" border class="graph-card">
        <div ref="box" class="graph-box">
          <v-progress-linear v-if="loading" indeterminate color="primary" absolute />
          <p v-if="!loading && data && !nodes.length" class="pa-6 text-medium-emphasis">
            No tags to show yet. They appear as videos are analysed.
          </p>
          <svg
            class="graph"
            :width="size.w"
            :height="size.h"
            role="img"
            aria-label="Network of tags"
            @pointerdown="startPan"
            @pointermove="onMove"
            @pointerup="onUp"
            @pointercancel="onUp"
            @wheel.prevent="onWheel"
          >
            <g :transform="transform" :data-tick="tick">
              <line
                v-for="(l, i) in links"
                :key="i"
                :x1="(l.source as GNode).x"
                :y1="(l.source as GNode).y"
                :x2="(l.target as GNode).x"
                :y2="(l.target as GNode).y"
                :class="['link', { active: linkActive(l), faded: selectedId != null && !linkActive(l) }]"
                :stroke-width="Math.min(8, 0.6 + l.shared * 0.9) / Math.sqrt(view.k)"
              />
              <g
                v-for="n in nodes"
                :key="n.id"
                :transform="`translate(${n.x ?? 0},${n.y ?? 0})`"
                :class="['node', { dim: dimmed(n), selected: n.id === selectedId }]"
                tabindex="0"
                role="button"
                :aria-label="`${n.name}, ${n.video_count} videos`"
                @pointerdown="startNode($event, n)"
                @pointerenter="hoverId = n.id"
                @pointerleave="hoverId = null"
                @keydown.enter="select(n)"
              >
                <circle :r="n.r" :fill="color(n.kind)" />
                <text
                  v-if="showLabel(n)"
                  :y="n.r + 12 / view.k"
                  :font-size="12 / view.k"
                  text-anchor="middle"
                >{{ n.name }}</text>
              </g>
            </g>
          </svg>
          <div class="zoom-buttons">
            <v-btn icon="mdi-plus" size="small" variant="tonal" title="Zoom in" @click="zoomBy(1.3)" />
            <v-btn icon="mdi-minus" size="small" variant="tonal" title="Zoom out" @click="zoomBy(1 / 1.3)" />
            <v-btn icon="mdi-fit-to-screen-outline" size="small" variant="tonal" title="Fit" @click="fit" />
          </div>
        </div>
      </v-card>
    </v-col>

    <v-col v-if="selected" cols="12" lg="4">
      <v-card variant="flat" border class="side">
        <v-card-text>
          <div class="d-flex align-center ga-2 mb-1">
            <span class="kind-dot" :style="{ background: color(selected.kind), borderColor: color(selected.kind) }" />
            <span class="text-overline">{{ KINDS[selected.kind]?.label ?? selected.kind }}</span>
            <v-spacer />
            <v-btn icon="mdi-close" size="x-small" variant="text" title="Close" @click="select(null)" />
          </div>
          <h2 class="text-h6 content-title mb-1">{{ selected.name }}</h2>
          <p class="text-body-2 text-medium-emphasis mb-4">
            On {{ selected.video_count }} {{ selected.video_count === 1 ? 'video' : 'videos' }},
            linked to {{ neighbours.length }} {{ neighbours.length === 1 ? 'tag' : 'tags' }}
          </p>

          <template v-if="neighbours.length">
            <div class="text-subtitle-2 mb-2">Connected to</div>
            <div class="d-flex flex-wrap ga-1 mb-4">
              <v-chip
                v-for="nb in neighbours.slice(0, 20)"
                :key="nb.node.id"
                size="small"
                variant="tonal"
                @click="focus(nb.node.id)"
              >
                <span class="kind-dot mr-2" :style="{ background: color(nb.node.kind), borderColor: color(nb.node.kind) }" />
                {{ nb.node.name }}
                <span v-if="nb.shared > 1" class="text-medium-emphasis ml-1">×{{ nb.shared }}</span>
              </v-chip>
            </div>
          </template>

          <div class="text-subtitle-2 mb-2">Videos</div>
          <v-skeleton-loader v-if="videosLoading" type="list-item-avatar@3" />
          <v-list v-else density="compact" class="py-0 bg-transparent">
            <v-list-item v-for="v in videos" :key="v.id" :to="`/videos/${v.id}`" class="px-0">
              <template #prepend>
                <v-img :src="v.thumbnail_url ?? undefined" width="96" aspect-ratio="16/9" cover class="mr-3 bg-surface-variant" />
              </template>
              <v-list-item-title class="text-body-2 text-wrap clamp-2">{{ v.title || 'Untitled' }}</v-list-item-title>
            </v-list-item>
          </v-list>
          <v-btn
            v-if="videoTotal > videos.length"
            :to="{ path: '/', query: { tag: selected.slug } }"
            variant="text"
            class="mt-2 px-0"
          >
            All {{ videoTotal }} videos
          </v-btn>
        </v-card-text>
      </v-card>
    </v-col>
  </v-row>
</template>

<style scoped>
.graph-box { position: relative; height: max(480px, 70vh); overflow: hidden; touch-action: none; }
.graph { display: block; cursor: grab; user-select: none; }
.graph:active { cursor: grabbing; }
.link { stroke: rgba(var(--v-theme-on-surface), 0.22); transition: stroke-opacity 0.2s; }
.link.active { stroke: rgb(var(--v-theme-primary)); stroke-opacity: 0.9; }
.link.faded { stroke-opacity: 0.12; }
.node { cursor: pointer; transition: opacity 0.2s; }
.node circle { stroke: rgb(var(--v-theme-surface)); stroke-width: 1.5px; }
.node.selected circle { stroke: rgb(var(--v-theme-on-surface)); stroke-width: 3px; }
.node.dim { opacity: 0.15; }
.node:focus-visible { outline: none; }
.node:focus-visible circle { stroke: rgb(var(--v-theme-primary)); stroke-width: 3px; }
.node text {
  fill: rgb(var(--v-theme-on-surface)); pointer-events: none;
  paint-order: stroke; stroke: rgb(var(--v-theme-surface)); stroke-width: 3px; stroke-linejoin: round;
}
.zoom-buttons { position: absolute; right: 12px; bottom: 12px; display: flex; flex-direction: column; gap: 6px; }
.kind-dot { display: inline-block; width: 10px; height: 10px; border-radius: 50%; border: 2px solid; flex-shrink: 0; }
.side { position: sticky; top: 96px; max-height: calc(100vh - 120px); overflow-y: auto; }
</style>
