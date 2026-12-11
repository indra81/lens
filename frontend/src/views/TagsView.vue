<script setup lang="ts">
/** Every tag in the library, with how many videos have it. Admins also merge duplicates here. */
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api, type TagCount, type TagDuplicate } from '../api'
import { currentUser } from '../auth'

const route = useRoute()
const router = useRouter()
const me = currentUser()

const tags = ref<TagCount[]>([])
const loading = ref(true)
const error = ref('')
const tab = ref<'all' | 'duplicates'>(route.query.tab === 'duplicates' && me.isAdmin ? 'duplicates' : 'all')
const q = ref((route.query.q as string) || '')
const kind = ref<string | null>(null)
const sort = ref<'used' | 'name'>('used')
// Most tags name something only one video mentions. They'd bury the shared ones, so they're
// hidden unless asked for; a search always looks through every tag.
const showSingles = ref(false)
const shared = computed(() => tags.value.filter((t) => t.video_count > 1))
const singles = computed(() => tags.value.length - shared.value.length)
const searching = computed(() => !!q.value.trim())
const base = computed(() => (showSingles.value || searching.value ? tags.value : shared.value))

const KINDS: Record<string, { label: string; icon: string; color: string }> = {
  topic: { label: 'Subjects', icon: 'mdi-lightbulb-outline', color: 'primary' },
  person: { label: 'People', icon: 'mdi-account-outline', color: 'deep-purple' },
  place: { label: 'Places', icon: 'mdi-map-marker-outline', color: 'teal' },
  landmark: { label: 'Landmarks', icon: 'mdi-bank', color: 'brown' },
  event: { label: 'Events', icon: 'mdi-calendar-star', color: 'orange-darken-2' },
  period: { label: 'Periods', icon: 'mdi-history', color: 'blue-grey' },
  dynasty: { label: 'Dynasties', icon: 'mdi-crown-outline', color: 'amber-darken-3' },
  other: { label: 'Other', icon: 'mdi-tag-outline', color: 'grey' },
}
const kindCounts = computed(() => {
  const c: Record<string, number> = {}
  for (const t of base.value) c[t.kind] = (c[t.kind] ?? 0) + 1
  return c
})

// A search also finds topics by their search words (written by the AI: "spaceships" finds UFO),
// ignoring a plural ending; those come after topics whose name matches.
const stem = (w: string) => w.toLowerCase().replace(/(ies|es|s)$/, '')
const search = computed(() => {
  const needle = q.value.trim().toLowerCase()
  const n = stem(needle)
  const byWord = new Map<number, string>()
  const named: TagCount[] = []
  const related: TagCount[] = []
  for (const t of base.value) {
    if (kind.value && t.kind !== kind.value) continue
    if (!needle || t.name.toLowerCase().includes(needle)) named.push(t)
    else if (n.length >= 3 && t.related) {
      const word = t.related.split(', ').find((w) => stem(w).includes(n) || w.toLowerCase().split(' ').some((x) => stem(x) === n))
      if (word) {
        related.push(t)
        byWord.set(t.id, word)
      }
    }
  }
  const list = [...named, ...related]
  if (sort.value === 'name') list.sort((a, b) => a.name.localeCompare(b.name, undefined, { sensitivity: 'base' }))
  return { list, byWord } // 'used' keeps the server's order: most videos first
})
const shown = computed(() => search.value.list)
const viaWord = computed(() => search.value.byWord)   // topic id -> the search word it was found by

const PAGE = 120
const pageSize = ref(PAGE)
watch([q, kind, sort, showSingles], () => (pageSize.value = PAGE))
watch([q, tab], () =>
  router.replace({ query: { ...(q.value.trim() ? { q: q.value.trim() } : {}), ...(tab.value === 'duplicates' ? { tab: 'duplicates' } : {}) } }),
)

// ---- Admin: duplicates and merging --------------------------------------------------

const duplicates = ref<TagDuplicate[]>([])
const dupLoading = ref(false)
const busy = ref(false)
const notice = ref('')

async function loadDuplicates() {
  if (!me.isAdmin) return
  dupLoading.value = true
  try {
    duplicates.value = await api.tagDuplicates()
  } catch (e) {
    error.value = String(e)
  } finally {
    dupLoading.value = false
  }
}

async function load() {
  loading.value = true
  try {
    tags.value = await api.allTags()
  } catch (e) {
    error.value = String(e)
  } finally {
    loading.value = false
  }
}

async function merge(from: TagCount, into: TagCount) {
  busy.value = true
  try {
    await api.mergeTag(from.id, into.id)
    notice.value = `Merged “${from.name}” into “${into.name}”.`
    mergeFrom.value = null
    await Promise.all([load(), loadDuplicates()])
  } catch (e) {
    error.value = String(e)
  } finally {
    busy.value = false
  }
}

