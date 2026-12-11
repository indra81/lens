<script setup lang="ts">
import { askConfirm } from '../confirm'
/** The places and landmarks videos mention, on a world map. A pin per place (bigger for more
 * videos; nearby pins group when zoomed out); clicking one lists its videos, each opening at the
 * moment the place comes up. Admins can move a pin, or put a place without one on the map. */
import { computed, nextTick, onBeforeUnmount, onMounted, ref, shallowRef, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useTheme } from 'vuetify'
import L from 'leaflet'
import 'leaflet.markercluster'
import 'leaflet/dist/leaflet.css'
import 'leaflet.markercluster/dist/MarkerCluster.css'
import { api, formatTime, type MapPlace, type OffMapPlace, type PlaceVideos } from '../api'
import { currentUser } from '../auth'

const route = useRoute()
const router = useRouter()
const theme = useTheme()
const isAdmin = currentUser().isAdmin

const places = ref<MapPlace[]>([])
const offMap = ref<OffMapPlace[]>([])
const loading = ref(true)
const error = ref('')
const show = ref<'all' | 'place' | 'landmark'>('all')
const shown = computed(() => places.value.filter((p) => show.value === 'all' || p.kind === show.value))

const selected = ref<PlaceVideos | null>(null)
const selectedPin = computed(() => places.value.find((p) => p.id === selected.value?.id) ?? null)
const panelLoading = ref(false)
// Admin: the next click on the map puts the selected place there.
const placing = ref(false)
const adminNote = ref('')

const mapEl = ref<HTMLElement | null>(null)
const map = shallowRef<L.Map | null>(null)
let cluster: L.MarkerClusterGroup | null = null
const markers = new Map<number, L.CircleMarker>()

const COLORS = { place: '#1e88e5', landmark: '#e65100' }
const radius = (videos: number) => Math.min(6 + 2.4 * Math.sqrt(videos), 22)

function setupMap() {
  if (!mapEl.value) return
  const m = L.map(mapEl.value, { worldCopyJump: true, minZoom: 2, zoomControl: true }).setView([30, 15], 2)
  // OpenStreetMap's own map images (free, no key; their policy asks for the credit line).
  // Dark mode darkens them with a CSS filter (.map-dark).
  L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png', {
    maxZoom: 19,
    attribution: '&copy; <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener">OpenStreetMap</a> contributors',
  }).addTo(m)
  cluster = L.markerClusterGroup({
    showCoverageOnHover: false,
    maxClusterRadius: 45,
    disableClusteringAtZoom: 10,  // from city level on, every pin on its own
    spiderfyOnMaxZoom: true,
    iconCreateFunction: (c) => {
      // The number of videos in the group, not the number of places.
      const videos = c.getAllChildMarkers().reduce((n, mk) => n + ((mk.options as { videos?: number }).videos ?? 0), 0)
      const size = videos >= 100 ? 46 : videos >= 20 ? 38 : 30
      return L.divIcon({ html: `<span>${videos}</span>`, className: 'map-cluster', iconSize: [size, size] })
    },
  })
  m.addLayer(cluster)
  m.on('click', (e: L.LeafletMouseEvent) => {
    if (placing.value) void placeAt(e.latlng)
  })
  map.value = m
}

function drawPins() {
  if (!cluster) return
  cluster.clearLayers()
  markers.clear()
  for (const p of shown.value) {
    const mk = L.circleMarker([p.lat, p.lon], {
      radius: radius(p.videos),
      color: '#fff',
      weight: 1.5,
      fillColor: COLORS[p.kind],
      fillOpacity: 0.85,
      videos: p.videos,
    } as L.CircleMarkerOptions)
    // A text node, not HTML: topic names come from Gemini and members.
    const label = document.createElement('span')
    label.textContent = `${p.name} · ${p.videos} ${p.videos === 1 ? 'video' : 'videos'}`
    mk.bindTooltip(label, { direction: 'top' })
    mk.on('click', async () => {
      await select(p.id)
      // Narrow screens show the list under the map: bring it into view.
      if (window.innerWidth < 960) {
        await nextTick()
        document.querySelector('.map-panel')?.scrollIntoView({ block: 'start' })  // not smooth: the map taking focus cancels that
      }
    })
    markers.set(p.id, mk)
    cluster.addLayer(mk)
  }
  if (highlighted != null) highlight(highlighted)
}

