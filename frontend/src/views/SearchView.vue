<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { api, formatTime, type SearchHit, type SearchResults, type SemanticHit, type VideoHit } from '../api'
import ThumbCard from '../components/ThumbCard.vue'

const route = useRoute()
const q = computed(() => (route.query.q as string) || '')
const videos = ref<VideoHit[]>([])
const moments = ref<SearchHit[]>([])
const loading = ref(true)
const error = ref('')
const showAllVideos = ref(false)
// Found by meaning: loaded separately, so the word matches show without waiting for it.
const related = ref<SemanticHit[]>([])
const relatedLoading = ref(true)
const relatedFailed = ref(false)

const VIDEOS_SHOWN = 8
const shownVideos = computed(() => (showAllVideos.value ? videos.value : videos.value.slice(0, VIDEOS_SHOWN)))

const KIND: Record<string, { label: string; icon: string; color: string }> = {
  speech: { label: 'Said', icon: 'mdi-microphone-outline', color: 'primary' },
  screen_text: { label: 'On screen', icon: 'mdi-text-box-outline', color: 'info' },
  visual: { label: 'Shown', icon: 'mdi-image-outline', color: 'teal' },
  note: { label: 'Note', icon: 'mdi-note-text-outline', color: 'secondary' },
}
const RELATED_KIND: Record<string, { label: string; icon: string; color: string }> = {
  transcript: KIND.speech,
  frame: KIND.visual,
  summary: { label: 'Summary', icon: 'mdi-text-short', color: 'deep-purple' },
  note: KIND.note,
}

/** How close a hit is, in words: raw similarities (0.6–0.8 for useful hits with this model)
 *  mean little to people, and a percentage would suggest more precision than there is. */
const match = (s: number) => (s >= 0.7 ? 'Strong match' : s >= 0.65 ? 'Good match' : 'Related')

async function loadRelated(query: string) {
  relatedLoading.value = true
  relatedFailed.value = false
  try {
    const hits = await api.semanticSearch(query)
    if (query === q.value) related.value = hits
  } catch {
    if (query === q.value) {
      related.value = []
      relatedFailed.value = true
    }
  } finally {
    if (query === q.value) relatedLoading.value = false
  }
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

const topics = ref<SearchResults['topics']>([])

// Also re-runs when a new search is made from the top bar while this page is open.
watch(
  q,
  async (query) => {
    loading.value = true
    error.value = ''
    showAllVideos.value = false
    loadRelated(query)
    try {
      const result = await api.search(query)
      videos.value = result.videos
      moments.value = result.moments
      topics.value = result.topics ?? []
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
  <h1 class="page-title mb-6">Results for “{{ q }}”</h1>
  <v-alert v-if="error" type="error" variant="tonal">{{ error }}</v-alert>
  <v-skeleton-loader v-else-if="loading" type="list-item-three-line@4" />
  <v-alert v-else-if="!videos.length && !moments.length && !topics.length && !relatedLoading && !related.length" type="info" variant="tonal">
    Nothing found.
  </v-alert>

  <template v-else>
    <div v-if="topics.length" class="d-flex flex-wrap align-center ga-2 mb-6">
      <span class="text-body-2 text-medium-emphasis mr-1">Topics:</span>
      <v-chip
        v-for="t in topics"
        :key="t.id"
        :to="{ path: '/', query: { tag: t.slug } }"
        size="small"
        variant="tonal"
        color="primary"
        :title="t.by_name ? undefined : `Found by a word people also use for ${t.name}`"
      >
        {{ t.name }}<span class="text-medium-emphasis ml-1">{{ t.video_count }}</span>
      </v-chip>
    </div>
    <section v-if="videos.length" class="mb-6">
      <h2 class="section-title mt-0">
        Videos <span class="text-medium-emphasis ml-2">{{ videos.length }}</span>
      </h2>
      <v-row dense>
        <v-col v-for="v in shownVideos" :key="v.video_id" cols="12" sm="6" md="4" lg="3">
          <ThumbCard
            :to="`/videos/${v.video_id}`"
            :thumbnail="v.thumbnail_url"
            :video-id="v.video_id"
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
      <h2 class="section-title mt-0">
        Moments <span class="text-medium-emphasis ml-2">{{ moments.length }}</span>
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

    <section class="mt-6">
      <h2 class="section-title mt-0">
        Related by meaning <span v-if="related.length" class="text-medium-emphasis ml-2">{{ related.length }}</span>
      </h2>
      <p class="text-body-2 text-medium-emphasis mt-n2 mb-4">
        Moments about the same thing, even when they use other words.
      </p>
      <v-skeleton-loader v-if="relatedLoading" type="list-item-avatar-two-line@3" />
      <v-alert v-else-if="relatedFailed" type="warning" variant="tonal" density="compact">
        Search by meaning is not available right now.
      </v-alert>
      <p v-else-if="!related.length" class="text-body-2 text-medium-emphasis">No closely related moments.</p>
      <v-card v-for="(h, i) in related" v-else :key="`r${i}`" variant="flat" border class="mb-3"
        :to="{ path: `/videos/${h.video_id}`, query: h.t_s != null ? { t: Math.floor(h.t_s) } : {} }">
        <div class="d-flex ga-3 pa-3">
          <div class="related-thumb bg-surface-variant flex-shrink-0">
            <v-img v-if="h.thumbnail_url" :src="h.thumbnail_url" aspect-ratio="16/9" cover />
          </div>
          <div style="min-width: 0">
            <div class="d-flex align-center flex-wrap ga-2 mb-1">
              <v-chip :color="RELATED_KIND[h.kind]?.color" :prepend-icon="RELATED_KIND[h.kind]?.icon" variant="tonal" size="x-small">
                {{ RELATED_KIND[h.kind]?.label ?? h.kind }}
              </v-chip>
              <span class="text-subtitle-2">{{ h.title || 'Untitled' }}</span>
              <v-chip v-if="h.t_s != null" size="x-small" variant="outlined" prepend-icon="mdi-play">{{ formatTime(h.t_s) }}</v-chip>
              <span class="text-caption text-medium-emphasis" :title="`Similarity ${h.similarity}`">{{ match(h.similarity) }}</span>
            </div>
            <!-- Plain text interpolation: Vue escapes it (snippets can come from notes). -->
            <p class="text-body-2 mb-0 clamp-2">{{ h.snippet }}</p>
          </div>
        </div>
      </v-card>
    </section>
  </template>

</template>

<style scoped>
.related-thumb { width: 120px; aspect-ratio: 16 / 9; }
@media (max-width: 600px) { .related-thumb { width: 88px; } }
</style>