async function distinct(d: TagDuplicate) {
  busy.value = true
  try {
    await api.markTagsDistinct(d.a.id, d.b.id)
    duplicates.value = duplicates.value.filter((x) => x !== d)
    notice.value = `“${d.a.name}” and “${d.b.name}” stay separate.`
  } catch (e) {
    error.value = String(e)
  } finally {
    busy.value = false
  }
}

// Merge dialog from the list: pick the tag to keep.
const mergeFrom = ref<TagCount | null>(null)
const mergeInto = ref<TagCount | null>(null)
const mergeChoices = computed(() => tags.value.filter((t) => t.id !== mergeFrom.value?.id))
// Look-alike names first in the dialog, as suggestions.
const suggestions = computed(() => {
  const from = mergeFrom.value
  if (!from) return []
  const bare = (s: string) => s.toLowerCase().replace(/^(the|a|an) /, '').replace(/e?s$/, '')
  const b = bare(from.name)
  return mergeChoices.value
    .filter((t) => {
      const o = bare(t.name)
      return o === b || (o.length > 3 && b.length > 3 && (o.includes(b) || b.includes(o)))
    })
    .slice(0, 6)
})
function openMerge(t: TagCount) {
  mergeFrom.value = t
  mergeInto.value = null
}

onMounted(() => {
  load()
  loadDuplicates()
})
</script>

