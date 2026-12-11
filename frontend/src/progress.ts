/** Where the member left off in each video, and which videos they watched (like YouTube).
 *  Loaded once from the server, then kept up to date here while videos play, so every
 *  thumbnail can show its red bar without asking the server again. */
import { reactive } from 'vue'
import { api, type WatchProgress } from './api'

const state = reactive<{ byId: Record<string, WatchProgress> }>({ byId: {} })
let loadedAt = 0
let loading: Promise<void> | null = null

/** Loads the member's progress; again only after a minute (another device may have played). */
export function loadProgress(): Promise<void> {
  if (loading) return loading
  if (Date.now() - loadedAt < 60_000) return Promise.resolve()
  loading = api
    .myProgress()
    .then((rows) => {
      state.byId = Object.fromEntries(rows.map((r) => [r.video_id, r]))
      loadedAt = Date.now()
    })
    .catch(() => {})
    .finally(() => (loading = null))
  return loading
}

export function progressOf(videoId: string): WatchProgress | undefined {
  return state.byId[videoId]
}

/** Share of the video seen (0–1); a watched video counts as all of it. */
export function progressShare(videoId: string): number {
  const p = state.byId[videoId]
  if (!p) return 0
  return p.watched ? 1 : Math.min(1, p.position_s / p.duration_s)
}

// Same rule as the server (backend/app/routers/progress.py).
const isWatched = (pos: number, dur: number) => pos >= dur * 0.92 || (dur >= 600 && dur - pos <= 30)

/** Saves the position here at once and on the server. keepalive: also when the page is closing.
 *  lang/dubbed: the translation on screen (and whether it is heard), for the admins' history. */
export function saveProgress(videoId: string, position: number, duration: number, keepalive = false,
                             lang: string | null = null, dubbed = false) {
  if (!(duration > 0) || position < 0) return
  const old = state.byId[videoId]
  state.byId[videoId] = {
    video_id: videoId,
    position_s: position,
    duration_s: duration,
    watched: (old?.watched ?? false) || isWatched(position, duration),
  }
  api.saveProgress(videoId, position, duration, keepalive, lang, dubbed).catch(() => {})
}

export async function clearProgress(videoId: string) {
  delete state.byId[videoId]
  await api.clearProgress(videoId)
}
