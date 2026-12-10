<script setup lang="ts">
/** A clickable 16:9 thumbnail card, used for videos and series. With videoId: the member's red
 *  progress bar along the bottom, and "Watched" once seen to the end. */
import { computed, onMounted } from 'vue'
import { loadProgress, progressOf, progressShare } from '../progress'

const props = defineProps<{
  to: string
  thumbnail: string | null | undefined
  title: string
  overline?: string | null
  badge?: string | null
  badgeIcon?: string
  videoId?: string
}>()

onMounted(() => props.videoId && loadProgress())
const share = computed(() => (props.videoId ? progressShare(props.videoId) : 0))
const watched = computed(() => !!props.videoId && !!progressOf(props.videoId)?.watched)
</script>

<template>
  <v-card :to="to" class="thumb-card h-100" variant="flat" border>
    <v-img :src="thumbnail ?? undefined" aspect-ratio="16/9" cover class="bg-surface-variant">
      <template #placeholder>
        <div class="d-flex align-center justify-center fill-height">
          <v-icon icon="mdi-movie-open-outline" size="40" color="medium-emphasis" />
        </div>
      </template>
      <template #error>
        <div class="d-flex align-center justify-center fill-height">
          <v-icon icon="mdi-movie-open-outline" size="40" color="medium-emphasis" />
        </div>
      </template>
      <v-chip v-if="watched" class="watched" size="x-small" variant="flat" color="black" prepend-icon="mdi-check">
        Watched
      </v-chip>
      <v-chip v-if="badge" class="badge" size="x-small" variant="flat" color="black" :prepend-icon="badgeIcon">
        {{ badge }}
      </v-chip>
      <div v-if="share > 0" class="watch-track" :title="watched ? 'Watched' : `${Math.round(share * 100)}% watched`">
        <div class="watch-fill" :style="{ width: `${Math.max(share * 100, 2)}%` }" />
      </div>
    </v-img>
    <v-card-text class="pa-3">
      <div v-if="overline" class="text-caption text-primary text-truncate mb-1">{{ overline }}</div>
      <div class="text-subtitle-2 title-clamp">{{ title || 'Untitled' }}</div>
      <slot />
    </v-card-text>
  </v-card>
</template>
