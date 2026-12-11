import { getToken, sessionExpired } from './auth'

export interface Tag {
  id: number
  name: string
  slug: string
  kind: string
  source?: 'ai' | 'member'
  t_s?: number | null
  created_by?: string | null
  created_by_name?: string | null
}

export interface VideoSummary {
  id: string
  title: string
  duration_s: number | null
  posted_at: string | null
  /** When it was first published on the channel (YYYY-MM-DD), where known. */
  uploaded_on?: string | null
  summary: string | null
  thumbnail_url: string | null
  tags: Tag[]
  series_id?: number | null
  series_name?: string | null
  episode?: number | null
}

export interface Episode { id: string; title: string; episode: number | null; duration_s: number | null; summary?: string | null; thumbnail_url?: string | null }
export interface SeriesSummary { id: number; name: string; slug: string; description: string | null; episode_count: number; total_duration_s: number | null; thumbnail_url: string | null }
export interface SeriesDetail { id: number; name: string; slug: string; description: string | null; episodes: Episode[] }

export interface Segment { id: number; start_s: number; end_s: number; text: string; language: string | null; translation: string | null; sung: boolean }
export interface Frame {
  id: number
  t_s: number
  has_text: boolean
  ocr_text: string | null
  description: string | null
  screenshot_url: string | null
  /** A notable thing the frame shows ("Great Sphinx of Giza"), with its kind; null otherwise. */
  subject: string | null
  subject_kind: string | null
  /** Things visible in the frame, comma-separated ("owl statue, Eye of Providence"). */
  elements: string | null
  /** 'member': a screenshot a member added (with their note), 'ai': from the analysis. */
  source: 'ai' | 'member'
  note: string | null
  added_by_name: string | null
  added_at: string | null
  /** Gemini has looked at it (an added screenshot waits a minute or so). */
  described: boolean
  can_remove: boolean
}

/** Tags as a network: linked when they appear on the same videos. */
export interface TagNode { id: number; name: string; slug: string; kind: string; video_count: number }
export interface TagLink { source: number; target: number; shared: number }
export interface Connections { nodes: TagNode[]; links: TagLink[]; tagged_videos: number }

/** One song and the videos it plays in (times = seconds where it starts in that video). */
export interface Song {
  title: string
  artist: string | null
  album: string | null
  cover_url: string | null
  musicbrainz_url: string | null
  fingerprinted: boolean
  videos: { video_id: string; title: string; thumbnail_url: string | null; times: number[] }[]
}
export interface Track {
  start_s: number | null
  end_s: number | null
  title: string | null
  artist: string | null
  album: string | null
  source: string
  cover_url: string | null
  musicbrainz_url: string | null
}
export interface Note { id: number; t_s: number | null; body: string; author_sub: string; author_name: string; created_at: string }

export interface VideoDetail extends VideoSummary {
  uploaded_on_source: 'import' | 'manual' | null
  /** Screenshots not yet scanned for visible elements (videos analysed before that existed). */
  elements_missing: number
  description: string | null
  status: string
  transcript: Segment[]
  frames: Frame[]
  music: Track[]
  notes: Note[]
  series: { id: number; name: string; episodes: Episode[] } | null
}

export interface ProcessingStatus {
  // Watchable videos analysed with an older version; refreshing: refreshes queued or running
  outdated: { videos: number; hours: number; refreshing: number }
  videos: Record<string, number>
  analyzed: number
  jobs: Record<string, number>
  done_last_hour: number
  running: { id: string; title: string; started_at: string }[]
  recent_failures: { id: string; title: string; error: string | null; updated_at: string }[]
}

