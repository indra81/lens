<script setup lang="ts">
import { askConfirm } from '../confirm'
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { api, formatDay, formatTime, formatWhen, type DubList, type FixPart, type Frame, type Translation, type TranslationLineGroup, type TranslationList, type VideoDate, type VideoDetail } from '../api'
import { currentUser } from '../auth'
import { clearProgress, loadProgress, progressOf, saveProgress } from '../progress'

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

const screenshots = computed(() => video.value?.frames.filter((f) => f.source === 'ai' && f.has_text && f.screenshot_url) ?? [])
const addedShots = computed(() => video.value?.frames.filter((f) => f.source === 'member' && f.screenshot_url) ?? [])

// Key visuals: the first sighting of each notable thing (statue, landmark, place...), with a screenshot.
const VISUAL_KINDS: Record<string, { label: string; icon: string }> = {
  landmark: { label: 'Landmarks', icon: 'mdi-bank' },
  statue: { label: 'Statues', icon: 'mdi-pillar' },
  place: { label: 'Places', icon: 'mdi-image-filter-hdr' },
  artifact: { label: 'Artifacts', icon: 'mdi-treasure-chest' },
  artwork: { label: 'Artworks', icon: 'mdi-palette-outline' },
  map: { label: 'Maps', icon: 'mdi-map-outline' },
  event: { label: 'Historical events', icon: 'mdi-history' },
  symbol: { label: 'Symbols & hidden motifs', icon: 'mdi-eye-outline' },
}
const keyVisuals = computed(() => video.value?.frames.filter((f) => f.source === 'ai' && f.subject && f.screenshot_url) ?? [])
const visualKinds = computed(() => [...new Set(keyVisuals.value.map((f) => f.subject_kind!))])
const visualKind = ref<string | null>(null)  // filter; null = all
const shownVisuals = computed(() =>
  visualKind.value ? keyVisuals.value.filter((f) => f.subject_kind === visualKind.value) : keyVisuals.value,
)
const dates = ref<VideoDate[]>([])  // dates the video mentions, in time order
const enlarged = ref<Frame | null>(null)  // screenshot shown large in a dialog
const aiTags = computed(() => video.value?.tags.filter((t) => t.source === 'ai') ?? [])
const memberTags = computed(() => video.value?.tags.filter((t) => t.source === 'member') ?? [])
// Position in the series, for "3 of 8" and previous/next links.
const seriesNav = computed(() => {
  const s = video.value?.series
  if (!s) return null
  const i = s.episodes.findIndex((e) => e.id === props.id)
  return {
    ...s,
    position: i + 1,
    prev: i > 0 ? s.episodes[i - 1] : null,
    next: i >= 0 && i < s.episodes.length - 1 ? s.episodes[i + 1] : null,
  }
})
const activeSegment = computed(() =>
  video.value?.transcript.findIndex((s) => now.value >= s.start_s && now.value < s.end_s) ?? -1,
)

// Translation: made with Gemini when someone picks a language, then saved for everyone.
// The last language picked is remembered and shown automatically where it is already saved.
const PREFERRED_KEY = 'lens.translateTo'
const translations = ref<TranslationList | null>(null)
const tr = ref<Translation | null>(null)  // the translation being shown or made
const trError = ref('')
let pollTimer: ReturnType<typeof setTimeout> | undefined
const shown = computed(() => (tr.value?.status === 'done' ? tr.value.content : null))
const langName = (code: string) =>
  translations.value?.languages.find((l) => l.code === code)?.name ?? (tr.value?.lang === code ? tr.value.lang_name : code)
const langSearch = ref('')  // filters the menu; a language not listed can be typed in here
const sortedLanguages = computed(() => {
  const ls = translations.value?.languages ?? []
  const saved = translations.value?.saved ?? {}
  const q = langSearch.value.trim().toLowerCase()
  return ls
    .filter((l) => !q || l.name.toLowerCase().includes(q))
    .sort((a, b) => Number(saved[b.code] === 'done') - Number(saved[a.code] === 'done'))
})
const typedLanguage = computed(() => {
  const q = langSearch.value.trim()
  return q.length >= 2 && !sortedLanguages.value.length ? q : ''  // offered only when nothing listed matches
})
const langMenu = ref(false)

function pickLanguage(language: string) {
  langMenu.value = false
  langSearch.value = ''
  showTranslation(language)
}
const visualName = (f: Frame) => shown.value?.visuals[f.id] ?? f.subject
const dateEvent = (d: VideoDate) => shown.value?.dates[d.id] ?? d.event
const visualNote = (f: Frame) => shown.value?.visual_notes?.[f.id] ?? f.description
const ocrText = (f: Frame) => shown.value?.ocr?.[f.id] ?? f.ocr_text
// Text on screen is shown whole; only a long one (a page of text) starts folded to 10 lines.
const LONG_TEXT = 600
const isLongText = (f: Frame) => (ocrText(f)?.length ?? 0) > LONG_TEXT
const openText = ref(new Set<number>())
function toggleText(id: number) {
  const open = new Set(openText.value)
  if (!open.delete(id)) open.add(id)
  openText.value = open
}
const tagName = (t: { id: number; name: string }) => shown.value?.tags?.[t.id] ?? t.name
const label = (key: string, english: string) => shown.value?.labels?.[key] ?? english
const kindLabel = (k: string) => label(k, VISUAL_KINDS[k]?.label ?? k)

async function loadTranslations() {
  translations.value = await api.translations(props.id)
  // A link can ask for a saved translation (?lang=nl, from the admin list); else the last one picked.
  const asked = typeof route.query.lang === 'string' ? route.query.lang : ''
  const preferred = asked && translations.value.saved[asked] === 'done' ? asked : localStorage.getItem(PREFERRED_KEY)
  if (preferred && translations.value.saved[preferred] === 'done') await showTranslation(preferred, false)
}

async function showTranslation(lang: string | null, remember = true) {
  clearTimeout(pollTimer)
  trError.value = ''
  if (remember) lang ? localStorage.setItem(PREFERRED_KEY, lang) : localStorage.removeItem(PREFERRED_KEY)
  if (!lang) {
    tr.value = null
    return
  }
  try {
    const saved = translations.value?.saved[lang]
    tr.value = saved === 'done' || saved === 'working'
      ? await api.translation(props.id, lang)
      : await api.translate(props.id, lang)  // starts it (or joins one already running)
    // A typed-in language comes back with its code: list it and remember the code.
    const list = translations.value
    if (list && !list.languages.some((l) => l.code === tr.value!.lang)) {
      list.languages.push({ code: tr.value.lang, name: tr.value.lang_name })
    }
    if (remember) localStorage.setItem(PREFERRED_KEY, tr.value.lang)
    followTranslation()
  } catch (e) {
    trError.value = String(e)
    tr.value = null
  }
}

function followTranslation() {
  const t = tr.value
  if (!t) return
  if (translations.value) translations.value.saved[t.lang] = t.status
  if (t.status === 'failed') trError.value = t.error ?? 'Translation failed'
  if (t.status !== 'working') return
  pollTimer = setTimeout(async () => {
    try {
      const next = await api.translation(props.id, t.lang)
      if (tr.value?.lang === t.lang) {
        tr.value = next
        followTranslation()
      }
    } catch (e) {
      trError.value = String(e)
    }
  }, 2500)
}

