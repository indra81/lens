<script setup lang="ts">
import { computed, nextTick, onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import { api, formatTime, type VideoDetail } from '../api'
import { currentUser } from '../auth'

const props = defineProps<{ id: string }>()
const route = useRoute()
const me = currentUser()

const video = ref<VideoDetail | null>(null)
const streamUrl = ref('')
const error = ref('')
const player = ref<HTMLVideoElement | null>(null)
const now = ref(0)

const newTag = ref('')
const newNote = ref('')
const noteAtTime = ref(true)
const busy = ref(false)

const screenshots = computed(() => video.value?.frames.filter((f) => f.screenshot_url) ?? [])
const visualMoments = computed(() => video.value?.frames.filter((f) => !f.has_text && f.description) ?? [])
const aiTags = computed(() => video.value?.tags.filter((t) => t.source === 'ai') ?? [])
const memberTags = computed(() => video.value?.tags.filter((t) => t.source === 'member') ?? [])
const activeSegment = computed(() =>
  video.value?.transcript.findIndex((s) => now.value >= s.start_s && now.value < s.end_s) ?? -1,
)

async function load() {
  try {
    const [v, s] = await Promise.all([api.video(props.id), api.streamUrl(props.id)])
    video.value = v
    streamUrl.value = s.url
    const t = Number(route.query.t)
    if (t > 0) {
      await nextTick()
      player.value?.addEventListener('loadedmetadata', () => seek(t), { once: true })
    }
  } catch (e) {
    error.value = String(e)
  }
}

function seek(t: number) {
  if (!player.value) return
  player.value.currentTime = t
  player.value.play().catch(() => {})
  window.scrollTo({ top: 0, behavior: 'smooth' })
}

async function addTag() {
  const name = newTag.value.trim()
  if (!name || !video.value) return
  busy.value = true
  try {
    await api.addTag(props.id, name)
    newTag.value = ''
    video.value = await api.video(props.id)
  } catch (e) {
    error.value = String(e)
  } finally {
    busy.value = false
  }
}

async function removeTag(tagId: number) {
  await api.removeTag(props.id, tagId)
  video.value = await api.video(props.id)
}

async function addNote() {
  const body = newNote.value.trim()
  if (!body || !video.value) return
  busy.value = true
  try {
    // Only pin the note to a moment once the video has actually been played.
    const atTime = noteAtTime.value && now.value > 0 ? Math.floor(now.value) : undefined
    const note = await api.addNote(props.id, body, atTime)
    video.value.notes.push(note)
    newNote.value = ''
  } catch (e) {
    error.value = String(e)
  } finally {
    busy.value = false
  }
}

async function deleteNote(id: number) {
  await api.deleteNote(id)
  if (video.value) video.value.notes = video.value.notes.filter((n) => n.id !== id)
}

onMounted(load)
</script>

<template>
  <p v-if="error" class="error">{{ error }}</p>
  <div v-if="video" class="detail">
    <section class="main-col">
      <video
        ref="player"
        :src="streamUrl"
        :poster="video.thumbnail_url ?? undefined"
        controls
        preload="metadata"
        class="player"
        @timeupdate="now = player?.currentTime ?? 0"
      />
      <h1>{{ video.title || 'Untitled' }}</h1>
      <p v-if="video.status !== 'ready'" class="muted">Analysis status: {{ video.status }}</p>
      <p v-if="video.summary" class="summary">{{ video.summary }}</p>

      <div class="tags">
        <RouterLink v-for="t in aiTags" :key="`ai-${t.id}`" :to="{ path: '/', query: { tag: t.slug } }" class="tag">
          {{ t.name }}
        </RouterLink>
        <span v-for="t in memberTags" :key="`m-${t.id}`" class="tag member" :title="`Added by ${t.created_by_name}`">
          <RouterLink :to="{ path: '/', query: { tag: t.slug } }">{{ t.name }}</RouterLink>
          <button v-if="t.created_by === me.sub || me.isAdmin" class="x" title="Remove" @click="removeTag(t.id)">×</button>
        </span>
        <form class="inline" @submit.prevent="addTag">
          <input v-model="newTag" placeholder="Add a tag" maxlength="80" />
        </form>
      </div>

      <h2 v-if="screenshots.length">Text on screen</h2>
      <div class="shots">
        <figure v-for="f in screenshots" :key="f.id" @click="seek(f.t_s)">
          <img :src="f.screenshot_url!" :alt="f.ocr_text ?? ''" loading="lazy" />
          <figcaption><span class="time">{{ formatTime(f.t_s) }}</span> {{ f.ocr_text }}</figcaption>
        </figure>
      </div>

      <h2 v-if="visualMoments.length">What's shown</h2>
      <ul class="moments">
        <li v-for="f in visualMoments" :key="f.id">
          <button class="time" @click="seek(f.t_s)">{{ formatTime(f.t_s) }}</button> {{ f.description }}
        </li>
      </ul>

      <h2 v-if="video.music.length">Music</h2>
      <ul class="moments">
        <li v-for="(m, i) in video.music" :key="i">
          <button v-if="m.start_s != null" class="time" @click="seek(m.start_s)">{{ formatTime(m.start_s) }}</button>
          <strong>{{ m.title ?? 'Unknown title' }}</strong> — {{ m.artist ?? 'unknown artist' }}
        </li>
      </ul>

      <h2>Notes</h2>
      <ul class="notes">
        <li v-for="n in video.notes" :key="n.id">
          <button v-if="n.t_s != null" class="time" @click="seek(n.t_s)">{{ formatTime(n.t_s) }}</button>
          <span class="author">{{ n.author_name }}</span>
          <p>{{ n.body }}</p>
          <button v-if="n.author_sub === me.sub || me.isAdmin" class="link small" @click="deleteNote(n.id)">Delete</button>
        </li>
      </ul>
      <form class="note-form" @submit.prevent="addNote">
        <textarea v-model="newNote" rows="3" maxlength="10000" placeholder="Add a note for all members" />
        <label v-if="now > 0"><input v-model="noteAtTime" type="checkbox" /> at {{ formatTime(now) }}</label>
        <button :disabled="busy || !newNote.trim()">Add note</button>
      </form>
    </section>

    <aside class="transcript">
      <h2>Transcript</h2>
      <p v-if="!video.transcript.length" class="muted">No transcript yet.</p>
      <p
        v-for="(s, i) in video.transcript"
        :key="i"
        :class="{ active: i === activeSegment }"
        @click="seek(s.start_s)"
      >
        <span class="time">{{ formatTime(s.start_s) }}</span>
        {{ s.text }}
        <em v-if="s.translation" class="translation">{{ s.translation }}</em>
      </p>
    </aside>
  </div>
</template>