export interface SearchHit { video_id: string; title: string; t_s: number | null; kind: string; snippet: string }
export interface VideoHit {
  video_id: string
  title: string
  duration_s: number | null
  thumbnail_url: string | null
  series_name: string | null
  snippet: string | null
}
/** A date mentioned in a video. Years are negative for BC. */
export interface VideoDate {
  id: number
  year_from: number
  year_to: number
  month: number | null
  day: number | null
  precision: 'day' | 'month' | 'year' | 'decade' | 'century' | 'millennium' | 'approx'
  label: string
  event: string
  t_s: number | null
}
export interface TimelineEntry extends VideoDate { video_id: string; title: string; thumbnail_url: string | null }
export interface Timeline {
  from: number
  to: number
  bucket_size: number
  buckets: { start: number; end: number; count: number }[]
  entries: TimelineEntry[]
  total: number
  videos: number
  older: number
  earliest: number | null
  latest: number | null
}
export interface TagCount {
  id: number; name: string; slug: string; kind: string; video_count: number
  /** Other words people search it by, comma-separated ("flying saucer, alien spaceship" for UFO). */
  related?: string | null
}
export interface TagDuplicate { a: TagCount; b: TagCount; similarity: number }
export interface SearchResults {
  videos: VideoHit[]
  moments: SearchHit[]
  /** Topics by name or by their search words ("spaceships" finds UFO). */
  topics: (TagCount & { by_name: boolean })[]
}
/** A moment found by meaning; kind is the chunk type: transcript, frame, summary or note. */
export interface SemanticHit {
  video_id: string
  title: string
  thumbnail_url: string | null
  kind: string
  t_s: number | null
  snippet: string
  similarity: number
}

/** A saved (or running) translation of a video's text; segments follow the transcript order. */
export interface Translation {
  lang: string
  lang_name: string
  status: 'working' | 'done' | 'failed'
  parts_done: number
  parts_total: number
  error: string | null
  content: {
    title: string
    summary: string
    segments: string[]
    dates: Record<string, string>
    visuals: Record<string, string>
    visual_notes?: Record<string, string>
    ocr?: Record<string, string>
    tags?: Record<string, string>  // tag id -> name
    labels?: Record<string, string>  // section headings, by key (key_visuals, ocr, landmark...)
  } | null
}
export type TranslationLineGroup = 'segments' | 'ocr' | 'title' | 'summary'
export interface TranslationList {
  languages: { code: string; name: string }[]
  saved: Record<string, Translation['status']>
}

/** A dubbed voice track of a video in one language: made once by the worker, then saved. */
export interface Dub {
  lang: string
  status: 'queued' | 'working' | 'done' | 'failed'
  voice: string | null
  parts_done: number
  parts_total: number
  error: string | null
  url: string | null  // signed link to the audio, when done
}
export interface DubList {
  languages: string[]  // language codes that have a voice
  dubs: Record<string, Dub>
}

async function request<T>(method: string, path: string, body?: unknown, keepalive = false): Promise<T> {
  const res = await fetch(path, {
    method,
    keepalive,  // still sent when the page is closing (the last watch position)
    headers: {
      Authorization: `Bearer ${await getToken()}`,
      ...(body !== undefined ? { 'Content-Type': 'application/json' } : {}),
    },
    body: body !== undefined ? JSON.stringify(body) : undefined,
  })
  // The API no longer accepts the login: sign in again (not while the page is closing).
  if (res.status === 401 && !keepalive) return sessionExpired()
  if (!res.ok) {
    const detail = await res.json().catch(() => ({}))
    throw new Error(detail.detail ?? `${res.status} ${res.statusText}`)
  }
  return res.status === 204 ? (undefined as T) : res.json()
}

/** A place or landmark topic on the Map page. */
export interface MapPlace {
  id: number
  slug: string
  name: string
  kind: 'place' | 'landmark'
  lat: number
  lon: number
  precision: 'country' | 'region' | 'city' | 'site' | null
  source: 'ai' | 'manual' | null
  videos: number
}
/** Places without a pin (admins only): not on Earth, too vague, or not looked up yet. */
export interface OffMapPlace {
  id: number
  slug: string
  name: string
  kind: 'place' | 'landmark'
  videos: number
  checked: boolean
}
export interface MapPlaces {
  places: MapPlace[]
  off_map?: OffMapPlace[]
}
export interface PlaceVideo {
  id: string
  title: string
  duration_s: number | null
  thumbnail_url: string | null
  series_name: string | null
  episode: number | null
  t_s: number | null  // first moment the place comes up
}
export interface PlaceVideos {
  id: number
  slug: string
  name: string
  kind: 'place' | 'landmark'
  videos: PlaceVideo[]
}

/** One admin action from the audit log. */
export interface RefusedPassage {
  id: number
  step: 'transcript' | 'frames' | 'summary' | 'translation'
  lang: string
  start_s: number | null
  end_s: number | null
  outcome: 'paraphrased' | 'missing' | 'tesseract' | 'original' | 'speech-to-text'
  detail: string | null
}

