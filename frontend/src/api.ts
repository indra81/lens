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
}

export interface Segment { start_s: number; end_s: number; text: string; language: string | null; translation: string | null }
export interface Frame { id: number; t_s: number; has_text: boolean; ocr_text: string | null; description: string | null; screenshot_url: string | null }
export interface Track { start_s: number | null; end_s: number | null; title: string | null; artist: string | null; album: string | null }
export interface Note { id: number; t_s: number | null; body: string; author_sub: string; author_name: string; created_at: string }

export interface VideoDetail extends VideoSummary {
  description: string | null
  status: string
  transcript: Segment[]
  frames: Frame[]
  music: Track[]
  notes: Note[]
}

export interface SearchHit { video_id: string; title: string; t_s: number | null; kind: string; snippet: string }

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
  videos: (params: { q?: string; tag?: string; offset?: number }) => {
    const qs = new URLSearchParams(
      Object.entries(params).filter(([, v]) => v !== undefined && v !== '').map(([k, v]) => [k, String(v)]),
    )
    return request<{ total: number; items: VideoSummary[] }>('GET', `/api/videos?${qs}`)
  },
  video: (id: string) => request<VideoDetail>('GET', `/api/videos/${id}`),
  streamUrl: (id: string) => request<{ url: string }>('GET', `/api/videos/${id}/stream-url`),
  search: (q: string) => request<SearchHit[]>('GET', `/api/search?q=${encodeURIComponent(q)}`),
  tags: (q?: string) => request<(Tag & { video_count: number })[]>('GET', `/api/tags${q ? `?q=${encodeURIComponent(q)}` : ''}`),
  addTag: (videoId: string, name: string, t_s?: number) => request<Tag>('POST', `/api/videos/${videoId}/tags`, { name, t_s }),
  removeTag: (videoId: string, tagId: number) => request<void>('DELETE', `/api/videos/${videoId}/tags/${tagId}`),
  addNote: (videoId: string, body: string, t_s?: number) => request<Note>('POST', `/api/videos/${videoId}/notes`, { body, t_s }),
  deleteNote: (noteId: number) => request<void>('DELETE', `/api/notes/${noteId}`),
}

export function formatTime(s: number | null | undefined): string {
  if (s == null) return ''
  const total = Math.floor(s)
  const h = Math.floor(total / 3600)
  const m = Math.floor((total % 3600) / 60)
  const sec = String(total % 60).padStart(2, '0')
  return h ? `${h}:${String(m).padStart(2, '0')}:${sec}` : `${m}:${sec}`
}