// ---- Admins: correct one translated line ------------------------------------------------------
const lineEdit = ref<{ group: TranslationLineGroup; key: string; original: string; text: string } | null>(null)
const lineSaving = ref(false)
const lineError = ref('')
function editLine(group: TranslationLineGroup, key: string, original: string, current: string) {
  lineEdit.value = { group, key, original, text: current }
  lineError.value = ''
}
async function saveLine() {
  const e = lineEdit.value
  if (!e || !tr.value || !e.text.trim()) return
  lineSaving.value = true
  try {
    tr.value = await api.editTranslationLine(props.id, tr.value.lang, e.group, e.key, e.text)
    lineEdit.value = null
  } catch (err) {
    lineError.value = String(err)
  } finally {
    lineSaving.value = false
  }
}

// ---- Admins: correct the original transcript line or the summary --------------------------------
const origEdit = ref<
  | { kind: 'segment'; index: number; text: string; translation: string | null }
  | { kind: 'summary'; text: string }
  | null
>(null)
const origSaving = ref(false)
const origError = ref('')
function editSegment(index: number) {
  const s = video.value!.transcript[index]
  origEdit.value = { kind: 'segment', index, text: s.text, translation: s.translation }
  origError.value = ''
}
function editSummary() {
  if (shown.value) {
    editLine('summary', '', video.value!.summary ?? '', shown.value.summary ?? '')
    return
  }
  origEdit.value = { kind: 'summary', text: video.value!.summary ?? '' }
  origError.value = ''
}
async function saveOriginal() {
  const e = origEdit.value
  const v = video.value
  if (!e || !v) return
  origSaving.value = true
  try {
    if (e.kind === 'segment') {
      const seg = v.transcript[e.index]
      const r = await api.editSegment(props.id, seg.id, e.text, e.translation)
      seg.text = r.text
      seg.translation = r.translation
    } else {
      v.summary = (await api.editSummary(props.id, e.text)).summary
    }
    origEdit.value = null
  } catch (err) {
    origError.value = String(err)
  } finally {
    origSaving.value = false
  }
}

// ---- Members: suggest a fix (the AI can get names and words wrong); the admin gets an email ----
const FIX_PARTS: { value: FixPart; label: string }[] = [
  { value: 'transcript', label: 'Transcript or names' },
  { value: 'translation', label: 'Translation' },
  { value: 'screen', label: 'Text on screen' },
  { value: 'description', label: 'Title or description' },
  { value: 'other', label: 'Something else' },
]
const fix = ref<{ part: FixPart; note: string; atTime: boolean; t: number; sent: boolean } | null>(null)
const fixSending = ref(false)
const fixError = ref('')
const fixParts = computed(() => FIX_PARTS.filter((p) => p.value !== 'translation' || !!tr.value))
function openFix() {
  fix.value = { part: tr.value ? 'translation' : 'transcript', note: '', atTime: now.value > 1, t: now.value, sent: false }
  fixError.value = ''
}
async function sendFix() {
  const f = fix.value
  if (!f) return
  fixSending.value = true
  try {
    const lang = f.part === 'translation' || f.part === 'screen' || f.part === 'description' ? tr.value?.lang ?? '' : ''
    await api.suggestFix(props.id, f.part, lang, f.atTime ? Math.floor(f.t) : null, f.note)
    f.sent = true
  } catch (err) {
    fixError.value = String(err)
  } finally {
    fixSending.value = false
  }
}

// Admin: queue a refresh (worker); the page keeps showing what it has until the next visit.
const refreshNote = ref('')
async function refreshVideo() {
  try {
    const r = await api.refresh(props.id)
    refreshNote.value = r.queued ? 'refresh queued; new lines appear when it is done' : 'a refresh is already waiting'
  } catch (e) {
    refreshNote.value = String(e)
  }
}

// Admin: when the video was first published (an import of upload dates never changes one set here).
const dateEdit = ref<string | null>(null)   // YYYY-MM-DD in the dialog; null: closed
const dateSaving = ref(false)
async function saveDate(value: string | null) {
  if (!video.value) return
  dateSaving.value = true
  try {
    await api.setUploadedOn(props.id, value || null)
    video.value = await api.video(props.id)
    dateEdit.value = null
  } catch (e) {
    error.value = String(e)
  } finally {
    dateSaving.value = false
  }
}

// Admin: scan this video's older screenshots for visible elements (job "elements").
async function scanElements() {
  try {
    const r = await api.scanElements(props.id)
    refreshNote.value = r.queued
      ? `scan of ${r.frames} screenshots queued; searchable in a few minutes`
      : 'a scan is already waiting'
  } catch (e) {
    refreshNote.value = String(e)
  }
}

async function reprocessVideo() {
  const ok = await askConfirm({
    title: 'Reprocess this video from scratch?',
    text: 'The whole analysis runs again: transcript, screenshots and topics are made anew. This deletes:',
    items: ['Its translations', 'Its dubs (spoken translations)', 'Lines corrected by hand'],
    note: 'Screenshots members added stay. Members can pick a language again once it is done.',
    confirmText: 'Reprocess',
    icon: 'mdi-refresh',
    danger: true,
  })
  if (!ok) return
  try {
    await api.reprocess(props.id)
    refreshNote.value = 'reprocess queued'
  } catch (e) {
    refreshNote.value = String(e)
  }
}

async function redoTranslation() {
  if (!tr.value) return
  const lang = tr.value.lang
  await api.deleteTranslation(props.id, lang)
  if (translations.value) delete translations.value.saved[lang]
  await showTranslation(lang)
}

// ---- Subtitles and text on screen --------------------------------------------------------
// The player's own text tracks, so they also show in full screen. Subtitles: the translated
// lines when a translation is shown, else the English translation or the words as spoken; on by
// default only with a translation. Text on screen: its translation, shown at the top of the
// picture while that text is visible; only when the translation has it (otherwise the text is on
// screen already; translations made before 2026-12-04 don't have it: Translate again).
const SUBS_KEY = 'lens.subtitles'
const SCREEN_KEY = 'lens.screenText'
const subsPref = ref(localStorage.getItem(SUBS_KEY))  // 'on' | 'off' | null (default)
const subsOn = computed(() => (subsPref.value ? subsPref.value === 'on' : !!shown.value))
const screenTextOn = ref(localStorage.getItem(SCREEN_KEY) !== 'off')
const screenTexts = computed(() =>
  video.value?.frames.filter((f) => f.has_text && f.ocr_text && shown.value?.ocr?.[f.id]) ?? [])
let subsTrack: TextTrack | null = null
let screenTrack: TextTrack | null = null

function toggleSubs() {
  subsPref.value = subsOn.value ? 'off' : 'on'
  localStorage.setItem(SUBS_KEY, subsPref.value)
}
function toggleScreenText() {
  screenTextOn.value = !screenTextOn.value
  localStorage.setItem(SCREEN_KEY, screenTextOn.value ? 'on' : 'off')
}

// Cue text is parsed like HTML (<i>, <c.class>...): escape the words themselves.
const escapeCue = (t: string) => t.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')

function fillTrack(track: TextTrack, cues: VTTCue[]) {
  while (track.cues?.length) track.removeCue(track.cues[0])
  for (const c of cues) track.addCue(c)
}