export interface RefusalVideo {
  video_id: string
  title: string
  latest: string
  passages: RefusedPassage[]
}

export type FixPart = 'transcript' | 'translation' | 'screen' | 'description' | 'other'

export interface FixSuggestion {
  id: number
  video_id: string
  title: string
  part: FixPart
  lang: string        // the translation shown, '' = the original
  lang_name: string
  t_s: number | null
  note: string
  reporter_name: string
  created_at: string
}

export interface SearchLog {
  recent: { id: number; at: string; user_name: string; query: string; videos: number; moments: number }[]
  top: { query: string; times: number; members: number; found: boolean }[]   // last 30 days
}

/** Admins: who watched what (one row per member and video, latest first). */
export interface WatchHistory {
  recent: {
    user_sub: string; user_name: string; video_id: string; title: string
    position_s: number; duration_s: number; watched: boolean
    lang: string | null; dubbed: boolean; started_at: string; updated_at: string
  }[]
  members: { user_sub: string; user_name: string; videos: number; last_at: string }[]
}

/** One video in the member's own watch history (latest first). */
export interface HistoryItem {
  video_id: string; title: string; thumbnail_url: string | null
  position_s: number; duration_s: number; watched: boolean
  lang: string | null; dubbed: boolean; started_at: string; updated_at: string
}

export interface WatchProgress {
  video_id: string
  position_s: number
  duration_s: number
  watched: boolean
}

export interface AuditEntry {
  id: number
  at: string
  actor_name: string
  action: string   // note.edit, note.delete, tag.remove, tag.merge, tag.distinct, video.reprocess, video.refresh, translation.delete, translation.edit, dub.delete
  target: string | null
  details: Record<string, unknown>
}

