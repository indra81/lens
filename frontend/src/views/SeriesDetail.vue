<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { api, formatTime, type SeriesDetail } from '../api'
import { loadProgress, progressOf, progressShare } from '../progress'

const props = defineProps<{ id: string }>()
const series = ref<SeriesDetail | null>(null)
const error = ref('')

const totalDuration = computed(() => series.value?.episodes.reduce((sum, e) => sum + (e.duration_s ?? 0), 0) ?? 0)

onMounted(async () => {
  loadProgress()
  try {
    series.value = await api.series(props.id)
  } catch (e) {
    error.value = String(e)
  }
})
</script>

<template>
  <v-alert v-if="error" type="error" variant="tonal">{{ error }}</v-alert>
  <v-skeleton-loader v-else-if="!series" type="heading, list-item-avatar-two-line@4" />
  <template v-else>
    <v-btn to="/series" variant="text" prepend-icon="mdi-arrow-left" class="mb-2 px-1">All series</v-btn>
    <h1 class="text-h5 content-title mb-1">{{ series.name }}</h1>
    <p class="text-body-2 text-medium-emphasis mb-4">
      {{ series.episodes.length }} {{ series.episodes.length === 1 ? 'video' : 'videos' }}
      <template v-if="totalDuration"> · {{ formatTime(totalDuration) }}</template>
    </p>
    <p v-if="series.description" class="mb-4">{{ series.description }}</p>

    <v-btn
      v-if="series.episodes.length"
      :to="`/videos/${series.episodes[0].id}`"
      color="primary"
      prepend-icon="mdi-play"
      class="mb-4"
    >
      Play from the start
    </v-btn>

    <v-card variant="flat" border>
      <v-list lines="three" class="py-0">
        <template v-for="(e, i) in series.episodes" :key="e.id">
          <v-divider v-if="i" />
          <v-list-item :to="`/videos/${e.id}`" class="py-3">
            <template #prepend>
              <div class="ep-number text-h6 text-medium-emphasis mr-3">{{ e.episode ?? i + 1 }}</div>
              <v-img :src="e.thumbnail_url ?? undefined" width="160" aspect-ratio="16/9" cover class="rounded mr-4 bg-surface-variant">
                <v-chip v-if="progressOf(e.id)?.watched" class="watched" size="x-small" variant="flat" color="black" prepend-icon="mdi-check">
                  Watched
                </v-chip>
                <v-chip v-if="e.duration_s" class="badge" size="x-small" variant="flat" color="black">
                  {{ formatTime(e.duration_s) }}
                </v-chip>
                <div v-if="progressShare(e.id) > 0" class="watch-track">
                  <div class="watch-fill" :style="{ width: `${Math.max(progressShare(e.id) * 100, 2)}%` }" />
                </div>
              </v-img>
            </template>
            <v-list-item-title class="text-wrap font-weight-medium">{{ e.title || 'Untitled' }}</v-list-item-title>
            <v-list-item-subtitle v-if="e.summary">{{ e.summary }}</v-list-item-subtitle>
          </v-list-item>
        </template>
      </v-list>
    </v-card>
  </template>
</template>