function updateTracks() {
  const p = player.value
  const v = video.value
  if (!p || !v) return
  // Tracks added from script can't be removed, so there are two, refilled on every change.
  subsTrack ??= p.addTextTrack('subtitles', 'Subtitles')
  screenTrack ??= p.addTextTrack('captions', 'Text on screen')
  fillTrack(subsTrack, v.transcript.map((s, i) => {
    const words = shown.value ? (shown.value.segments[i] ?? s.text) : (s.translation || s.text)
    return new VTTCue(s.start_s, Math.max(s.end_s, s.start_s + 1), escapeCue(s.sung ? `♪ ${words} ♪` : words))
  }))
  // Each text shows until the picture changes (the next analysed frame), at most 30 s. It
  // appeared somewhere after the previous analysed frame, so it starts halfway back to that
  // frame (at most 10 s early): long videos have a frame only every ~12 s.
  const allTimes = v.frames.map((f) => f.t_s).sort((a, b) => a - b)
  const shownFrom = (t: number) => Math.max(t - 10, ((allTimes.filter((x) => x < t).pop() ?? 0) + t) / 2)
  fillTrack(screenTrack, screenTexts.value.map((f) => {
    const next = allTimes.find((t) => t > f.t_s)
    const end = Math.min(f.t_s + 30, next === undefined ? Infinity : shownFrom(next))
    const words = escapeCue((shown.value?.ocr?.[f.id] ?? '').slice(0, 300))
    const cue = new VTTCue(shownFrom(f.t_s), Math.max(f.t_s + 2, end), `<c.screen>${words}</c>`)
    cue.line = 0  // top of the picture, clear of the subtitles
    return cue
  }))
  subsTrack.mode = subsOn.value ? 'showing' : 'hidden'
  screenTrack.mode = screenTextOn.value && shown.value ? 'showing' : 'hidden'
}
watch([video, shown, subsOn, screenTextOn, player], updateTracks)

// ---- Dubbed audio ----------------------------------------------------------------------------
// A translated voice track made once per language by the worker (local voices, no Gemini), then
// saved for everyone. It plays alongside the video, kept in step with it; the video's own sound
// is turned down meanwhile, and back up while a song plays (sung lines aren't dubbed).
const DUCKED = 0.2  // the original sound under the dub
const dubs = ref<DubList | null>(null)
const dubAudio = ref<HTMLAudioElement | null>(null)
const dubOn = ref(false)  // off on every video: the member turns it on with "Dubbed audio"
const dubError = ref('')
let dubTimer: ReturnType<typeof setTimeout> | undefined
const dub = computed(() => (tr.value ? dubs.value?.dubs[tr.value.lang] ?? null : null))
const canDub = computed(() => !!shown.value && !!tr.value && !!dubs.value?.languages.includes(tr.value.lang))
const dubPlaying = computed(() => dubOn.value && dub.value?.status === 'done' && !!dub.value.url)

async function loadDubs() {
  dubs.value = await api.dubs(props.id)
  for (const d of Object.values(dubs.value.dubs)) followDub(d.lang)
}

function followDub(lang: string) {
  const d = dubs.value?.dubs[lang]
  if (!d || (d.status !== 'queued' && d.status !== 'working')) return
  clearTimeout(dubTimer)
  dubTimer = setTimeout(async () => {
    try {
      if (dubs.value) dubs.value.dubs[lang] = await api.dub(props.id, lang)
      followDub(lang)
    } catch (e) {
      dubError.value = String(e)
    }
  }, 4000)
}

async function makeDub(again = false) {
  const lang = tr.value?.lang
  if (!lang || !dubs.value) return
  dubError.value = ''
  try {
    if (again) await api.deleteDub(props.id, lang)
    dubs.value.dubs[lang] = await api.requestDub(props.id, lang)
    setDub(true)
    followDub(lang)
  } catch (e) {
    dubError.value = String(e)
  }
}

// The dub button is one switch: on plays the saved dub, or asks for it when there is none yet
// (it then plays once ready); off stops it.
const dubMaking = computed(() => dub.value?.status === 'queued' || dub.value?.status === 'working')
const dubWanted = computed(() => dubOn.value && (dub.value?.status === 'done' || dubMaking.value))

function toggleDub() {
  if (dubWanted.value) setDub(false)
  else if (dub.value?.status === 'done' || dubMaking.value) setDub(true)
  else makeDub()
}

function setDub(on: boolean) {
  dubOn.value = on
  syncDub(true)
}

// The video's sound goes through a Web Audio gain to turn it down. Made on first use, after the
// member has clicked something: browsers keep audio off until then.
let audioCtx: AudioContext | null = null
let duckGain: GainNode | null = null
function ensureDucking() {
  if (audioCtx || !player.value) return
  try {
    audioCtx = new AudioContext()
    duckGain = audioCtx.createGain()
    audioCtx.createMediaElementSource(player.value).connect(duckGain).connect(audioCtx.destination)
  } catch {
    audioCtx = null  // no Web Audio: the dub plays over the full original sound
  }
}

function setDucking(level: number) {
  if (!audioCtx || !duckGain) return
  if (audioCtx.state === 'suspended') audioCtx.resume().catch(() => {})
  duckGain.gain.setTargetAtTime(level, audioCtx.currentTime, 0.15)
}

function syncDub(force = false) {
  const p = player.value
  const a = dubAudio.value
  if (!p) return
  if (!dubPlaying.value || !a) {
    if (a && !a.paused) a.pause()
    setDucking(1)
    return
  }
  a.playbackRate = p.playbackRate
  a.volume = p.volume
  a.muted = p.muted
  if (force || Math.abs(a.currentTime - p.currentTime) > 0.3) a.currentTime = p.currentTime
  const playing = !p.paused && !p.seeking && p.readyState >= 3
  if (playing) {
    ensureDucking()
    if (a.paused) a.play().catch(() => {})
  } else if (!a.paused) {
    a.pause()
  }
  const t = p.currentTime
  const singing = video.value?.transcript.some((s) => s.sung && t >= s.start_s && t < s.end_s)
  setDucking(singing ? 1 : DUCKED)
}
watch(dubPlaying, () => syncDub(true))

async function load() {
  try {
    const [v, s] = await Promise.all([api.video(props.id), api.streamUrl(props.id)])
    api.videoDates(props.id).then((d) => (dates.value = d)).catch(() => {})
    loadTranslations().catch(() => {})
    loadDubs().catch(() => {})
    video.value = v
    streamUrl.value = s.url
    pollAdded()  // an added screenshot still being described
    const t = Number(route.query.t)
    if (t > 0) {
      await nextTick()
      player.value?.addEventListener('loadedmetadata', () => seek(t), { once: true })
    } else {
      // Where the member left off: start there (not playing yet), unless watched to the end.
      await loadProgress()
      const p = progressOf(props.id)
      if (p && !p.watched && p.position_s > 10 && p.position_s < p.duration_s - 10) {
        await nextTick()
        player.value?.addEventListener('loadedmetadata', () => {
          if (player.value) player.value.currentTime = Math.max(0, p.position_s - 3)
          resumedFrom.value = p.position_s
        }, { once: true })
      }
    }
  } catch (e) {
    error.value = String(e)
  }
}

// Video links expire after an hour. When the player fails on an expired link, get a new one and
// carry on from the same spot (at most once a minute, so a broken video doesn't loop).
let renewedAt = 0
let lastPos = 0   // last real position (a failed or new link reports 0)
let lastTick = 0  // when the position last moved, to tell whether it was playing

// ---- Watch progress (the red bar on thumbnails): saved every 10 s while playing, on pause, at
// the end and when leaving the page.
const resumedFrom = ref<number | null>(null)
const watchedIt = computed(() => !!progressOf(props.id)?.watched)
let lastSaved = 0
function savePosition(keepalive = false) {
  const p = player.value
  if (!p || !Number.isFinite(p.duration) || !p.duration) return
  const pos = p.currentTime || lastPos
  if (pos < 1) return
  saveProgress(props.id, pos, p.duration, keepalive, tr.value?.lang ?? null, dubPlaying.value)
  lastSaved = Date.now()
}
function startOver() {
  resumedFrom.value = null
  if (player.value) player.value.currentTime = 0
}
async function markNotWatched() {
  await clearProgress(props.id)
  resumedFrom.value = null
}
const onPageHide = () => savePosition(true)