async function load() {
  loading.value = true
  error.value = ''
  try {
    const r = await api.mapPlaces()
    places.value = r.places
    offMap.value = r.off_map ?? []
    drawPins()
  } catch (e) {
    error.value = (e as Error).message
  } finally {
    loading.value = false
  }
}

async function select(id: number, fly = false) {
  placing.value = false
  adminNote.value = ''
  panelLoading.value = true
  try {
    selected.value = await api.placeVideos(id)
    if (route.query.place !== selected.value.slug) {
      router.replace({ query: { ...route.query, place: selected.value.slug } })
    }
    highlight(id)
    const mk = markers.get(id)
    if (fly && mk && cluster) {
      // Zooms in until the pin is out of its group (or opens the group), then centres on it.
      cluster.zoomToShowLayer(mk, () => map.value?.panTo(mk.getLatLng()))
    }
  } catch (e) {
    error.value = (e as Error).message
  } finally {
    panelLoading.value = false
  }
}

// The selected place's pin: a dark ring and on top.
let highlighted: number | null = null
function highlight(id: number | null) {
  if (highlighted != null) markers.get(highlighted)?.setStyle({ color: '#fff', weight: 1.5 })
  highlighted = id
  const mk = id != null ? markers.get(id) : undefined
  if (mk) {
    mk.setStyle({ color: '#111', weight: 3 })
    if (map.value?.hasLayer(mk)) mk.bringToFront()
  }
}

function close() {
  highlight(null)
  selected.value = null
  placing.value = false
  const { place: _, ...rest } = route.query
  router.replace({ query: rest })
}

// "Find a place": every pinned place, plus (admins) the ones without a pin.
const findItems = computed(() =>
  [...places.value, ...offMap.value]
    .map((p) => ({ title: p.name, value: p.id, subtitle: `${p.videos} ${p.videos === 1 ? 'video' : 'videos'}` }))
    .sort((a, b) => a.title.localeCompare(b.title)),
)
const found = ref<number | null>(null)
watch(found, (id) => {
  if (id != null) {
    void select(id, true)
    void nextTick(() => (found.value = null))
  }
})

function videoLink(v: { id: string; t_s: number | null }) {
  return v.t_s != null ? `/videos/${v.id}?t=${Math.floor(v.t_s)}` : `/videos/${v.id}`
}

// ---- Admin -------------------------------------------------------------------------------

async function placeAt(latlng: L.LatLng) {
  if (!selected.value) return
  const id = selected.value.id
  const lon = ((((latlng.lng + 180) % 360) + 360) % 360) - 180  // the map repeats sideways
  placing.value = false
  try {
    await api.movePlace(id, latlng.lat, lon)
    adminNote.value = 'Pin placed.'
    await load()
  } catch (e) {
    adminNote.value = (e as Error).message
  }
}

async function takeOff() {
  if (!selected.value) return
  const ok = await askConfirm({
    title: `Take “${selected.value.name}” off the map?`,
    text: 'It stays off until you place it again.',
    confirmText: 'Take off',
    icon: 'mdi-map-marker-remove-outline',
  })
  if (!ok || !selected.value) return
  try {
    await api.removePlace(selected.value.id)
    adminNote.value = 'Taken off the map.'
    await load()
  } catch (e) {
    adminNote.value = (e as Error).message
  }
}

watch(placing, (on) => mapEl.value?.classList.toggle('placing', on))
watch(show, drawPins)
const isDark = computed(() => theme.global.current.value.dark)

onMounted(async () => {
  setupMap()
  await load()
  const slug = route.query.place as string | undefined
  const p = slug && [...places.value, ...offMap.value].find((x) => x.slug === slug)
  if (p) await select(p.id, true)
})

onBeforeUnmount(() => {
  map.value?.remove()
  map.value = null
})
</script>

