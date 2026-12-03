<script setup lang="ts">
/** Every song heard in the videos, with album art and links to the moments it plays. */
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api, formatTime, type Song } from '../api'

const route = useRoute()
const router = useRouter()

const songs = ref<Song[]>([])
const loading = ref(true)
const error = ref('')
const q = ref((route.query.q as string) || '')
const sort = ref<'used' | 'artist' | 'title'>('used')
const expanded = ref(new Set<string>())   // songs showing all their videos

const SORTS = [
  { title: 'Most used', value: 'used' },
  { title: 'Artist A–Z', value: 'artist' },
  { title: 'Title A–Z', value: 'title' },
]
const VIDEOS_SHOWN = 3

const key = (s: Song) => `${s.title}|${s.artist ?? ''}`
const artists = computed(() => new Set(songs.value.map((s) => s.artist?.toLowerCase()).filter(Boolean)).size)

const shown = computed(() => {
  const needle = q.value.trim().toLowerCase()
  const list = needle
    ? songs.value.filter((s) =>
        [s.title, s.artist, s.album, ...s.videos.map((v) => v.title)].some((x) => x?.toLowerCase().includes(needle)),
      )
    : [...songs.value]
  const byText = (a: string | null, b: string | null) => (a ?? '~').localeCompare(b ?? '~', undefined, { sensitivity: 'base' })
  if (sort.value === 'artist') list.sort((a, b) => byText(a.artist, b.artist) || byText(a.title, b.title))
  else if (sort.value === 'title') list.sort((a, b) => byText(a.title, b.title))
  return list   // 'used' keeps the server's order: most videos first
})

// Keep the search in the URL, so a filtered list can be shared or revisited.
watch(q, (v) => router.replace({ query: v.trim() ? { q: v.trim() } : {} }))

function toggle(s: Song) {
  const k = key(s)
  const next = new Set(expanded.value)
  if (next.has(k)) next.delete(k)
  else next.add(k)
  expanded.value = next
}

onMounted(async () => {
  try {
    songs.value = await api.music()
  } catch (e) {
    error.value = String(e)
  } finally {
    loading.value = false
  }
})
</script>

<template>
  <h1 class="page-title mb-2">Music</h1>
  <p class="text-body-1 text-medium-emphasis mb-6">
    Songs heard in the videos<template v-if="songs.length">: {{ songs.length }} songs by {{ artists }} artists</template>.
    Click a time to play the video from where the song starts.
  </p>

  <div class="d-flex flex-wrap align-center ga-3 mb-4">
    <v-text-field
      v-model="q"
      placeholder="Song, artist, album or video"
      prepend-inner-icon="mdi-magnify"
      density="compact"
      hide-details
      clearable
      max-width="360"
      min-width="240"
    />
    <v-select v-model="sort" :items="SORTS" density="compact" hide-details max-width="180" />
    <v-spacer />
    <span v-if="q && !loading" class="text-body-2 text-medium-emphasis">{{ shown.length }} of {{ songs.length }}</span>
  </div>

  <v-alert v-if="error" type="error" variant="tonal">{{ error }}</v-alert>
  <v-row v-else-if="loading" dense>
    <v-col v-for="i in 6" :key="i" cols="12" md="6" xl="4"><v-skeleton-loader type="list-item-avatar-three-line" /></v-col>
  </v-row>
  <v-alert v-else-if="!songs.length" type="info" variant="tonal">No music found yet. Songs appear as videos are analysed.</v-alert>
  <v-alert v-else-if="!shown.length" type="info" variant="tonal">No song matches “{{ q }}”.</v-alert>

  <v-row v-else dense>
    <v-col v-for="s in shown" :key="key(s)" cols="12" md="6" xl="4">
      <v-card variant="flat" border class="h-100 song">
        <div class="d-flex pa-3 ga-3">
          <v-avatar size="96" rounded="0" color="surface-variant" class="flex-shrink-0">
            <v-img v-if="s.cover_url" :src="s.cover_url" :alt="s.album ?? s.title" cover />
            <v-icon v-else icon="mdi-music" size="40" />
          </v-avatar>
          <div class="flex-grow-1" style="min-width: 0">
            <div class="text-subtitle-1 font-weight-bold clamp-2">{{ s.title }}</div>
            <a
              v-if="s.artist"
              class="text-body-2 text-primary artist"
              href="#"
              :title="`All songs by ${s.artist}`"
              @click.prevent="q = s.artist!"
            >{{ s.artist }}</a>
            <div v-else class="text-body-2 text-medium-emphasis">Unknown artist</div>
            <div v-if="s.album" class="text-caption text-medium-emphasis text-truncate">{{ s.album }}</div>
            <div class="d-flex align-center ga-1 mt-1">
              <v-chip size="x-small" variant="tonal" prepend-icon="mdi-play-box-multiple-outline">
                {{ s.videos.length }} {{ s.videos.length === 1 ? 'video' : 'videos' }}
              </v-chip>
              <v-btn
                v-if="s.musicbrainz_url"
                :href="s.musicbrainz_url"
                target="_blank"
                rel="noopener noreferrer"
                icon="mdi-open-in-new"
                size="x-small"
                variant="text"
                title="Album on MusicBrainz"
              />
            </div>
          </div>
        </div>
        <v-divider />
        <v-list density="compact" class="py-1 bg-transparent">
          <v-list-item
            v-for="v in expanded.has(key(s)) ? s.videos : s.videos.slice(0, VIDEOS_SHOWN)"
            :key="v.video_id"
            :to="`/videos/${v.video_id}`"
            class="px-3"
          >
            <template #prepend>
              <div class="thumb mr-3 bg-surface-variant">
                <v-img v-if="v.thumbnail_url" :src="v.thumbnail_url" aspect-ratio="16/9" cover />
              </div>
            </template>
            <v-list-item-title class="text-body-2 text-truncate">{{ v.title || 'Untitled' }}</v-list-item-title>
            <template #append>
              <div class="d-flex ga-1 ml-2">
                <v-chip
                  v-for="t in v.times"
                  :key="t"
                  :to="{ path: `/videos/${v.video_id}`, query: { t: Math.floor(t) } }"
                  size="x-small"
                  variant="tonal"
                  color="primary"
                  prepend-icon="mdi-play"
                  @click.stop
                >{{ formatTime(t) }}</v-chip>
              </div>
            </template>
          </v-list-item>
        </v-list>
        <v-btn
          v-if="s.videos.length > VIDEOS_SHOWN"
          variant="text"
          size="small"
          class="ml-1 mb-1"
          @click="toggle(s)"
        >
          {{ expanded.has(key(s)) ? 'Show fewer' : `Show all ${s.videos.length} videos` }}
        </v-btn>
      </v-card>
    </v-col>
  </v-row>
</template>

<style scoped>
.artist:hover { text-decoration: underline; }
.thumb { width: 64px; aspect-ratio: 16 / 9; flex-shrink: 0; }
</style>