function onTime() {
  const t = player.value?.currentTime ?? 0
  now.value = t
  syncDub()
  if (t > 0) {
    lastPos = t
    lastTick = Date.now()
  }
  if (Date.now() - lastSaved > 10_000 && player.value && !player.value.paused) savePosition()
}

async function renewStream() {
  const p = player.value
  if (!p || Date.now() - renewedAt < 60_000) return
  renewedAt = Date.now()
  const at = p.currentTime || lastPos
  const wasPlaying = Date.now() - lastTick < 3000
  try {
    streamUrl.value = (await api.streamUrl(props.id)).url
    await nextTick()
    p.addEventListener('loadedmetadata', () => {
      p.currentTime = at
      if (wasPlaying) p.play().catch(() => {})
    }, { once: true })
  } catch {
    /* the player keeps showing its own error */
  }
}

// Add screenshot: the frame on screen now, taken in the browser (the video is served by this
// site, so the canvas may read it), saved with an optional note; Gemini describes it shortly.
const shot = ref<{ t: number; image: string; note: string } | null>(null)
const shotSaving = ref(false)
const shotError = ref('')

function takeShot() {
  const p = player.value
  if (!p || !p.videoWidth) {
    error.value = 'Start the video first, then pause where the screenshot should be.'
    return
  }
  p.pause()
  const scale = Math.min(1, 1280 / p.videoWidth)
  const canvas = document.createElement('canvas')
  canvas.width = Math.round(p.videoWidth * scale)
  canvas.height = Math.round(p.videoHeight * scale)
  try {
    canvas.getContext('2d')!.drawImage(p, 0, 0, canvas.width, canvas.height)
    let image = canvas.toDataURL('image/jpeg', 0.85)
    if (image.length > 950_000) image = canvas.toDataURL('image/jpeg', 0.6)
    shot.value = { t: p.currentTime, image, note: '' }
    shotError.value = ''
  } catch (e) {
    error.value = `This browser would not take the screenshot (${e}).`
  }
}

async function saveShot() {
  if (!shot.value) return
  shotSaving.value = true
  shotError.value = ''
  try {
    await api.addFrame(props.id, shot.value.t, shot.value.note.trim() || null, shot.value.image)
    shot.value = null
    video.value = await api.video(props.id)
    pollAdded()
  } catch (e) {
    shotError.value = String(e)
  } finally {
    shotSaving.value = false
  }
}

// Admins: take a misread screenshot (scribbles copied as letters) out of "Text on screen".
async function hideText(f: Frame) {
  const ok = await askConfirm({
    title: `Hide the text at ${formatTime(f.t_s)}?`,
    text: 'The screenshot leaves "Text on screen"; it stays in the video\'s screenshots and its description stays searchable.',
    note: 'Reprocessing the video reads the frame again.',
    confirmText: 'Hide',
    icon: 'mdi-eye-off-outline',
  })
  if (!ok) return
  try {
    await api.hideScreenText(props.id, f.id)
    video.value = await api.video(props.id)
  } catch (e) {
    refreshNote.value = String(e)
  }
}

async function removeShot(f: Frame) {
  const ok = await askConfirm({
    title: `Remove the screenshot at ${formatTime(f.t_s)}?`,
    text: 'It disappears from this video and from search.',
    confirmText: 'Remove',
    icon: 'mdi-image-remove-outline',
    danger: true,
  })
  if (!ok) return
  try {
    await api.removeFrame(props.id, f.id)
    video.value = await api.video(props.id)
  } catch (e) {
    error.value = String(e)
  }
}

