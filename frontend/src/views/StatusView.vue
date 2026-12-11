<script setup lang="ts">
import { askConfirm } from '../confirm'
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { api, formatTime, type AuditEntry, type ProcessingStatus, type RefusalVideo, type RefusedPassage, type FixPart, type FixSuggestion, type SearchLog, type WatchHistory } from '../api'
import { currentUser } from '../auth'

const me = currentUser()
const status = ref<ProcessingStatus | null>(null)
const audit = ref<AuditEntry[]>([])
const showAudit = ref(false)
const refusals = ref<RefusalVideo[]>([])
const showRefusals = ref(false)
const fixes = ref<FixSuggestion[]>([])
const searchLog = ref<SearchLog | null>(null)
const searchTab = ref<'recent' | 'top'>('recent')
const onlyNotFound = ref(false)
const showAllSearches = ref(false)
const searchesShown = computed(() => {
  const all = (searchLog.value?.recent ?? []).filter((s) => !onlyNotFound.value || s.videos + s.moments === 0)
  return showAllSearches.value ? all : all.slice(0, 10)
})
// Watch history: who watched which video, how far, and with which translation.
const watching = ref<WatchHistory | null>(null)
const watchMember = ref<string | null>(null)
const showAllWatching = ref(false)
const watchingShown = computed(() => {
  const all = watching.value?.recent ?? []
  return showAllWatching.value ? all : all.slice(0, 10)
})
const languages = new Intl.DisplayNames(['en'], { type: 'language' })
function watchLang(w: WatchHistory['recent'][number]) {
  if (!w.lang) return 'original'
  const name = languages.of(w.lang) ?? w.lang
  return `${name} translation${w.dubbed ? ' (spoken)' : ''}`
}
function watchHow(w: WatchHistory['recent'][number]) {
  return w.watched ? 'watched to the end' : `up to ${formatTime(w.position_s)} of ${formatTime(w.duration_s)}`
}
// Opens the video where the member was, with the translation they had on.
function watchLink(w: WatchHistory['recent'][number]) {
  const q = new URLSearchParams({ t: String(Math.floor(w.position_s)) })
  if (w.lang) q.set('lang', w.lang)
  return `/videos/${w.video_id}?${q}`
}
async function loadWatching() {
  watching.value = await api.watching(watchMember.value ?? undefined)
}

const error = ref('')
let timer: number | undefined

const total = computed(() => Object.values(status.value?.videos ?? {}).reduce((a, b) => a + b, 0))
const done = computed(() => status.value?.analyzed ?? 0)
const percent = computed(() => (total.value ? (100 * done.value) / total.value : 0))
const eta = computed(() => {
  const perHour = status.value?.done_last_hour ?? 0
  if (!perHour) return null
  const hours = (total.value - done.value) / perHour
  return hours < 1 ? `${Math.ceil(hours * 60)} min` : `${hours.toFixed(1)} hours`
})

const STATES = [
  { key: 'ready', label: 'Watchable', icon: 'mdi-check-circle-outline', color: 'success' },
  { key: 'pending', label: 'Waiting', icon: 'mdi-clock-outline', color: 'info' },
  { key: 'processing', label: 'Processing', icon: 'mdi-cog-outline', color: 'primary' },
  { key: 'failed', label: 'Failed', icon: 'mdi-alert-circle-outline', color: 'error' },
]

async function load() {
  try {
    status.value = await api.status()
    audit.value = await api.audit()
    refusals.value = await api.refusals()
    fixes.value = await api.fixes()
    searchLog.value = await api.searches()
    await loadWatching()
    error.value = ''
  } catch (e) {
    error.value = String(e)
  }
}

async function retry(id: string) {
  await api.reprocess(id)
  await load()
}

// What Gemini refused (its recitation check on quoted scripture or songs), and what became of it.
const STEP_LABEL: Record<RefusedPassage['step'], string> = {
  transcript: 'Speech', frames: 'Text on screen', summary: 'Summary', translation: 'Translation',
}
const OUTCOME_LABEL: Record<RefusedPassage['outcome'], string> = {
  paraphrased: 'paraphrased, not word for word',
  missing: 'left out',
  tesseract: 'read with Tesseract instead',
  original: 'left untranslated',
  'speech-to-text': 'filled in by Google Speech-to-Text',
}

