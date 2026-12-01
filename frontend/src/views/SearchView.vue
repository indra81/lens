<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import { api, formatTime, type SearchHit } from '../api'

const route = useRoute()
const q = (route.query.q as string) || ''
const hits = ref<SearchHit[]>([])
const loading = ref(true)
const error = ref('')

const KIND_LABEL: Record<string, string> = {
  speech: 'Said',
  screen_text: 'On screen',
  visual: 'Shown',
  note: 'Note',
}

/** Escapes everything, then turns the server's ⟦ ⟧ match markers into <mark>. */
function highlight(snippet: string): string {
  const escaped = snippet
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
  return escaped.replace(/⟦/g, '<mark>').replace(/⟧/g, '</mark>')
}

onMounted(async () => {
  try {
    hits.value = await api.search(q)
  } catch (e) {
    error.value = String(e)
  } finally {
    loading.value = false
  }
})
</script>

<template>
  <h1>Results for “{{ q }}”</h1>
  <p v-if="error" class="error">{{ error }}</p>
  <p v-else-if="loading" class="muted">Searching…</p>
  <p v-else-if="!hits.length" class="muted">Nothing found.</p>
  <ul class="hits">
    <li v-for="(h, i) in hits" :key="i">
      <RouterLink :to="{ path: `/videos/${h.video_id}`, query: h.t_s != null ? { t: Math.floor(h.t_s) } : {} }">
        <span class="kind">{{ KIND_LABEL[h.kind] ?? h.kind }}</span>
        <strong>{{ h.title }}</strong>
        <span v-if="h.t_s != null" class="time">{{ formatTime(h.t_s) }}</span>
      </RouterLink>
      <p class="snippet" v-html="highlight(h.snippet)" />
    </li>
  </ul>
</template>