export const api = {
  videos: (params: { q?: string; tag?: string; offset?: number; standalone?: boolean }) => {
    const qs = new URLSearchParams(
      Object.entries(params).filter(([, v]) => v !== undefined && v !== '' && v !== false).map(([k, v]) => [k, String(v)]),
    )
    return request<{ total: number; items: VideoSummary[] }>('GET', `/api/videos?${qs}`)
  },
  status: () => request<ProcessingStatus>('GET', '/api/admin/status'),
  audit: () => request<AuditEntry[]>('GET', '/api/admin/audit?limit=100'),
  reprocess: (videoId: string) => request<unknown>('POST', `/api/admin/videos/${videoId}/reprocess`),
  refresh: (videoId: string) => request<{ queued: boolean }>('POST', `/api/admin/videos/${videoId}/refresh`),
  refusals: () => request<RefusalVideo[]>('GET', '/api/admin/refusals'),
  dismissRefusal: (id: number) => request<void>('DELETE', `/api/admin/refusals/${id}`),
  searches: () => request<SearchLog>('GET', '/api/admin/searches'),
  editSegment: (videoId: string, segmentId: number, text: string, translation: string | null) =>
    request<{ id: number; text: string; translation: string | null }>('PATCH', `/api/admin/videos/${videoId}/segments/${segmentId}`, { text, translation }),
  editSummary: (videoId: string, summary: string) =>
    request<{ summary: string | null }>('PATCH', `/api/admin/videos/${videoId}/summary`, { summary }),
  myProgress: () => request<WatchProgress[]>('GET', '/api/me/progress'),
  myHistory: () => request<HistoryItem[]>('GET', '/api/me/history'),
  saveProgress: (videoId: string, position_s: number, duration_s: number, keepalive = false,
                 lang: string | null = null, dubbed = false) =>
    request<void>('PUT', `/api/videos/${videoId}/progress`, { position_s, duration_s, lang, dubbed }, keepalive),
  watching: (member?: string) =>
    request<WatchHistory>('GET', `/api/admin/watching${member ? `?member=${encodeURIComponent(member)}` : ''}`),
  clearProgress: (videoId: string) => request<void>('DELETE', `/api/videos/${videoId}/progress`),
  fixes: () => request<FixSuggestion[]>('GET', '/api/admin/fixes'),
  closeFix: (id: number) => request<void>('DELETE', `/api/admin/fixes/${id}`),
  suggestFix: (videoId: string, part: FixPart, lang: string, t_s: number | null, note: string) =>
    request<{ ok: boolean }>('POST', `/api/videos/${videoId}/fixes`, { part, lang, t_s, note }),
  mapPlaces: () => request<MapPlaces>('GET', '/api/map/places'),
  placeVideos: (tagId: number) => request<PlaceVideos>('GET', `/api/map/places/${tagId}`),
  movePlace: (tagId: number, lat: number, lon: number) =>
    request<void>('PUT', `/api/map/places/${tagId}/location`, { lat, lon }),
  removePlace: (tagId: number) => request<void>('DELETE', `/api/map/places/${tagId}/location`),
  allTags: () => request<TagCount[]>('GET', '/api/tags?limit=5000'),
  tagDuplicates: () => request<TagDuplicate[]>('GET', '/api/admin/tags/duplicates'),
  mergeTag: (tagId: number, intoTagId: number) =>
    request<unknown>('POST', `/api/admin/tags/${tagId}/merge`, { into_tag_id: intoTagId }),
  markTagsDistinct: (a: number, b: number) => request<void>('POST', '/api/admin/tags/distinct', { tag_a: a, tag_b: b }),
  seriesList: () => request<SeriesSummary[]>('GET', '/api/series'),
  series: (id: string | number) => request<SeriesDetail>('GET', `/api/series/${id}`),
  video: (id: string) => request<VideoDetail>('GET', `/api/videos/${id}`),
  streamUrl: (id: string) => request<{ url: string }>('GET', `/api/videos/${id}/stream-url`),
  search: (q: string) => request<SearchResults>('GET', `/api/search?q=${encodeURIComponent(q)}`),
  semanticSearch: (q: string) => request<SemanticHit[]>('GET', `/api/search/semantic?q=${encodeURIComponent(q)}`),
  tags: (q?: string) => request<(Tag & { video_count: number })[]>('GET', `/api/tags${q ? `?q=${encodeURIComponent(q)}` : ''}`),
  addTag: (videoId: string, name: string, t_s?: number) => request<Tag>('POST', `/api/videos/${videoId}/tags`, { name, t_s }),
  removeTag: (videoId: string, tagId: number) => request<void>('DELETE', `/api/videos/${videoId}/tags/${tagId}`),
  setUploadedOn: (videoId: string, uploaded_on: string | null) =>
    request<{ uploaded_on: string | null }>('PUT', `/api/admin/videos/${videoId}/uploaded-on`, { uploaded_on }),
  hideScreenText: (videoId: string, frameId: number) =>
    request<void>('POST', `/api/admin/videos/${videoId}/frames/${frameId}/hide-text`),
  scanElements: (videoId: string) =>
    request<{ queued: boolean; frames: number }>('POST', `/api/admin/videos/${videoId}/elements`),
  addFrame: (videoId: string, t_s: number, note: string | null, image: string) =>
    request<{ id: number; screenshot_url: string }>('POST', `/api/videos/${videoId}/frames`, { t_s, note, image }),
  removeFrame: (videoId: string, frameId: number) => request<void>('DELETE', `/api/videos/${videoId}/frames/${frameId}`),
  addNote: (videoId: string, body: string, t_s?: number) => request<Note>('POST', `/api/videos/${videoId}/notes`, { body, t_s }),
  deleteNote: (noteId: number) => request<void>('DELETE', `/api/notes/${noteId}`),
  music: () => request<Song[]>('GET', '/api/music'),
  renameSong: (from: { title: string; artist: string | null }, title: string, artist: string | null) =>
    request<{ renamed: number }>('POST', '/api/admin/music/rename', {
      from_title: from.title, from_artist: from.artist, title, artist,
    }),
  timeline: (o: { from?: number; to?: number; tag?: string } = {}) => {
    const q = new URLSearchParams()
    if (o.from != null) q.set('from', String(o.from))
    if (o.to != null) q.set('to', String(o.to))
    if (o.tag) q.set('tag', o.tag)
    return request<Timeline>('GET', `/api/timeline?${q}`)
  },
  videoDates: (videoId: string) => request<VideoDate[]>('GET', `/api/videos/${videoId}/dates`),
  translations: (videoId: string) => request<TranslationList>('GET', `/api/videos/${videoId}/translations`),
  translation: (videoId: string, lang: string) =>
    request<Translation>('GET', `/api/videos/${videoId}/translations/${lang}`),
  /** language: a listed code, or any language name a member types in */
  translate: (videoId: string, language: string) =>
    request<Translation>('POST', `/api/videos/${videoId}/translations`, { language }),
  deleteTranslation: (videoId: string, lang: string) =>
    request<void>('DELETE', `/api/videos/${videoId}/translations/${lang}`),
  /** Admin: correct one translated line (key: transcript line index or frame id; none for title/summary) */
  editTranslationLine: (videoId: string, lang: string, group: TranslationLineGroup, key: string, text: string) =>
    request<Translation>('PATCH', `/api/videos/${videoId}/translations/${lang}`, { group, key, text }),
  dubs: (videoId: string) => request<DubList>('GET', `/api/videos/${videoId}/dubs`),
  dub: (videoId: string, lang: string) => request<Dub>('GET', `/api/videos/${videoId}/dubs/${lang}`),
  requestDub: (videoId: string, lang: string) => request<Dub>('POST', `/api/videos/${videoId}/dubs`, { lang }),
  deleteDub: (videoId: string, lang: string) => request<void>('DELETE', `/api/videos/${videoId}/dubs/${lang}`),
  connections: (minVideos = 1, limit = 200) =>
    request<Connections>('GET', `/api/connections?min_videos=${minVideos}&limit=${limit}`),
}