function clock(s: number) {
  const m = Math.floor(s / 60)
  return `${m}:${String(Math.floor(s % 60)).padStart(2, '0')}`
}

function passageTitle(p: RefusedPassage) {
  const lang = p.lang ? ` (${p.lang})` : ''
  let at = ''
  if (p.start_s != null) at = p.end_s != null && p.end_s - p.start_s >= 1 ? ` ${clock(p.start_s)}–${clock(p.end_s)}` : ` ${clock(p.start_s)}`
  return `${STEP_LABEL[p.step]}${lang}${at}: ${OUTCOME_LABEL[p.outcome]}`
}

function passageLink(videoId: string, p: RefusedPassage) {
  const q = new URLSearchParams()
  if (p.start_s != null) q.set('t', String(Math.floor(p.start_s)))
  if (p.lang) q.set('lang', p.lang)
  const s = q.toString()
  return `/videos/${videoId}${s ? '?' + s : ''}`
}

async function dismiss(p: RefusedPassage) {
  await api.dismissRefusal(p.id)
  await load()
}

function searchLink(q: string) {
  return `/search?q=${encodeURIComponent(q)}`
}

function found(videos: number, moments: number) {
  if (!videos && !moments) return 'nothing found'
  return [videos && `${videos} video${videos === 1 ? '' : 's'}`, moments && `${moments} moment${moments === 1 ? '' : 's'}`]
    .filter(Boolean).join(', ')
}

const PART_LABEL: Record<FixPart, string> = {
  transcript: 'Transcript or names', translation: 'Translation', screen: 'Text on screen',
  description: 'Title or description', other: 'Something else',
}

function fixLink(f: FixSuggestion) {
  const q = new URLSearchParams()
  if (f.t_s != null) q.set('t', String(Math.floor(f.t_s)))
  if (f.lang) q.set('lang', f.lang)
  const s = q.toString()
  return `/videos/${f.video_id}${s ? '?' + s : ''}`
}

function fixTitle(f: FixSuggestion) {
  const lang = f.lang ? ` (${f.lang_name})` : ''
  const at = f.t_s != null ? ` at ${clock(f.t_s)}` : ''
  return `${f.title} · ${PART_LABEL[f.part]}${lang}${at}`
}

async function closeFix(f: FixSuggestion) {
  await api.closeFix(f.id)
  await load()
}

async function reprocessRefused(id: string) {
  const ok = await askConfirm({
    title: 'Reprocess this video from scratch?',
    text: 'The whole analysis runs again. This deletes:',
    items: ['Its translations', 'Its dubs (spoken translations)', 'Lines corrected by hand'],
    note: 'Screenshots members added stay.',
    confirmText: 'Reprocess',
    icon: 'mdi-refresh',
    danger: true,
  })
  if (!ok) return
  await api.reprocess(id)
  await load()
}

// Refresh: the analysis again, keeping transcript, translations, dubs and corrections; only new
// lines and slides are added.
const refreshNote = ref('')

async function refreshOne(id: string) {
  const r = await api.refresh(id)
  refreshNote.value = r.queued ? 'Refresh queued.' : 'A refresh of that video is already waiting.'
  await load()
}



const ACTIONS: Record<string, string> = {
  'note.edit': 'Edited a note',
  'note.delete': 'Deleted a note',
  'tag.remove': 'Removed a topic',
  'tag.merge': 'Merged topics',
  'frame.add': 'Added a screenshot',
  'video.date': 'Set an upload date',
  'video.elements': 'Scanned for visible elements',
  'frame.remove': 'Removed a screenshot',
  'frame.hide_text': 'Hid misread text on screen',
  'music.rename': 'Renamed song',
  'tag.distinct': 'Marked topics as different',
  'video.reprocess': 'Reprocessed a video',
  'video.refresh': 'Refreshed a video',
  'place.move': 'Placed a map pin',
  'place.remove': 'Took a place off the map',
  'translation.delete': 'Dropped a translation',
  'translation.edit': 'Corrected a translated line',
  'dub.delete': 'Dropped a dub',
  'refusal.dismiss': 'Took a refused passage off the list',
  'fix.done': 'Ticked off a suggested fix',
  'transcript.edit': 'Corrected a transcript line',
  'summary.edit': 'Corrected a description',
}

