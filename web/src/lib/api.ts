// lib/api.ts — typed calls to the SamClips FastAPI backend (/api/...).
// Every page uses these through TanStack Query hooks (see hooks/queries.ts).

// ----------------------------------------------------------------- types (mirror api/routes/dashboard.py)

export type Overview = {
  pending_review: number
  approved: number
  rejected: number
  failed: number
  rendering: number
  videos_processing: number
  jobs_waiting: number
  claude_calls_today: number
  claude_cost_today: number
  disk_free_gb: number
  disk_total_gb: number
}

export type DailyStat = { day: string; clips: number; claude_calls: number }
export type LayoutStat = { layout: string; seconds: number }

export type Source = {
  id: number
  title: string
  url: string
  kind: string
  status: string
  error: string | null
  duration_sec: number | null
  clips: number
  options: { language?: string; niche?: string; creator?: string }
  created_at: string
}

export type ClipStatus = 'pending_review' | 'approved' | 'rejected' | 'failed' | 'rendering'

export type Clip = {
  id: number
  status: ClipStatus
  duration: number | null
  error: string | null
  reject_reason: string | null
  url: string | null
  /** Poster image (frame from the clip), made once by the backend */
  thumb: string | null
  template: string
  hook: string
  title: string
  caption: string
  hashtags: string[]
  reason: string
  score: number
  start: number
  end: number
  source_id: number
  source_title: string
  created_at: string
  layouts?: Record<string, number>
  cold_open?: boolean
  /** Live clips: which detector found the moment (chat / audio / sweep) */
  detector?: 'chat' | 'audio' | 'sweep' | null
  /** Who proposed the moment: our Claude flow, or YouTube's Ask (Gemini) */
  picked_by?: 'claude' | 'gemini' | 'heuristic'
}

export type Job = {
  id: number
  type: string
  payload: Record<string, unknown>
  status: 'queued' | 'running' | 'done' | 'failed'
  attempts: number
  max_attempts: number
  error: string | null
  created_at: string
  run_after: string
}

/** A moment Claude found; `clip` is null while it's only a saved candidate */
export type Candidate = {
  id: number
  start: number
  end: number
  hook: string
  title: string
  reason: string
  score: number
  cold_open: boolean
  clip: { id: number; status: ClipStatus } | null
}

export type LiveChannel = {
  id: number
  url: string
  platform: 'twitch' | 'youtube' | 'kick'
  handle: string
  niche: string | null
  creator: string | null
  language: string | null
  enabled: boolean
  status: 'idle' | 'live' | 'recording' | 'error'
  last_checked: string | null
}

export type SpikeInfo = { start: number; ratio: number; messages: number; hype_share: number; top: string[]; score: number }

export type LiveSession = {
  id: number
  channel: string
  platform: string
  title: string | null
  status: 'recording' | 'ended' | 'error'
  started_at: string
  ended_at: string | null
  chat_messages: number
  spikes: number
  clips_queued: number
  top_spikes: SpikeInfo[]
}

export type TemplateLayer = { name: string; file: string; learned: boolean; playbook: string | null }
/** A clipping campaign found by Campaign Scout (scored 0–100 for our niches) */
export type Campaign = {
  id: number
  site: string
  site_name: string
  fee: number
  title: string
  creator: string | null
  organizer: string | null
  kind: 'clipping' | 'logo' | 'music' | 'ugc' | 'other'
  pay_model: 'cpm' | 'pool' | 'per_post' | 'other'
  rate_per_1k: number | null
  pool_usd: number | null
  budget_usd: number | null
  spent_usd: number | null
  platforms: string[]
  tags: string[]
  status: 'open' | 'locked' | 'application' | 'ended' | 'gone'
  url: string | null
  age_text: string | null
  score: number
  score_why: string
  first_seen: string
  last_seen: string
}

/** A creator/streamer we clip, with their numbers (GET /api/creators) */
export type Creator = {
  slug: string
  name: string
  niche: string | null
  aliases: string[]
  /** true = we have videos/clips of them; false = only seen in campaigns */
  mine: boolean
  clips: number
  pending: number
  approved: number
  rejected: number
  approval_rate: number | null
  videos: number
  campaigns: number
  best_campaign: { title: string; pay: string; score: number } | null
  reject_reasons: { reason: string; count: number }[]
  posted: number
  views: number
}

export type Templates = Record<'niche' | 'creator', TemplateLayer[]>

/** count undefined = automatic (by video length, only good-scoring clips) */
export type NewSource = { url: string; count?: number; language?: string; niche?: string; creator?: string; gemini?: boolean }

// ----------------------------------------------------------------- fetch helpers

/** GET/POST JSON and throw a readable error for non-2xx answers. */
async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(path, {
    ...init,
    headers: { 'Content-Type': 'application/json', ...(init?.headers ?? {}) },
  })
  if (!res.ok) {
    // FastAPI puts the reason in {"detail": ...}
    const body = await res.json().catch(() => ({}))
    throw new Error(body.detail ?? `${res.status} ${res.statusText}`)
  }
  return res.json() as Promise<T>
}

const post = <T>(path: string, body?: unknown) =>
  request<T>(path, { method: 'POST', body: body === undefined ? undefined : JSON.stringify(body) })

// ----------------------------------------------------------------- endpoints

export const api = {
  overview: () => request<Overview>('/api/overview'),
  daily: (days = 14) => request<DailyStat[]>(`/api/stats/daily?days=${days}`),
  layouts: () => request<LayoutStat[]>('/api/stats/layouts'),
  sources: () => request<Source[]>('/api/sources'),
  addSource: (body: NewSource) => post<{ source_id: number; job_id: number }>('/api/sources', body),
  clips: (status: string, creator?: string) =>
    request<Clip[]>(`/api/clips?status=${status}${creator ? `&creator=${encodeURIComponent(creator)}` : ''}`),
  approve: (id: number) => post<{ ok: boolean }>(`/api/clips/${id}/approve`),
  reject: (id: number, reason: string) => post<{ ok: boolean }>(`/api/clips/${id}/reject`, { reason }),
  rerender: (id: number) => post<{ job_id: number }>(`/api/clips/${id}/rerender`),
  candidates: (sourceId: number) => request<Candidate[]>(`/api/sources/${sourceId}/candidates`),
  renderMoment: (momentId: number) => post<{ job_id: number }>(`/api/moments/${momentId}/render`),
  liveChannels: () => request<LiveChannel[]>('/api/live/channels'),
  addLiveChannel: (body: { url: string; niche?: string; creator?: string; language?: string }) =>
    post<{ id: number }>('/api/live/channels', body),
  toggleLiveChannel: (id: number) => post<{ enabled: boolean }>(`/api/live/channels/${id}/toggle`),
  liveSessions: () => request<LiveSession[]>('/api/live/sessions'),
  jobs: () => request<Job[]>('/api/jobs'),
  campaigns: (creator?: string) => request<Campaign[]>(`/api/campaigns${creator ? `?creator=${encodeURIComponent(creator)}` : ''}`),
  creators: () => request<Creator[]>('/api/creators'),
  creator: (slug: string) => request<Creator>(`/api/creators/${encodeURIComponent(slug)}`),
  creatorSources: (slug: string) => request<Source[]>(`/api/sources?creator=${encodeURIComponent(slug)}&limit=100`),
  scanCampaigns: () => post<{ job_id: number }>('/api/campaigns/scan'),
  templates: () => request<Templates>('/api/templates'),
}
