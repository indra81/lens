import { getToken } from './auth'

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

export interface Segment { start_s: number; end_s: number; text: string; language: string | null; translation: string | null }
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
  description: string | null
  status: string
  transcript: Segment[]
  frames: Frame[]
  music: Track[]
  notes: Note[]
  series: { id: number; name: string; episodes: Episode[] } | null
}

export interface ProcessingStatus {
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
export interface TagCount { id: number; name: string; slug: string; kind: string; video_count: number }
export interface TagDuplicate { a: TagCount; b: TagCount; similarity: number }
export interface SearchResults { videos: VideoHit[]; moments: SearchHit[] }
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

async function request<T>(method: string, path: string, body?: unknown): Promise<T> {
  const res = await fetch(path, {
    method,
    headers: {
      Authorization: `Bearer ${await getToken()}`,
      ...(body !== undefined ? { 'Content-Type': 'application/json' } : {}),
    },
    body: body !== undefined ? JSON.stringify(body) : undefined,
  })
  if (!res.ok) {
    const detail = await res.json().catch(() => ({}))
    throw new Error(detail.detail ?? `${res.status} ${res.statusText}`)
  }
  return res.status === 204 ? (undefined as T) : res.json()
}

export const api = {
  videos: (params: { q?: string; tag?: string; offset?: number; standalone?: boolean }) => {
    const qs = new URLSearchParams(
      Object.entries(params).filter(([, v]) => v !== undefined && v !== '' && v !== false).map(([k, v]) => [k, String(v)]),
    )
    return request<{ total: number; items: VideoSummary[] }>('GET', `/api/videos?${qs}`)
  },
  status: () => request<ProcessingStatus>('GET', '/api/admin/status'),
  reprocess: (videoId: string) => request<unknown>('POST', `/api/admin/videos/${videoId}/reprocess`),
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
  addNote: (videoId: string, body: string, t_s?: number) => request<Note>('POST', `/api/videos/${videoId}/notes`, { body, t_s }),
  deleteNote: (noteId: number) => request<void>('DELETE', `/api/notes/${noteId}`),
  music: () => request<Song[]>('GET', '/api/music'),
  connections: (minVideos = 1, limit = 200) =>
    request<Connections>('GET', `/api/connections?min_videos=${minVideos}&limit=${limit}`),
}

export function formatTime(s: number | null | undefined): string {
  if (s == null) return ''
  const total = Math.floor(s)
  const h = Math.floor(total / 3600)
  const m = Math.floor((total % 3600) / 60)
  const sec = String(total % 60).padStart(2, '0')
  return h ? `${h}:${String(m).padStart(2, '0')}:${sec}` : `${m}:${sec}`
}