<template>
  <h1 class="page-title mb-2">Map</h1>
  <p class="text-body-1 text-medium-emphasis mb-4" style="max-width: 760px">
    The places and landmarks the videos mention. Bigger pins have more videos; click one to see
    them, each opening at the moment the place comes up.
  </p>

  <div class="d-flex flex-wrap align-center ga-3 mb-3">
    <div class="d-flex ga-2">
      <v-chip
        v-for="o in [{ v: 'all', l: 'All' }, { v: 'place', l: 'Places' }, { v: 'landmark', l: 'Landmarks' }] as const"
        :key="o.v"
        :color="show === o.v ? 'primary' : undefined"
        :variant="show === o.v ? 'tonal' : 'outlined'"
        size="small"
        @click="show = o.v"
      >
        <span v-if="o.v !== 'all'" class="map-dot mr-1" :style="{ background: COLORS[o.v] }" />
        {{ o.l }}
      </v-chip>
    </div>
    <v-autocomplete
      v-model="found"
      :items="findItems"
      label="Find a place"
      prepend-inner-icon="mdi-magnify"
      variant="outlined"
      density="compact"
      hide-details
      clearable
      max-width="320"
      min-width="220"
    />
    <span v-if="!loading" class="text-body-2 text-medium-emphasis">{{ shown.length.toLocaleString() }} on the map</span>
  </div>

  <v-alert v-if="error" type="error" variant="tonal" class="mb-3">{{ error }}</v-alert>

  <div class="map-layout">
    <!-- The dark class goes on the wrapper: Vue must not touch the classes Leaflet sets on the map. -->
    <div class="map-wrap" :class="{ 'map-dark': isDark }">
      <div ref="mapEl" class="map" />
      <v-progress-linear v-if="loading" indeterminate color="primary" class="map-loading" />
      <div v-if="placing" class="map-hint">Click on the map where "{{ selected?.name }}" is</div>
    </div>

    <v-card v-if="selected || panelLoading" variant="flat" border class="map-panel">
      <v-progress-linear v-if="panelLoading" indeterminate color="primary" />
      <template v-if="selected">
        <div class="d-flex align-start pa-4 pb-2">
          <div class="flex-grow-1">
            <div class="text-overline text-medium-emphasis" style="line-height: 1.4">
              {{ selected.kind === 'landmark' ? 'Landmark' : 'Place' }}
            </div>
            <h2 class="text-h6 font-weight-bold">{{ selected.name }}</h2>
            <div class="text-body-2 text-medium-emphasis">
              {{ selected.videos.length }} {{ selected.videos.length === 1 ? 'video' : 'videos' }}
            </div>
          </div>
          <v-btn icon="mdi-close" variant="text" size="small" aria-label="Close" @click="close" />
        </div>

        <v-list density="compact" class="map-videos py-0">
          <v-list-item v-for="v in selected.videos" :key="v.id" :to="videoLink(v)" class="py-2">
            <template #prepend>
              <div class="map-thumb mr-3">
                <img v-if="v.thumbnail_url" :src="v.thumbnail_url" alt="" loading="lazy" />
                <span v-if="v.t_s != null" class="map-time">{{ formatTime(v.t_s) }}</span>
              </div>
            </template>
            <v-list-item-title class="map-video-title">{{ v.title }}</v-list-item-title>
            <v-list-item-subtitle v-if="v.series_name">
              {{ v.series_name }}<template v-if="v.episode"> · episode {{ v.episode }}</template>
            </v-list-item-subtitle>
          </v-list-item>
        </v-list>

        <div class="pa-4 pt-2 d-flex flex-wrap ga-2 align-center">
          <v-btn :to="`/?tag=${selected.slug}`" variant="tonal" size="small" prepend-icon="mdi-view-grid-outline">
            Open as topic
          </v-btn>
          <template v-if="isAdmin">
            <v-btn
              size="small" variant="text" :color="placing ? 'primary' : undefined"
              :prepend-icon="selectedPin ? 'mdi-map-marker-right-outline' : 'mdi-map-marker-plus-outline'"
              @click="placing = !placing"
            >
              {{ placing ? 'Cancel' : selectedPin ? 'Move pin' : 'Place on map' }}
            </v-btn>
            <v-btn v-if="selectedPin" size="small" variant="text" prepend-icon="mdi-map-marker-remove-outline" @click="takeOff">
              Take off map
            </v-btn>
          </template>
          <span v-if="adminNote" class="text-body-2 text-medium-emphasis">{{ adminNote }}</span>
        </div>
      </template>
    </v-card>
  </div>

  <!-- Admin: places without a pin, to put on the map by hand -->
  <v-expansion-panels v-if="isAdmin && offMap.length" variant="accordion" class="mt-4">
    <v-expansion-panel elevation="0" class="border">
      <v-expansion-panel-title>
        Not on the map ({{ offMap.length }})
        <span class="text-body-2 text-medium-emphasis ml-2">Not on Earth, too vague, or not looked up yet</span>
      </v-expansion-panel-title>
      <v-expansion-panel-text>
        <div class="d-flex flex-wrap ga-2">
          <v-chip v-for="p in offMap" :key="p.id" size="small" variant="outlined" @click="select(p.id)">
            {{ p.name }}<span class="text-medium-emphasis ml-1">{{ p.videos }}</span>
            <span v-if="!p.checked" class="text-medium-emphasis ml-1">· pending</span>
          </v-chip>
        </div>
        <p class="text-body-2 text-medium-emphasis mt-3 mb-0">
          Click one, then "Place on map" and click where it is.
        </p>
      </v-expansion-panel-text>
    </v-expansion-panel>
  </v-expansion-panels>
