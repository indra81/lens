<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { api, formatTime, type SeriesSummary } from '../api'
import ThumbCard from '../components/ThumbCard.vue'

const series = ref<SeriesSummary[]>([])
const loading = ref(true)
const error = ref('')
const filter = ref('')

const shown = computed(() => {
  const f = filter.value.trim().toLowerCase()
  return f ? series.value.filter((s) => s.name.toLowerCase().includes(f)) : series.value
})

onMounted(async () => {
  try {
    series.value = await api.seriesList()
  } catch (e) {
    error.value = String(e)
  } finally {
    loading.value = false
  }
})
</script>

<template>
  <div class="d-flex align-center flex-wrap ga-3 mb-4">
    <h1 class="page-title">Series</h1>
    <span v-if="series.length" class="text-body-2 text-medium-emphasis">{{ series.length }}</span>
    <v-spacer />
    <v-text-field v-model="filter" placeholder="Filter series" prepend-inner-icon="mdi-filter-outline" max-width="280" clearable />
  </div>

  <v-alert v-if="error" type="error" variant="tonal">{{ error }}</v-alert>
  <v-alert v-else-if="!loading && !series.length" type="info" variant="tonal">
    No series yet. Videos in a Drive sub folder become a series.
  </v-alert>

  <v-row dense>
    <template v-if="loading">
      <v-col v-for="i in 8" :key="i" cols="12" sm="6" md="4" lg="3"><v-skeleton-loader type="image, list-item" /></v-col>
    </template>
    <v-col v-for="s in shown" :key="s.id" cols="12" sm="6" md="4" lg="3">
      <ThumbCard
        :to="`/series/${s.id}`"
        :thumbnail="s.thumbnail_url"
        :title="s.name"
        :badge="`${s.episode_count} ${s.episode_count === 1 ? 'video' : 'videos'}`"
        badge-icon="mdi-playlist-play"
      >
        <div v-if="s.total_duration_s" class="text-caption text-medium-emphasis mt-1">
          {{ formatTime(s.total_duration_s) }} in total
        </div>
      </ThumbCard>
    </v-col>
  </v-row>
</template>