function when(iso: string) {
  return new Date(iso).toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' })
}

function since(iso: string) {
  const min = Math.round((Date.now() - new Date(iso).getTime()) / 60000)
  return min < 1 ? 'just now' : `${min} min ago`
}

onMounted(() => {
  load()
  timer = window.setInterval(load, 10000) // refresh every 10 seconds while the page is open
})
onUnmounted(() => window.clearInterval(timer))
</script>

<template>
  <h1 class="page-title mb-6">Processing</h1>
  <v-alert v-if="!me.isAdmin" type="warning" variant="tonal">Only admins can see this page.</v-alert>
  <v-alert v-else-if="error" type="error" variant="tonal">{{ error }}</v-alert>
  <v-skeleton-loader v-else-if="!status" type="card" />

  <template v-else>
    <v-card variant="flat" border class="mb-4">
      <v-card-text>
        <div class="d-flex align-end flex-wrap ga-2 mb-3">
          <span class="text-h4 font-weight-bold">{{ done }}</span>
          <span class="text-body-1 text-medium-emphasis mb-1">of {{ total }} videos analysed</span>
          <v-spacer />
          <span class="text-body-2 text-medium-emphasis mb-1">
            <template v-if="eta">{{ status.done_last_hour }} in the last hour · about {{ eta }} to go</template>
            <template v-else>Nothing finished in the last hour</template>
          </span>
        </div>
        <v-progress-linear :model-value="percent" color="primary" height="10" rounded />
      </v-card-text>
    </v-card>

    <v-row dense class="mb-4">
      <v-col v-for="s in STATES" :key="s.key" cols="6" md="3">
        <v-card variant="tonal" :color="s.color">
          <v-card-text class="d-flex align-center ga-3">
            <v-icon :icon="s.icon" size="28" />
            <div>
              <div class="text-h6">{{ status.videos[s.key] ?? 0 }}</div>
              <div class="text-caption">{{ s.label }}</div>
            </div>
          </v-card-text>
        </v-card>
      </v-col>
    </v-row>

    <!-- Videos analysed with an older version: each is refreshed when someone opens it -->
    <v-card v-if="status.outdated.videos || status.outdated.refreshing" variant="flat" border class="mb-4">
      <v-card-title class="text-subtitle-1">Older analyses</v-card-title>
      <v-card-text>
        <p>
          {{ status.outdated.videos }} videos ({{ status.outdated.hours }} hours) were analysed with an older version.
          Each is refreshed in the background when someone opens it: the analysis runs again and only new lines and
          slides are added; transcript, translations, dubs and corrections stay.
          <template v-if="status.outdated.refreshing">
            {{ status.outdated.refreshing }} {{ status.outdated.refreshing === 1 ? 'refresh is' : 'refreshes are' }} waiting or running.
          </template>
        </p>
        <p v-if="refreshNote" class="text-body-2 text-medium-emphasis">{{ refreshNote }}</p>
      </v-card-text>
    </v-card>

    <v-card variant="flat" border class="mb-4">
      <v-card-title class="text-subtitle-1">Working on now</v-card-title>
      <v-list v-if="status.running.length" density="compact">
        <v-list-item v-for="r in status.running" :key="r.id" :to="`/videos/${r.id}`" :title="r.title" :subtitle="`started ${since(r.started_at)}`">
          <template #prepend><v-progress-circular indeterminate size="20" width="2" color="primary" class="mr-3" /></template>
        </v-list-item>
      </v-list>
      <v-card-text v-else class="text-medium-emphasis">Nothing right now. Is the worker running? (make worker-start)</v-card-text>
    </v-card>

    <v-card v-if="status.recent_failures.length" variant="flat" border>
      <v-card-title class="text-subtitle-1">Failed</v-card-title>
      <v-list density="compact" lines="two">
        <v-list-item v-for="f in status.recent_failures" :key="f.id" :title="f.title" :subtitle="f.error ?? ''">
          <template #append>
            <v-btn size="small" variant="tonal" prepend-icon="mdi-refresh" @click="retry(f.id)">Retry</v-btn>
          </template>
        </v-list-item>
      </v-list>
    </v-card>

    <!-- Fixes members suggested: wrong names or words, translations (each one also sent an email) -->
    <v-card v-if="fixes.length" variant="flat" border class="mt-4">
      <v-card-title class="text-subtitle-1 d-flex align-center">
        Suggested fixes
        <v-chip size="x-small" class="ml-2">{{ fixes.length }}</v-chip>
      </v-card-title>
      <v-list density="compact" lines="two">
        <v-list-item v-for="f in fixes" :key="f.id" :to="fixLink(f)" :title="fixTitle(f)"
                     :subtitle="`${f.reporter_name} · ${when(f.created_at)}${f.note ? ' · “' + f.note + '”' : ''}`">
          <template #append>
            <v-btn size="small" variant="text" icon="mdi-check" title="Done: take off the list"
                   @click.prevent.stop="closeFix(f)" />
          </template>
        </v-list-item>
      </v-list>
    </v-card>

    <!-- Watch history: which member watched which video, and with which translation -->
    <v-card v-if="watching" variant="flat" border class="mt-4">
      <v-card-title class="text-subtitle-1 d-flex align-center flex-wrap ga-2">
        Watching
        <v-spacer />
        <v-select
          v-model="watchMember"
          :items="[{ title: 'All members', value: null }, ...watching.members.map((m) => ({ title: `${m.user_name} (${m.videos})`, value: m.user_sub }))]"
          density="compact"
          variant="outlined"
          hide-details
          style="max-width: 260px"
          @update:model-value="showAllWatching = false; loadWatching()"
        />
      </v-card-title>
      <v-list v-if="watchingShown.length" density="compact" lines="two">
        <v-list-item
          v-for="w in watchingShown"
          :key="`${w.user_sub}-${w.video_id}`"
          :to="watchLink(w)"
          :title="w.title"
          :subtitle="`${w.user_name} · ${when(w.updated_at)} · ${watchHow(w)} · ${watchLang(w)}`"
        >
          <template #prepend>
            <v-icon :icon="w.watched ? 'mdi-eye-check-outline' : 'mdi-play-circle-outline'" size="small" />
          </template>
        </v-list-item>
      </v-list>
      <v-card-text v-else class="text-medium-emphasis">Nobody has watched a video yet.</v-card-text>
      <v-card-actions v-if="!showAllWatching && watching.recent.length > 10">
        <v-btn size="small" variant="text" @click="showAllWatching = true">Show more</v-btn>
      </v-card-actions>
    </v-card>

    <!-- What members search for (search bar), and what found nothing -->
    <v-card v-if="searchLog" variant="flat" border class="mt-4">
      <v-card-title class="text-subtitle-1 d-flex align-center flex-wrap ga-2">
        Searches
        <v-spacer />
        <v-btn-toggle v-model="searchTab" density="compact" variant="outlined" mandatory divided>
          <v-btn value="recent" size="small">Latest</v-btn>
          <v-btn value="top" size="small">Most searched (30 days)</v-btn>
        </v-btn-toggle>
      </v-card-title>
      <template v-if="searchTab === 'recent'">
        <div class="px-4 d-flex align-center">
          <v-checkbox v-model="onlyNotFound" label="Only searches that found nothing" density="compact" hide-details />
        </div>
        <v-list v-if="searchesShown.length" density="compact" lines="two">
          <v-list-item v-for="s in searchesShown" :key="s.id" :to="searchLink(s.query)" :title="`“${s.query}”`"
                       :subtitle="`${s.user_name} · ${when(s.at)} · ${found(s.videos, s.moments)}`">
            <template #prepend>
              <v-icon :icon="s.videos + s.moments ? 'mdi-magnify' : 'mdi-magnify-close'"
                      :color="s.videos + s.moments ? undefined : 'warning'" size="small" />
            </template>
          </v-list-item>
        </v-list>
        <v-card-text v-else class="text-medium-emphasis">No searches yet.</v-card-text>
        <v-card-actions v-if="!showAllSearches && (searchLog.recent.length > 10)">
          <v-btn size="small" variant="text" @click="showAllSearches = true">Show more</v-btn>
        </v-card-actions>
      </template>
      <template v-else>
        <v-list v-if="searchLog.top.length" density="compact">
          <v-list-item v-for="t in searchLog.top" :key="t.query" :to="searchLink(t.query)" :title="`“${t.query}”`"
                       :subtitle="`${t.times}× by ${t.members} member${t.members === 1 ? '' : 's'}${t.found ? '' : ' · nothing found'}`" />
        </v-list>
        <v-card-text v-else class="text-medium-emphasis">No searches in the last 30 days.</v-card-text>
      </template>
    </v-card>

    <!-- Passages Gemini refused: gaps in the transcript, slides read locally, lines left untranslated -->
    <v-card variant="flat" border class="mt-4">
      <v-card-title class="text-subtitle-1 d-flex align-center">
        Passages Gemini refused
        <v-spacer />
        <v-btn v-if="refusals.length > 5" size="small" variant="text" @click="showRefusals = !showRefusals">
          {{ showRefusals ? 'Show fewer' : `Show all ${refusals.length} videos` }}
        </v-btn>
      </v-card-title>
      <v-card-subtitle class="refusals-help">
        Gemini won't repeat some quoted texts word for word, often Bible verses or songs. Speech it
        refuses is paraphrased, or else filled in by Google Speech-to-Text; slides are read with
        Tesseract, and lines it won't translate stay in the original language. Correct a line from the video page, or reprocess
        the video.
      </v-card-subtitle>
      <v-expansion-panels v-if="refusals.length" variant="accordion" class="pa-2">
        <v-expansion-panel v-for="v in showRefusals ? refusals : refusals.slice(0, 5)" :key="v.video_id">
          <v-expansion-panel-title>
            <span class="text-truncate">{{ v.title }}</span>
            <v-chip size="x-small" class="ml-2 flex-shrink-0">{{ v.passages.length }}</v-chip>
          </v-expansion-panel-title>
          <v-expansion-panel-text>
            <v-list density="compact" lines="two">
              <v-list-item v-for="p in v.passages" :key="p.id" :to="passageLink(v.video_id, p)"
                           :title="passageTitle(p)" :subtitle="p.detail ?? ''">
                <template #append>
                  <v-btn size="small" variant="text" icon="mdi-check" title="Checked: take off the list"
                         @click.prevent.stop="dismiss(p)" />
                </template>
              </v-list-item>
            </v-list>
            <v-btn size="small" variant="tonal" prepend-icon="mdi-update" class="mt-1 mr-2" @click="refreshOne(v.video_id)">
              Refresh
            </v-btn>
            <v-btn size="small" variant="tonal" prepend-icon="mdi-refresh" class="mt-1" @click="reprocessRefused(v.video_id)">
              Reprocess video
            </v-btn>
          </v-expansion-panel-text>
        </v-expansion-panel>
      </v-expansion-panels>
      <v-card-text v-else class="text-medium-emphasis">
        None recorded. Videos analysed before this list existed aren't on it until they're processed again.
      </v-card-text>
    </v-card>

    <!-- Who changed other members' notes and topics, merged topics, reprocessed videos -->
    <v-card variant="flat" border class="mt-4">
      <v-card-title class="text-subtitle-1 d-flex align-center">
        Admin actions
        <v-spacer />
        <v-btn v-if="audit.length > 5" size="small" variant="text" @click="showAudit = !showAudit">
          {{ showAudit ? 'Show fewer' : `Show all ${audit.length}` }}
        </v-btn>
      </v-card-title>
      <v-list v-if="audit.length" density="compact" lines="two">
        <v-list-item
          v-for="a in showAudit ? audit : audit.slice(0, 5)"
          :key="a.id"
          :title="`${ACTIONS[a.action] ?? a.action}: ${a.target ?? ''}`"
          :subtitle="`${a.actor_name} · ${when(a.at)}${typeof a.details.body === 'string' ? ' · “' + a.details.body.slice(0, 120) + '”' : ''}`"
        />
      </v-list>
      <v-card-text v-else class="text-medium-emphasis">No admin actions yet.</v-card-text>
    </v-card>
  </template>
</template>

<style scoped>
.refusals-help { white-space: normal; }
</style>
