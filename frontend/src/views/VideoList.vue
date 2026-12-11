<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api, formatDay, formatTime, type VideoSummary } from '../api'
import ThumbCard from '../components/ThumbCard.vue'

const route = useRoute()
const router = useRouter()
const query = ref('')

function search() {
  if (query.value.trim().length >= 2) router.push({ path: '/search', query: { q: query.value.trim() } })
}
const tag = (route.query.tag as string) || undefined
const videos = ref<VideoSummary[]>([])
const total = ref(0)
const loading = ref(false)
const error = ref('')

async function load(more = false) {
  loading.value = true
  error.value = ''
  try {
    const res = await api.videos({ tag, offset: more ? videos.value.length : 0 })
    videos.value = more ? [...videos.value, ...res.items] : res.items
    total.value = res.total
  } catch (e) {
    error.value = String(e)
  } finally {
    loading.value = false
  }
}

onMounted(() => load())
</script>

<template>
  <v-sheet v-if="!tag" class="hero px-6 px-md-12 py-10 py-md-14 mb-8" theme="dark">
    <v-icon icon="mdi-aperture" size="320" class="hero-mark" />
    <div class="text-overline text-primary mb-2">Video study library</div>
    <h1 class="hero-title text-h4 text-md-h3 mb-4">Connecting dots...</h1>
    <p class="text-body-1 mb-6" style="max-width: 560px; opacity: 0.85">
      Search what is said, shown on screen or written in notes across
      {{ total ? total.toLocaleString() : 'all' }} videos.
    </p>
    <v-text-field
      v-model="query"
      class="hero-search"
      placeholder="Try a video title, name, a place or a keyword…"
      prepend-inner-icon="mdi-magnify"
      variant="solo"
      density="comfortable"
      bg-color="white"
      base-color="black"
      color="black"
      single-line
      @keydown.enter="search"
    >
      <template #append-inner>
        <v-btn color="primary" variant="flat" @click="search">Search</v-btn>
      </template>
    </v-text-field>
  </v-sheet>

  <div class="d-flex align-end flex-wrap ga-2 mb-5">
    <h1 class="page-title">{{ tag ? 'Videos' : 'Latest videos' }}</h1>
    <v-chip v-if="tag" closable color="primary" prepend-icon="mdi-tag-outline" class="mb-2" @click:close="$router.push('/')">
      {{ tag }}
    </v-chip>
    <v-spacer />
    <span v-if="total" class="text-body-2 text-medium-emphasis mb-2">{{ total.toLocaleString() }} videos</span>
  </div>

  <v-alert v-if="error" type="error" variant="tonal" class="mb-4">{{ error }}</v-alert>
  <v-alert v-else-if="!loading && !videos.length" type="info" variant="tonal">No analysed videos yet.</v-alert>

  <v-row dense>
    <template v-if="loading && !videos.length">
      <v-col v-for="i in 8" :key="i" cols="12" sm="6" md="4" lg="3">
        <v-skeleton-loader type="image, list-item-two-line" />
      </v-col>
    </template>
    <v-col v-for="v in videos" :key="v.id" cols="12" sm="6" md="4" lg="3">
      <ThumbCard
        :to="`/videos/${v.id}`"
        :thumbnail="v.thumbnail_url"
        :video-id="v.id"
        :title="v.title"
        :overline="v.series_name ? `${v.series_name}${v.episode ? ` · Ep ${v.episode}` : ''}` : null"
        :badge="v.duration_s ? formatTime(v.duration_s) : null"
      >
        <div v-if="v.uploaded_on" class="text-caption text-medium-emphasis">{{ formatDay(v.uploaded_on) }}</div>
        <div v-if="v.tags.length" class="d-flex flex-wrap ga-1 mt-2">
          <v-chip v-for="t in v.tags.slice(0, 4)" :key="t.id" size="x-small" variant="tonal">{{ t.name }}</v-chip>
        </div>
      </ThumbCard>
    </v-col>
  </v-row>

  <div v-if="videos.length < total" class="text-center my-6">
    <v-btn :loading="loading" variant="tonal" color="primary" prepend-icon="mdi-chevron-down" @click="load(true)">
      Show more ({{ total - videos.length }} left)
    </v-btn>
  </div>
</template>