</template>

<style scoped>
.map-layout {
  display: flex;
  gap: 16px;
  align-items: stretch;
}
.map-wrap {
  position: relative;
  flex: 1 1 auto;
  min-width: 0;
}
.map {
  height: min(72vh, 720px);
  min-height: 380px;
  border-radius: 6px;
  border: 1px solid rgba(var(--v-border-color), var(--v-border-opacity));
  z-index: 0;  /* below the app bar and menus */
}
.map-dark :deep(.leaflet-tile-pane) {
  filter: invert(1) hue-rotate(180deg) brightness(0.9) contrast(0.9);
}
.map-dark .map {
  background: #1b1b1b;
}
.map.placing {
  cursor: crosshair;
}
.map-loading {
  position: absolute;
  top: 0;
  left: 0;
  right: 0;
  z-index: 500;
}
.map-hint {
  position: absolute;
  top: 12px;
  left: 50%;
  transform: translateX(-50%);
  z-index: 500;
  background: rgb(var(--v-theme-primary));
  color: rgb(var(--v-theme-on-primary));
  padding: 6px 14px;
  border-radius: 16px;
  font-size: 0.875rem;
}
.map-panel {
  flex: 0 0 380px;
  max-height: min(72vh, 720px);
  display: flex;
  flex-direction: column;
}
.map-videos {
  overflow-y: auto;
  flex: 1 1 auto;
}
.map-thumb {
  position: relative;
  width: 112px;
  aspect-ratio: 16 / 9;
  border-radius: 4px;
  overflow: hidden;
  background: rgba(var(--v-theme-on-surface), 0.08);
  flex-shrink: 0;
}
.map-thumb img {
  width: 100%;
  height: 100%;
  object-fit: cover;
  display: block;
}
.map-time {
  position: absolute;
  right: 4px;
  bottom: 4px;
  background: rgba(0, 0, 0, 0.78);
  color: #fff;
  font-size: 0.7rem;
  line-height: 1;
  padding: 3px 4px;
  border-radius: 3px;
}
.map-video-title {
  white-space: normal;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
  font-weight: 600;
}
.map-dot {
  display: inline-block;
  width: 9px;
  height: 9px;
  border-radius: 50%;
}
:deep(.map-cluster) {
  background: rgba(var(--v-theme-primary), 0.85);
  color: rgb(var(--v-theme-on-primary));
  border: 2px solid #fff;
  border-radius: 50%;
  display: flex;
  align-items: center;
  justify-content: center;
  font-weight: 700;
  font-size: 0.8rem;
  box-shadow: 0 1px 4px rgba(0, 0, 0, 0.3);
}
@media (max-width: 960px) {
  .map-layout {
    flex-direction: column;
  }
  .map {
    height: 60vh;
  }
  .map-panel {
    flex-basis: auto;
    max-height: none;
  }
}
</style>
