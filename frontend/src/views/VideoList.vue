<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import { api, formatTime, type VideoSummary } from '../api'

const route = useRoute()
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
  <h1 v-if="tag">Tag: {{ tag }} <RouterLink to="/" class="small">clear</RouterLink></h1>
  <h1 v-else>Videos</h1>
  <p v-if="error" class="error">{{ error }}</p>
  <p v-else-if="!loading && !videos.length" class="muted">No analysed videos yet.</p>

  <div class="grid">
    <RouterLink v-for="v in videos" :key="v.id" :to="`/videos/${v.id}`" class="card">
      <div class="thumb">
        <img v-if="v.thumbnail_url" :src="v.thumbnail_url" alt="" loading="lazy" />
        <span v-if="v.duration_s" class="duration">{{ formatTime(v.duration_s) }}</span>
      </div>
      <div class="card-body">
        <strong>{{ v.title || 'Untitled' }}</strong>
        <div class="tags">
          <span v-for="t in v.tags.slice(0, 5)" :key="t.id" class="tag">{{ t.name }}</span>
        </div>
      </div>
    </RouterLink>
  </div>

  <button v-if="videos.length < total" class="more" :disabled="loading" @click="load(true)">
    {{ loading ? 'Loading…' : `Show more (${total - videos.length} left)` }}
  </button>
</template>
