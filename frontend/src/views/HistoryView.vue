<script setup lang="ts">
/** My history: the videos this member opened, latest first and grouped by day, with how far they
 *  got and the translation they had on. Only their own (the server reads it from the sign-in). */
import { computed, onMounted, ref } from 'vue'
import { api, formatTime, type HistoryItem } from '../api'
import { clearProgress } from '../progress'

const items = ref<HistoryItem[]>([])
const loading = ref(true)
const error = ref('')
const filter = ref('')
const notice = ref('')

onMounted(async () => {
  try {
    items.value = await api.myHistory()
  } catch (e) {
    error.value = String(e)
  } finally {
    loading.value = false
  }
})

const dayFormat = new Intl.DateTimeFormat(undefined, { weekday: 'long', day: 'numeric', month: 'long', year: 'numeric' })
const timeFormat = new Intl.DateTimeFormat(undefined, { timeStyle: 'short' })
function dayLabel(iso: string) {
  const d = new Date(iso)
  const today = new Date()
  const yesterday = new Date(today)
  yesterday.setDate(today.getDate() - 1)
  if (d.toDateString() === today.toDateString()) return 'Today'
  if (d.toDateString() === yesterday.toDateString()) return 'Yesterday'
  return dayFormat.format(d)
}

const groups = computed(() => {
  const needle = filter.value.trim().toLowerCase()
  const out: { day: string; items: HistoryItem[] }[] = []
  for (const it of items.value) {
    if (needle && !it.title.toLowerCase().includes(needle)) continue
    const day = dayLabel(it.updated_at)
    if (out.at(-1)?.day !== day) out.push({ day, items: [] })
    out.at(-1)!.items.push(it)
  }
  return out
})

const languages = new Intl.DisplayNames(['en'], { type: 'language' })
const langLabel = (it: HistoryItem) =>
  it.lang ? `${languages.of(it.lang) ?? it.lang} translation${it.dubbed ? ' (spoken)' : ''}` : 'Original'
const share = (it: HistoryItem) => (it.watched ? 100 : Math.min(100, (100 * it.position_s) / it.duration_s))

// Continue where they were, with the same translation on; a watched video starts over.
function link(it: HistoryItem) {
  const q = new URLSearchParams()
  if (!it.watched) q.set('t', String(Math.floor(it.position_s)))
  if (it.lang) q.set('lang', it.lang)
  const s = q.toString()
  return `/videos/${it.video_id}${s ? `?${s}` : ''}`
}

async function remove(it: HistoryItem) {
  await clearProgress(it.video_id)
  items.value = items.value.filter((x) => x.video_id !== it.video_id)
  notice.value = `Removed “${it.title}” from your history`
}
</script>

<template>
  <h1 class="page-title mb-2">My history</h1>
  <p class="text-body-2 text-medium-emphasis mb-4">
    The videos you watched, latest first. Only you see your own history; admins can see it too.
  </p>

  <v-alert v-if="error" type="error" variant="tonal">{{ error }}</v-alert>
  <v-skeleton-loader v-else-if="loading" type="list-item-avatar-two-line@6" />
  <v-alert v-else-if="!items.length" type="info" variant="tonal">You haven't watched any videos yet.</v-alert>

  <template v-else>
    <v-text-field
      v-model="filter"
      placeholder="Search your history"
      prepend-inner-icon="mdi-magnify"
      density="compact"
      variant="outlined"
      hide-details
      clearable
      class="mb-4"
      style="max-width: 420px"
    />
    <p v-if="!groups.length" class="text-medium-emphasis">Nothing in your history matches “{{ filter }}”.</p>

    <section v-for="g in groups" :key="g.day" class="mb-6">
      <h2 class="section-title mt-0">{{ g.day }}</h2>
      <v-card variant="flat" border>
        <v-list lines="three" class="py-0">
          <template v-for="(it, i) in g.items" :key="it.video_id">
            <v-divider v-if="i" />
            <v-list-item :to="link(it)" class="py-2">
              <template #prepend>
                <div class="history-thumb mr-4">
                  <v-img :src="it.thumbnail_url ?? undefined" aspect-ratio="16/9" cover class="bg-surface-variant rounded" />
                  <div class="history-bar"><div :style="{ width: `${share(it)}%` }" /></div>
                </div>
              </template>
              <v-list-item-title class="text-body-1 font-weight-medium text-wrap" dir="auto">{{ it.title }}</v-list-item-title>
              <v-list-item-subtitle>
                {{ timeFormat.format(new Date(it.updated_at)) }} ·
                {{ it.watched ? 'Watched' : `${formatTime(it.position_s)} of ${formatTime(it.duration_s)}` }} ·
                {{ langLabel(it) }}
              </v-list-item-subtitle>
              <template #append>
                <v-btn
                  icon="mdi-close"
                  size="small"
                  variant="text"
                  :title="`Remove from history (also resets where you were)`"
                  :aria-label="`Remove ${it.title} from history`"
                  @click.prevent.stop="remove(it)"
                />
              </template>
            </v-list-item>
          </template>
        </v-list>
      </v-card>
    </section>
  </template>

  <v-snackbar :model-value="!!notice" timeout="3000" @update:model-value="notice = ''">{{ notice }}</v-snackbar>
</template>

<style scoped>
.history-thumb { width: 160px; flex: none; position: relative; }
.history-bar { position: absolute; left: 0; right: 0; bottom: 0; height: 3px; background: rgba(255, 255, 255, 0.35); }
.history-bar > div { height: 100%; background: #e53935; }
@media (max-width: 600px) { .history-thumb { width: 110px; } }
</style>