// An added screenshot is described by the worker within a minute or two: look again until it is.
let addedTimer: ReturnType<typeof setTimeout> | undefined
function pollAdded(tries = 12) {
  clearTimeout(addedTimer)
  if (!tries || !addedShots.value.some((f) => !f.described)) return
  addedTimer = setTimeout(async () => {
    try {
      video.value = await api.video(props.id)
    } catch { /* next try */ }
    pollAdded(tries - 1)
  }, 15000)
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

onMounted(() => {
  load()
  window.addEventListener('pagehide', onPageHide)
})
onUnmounted(() => {
  savePosition(true)
  window.removeEventListener('pagehide', onPageHide)
  clearTimeout(pollTimer)
  clearTimeout(dubTimer)
  clearTimeout(addedTimer)
  audioCtx?.close().catch(() => {})
})
</script>

<template>
  <v-alert v-if="error" type="error" variant="tonal" closable class="mb-4" @click:close="error = ''">{{ error }}</v-alert>
  <v-skeleton-loader v-if="!video && !error" type="image, heading, paragraph" />

  <v-row v-if="video">
    <v-col cols="12" lg="8">
      <div class="player-wrap">
        <video
          ref="player"
          :src="streamUrl"
          :poster="video.thumbnail_url ?? undefined"
          controls
          preload="metadata"
          class="player"
          @timeupdate="onTime"
          @error="renewStream"
          @play="syncDub(true)"
          @pause="syncDub(); savePosition()"
          @ended="savePosition()"
          @seeked="syncDub(true)"
          @waiting="syncDub()"
          @playing="syncDub(true)"
          @ratechange="syncDub()"
          @volumechange="syncDub()"
        />
        <audio v-if="dub?.url" ref="dubAudio" :src="dub.url" preload="auto" @error="loadDubs().catch(() => {})" />
      </div>

      <!-- Series: where this video sits, with previous / next -->
      <v-sheet v-if="seriesNav" border rounded="lg" class="d-flex align-center pa-1 mt-3">
        <v-btn
          :to="seriesNav.prev ? `/videos/${seriesNav.prev.id}` : undefined"
          :disabled="!seriesNav.prev"
          :title="seriesNav.prev?.title"
          variant="text"
          prepend-icon="mdi-skip-previous"
        >
          Previous
        </v-btn>
        <div class="flex-grow-1 text-center text-truncate px-2">
          <RouterLink :to="`/series/${seriesNav.id}`" class="text-primary font-weight-medium">
            <v-icon icon="mdi-folder-play-outline" size="small" class="mr-1" />{{ seriesNav.name }}
          </RouterLink>
          <span v-if="seriesNav.position > 0" class="text-medium-emphasis">
            · {{ seriesNav.position }} of {{ seriesNav.episodes.length }}
          </span>
        </div>
        <v-btn
          :to="seriesNav.next ? `/videos/${seriesNav.next.id}` : undefined"
          :disabled="!seriesNav.next"
          :title="seriesNav.next?.title"
          variant="text"
          append-icon="mdi-skip-next"
        >
          Next
        </v-btn>
      </v-sheet>

      <div class="d-flex flex-wrap align-center ga-2 mt-2">
      <div v-if="resumedFrom !== null || watchedIt" class="text-caption text-medium-emphasis flex-grow-1">
        <template v-if="resumedFrom !== null">
          <v-icon icon="mdi-history" size="x-small" /> Continuing where you left off ({{ formatTime(resumedFrom) }}).
          <a href="#" class="text-primary" @click.prevent="startOver">Start from the beginning</a>
        </template>
        <template v-else>
          <v-icon icon="mdi-check" size="x-small" /> You've watched this.
          <a href="#" class="text-primary" @click.prevent="markNotWatched">Mark as not watched</a>
        </template>
      </div>
        <v-btn
          v-if="video.status === 'ready'"
          class="ml-auto"
          size="small"
          variant="text"
          prepend-icon="mdi-camera-plus-outline"
          title="Pause where something is shown that the screenshots below miss, then add it"
          @click="takeShot"
        >
          Add screenshot
        </v-btn>
      </div>
      <h1 class="text-h5 content-title mt-4 mb-1 editable" dir="auto">
        {{ shown?.title || video.title || 'Untitled' }}
        <v-btn
          v-if="me.isAdmin && shown"
          class="edit-line"
          icon="mdi-pencil-outline"
          size="x-small"
          variant="text"
          density="comfortable"
          title="Correct the translated title"
          @click="editLine('title', '', video.title ?? '', shown.title ?? video.title ?? '')"
        />
      </h1>
      <div v-if="video.uploaded_on || me.isAdmin" class="text-body-2 text-medium-emphasis d-flex align-center ga-1 mb-1">
        <template v-if="video.uploaded_on">
          <v-icon icon="mdi-calendar-blank-outline" size="small" />
          <span :title="video.uploaded_on_source === 'manual' ? 'Set by an admin' : 'From the channel\'s list of upload dates'">
            Uploaded {{ formatDay(video.uploaded_on) }}
          </span>
        </template>
        <v-btn
          v-if="me.isAdmin"
          :icon="video.uploaded_on ? 'mdi-pencil-outline' : undefined"
          :prepend-icon="video.uploaded_on ? undefined : 'mdi-calendar-plus'"
          :text="video.uploaded_on ? undefined : 'Add upload date'"
          size="x-small"
          variant="text"
          density="comfortable"
          title="When the video was first published"
          @click="dateEdit = video.uploaded_on ?? ''"
        />
      </div>
      <v-dialog :model-value="dateEdit !== null" max-width="360" @update:model-value="(v) => !v && (dateEdit = null)">
        <v-card v-if="dateEdit !== null" title="Upload date">
          <v-card-text>
            <p class="text-body-2 text-medium-emphasis mb-3">When this video was first published. Lists sort by it.</p>
            <v-text-field v-model="dateEdit" type="date" label="Date" :max="new Date().toISOString().slice(0, 10)" autofocus />
          </v-card-text>
          <v-card-actions>
            <v-btn v-if="video.uploaded_on" variant="text" color="error" :loading="dateSaving" @click="saveDate(null)">Clear</v-btn>
            <v-spacer />
            <v-btn variant="text" @click="dateEdit = null">Cancel</v-btn>
            <v-btn color="primary" variant="flat" :loading="dateSaving" :disabled="!dateEdit" @click="saveDate(dateEdit)">Save</v-btn>
          </v-card-actions>
        </v-card>
      </v-dialog>
      <v-chip v-if="video.status !== 'ready'" color="warning" variant="tonal" prepend-icon="mdi-progress-clock" class="mb-2">
        Analysis: {{ video.status }}
      </v-chip>
      <!-- Translate: pick a language; made once with Gemini, then saved for everyone -->
      <div v-if="video.status === 'ready'" class="d-flex flex-wrap align-center ga-2 mt-4 mb-1">
        <v-menu v-if="translations" v-model="langMenu" :close-on-content-click="false">
          <template #activator="{ props: menu }">
            <v-btn v-bind="menu" color="blue-darken-2" variant="flat" rounded="pill" prepend-icon="mdi-translate" append-icon="mdi-menu-down" class="translate-btn">
              {{ tr ? langName(tr.lang) : 'Translate' }}
            </v-btn>
          </template>
          <v-list density="compact" max-height="460" min-width="260">
            <div class="px-3 pt-1 pb-2">
              <v-text-field
                v-model="langSearch"
                placeholder="Find or type a language"
                prepend-inner-icon="mdi-magnify"
                density="compact"
                variant="outlined"
                hide-details
                autofocus
                maxlength="40"
                @keydown.enter="sortedLanguages.length === 1 ? pickLanguage(sortedLanguages[0].code) : typedLanguage && pickLanguage(typedLanguage)"
              />
            </div>
            <v-list-item v-if="tr && !langSearch" prepend-icon="mdi-undo" title="Original" @click="langMenu = false; showTranslation(null)" />
            <v-divider v-if="tr && !langSearch" />
            <v-list-item
              v-if="typedLanguage"
              prepend-icon="mdi-plus"
              :title="`Translate into ${typedLanguage}`"
              subtitle="Not in the list: Gemini will try"
              @click="pickLanguage(typedLanguage)"
            />
            <v-list-item
              v-for="l in sortedLanguages"
              :key="l.code"
              :title="l.name"
              :active="tr?.lang === l.code"
              @click="pickLanguage(l.code)"
            >
              <template #append>
                <span v-if="translations.saved[l.code] === 'done'" class="text-caption text-medium-emphasis ml-4">saved</span>
              </template>
            </v-list-item>
          </v-list>
        </v-menu>
        <!-- On/off switches for the player: black (white in dark mode) when on -->
        <v-btn
          v-if="video.transcript.length"
          :class="['pill-btn', { 'toggle-on': subsOn }]"
          variant="flat"
          rounded="pill"
          :prepend-icon="subsOn ? 'mdi-closed-caption' : 'mdi-closed-caption-outline'"
          :aria-pressed="subsOn"
          title="Show the transcript as subtitles in the player"
          @click="toggleSubs"
        >
          Subtitles
        </v-btn>
        <v-btn
          v-if="shown && screenTexts.length"
          :class="['pill-btn', { 'toggle-on': screenTextOn }]"
          variant="flat"
          rounded="pill"
          prepend-icon="mdi-text-box-outline"
          :aria-pressed="screenTextOn"
          title="Show the translated text on screen at the top of the picture"
          @click="toggleScreenText"
        >
          Text on screen
        </v-btn>
        <v-btn
          v-if="canDub"
          :class="['pill-btn', { 'toggle-on': dubWanted }]"
          variant="flat"
          rounded="pill"
          :prepend-icon="dubMaking ? 'mdi-progress-clock' : 'mdi-account-voice'"
          :aria-pressed="dubWanted"
          title="Hear the translation spoken, with the original sound turned down"
          @click="toggleDub"
        >
          Dubbed audio
        </v-btn>
        <v-btn
          class="pill-btn"
          variant="flat"
          rounded="pill"
          prepend-icon="mdi-pencil-box-outline"
          title="Tell the admin about a wrong name, word or translation"
          @click="openFix"
        >
          Suggest a fix
        </v-btn>
      </div>
      <!-- What is happening: translation and dub progress, notes, admin actions -->
      <div v-if="tr" class="text-caption text-medium-emphasis">
        <template v-if="tr.status === 'working'">
          <v-progress-circular indeterminate size="14" width="2" class="mr-1" />
          Translating into {{ langName(tr.lang) }}<template v-if="tr.parts_total > 1">: part {{ Math.min(tr.parts_done + 1, tr.parts_total) }} of {{ tr.parts_total }}</template>
        </template>
        <template v-else-if="shown">
          Machine translation.
          <a href="#" class="text-primary" @click.prevent="showTranslation(null)">Show original</a>
          <template v-if="me.isAdmin"> · <a href="#" class="text-primary" @click.prevent="redoTranslation">Translate again</a></template>
          <template v-if="dubMaking">
            · <v-progress-circular indeterminate size="12" width="2" class="mx-1" />
            <template v-if="dub?.status === 'queued'">Dubbed audio: waiting for the worker</template>
            <template v-else>Dubbed audio: line {{ dub?.parts_done }} of {{ dub?.parts_total }}</template>
          </template>
          <template v-else-if="me.isAdmin && dub?.status === 'done'"> · <a href="#" class="text-primary" @click.prevent="makeDub(true)">Dub again</a></template>
        </template>
      </div>
      <v-alert v-if="dub?.status === 'failed' && canDub && dubOn" type="warning" variant="tonal" density="compact" class="mb-2">
        {{ dub.error }}
      </v-alert>
      <v-alert v-if="dubError" type="warning" variant="tonal" density="compact" closable class="mb-2" @click:close="dubError = ''">
        {{ dubError }}
      </v-alert>
      <v-alert v-if="trError" type="warning" variant="tonal" density="compact" closable class="mb-2" @click:close="trError = ''">
        {{ trError }}
      </v-alert>

      <p v-if="shown?.summary || video.summary || me.isAdmin" class="text-body-1 mt-4 mb-3 editable" dir="auto">
        {{ shown?.summary || video.summary }}
        <v-btn
          v-if="me.isAdmin"
          class="edit-line"
          icon="mdi-pencil-outline"
          size="x-small"
          variant="text"
          density="comfortable"
          :title="shown ? 'Correct the translated description' : 'Correct the description'"
          @click="editSummary"
        />
      </p>

      <!-- Tags: AI tags, member tags (removable by their author or an admin), add a tag -->
      <div class="d-flex flex-wrap align-center ga-2 mb-2">
        <v-chip
          v-for="t in aiTags"
          :key="`ai-${t.id}`"
          :to="{ path: '/', query: { tag: t.slug } }"
          variant="tonal"
          color="primary"
          prepend-icon="mdi-creation-outline"
          :title="shown?.tags?.[t.id] ? t.name : undefined"
        >
          <span dir="auto">{{ tagName(t) }}</span>
        </v-chip>
        <v-chip
          v-for="t in memberTags"
          :key="`m-${t.id}`"
          :to="{ path: '/', query: { tag: t.slug } }"
          variant="tonal"
          color="secondary"
          prepend-icon="mdi-account-outline"
          :closable="t.created_by === me.sub || me.isAdmin"
          :title="`Added by ${t.created_by_name}`"
          @click:close.prevent="removeTag(t.id)"
        >
          <span dir="auto">{{ tagName(t) }}</span>
        </v-chip>
        <v-text-field
          v-model="newTag"
          placeholder="Add a topic"
          maxlength="80"
          prepend-inner-icon="mdi-tag-plus-outline"
          density="compact"
          max-width="200"
          rounded="pill"
          :loading="busy"
          @keydown.enter="addTag"
        />
      </div>

      <!-- Admin: run the analysis again. Refresh keeps transcript, translations, dubs and
           corrections; Reprocess starts from scratch (after a confirm) -->
      <div v-if="me.isAdmin" class="d-flex flex-wrap align-center ga-2 mb-3">
        <v-btn
          v-if="video.status === 'ready'"
          size="small"
          variant="tonal"
          prepend-icon="mdi-update"
          class="admin-btn"
          title="Analyse again and add only new lines and slides; translations, dubs and corrections stay"
          @click="refreshVideo"
        >
          Refresh analysis
        </v-btn>
        <v-btn
          size="small"
          variant="tonal"
          prepend-icon="mdi-restart"
          class="admin-btn"
          title="Analyse again from scratch; deletes translations, dubs and corrected lines"
          @click="reprocessVideo"
        >
          Reprocess from scratch
        </v-btn>
        <v-btn
          v-if="video.status === 'ready' && video.elements_missing > 0"
          size="small"
          variant="tonal"
          prepend-icon="mdi-image-search-outline"
          class="admin-btn"
          :title="`List what is visible in this video's ${video.elements_missing} older screenshots, so search finds it (about $${(video.elements_missing * 0.00025).toFixed(3)})`"
          @click="scanElements"
        >
          Scan for visible elements
        </v-btn>
        <span v-if="refreshNote" class="text-caption text-medium-emphasis">{{ refreshNote }}</span>
      </div>

      <template v-if="keyVisuals.length">
        <h2 class="section-title"><v-icon icon="mdi-image-search-outline" class="mr-2" /><span dir="auto">{{ label('key_visuals', 'Key visuals') }}</span></h2>
        <v-chip-group v-if="visualKinds.length > 1" v-model="visualKind" color="primary" class="mb-2">
          <v-chip v-for="k in visualKinds" :key="k" :value="k" :prepend-icon="VISUAL_KINDS[k]?.icon" variant="tonal" size="small" filter>
            {{ kindLabel(k) }}
          </v-chip>
        </v-chip-group>
        <v-row dense>
          <v-col v-for="f in shownVisuals" :key="f.id" cols="6" sm="4" md="3">
            <v-card variant="flat" border class="h-100" @click="enlarged = f">
              <v-img :src="f.screenshot_url!" :alt="f.subject ?? ''" aspect-ratio="16/9" cover />
              <v-card-text class="pa-2">
                <div class="text-body-2 font-weight-medium clamp-2" dir="auto">{{ visualName(f) }}</div>
                <div class="d-flex align-center ga-1 mt-1 text-caption text-medium-emphasis">
                  <v-icon :icon="VISUAL_KINDS[f.subject_kind!]?.icon" size="small" />
                  {{ formatTime(f.t_s) }}
                </div>
              </v-card-text>
            </v-card>
          </v-col>
        </v-row>
      </template>

      <template v-if="addedShots.length">
        <h2 class="section-title"><v-icon icon="mdi-camera-plus-outline" class="mr-2" />Added screenshots</h2>
        <v-row dense>
          <v-col v-for="f in addedShots" :key="f.id" cols="12" sm="6" md="4">
            <v-card variant="flat" border class="h-100" @click="enlarged = f">
              <v-img :src="f.screenshot_url!" :alt="f.note ?? f.description ?? ''" aspect-ratio="16/9" cover />
              <v-card-text class="pa-2 text-body-2">
                <div class="d-flex align-center ga-1">
                  <v-chip size="x-small" variant="tonal" color="primary" @click.stop="seek(f.t_s)">{{ formatTime(f.t_s) }}</v-chip>
                  <span class="text-caption text-medium-emphasis text-truncate">by {{ f.added_by_name ?? 'a member' }}</span>
                  <v-spacer />
                  <v-btn
                    v-if="f.can_remove"
                    icon="mdi-delete-outline"
                    size="x-small"
                    variant="text"
                    title="Remove this screenshot"
                    @click.stop="removeShot(f)"
                  />
                </div>
                <div v-if="f.note" class="font-weight-medium mt-1 clamp-2" dir="auto">{{ f.note }}</div>
                <div v-if="f.described" class="text-medium-emphasis clamp-2" dir="auto">{{ visualNote(f) }}</div>
                <div v-else class="text-caption text-medium-emphasis"><v-icon icon="mdi-progress-clock" size="x-small" /> Being described…</div>
              </v-card-text>
            </v-card>
          </v-col>
        </v-row>
      </template>

      <v-dialog :model-value="!!shot" max-width="720" @update:model-value="(v) => !v && (shot = null)">
        <v-card v-if="shot" title="Add screenshot">
          <v-img :src="shot.image" max-height="50vh" contain class="bg-black" />
          <v-card-text>
            <p class="text-body-2 text-medium-emphasis mb-3">
              At {{ formatTime(shot.t) }}. The AI describes it like the other screenshots, so it can be found in search.
            </p>
            <v-text-field
              v-model="shot.note"
              label="What does it show? (optional)"
              placeholder="e.g. Eye of Providence on the wall behind him"
              counter="300"
              maxlength="300"
              autofocus
              @keyup.enter="saveShot"
            />
            <v-alert v-if="shotError" type="error" variant="tonal" density="compact">{{ shotError }}</v-alert>
          </v-card-text>
          <v-card-actions>
            <v-spacer />
            <v-btn variant="text" @click="shot = null">Cancel</v-btn>
            <v-btn color="primary" variant="flat" :loading="shotSaving" @click="saveShot">Add</v-btn>
          </v-card-actions>
        </v-card>
      </v-dialog>

      <v-dialog :model-value="!!lineEdit" max-width="720" @update:model-value="lineEdit = null">
        <v-card v-if="lineEdit">
          <v-card-title class="text-subtitle-1">Correct the translation</v-card-title>
          <v-card-text>
            <div class="text-caption text-medium-emphasis mb-1">Original</div>
            <p class="text-body-2 mb-4 original-line" dir="auto">{{ lineEdit.original }}</p>
            <v-textarea
              v-model="lineEdit.text"
              :label="tr?.lang_name ?? 'Translation'"
              auto-grow
              rows="2"
              variant="outlined"
              dir="auto"
              autofocus
              hide-details="auto"
              :error-messages="lineError"
            />
            <p v-if="lineEdit.group === 'segments' && dub?.status === 'done'" class="text-caption text-medium-emphasis mt-2">
              The dubbed audio keeps the old line until you choose Dub again.
            </p>
          </v-card-text>
          <v-card-actions>
            <v-spacer />
            <v-btn variant="text" @click="lineEdit = null">Cancel</v-btn>
            <v-btn color="primary" variant="flat" :loading="lineSaving" :disabled="!lineEdit.text.trim()" @click="saveLine">Save</v-btn>
          </v-card-actions>
        </v-card>
      </v-dialog>

      <v-dialog :model-value="!!origEdit" max-width="720" @update:model-value="origEdit = null">
        <v-card v-if="origEdit">
          <v-card-title class="text-subtitle-1">
            {{ origEdit.kind === 'segment' ? 'Correct the transcript line' : 'Correct the description' }}
          </v-card-title>
          <v-card-text>
            <v-textarea
              v-model="origEdit.text"
              :label="origEdit.kind === 'segment' ? 'What is said' : 'Description'"
              auto-grow
              :rows="origEdit.kind === 'segment' ? 2 : 4"
              variant="outlined"
              dir="auto"
              autofocus
              hide-details="auto"
              :error-messages="origEdit.kind === 'segment' && origEdit.translation === null ? origError : ''"
            />
            <v-textarea
              v-if="origEdit.kind === 'segment' && origEdit.translation !== null"
              v-model="origEdit.translation"
              label="English translation"
              auto-grow
              rows="2"
              variant="outlined"
              class="mt-3"
              hide-details="auto"
              :error-messages="origError"
            />
            <p v-if="origEdit.kind === 'summary' && origError" class="text-error text-caption mt-1">{{ origError }}</p>
            <p class="text-caption text-medium-emphasis mt-2">
              <template v-if="origEdit.kind === 'segment'">
                Saved translations into other languages keep their own line; correct those from the translation.
              </template>
              <template v-else>
                Kept when the summary is made again. Leave it empty to let the next analysis write it.
                Saved translations keep their own description.
              </template>
            </p>
          </v-card-text>
          <v-card-actions>
            <v-spacer />
            <v-btn variant="text" @click="origEdit = null">Cancel</v-btn>
            <v-btn color="primary" variant="flat" :loading="origSaving"
                   :disabled="origEdit.kind === 'segment' && !origEdit.text.trim()" @click="saveOriginal">Save</v-btn>
          </v-card-actions>
        </v-card>
      </v-dialog>

      <v-dialog :model-value="!!fix" max-width="580" @update:model-value="fix = null">
        <v-card v-if="fix">
          <v-card-title class="text-subtitle-1">Suggest a fix</v-card-title>
          <v-card-text v-if="fix.sent">
            Thank you. The admin has been told and will have a look.
          </v-card-text>
          <v-card-text v-else>
            <p class="text-body-2 text-medium-emphasis mb-3">
              The transcript and translations are made by AI, so names and words can come out wrong.
              What needs fixing?
            </p>
            <v-chip-group v-model="fix.part" mandatory selected-class="text-primary" column class="mb-2">
              <v-chip v-for="p in fixParts" :key="p.value" :value="p.value" variant="outlined" filter>{{ p.label }}</v-chip>
            </v-chip-group>
            <v-textarea
              v-model="fix.note"
              label="Comment (optional)"
              placeholder="For example: the name is Ribbentrop, not ribetrop"
              auto-grow
              rows="3"
              variant="outlined"
              maxlength="1000"
              autofocus
              hide-details="auto"
              :error-messages="fixError"
            />
            <v-checkbox
              v-if="fix.t > 1"
              v-model="fix.atTime"
              :label="`It's around ${formatTime(fix.t)} in the video`"
              density="compact"
              hide-details
              class="mt-2"
            />
          </v-card-text>
          <v-card-actions>
            <v-spacer />
            <template v-if="fix.sent">
              <v-btn color="primary" variant="flat" @click="fix = null">Close</v-btn>
            </template>
            <template v-else>
              <v-btn variant="text" @click="fix = null">Cancel</v-btn>
              <v-btn color="primary" variant="flat" :loading="fixSending" @click="sendFix">Send</v-btn>
            </template>
          </v-card-actions>
        </v-card>
      </v-dialog>

      <v-dialog :model-value="!!enlarged" max-width="1100" @update:model-value="enlarged = null">
        <v-card v-if="enlarged">
          <v-img :src="enlarged.screenshot_url!" :alt="enlarged.subject ?? ''" max-height="75vh" contain />
          <v-card-text class="d-flex flex-wrap align-center ga-2">
            <v-icon v-if="enlarged.subject_kind" :icon="VISUAL_KINDS[enlarged.subject_kind]?.icon" />
            <span class="text-subtitle-1 font-weight-medium" dir="auto">{{ enlarged.note || visualName(enlarged) }}</span>
            <span class="text-medium-emphasis" dir="auto">{{ visualNote(enlarged) }}</span>
          </v-card-text>
          <v-card-actions>
            <v-spacer />
            <v-btn variant="text" @click="enlarged = null">Close</v-btn>
            <v-btn color="primary" variant="flat" prepend-icon="mdi-play" @click="seek(enlarged.t_s); enlarged = null">
              Play from {{ formatTime(enlarged.t_s) }}
            </v-btn>
          </v-card-actions>
        </v-card>
      </v-dialog>

      <template v-if="dates.length">
        <h2 class="section-title"><v-icon icon="mdi-timeline-clock-outline" class="mr-2" /><span dir="auto">{{ label('dates', 'Dates mentioned') }}</span></h2>
        <v-card variant="flat" border class="mb-6">
          <v-list density="compact" class="py-0">
            <template v-for="(d, i) in dates" :key="d.id">
              <v-divider v-if="i" />
              <v-list-item :class="{ 'cursor-pointer': d.t_s != null }" @click="d.t_s != null && seek(d.t_s)">
                <template #prepend>
                  <span class="date-when">{{ formatWhen(d) }}</span>
                </template>
                <v-list-item-title class="text-body-2" dir="auto">{{ dateEvent(d) }}</v-list-item-title>
                <template #append>
                  <span v-if="d.t_s != null" class="text-caption text-medium-emphasis">{{ formatTime(d.t_s) }}</span>
                </template>
              </v-list-item>
            </template>
          </v-list>
        </v-card>
      </template>

      <template v-if="screenshots.length">
        <h2 class="section-title"><v-icon icon="mdi-text-box-outline" class="mr-2" /><span dir="auto">{{ label('ocr', 'Text on screen') }}</span></h2>
        <v-row dense>
          <v-col v-for="f in screenshots" :key="f.id" cols="12" sm="6" md="4">
            <v-card variant="flat" border class="h-100" @click="seek(f.t_s)">
              <v-img :src="f.screenshot_url!" :alt="f.ocr_text ?? ''" aspect-ratio="16/9" cover />
              <v-card-text class="pa-2 text-body-2">
                <v-chip size="x-small" variant="tonal" color="primary" class="mr-1">{{ formatTime(f.t_s) }}</v-chip>
                <span
                  dir="auto"
                  class="screen-text"
                  :class="{ 'clamp-10': isLongText(f) && !openText.has(f.id) }"
                >{{ ocrText(f) }}</span>
                <a
                  v-if="isLongText(f)"
                  href="#"
                  class="d-block text-primary text-caption mt-1"
                  @click.prevent.stop="toggleText(f.id)"
                >{{ openText.has(f.id) ? 'Show less' : 'Show all' }}</a>
                <div v-if="me.isAdmin" class="text-right">
                  <v-btn
                    size="x-small"
                    variant="text"
                    prepend-icon="mdi-eye-off-outline"
                    title="Not readable text: take this screenshot out of Text on screen"
                    @click.stop="hideText(f)"
                  >
                    Hide
                  </v-btn>
                  <v-btn
                    v-if="shown?.ocr?.[f.id]"
                    size="x-small"
                    variant="text"
                    prepend-icon="mdi-pencil-outline"
                    @click.stop="editLine('ocr', String(f.id), f.ocr_text ?? '', shown.ocr[f.id])"
                  >
                    Correct
                  </v-btn>
                </div>
              </v-card-text>
            </v-card>
          </v-col>
        </v-row>
      </template>

      <template v-if="video.music.length">
        <h2 class="section-title"><v-icon icon="mdi-music-note-outline" class="mr-2" />Music</h2>
        <v-card variant="flat" border>
          <v-list class="py-0">
            <template v-for="(m, i) in video.music" :key="i">
              <v-divider v-if="i" />
              <v-list-item class="py-2" @click="m.start_s != null && seek(m.start_s)">
                <template #prepend>
                  <v-avatar size="56" rounded="lg" color="surface-variant" class="mr-3">
                    <v-img v-if="m.cover_url" :src="m.cover_url" :alt="m.album ?? 'Album cover'" cover />
                    <v-icon v-else icon="mdi-music" />
                  </v-avatar>
                </template>
                <v-list-item-title class="font-weight-medium text-wrap">{{ m.title ?? 'Unknown title' }}</v-list-item-title>
                <v-list-item-subtitle>{{ m.artist ?? 'Unknown artist' }}</v-list-item-subtitle>
                <v-list-item-subtitle v-if="m.album" class="text-caption">{{ m.album }}</v-list-item-subtitle>
                <template #append>
                  <div class="d-flex align-center ga-1">
                    <v-chip v-if="m.start_s != null" size="x-small" variant="tonal" color="primary">{{ formatTime(m.start_s) }}</v-chip>
                    <v-btn
                      v-if="m.musicbrainz_url"
                      :href="m.musicbrainz_url"
                      target="_blank"
                      rel="noopener noreferrer"
                      icon="mdi-open-in-new"
                      size="x-small"
                      variant="text"
                      title="Album on MusicBrainz"
                      @click.stop
                    />
                  </div>
                </template>
              </v-list-item>
            </template>
          </v-list>
        </v-card>
      </template>

      <h2 class="section-title"><v-icon icon="mdi-note-text-outline" class="mr-2" />Notes</h2>
      <v-card variant="flat" border class="mb-3">
        <v-list v-if="video.notes.length" class="py-0">
          <template v-for="(n, i) in video.notes" :key="n.id">
            <v-divider v-if="i" />
            <v-list-item class="py-2">
              <div class="d-flex align-center ga-2 mb-1">
                <v-chip
                  v-if="n.t_s != null"
                  size="x-small"
                  variant="tonal"
                  color="primary"
                  prepend-icon="mdi-play"
                  @click="seek(n.t_s)"
                >
                  {{ formatTime(n.t_s) }}
                </v-chip>
                <span class="text-body-2 font-weight-medium">{{ n.author_name }}</span>
                <v-spacer />
                <v-btn
                  v-if="n.author_sub === me.sub || me.isAdmin"
                  icon="mdi-delete-outline"
                  size="x-small"
                  variant="text"
                  title="Delete note"
                  @click="deleteNote(n.id)"
                />
              </div>
              <div class="note-body text-body-2">{{ n.body }}</div>
            </v-list-item>
          </template>
        </v-list>
        <v-card-text v-else class="text-medium-emphasis">No notes yet.</v-card-text>
      </v-card>
      <v-textarea v-model="newNote" rows="3" auto-grow maxlength="10000" placeholder="Add a note for all members" />
      <div class="d-flex align-center ga-2 mt-2">
        <v-checkbox-btn v-if="now > 0" v-model="noteAtTime" :label="`at ${formatTime(now)}`" density="compact" />
        <v-spacer />
        <v-btn color="primary" :disabled="busy || !newNote.trim()" :loading="busy" prepend-icon="mdi-send" @click="addNote">
          Add note
        </v-btn>
      </div>
    </v-col>

    <!-- Transcript: follows playback, click a line to jump there -->
    <v-col cols="12" lg="4">
      <v-card variant="flat" border class="transcript">
        <v-card-title class="d-flex align-center text-subtitle-1">
          <v-icon icon="mdi-subtitles-outline" class="mr-2" /><span dir="auto">{{ label('transcript', 'Transcript') }}</span>
        </v-card-title>
        <v-divider />
        <div class="transcript-body">
          <p v-if="!video.transcript.length" class="text-medium-emphasis pa-4">No transcript yet.</p>
          <div
            v-for="(s, i) in video.transcript"
            :key="i"
            :class="['segment', { active: i === activeSegment }]"
            @click="seek(s.start_s)"
          >
            <span class="seg-time">{{ formatTime(s.start_s) }}</span>
            <v-icon v-if="s.sung" icon="mdi-music-note" size="x-small" class="mr-1" title="Sung" />
            <template v-if="shown">
              <span dir="auto" :class="{ sung: s.sung }">{{ shown.segments[i] ?? s.text }}</span>
              <v-btn
                v-if="me.isAdmin"
                class="edit-line"
                icon="mdi-pencil-outline"
                size="x-small"
                variant="text"
                density="comfortable"
                title="Correct this translated line"
                @click.stop="editLine('segments', String(i), s.text, shown.segments[i] ?? s.text)"
              />
            </template>
            <template v-else>
              <span :class="{ sung: s.sung }">{{ s.text }}</span>
              <em v-if="s.translation" class="translation">{{ s.translation }}</em>
              <v-btn
                v-if="me.isAdmin"
                class="edit-line"
                icon="mdi-pencil-outline"
                size="x-small"
                variant="text"
                density="comfortable"
                title="Correct this transcript line"
                @click.stop="editSegment(i)"
              />
            </template>
          </div>
        </div>
      </v-card>
    </v-col>
  </v-row>
</template>

<style scoped>
/* Admins' pencil on a transcript line, the title or the description: always there (faint), so it
   is found without hovering (and works on touch screens); stronger on the hovered line. */
.segment .edit-line, .editable .edit-line { opacity: 0.35; margin-left: 2px; }
.segment:hover .edit-line, .editable:hover .edit-line, .edit-line:focus-visible { opacity: 0.9; }
.original-line { white-space: pre-wrap; }
.translate-btn, .pill-btn, .admin-btn { text-transform: none; letter-spacing: normal; font-weight: 600; }
/* Player switches, the same in light and dark mode: off white with black text, on black with
   white text. The thin border keeps a white switch visible on a white page (and a black one on a
   dark page). */
.pill-btn {
  background: #fff !important;
  color: #000 !important;
  border: 1px solid rgba(var(--v-theme-on-surface), 0.6) !important;
}
.pill-btn.toggle-on {
  background: #000 !important;
  color: #fff !important;
}
.sung { font-style: italic; }
.date-when { width: 130px; flex-shrink: 0; font-weight: 600; font-size: 0.875rem; }
</style>
