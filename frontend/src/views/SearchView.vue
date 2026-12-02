<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { api, formatTime, type SearchHit, type VideoHit } from '../api'
import ThumbCard from '../components/ThumbCard.vue'

const route = useRoute()
const q = computed(() => (route.query.q as string) || '')
const videos = ref<VideoHit[]>([])
const moments = ref<SearchHit[]>([])
const loading = ref(true)
const error = ref('')
const showAllVideos = ref(false)

const VIDEOS_SHOWN = 8
const shownVideos = computed(() => (showAllVideos.value ? videos.value : videos.value.slice(0, VIDEOS_SHOWN)))

const KIND: Record<string, { label: string; icon: string; color: string }> = {
  speech: { label: 'Said', icon: 'mdi-microphone-outline', color: 'primary' },
  screen_text: { label: 'On screen', icon: 'mdi-text-box-outline', color: 'info' },
  visual: { label: 'Shown', icon: 'mdi-image-outline', color: 'teal' },
  note: { label: 'Note', icon: 'mdi-note-text-outline', color: 'secondary' },
}

/** Escapes everything, then turns the server's ⟦ ⟧ match markers into <mark>.
 *  Snippets include member-written notes, so never render them unescaped. */
function highlight(snippet: string): string {
  const escaped = snippet
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
  return escaped.replace(/⟦/g, '<mark>').replace(/⟧/g, '</mark>')
}

// Also re-runs when a new search is made from the top bar while this page is open.
watch(
  q,
  async (query) => {
    loading.value = true
    error.value = ''
    showAllVideos.value = false
    try {
      const result = await api.search(query)
      videos.value = result.videos
      moments.value = result.moments
    } catch (e) {
      error.value = String(e)
    } finally {
      loading.value = false
    }
  },
  { immediate: true },
)
</script>

<template>
  <h1 class="text-h5 mb-4">Results for “{{ q }}”</h1>
  <v-alert v-if="error" type="error" variant="tonal">{{ error }}</v-alert>
  <v-skeleton-loader v-else-if="loading" type="list-item-three-line@4" />
  <v-alert v-else-if="!videos.length && !moments.length" type="info" variant="tonal">Nothing found.</v-alert>

  <template v-else>
    <section v-if="videos.length" class="mb-6">
      <h2 class="text-subtitle-1 font-weight-medium mb-2">
        Videos <span class="text-medium-emphasis">{{ videos.length }}</span>
      </h2>
      <v-row dense>
        <v-col v-for="v in shownVideos" :key="v.video_id" cols="12" sm="6" md="4" lg="3">
          <ThumbCard
            :to="`/videos/${v.video_id}`"
            :thumbnail="v.thumbnail_url"
            :title="v.title || 'Untitled'"
            :overline="v.series_name"
            :badge="v.duration_s ? formatTime(v.duration_s) : null"
          >
            <p v-if="v.snippet" class="text-caption text-medium-emphasis clamp-4 mt-1 mb-0" v-html="highlight(v.snippet)" />
          </ThumbCard>
        </v-col>
      </v-row>
      <v-btn v-if="videos.length > VIDEOS_SHOWN && !showAllVideos" variant="text" class="mt-1" @click="showAllVideos = true">
        Show all {{ videos.length }} videos
      </v-btn>
    </section>

    <section v-if="moments.length">
      <h2 class="text-subtitle-1 font-weight-medium mb-2">
        Moments <span class="text-medium-emphasis">{{ moments.length }}</span>
      </h2>
      <v-card v-for="(h, i) in moments" :key="i" variant="flat" border class="mb-3"
        :to="{ path: `/videos/${h.video_id}`, query: h.t_s != null ? { t: Math.floor(h.t_s) } : {} }">
        <v-card-text>
          <div class="d-flex align-center flex-wrap ga-2 mb-2">
            <v-chip :color="KIND[h.kind]?.color" :prepend-icon="KIND[h.kind]?.icon" variant="tonal" size="x-small">
              {{ KIND[h.kind]?.label ?? h.kind }}
            </v-chip>
            <span class="text-subtitle-2">{{ h.title }}</span>
            <v-chip v-if="h.t_s != null" size="x-small" variant="outlined" prepend-icon="mdi-play">{{ formatTime(h.t_s) }}</v-chip>
          </div>
          <p class="text-body-2 mb-0" v-html="highlight(h.snippet)" />
        </v-card-text>
      </v-card>
    </section>
  </template>
</template>