/** 1307 -> "1307", -312 -> "312 BC". */
export function formatYear(y: number): string {
  return y < 0 ? `${-y} BC` : String(y)
}

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']
const ordinal = (n: number) => n + (['th', 'st', 'nd', 'rd'][n % 100 > 10 && n % 100 < 14 ? 0 : n % 10] ?? 'th')

/** When a date is, in a short uniform form: "13 Oct 1307", "1914–1918", "1960s", "14th century",
 * "c. 8000 BC" (from "10,000 years ago", rounded as loosely as such a figure is meant). */
export function formatWhen(d: VideoDate): string {
  const { year_from: a, year_to: b } = d
  if (d.precision === 'approx') {
    const ago = Math.abs(a)
    const step = ago >= 10000 ? 1000 : ago >= 1000 ? 100 : 10
    const r = Math.max(step, Math.round(ago / step) * step)
    return `c. ${a < 0 ? `${r} BC` : r}`
  }
  if (d.precision === 'day' && d.month && d.day) return `${d.day} ${MONTHS[d.month - 1]} ${formatYear(a)}`
  if (d.precision === 'month' && d.month) return `${MONTHS[d.month - 1]} ${formatYear(a)}`
  if (d.precision === 'decade' && a > 0 && b - a === 9 && a % 10 === 0) return `${a}s`
  if (d.precision === 'century' && b - a === 99) {
    const c = a > 0 ? Math.ceil(b / 100) : Math.ceil(-a / 100)
    return `${ordinal(c)} century${a < 0 ? ' BC' : ''}`
  }
  if (d.precision === 'millennium' && b - a === 999) {
    const m = a > 0 ? Math.ceil(b / 1000) : Math.ceil(-a / 1000)
    return `${ordinal(m)} millennium${a < 0 ? ' BC' : ''}`
  }
  if (a === b) return formatYear(a)
  return a < 0 && b < 0 ? `${-a}–${-b} BC` : `${formatYear(a)}–${formatYear(b)}`
}

/** "1300", "300 BC", "300bc" -> 1300, -300. Null when it isn't a year. */
export function parseYear(text: string): number | null {
  const m = text.trim().match(/^(-?\d{1,6})\s*(bc|bce|v\.?\s?chr\.?)?$/i)
  if (!m) return null
  const n = Number(m[1])
  if (!n) return null
  return m[2] ? -Math.abs(n) : n
}

export function formatTime(s: number | null | undefined): string {
  if (s == null) return ''
  const total = Math.floor(s)
  const h = Math.floor(total / 3600)
  const m = Math.floor((total % 3600) / 60)
  const sec = String(total % 60).padStart(2, '0')
  return h ? `${h}:${String(m).padStart(2, '0')}:${sec}` : `${m}:${sec}`
}

/** "28 Jan 2022" for a YYYY-MM-DD date (no time zone shift). */
export function formatDay(d: string): string {
  const [y, m, day] = d.split('-').map(Number)
  return new Date(Date.UTC(y, m - 1, day)).toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric', timeZone: 'UTC' })
}