<template>
  <h1 class="page-title mb-2">Topics</h1>
  <p class="text-body-1 text-medium-emphasis mb-4">
    <template v-if="tags.length">
      {{ shared.length.toLocaleString() }} topics shared by two or more videos, and
      {{ singles.toLocaleString() }} that only one video has.
    </template>
    Click a topic to see its videos.
  </p>

  <v-tabs v-if="me.isAdmin" v-model="tab" color="primary" class="mb-4">
    <v-tab value="all">All topics</v-tab>
    <v-tab value="duplicates">
      Possible duplicates
      <v-chip v-if="duplicates.length" size="x-small" class="ml-2" variant="tonal">{{ duplicates.length }}</v-chip>
    </v-tab>
  </v-tabs>

  <v-alert v-if="error" type="error" variant="tonal" closable class="mb-4" @click:close="error = ''">{{ error }}</v-alert>
  <v-snackbar :model-value="!!notice" :timeout="4000" color="success" location="bottom" @update:model-value="(v) => !v && (notice = '')">
    {{ notice }}
  </v-snackbar>

  <!-- ---- All tags ---- -->
  <template v-if="tab === 'all'">
    <div class="d-flex flex-wrap align-center ga-3 mb-3">
      <v-text-field
        v-model="q"
        placeholder="Find a topic"
        prepend-inner-icon="mdi-magnify"
        density="compact"
        hide-details
        clearable
        max-width="320"
        min-width="220"
      />
      <v-btn-toggle v-model="sort" mandatory density="compact" variant="outlined" divided>
        <v-btn value="used" size="small">Most used</v-btn>
        <v-btn value="name" size="small">A–Z</v-btn>
      </v-btn-toggle>
      <v-switch
        v-model="showSingles"
        :disabled="searching"
        :label="`Also topics only one video has (${singles.toLocaleString()})`"
        color="primary"
        density="compact"
        hide-details
        inset
        class="flex-grow-0"
      />
      <v-spacer />
      <span v-if="!loading" class="text-body-2 text-medium-emphasis">
        {{ shown.length.toLocaleString() }} shown<template v-if="searching && !showSingles"> (searching all topics)</template>
      </span>
    </div>
    <v-chip-group v-model="kind" selected-class="text-primary" class="mb-4">
      <v-chip v-for="(k, key) in KINDS" :key="key" :value="key" :prepend-icon="k.icon" filter variant="outlined" size="small">
        {{ k.label }} <span class="text-medium-emphasis ml-1">{{ kindCounts[key] ?? 0 }}</span>
      </v-chip>
    </v-chip-group>

    <v-skeleton-loader v-if="loading" type="list-item@8" />
    <v-alert v-else-if="!shown.length" type="info" variant="tonal">No topic matches.</v-alert>
    <v-card v-else variant="flat" border>
      <v-list density="compact" class="py-0">
        <template v-for="(t, i) in shown.slice(0, pageSize)" :key="t.id">
          <v-divider v-if="i" />
          <v-list-item :to="{ path: '/', query: { tag: t.slug } }" class="tag-row">
            <template #prepend>
              <v-icon :icon="KINDS[t.kind]?.icon ?? 'mdi-tag-outline'" :color="KINDS[t.kind]?.color" size="small" class="mr-3" />
            </template>
            <v-list-item-title class="text-body-1">{{ t.name }}</v-list-item-title>
            <v-list-item-subtitle v-if="viaWord.get(t.id)" class="text-caption">also known as “{{ viaWord.get(t.id) }}”</v-list-item-subtitle>
            <template #append>
              <span class="text-body-2 text-medium-emphasis count">
                {{ t.video_count }} {{ t.video_count === 1 ? 'video' : 'videos' }}
              </span>
              <v-btn
                v-if="me.isAdmin"
                icon="mdi-call-merge"
                size="small"
                variant="text"
                title="Merge into another topic"
                class="ml-1"
                @click.prevent.stop="openMerge(t)"
              />
            </template>
          </v-list-item>
        </template>
      </v-list>
    </v-card>
    <v-btn v-if="shown.length > pageSize" variant="text" class="mt-2" @click="pageSize += PAGE">
      Show more ({{ shown.length - pageSize }} left)
    </v-btn>
  </template>

  <!-- ---- Possible duplicates (admins) ---- -->
  <template v-else>
    <p class="text-body-2 text-medium-emphasis mb-4">
      Topics that look alike: similar spelling, singular and plural, or only “The” apart. Keep one and the other's
      videos move over; later videos given the old name get the kept topic. Names that only look alike (two
      different people, World War I and II) can be marked as different.
    </p>
    <v-skeleton-loader v-if="dupLoading" type="list-item-two-line@6" />
    <v-alert v-else-if="!duplicates.length" type="success" variant="tonal">No possible duplicates left.</v-alert>
    <v-card v-for="d in duplicates" v-else :key="`${d.a.id}-${d.b.id}`" variant="flat" border class="mb-3">
      <div class="d-flex flex-wrap align-center ga-3 pa-3">
        <div class="pair flex-grow-1">
          <router-link :to="{ path: '/', query: { tag: d.a.slug } }" class="text-body-1 font-weight-medium">{{ d.a.name }}</router-link>
          <span class="text-body-2 text-medium-emphasis ml-1">{{ d.a.video_count }}</span>
          <v-icon icon="mdi-swap-horizontal" size="small" class="mx-2 text-medium-emphasis" />
          <router-link :to="{ path: '/', query: { tag: d.b.slug } }" class="text-body-1 font-weight-medium">{{ d.b.name }}</router-link>
          <span class="text-body-2 text-medium-emphasis ml-1">{{ d.b.video_count }}</span>
        </div>
        <div class="d-flex flex-wrap ga-2">
          <v-btn size="small" variant="tonal" color="primary" class="text-none" :disabled="busy" @click="merge(d.b, d.a)">Keep “{{ d.a.name }}”</v-btn>
          <v-btn size="small" variant="tonal" color="primary" class="text-none" :disabled="busy" @click="merge(d.a, d.b)">Keep “{{ d.b.name }}”</v-btn>
          <v-btn size="small" variant="text" class="text-none" :disabled="busy" @click="distinct(d)">Different</v-btn>
        </div>
      </div>
    </v-card>
  </template>

  <!-- ---- Merge dialog ---- -->
  <v-dialog :model-value="!!mergeFrom" max-width="520" @update:model-value="(v) => !v && (mergeFrom = null)">
    <v-card v-if="mergeFrom">
      <v-card-title class="pt-4">Merge “{{ mergeFrom.name }}”</v-card-title>
      <v-card-text>
        <p class="text-body-2 mb-4">
          Its {{ mergeFrom.video_count }} {{ mergeFrom.video_count === 1 ? 'video gets' : 'videos get' }} the topic you choose,
          and “{{ mergeFrom.name }}” is removed. Videos given “{{ mergeFrom.name }}” later get the chosen topic too.
        </p>
        <div v-if="suggestions.length" class="mb-3">
          <div class="text-caption text-medium-emphasis mb-1">Look-alikes</div>
          <v-chip
            v-for="s in suggestions"
            :key="s.id"
            class="mr-1 mb-1"
            size="small"
            :variant="mergeInto?.id === s.id ? 'flat' : 'outlined'"
            :color="mergeInto?.id === s.id ? 'primary' : undefined"
            @click="mergeInto = s"
          >
            {{ s.name }} <span class="ml-1 text-medium-emphasis">{{ s.video_count }}</span>
          </v-chip>
        </div>
        <v-autocomplete
          v-model="mergeInto"
          :items="mergeChoices"
          item-title="name"
          return-object
          label="Keep this topic"
          density="comfortable"
          hide-details
          auto-select-first
        >
          <template #item="{ props, item }">
            <v-list-item v-bind="props" :subtitle="`${item.raw.video_count} videos · ${item.raw.kind}`" />
          </template>
        </v-autocomplete>
      </v-card-text>
      <v-card-actions class="pb-4 px-6">
        <v-spacer />
        <v-btn variant="text" @click="mergeFrom = null">Cancel</v-btn>
        <v-btn color="primary" variant="flat" :disabled="!mergeInto || busy" :loading="busy" @click="merge(mergeFrom, mergeInto!)">
          Merge
        </v-btn>
      </v-card-actions>
    </v-card>
  </v-dialog>
</template>

<style scoped>
.count { min-width: 5.5rem; text-align: right; }
.pair a { color: inherit; text-decoration: none; }
.pair a:hover { text-decoration: underline; }
</style>
