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
  /** posting still in dry-run mode (nothing is published) */
  dry_run: boolean
  /** live streams being recorded now */
  recording: number
  posted_total: number
}

/** One step of Home's "Finish setting up" checklist */
/** One "Finish setting up" step; optional steps don't count towards "x of y done" */
export type SetupStep = { key: string; label: string; hint: string; done: boolean; action: string; optional?: boolean }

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
  status: 'recording' | 'ended' | 'error' | 'stopped'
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
  /** matched creator (links to /creators/<slug>) */
  creator_slug: string | null
  organizer: string | null
  kind: 'clipping' | 'logo' | 'music' | 'ugc' | 'other'
  pay_model: 'cpm' | 'pool' | 'per_post' | 'other'
  rate_per_1k: number | null
  pool_usd: number | null
  budget_usd: number | null
  spent_usd: number | null
  /** clippers who joined (Content Rewards shows it), null = unknown */
  clippers: number | null
  platforms: string[]
  tags: string[]
  status: 'open' | 'locked' | 'application' | 'ended' | 'gone'
  url: string | null
  /** the campaign card's picture on the clipping site */
  image: string | null
  age_text: string | null
  /** what it's about (site text; Content Rewards) */
  description?: string | null
  /** when it launched (exact on Content Rewards) */
  launched_at?: string | null
  score: number
  score_why: string
  /** we joined it on the site */
  joined: boolean
  /** its rules were read (brief saved) */
  has_rules: boolean
  first_seen: string
  last_seen: string
}

/** A campaign you joined + its progress (GET /api/campaigns/mine — the Campaigns page) */
export type MyCampaign = Campaign & {
  joined_at: string
  /** false = it takes none of our platforms (e.g. X only) — nothing we can post */
  usable: boolean
  /** rules SamClips can't follow by itself */
  blockers: string[]
  required_tags: string[]
  deadline: string | null
  min_views_per_clip: number | null
  progress: {
    videos: number
    videos_working: number
    clips_waiting: number
    clips_approved: number
    posts_scheduled: number
    posts_live: number
    submitted: number
    submit_by_hand: number
    views: number
  }
}

/** One campaign + its rules, for the campaign page (GET /api/campaigns/<id>) */
export type CampaignDetail = Campaign & { brief: CampaignBrief['brief']; brief_at: string | null }

/** A creator/streamer we clip, with their numbers (GET /api/creators) */
export type Creator = {
  slug: string
  name: string
  niche: string | null
  aliases: string[]
  /** true = we have videos/clips of them; false = only seen in campaigns */
  mine: boolean
  /** /avatars/<slug>.jpg (YouTube avatar or campaign picture), null = show initials */
  avatar: string | null
  /** "is live → Record?" Telegram alerts for this creator (on by default) */
  live_alerts: boolean
  /** their stream channels (Twitch / Kick / YouTube), found by the live watch — detail page only */
  stream_channels?: string[]
  clips: number
  pending: number
  approved: number
  rejected: number
  /** cleared in bulk (review backlog clean-up) — not counted as rejected */
  cleared?: number
  /** clips per status (pending_review / approved / rejected / failed …) — the Clips tab's counts */
  by_status?: Record<string, number>
  approval_rate: number | null
  videos: number
  campaigns: number
  best_campaign: { title: string; pay: string; score: number; image: string | null } | null
  reject_reasons: { reason: string; count: number }[]
  posted: number
  views: number
}

/** A campaign's rules as read by Claude (scout/brief.py); brief is null until read */
export type CampaignBrief = {
  id: number
  title: string
  joined: boolean
  brief_at: string | null
  brief: {
    summary: string
    platforms: string[]
    required_tags: string[]
    disclosure: string | null
    min_clip_sec: number | null
    max_clip_sec: number | null
    min_views_per_clip: number | null
    qualify_total_views: number | null
    source_videos: string[]
    must_do: string[]
    must_not: string[]
    /** rules SamClips can't follow by itself (watermark, set song …) */
    blockers?: { rule: string; why: string; you_can?: string }[]
    /** every file / link the campaign shares; handled = SamClips uses it, else the user should look */
    resources?: { what: string; url: string | null; kind: string; purpose: string; handled: boolean; status: string }[]
    /** rules / files the site only shows after joining (the brief is read again then) */
    hidden_rules?: number
    hidden_files?: number
  } | null
}

/** A stream that's live right now (YouTube search), matched to creators + campaigns */
export type LiveNow = {
  channel: string
  channel_id: string
  title: string
  viewers: number
  video_url: string
  creator_name: string | null
  campaigns: number
  best_campaign: string | null
  watching: boolean
}

/** A channel = our themed group of social accounts */
export type Channel = {
  id: number
  slug: string
  name: string
  niche: string | null
  posts_per_day: number
  min_gap_min: number
  window: [number, number]
  /** Who it posts for, e.g. "Tier 1 (US · UK · CA · AU)" */
  audience: string
  enabled: boolean
  accounts: { id: number; platform: string; handle: string; status: string; scheduled: number; posted: number }[]
}

/** One social account with its safe pace + today's shared counter (posting/accounts.py, PLAN J) */
export type AccountInfo = {
  id: number
  channel: string
  channel_slug: string
  platform: string
  handle: string
  status: 'active' | 'warming' | 'braked' | 'blocked' | 'logged_out' | 'paused'
  tier: 'warming' | 'normal' | 'proven'
  per_day: number
  gap_min: number
  /** posted + scheduled on today's posting day, split AI / manual (Studio) */
  today: { used: number; limit: number; ai: number; manual: number; day: string }
  next_slot: string | null
  last_post: { at: string; url: string | null } | null
  health: { label: string; recent: number | null; before: number | null }
  brake: { until: string; reason: string | null } | null
  halved_to: number | null
  blocked_until: string | null
  upcoming: { day: string; scheduled: number }[]
}

/** Creator Playbook (services/playbook.py, PLAN F): what works for one creator + your notes */
export type PlaybookRow = { label: string; posts: number; median: number }
export type Playbook = {
  data: {
    posts?: number
    length?: PlaybookRow[]
    looks?: PlaybookRow[]
    hours?: PlaybookRow[]
    platforms?: PlaybookRow[]
    approval?: { reviewed: number; approved: number; rate: number | null }
    reject_reasons?: { reason: string; times: number }[]
    built_at?: string
  }
  notes: string
}

/** Viral examples you handed in + the creator's viral signature (services/viral.py, PLAN H) */
export type ViralExample = {
  name: string; url?: string; file?: string; status: 'queued' | 'done' | 'failed'; error?: string
  duration?: number; peak_sec?: number | null; loud_jump_db?: number; screaming?: boolean; motion_ratio?: number
  face_size?: number; words_at_peak?: string; silence_before?: boolean
}
export type ViralInfo = { examples: ViralExample[]; signature: Record<string, unknown> | null; text: string | null }

/** One clip going out on one account */
export type Post = {
  id: number
  clip_id: number
  platform: string
  account: string
  status: 'scheduled' | 'posting' | 'posted' | 'failed' | 'blocked' | 'cancelled'
  scheduled_at: string
  posted_at: string | null
  post_url: string | null
  error: string | null
  hook: string
  campaign_id: number | null
  creator: string | null
  /** Tracker numbers (null until the first reading) */
  views: number | null
  likes: number | null
  comments: number | null
  stats_at: string | null
}

// ----------------------------------------------------------------- Stats page (tracker, PLAN 6h)

/** Last 24 h in numbers (same as the daily Telegram summary) */
export type StatsSummary = {
  clips_made: number
  approved: number
  rejected: number
  top_reject_reason: string | null
  waiting_review: number
  posted: number
  scheduled_next: number
  post_failures: number
  views_gained: number
  views_total: number
  top_post: { hook: string; views: number; platform: string } | null
  estimated_usd: number
  paid_usd: number
  new_campaigns: number
  best_campaign: { title: string; score: number } | null
  claude_calls: number
  failed_jobs: number
}

/** A posted clip with its latest numbers */
export type TrackedPost = {
  id: number
  clip_id: number
  platform: string
  account: string
  hook: string
  duration: number | null
  posted_at: string | null
  post_url: string | null
  views: number | null
  likes: number | null
  comments: number | null
  stats_at: string | null
  stats_error: string | null
  campaign: string | null
  review_status: string | null
  estimated_usd: number | null
}

/** "Average views by …" row */
export type GroupRow = { name: string; posts: number; avg_views: number }

export type Insights = {
  clips: Record<string, number>
  approval_rate: number | null
  reject_reasons: { reason: string; count: number }[]
  by_detector: GroupRow[]
  by_length: GroupRow[]
  by_creator: GroupRow[]
  by_platform: GroupRow[]
  judged_posts: number
}

export type Payout = { id: number; site: string; amount_usd: number; note: string; campaign_id: number | null; paid_at: string }

export type Earnings = {
  estimated_usd: number
  paid_usd: number
  pool_views: number
  campaigns: { campaign_id: number; title: string; site: string; pay_model: string; posts: number; views: number; estimated_usd: number }[]
  payouts: Payout[]
}

/** One editable setting (services/settings_ui.py). Secrets never come with a value. */
export type SettingItem = {
  key: string
  label: string
  help: string
  kind: 'bool' | 'int' | 'float' | 'choice' | 'text' | 'secret'
  value: unknown
  display: string
  default: unknown
  changed: boolean
  options: { value: string | number | boolean; label: string }[]
  min: number | null
  max: number | null
  step: number | null
  unit: string
  danger_on: unknown
  danger_text: string
}
export type SettingGroup = { key: string; title: string; icon: string; description: string; items: SettingItem[] }

export type ControlState ={ paused: { by: string; at: string | null } | null; worker_alive: boolean; live_alive: boolean }

export type Templates = Record<'niche' | 'creator', TemplateLayer[]>

/** count undefined = automatic (by video length, only good-scoring clips) */
export type NewSource = { url: string; count?: number; language?: string; niche?: string; creator?: string; gemini?: boolean; campaign_id?: number }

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
  setup: () => request<SetupStep[]>('/api/setup'),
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
  myCampaigns: () => request<MyCampaign[]>('/api/campaigns/mine'),
  campaign: (id: number) => request<CampaignDetail>(`/api/campaigns/${id}`),
  campaignBrief: (id: number) => request<CampaignBrief>(`/api/campaigns/${id}/brief`),
  campaignAction: (id: number, action: 'rules' | 'join' | 'clips' | 'leave') => post<{ job_id: number }>(`/api/campaigns/${id}/${action}`),
  channels: () => request<Channel[]>('/api/channels'),
  accounts: () => request<AccountInfo[]>('/api/accounts'),
  campaignChannels: (id: number) =>
    request<{ pinned: string[]; channels: { slug: string; name: string; niche: string | null }[] }>(`/api/campaigns/${id}/channels`),
  setCampaignChannels: (id: number, slugs: string[]) =>
    request<{ pinned: string[] }>(`/api/campaigns/${id}/channels`, { method: 'PUT', body: JSON.stringify({ slugs }) }),
  playbook: (slug: string) => request<Playbook>(`/api/creators/${slug}/playbook`),
  setPlaybookNotes: (slug: string, notes: string) =>
    request<Playbook>(`/api/creators/${slug}/playbook`, { method: 'PUT', body: JSON.stringify({ notes }) }),
  rebuildPlaybook: (slug: string) => post<Playbook>(`/api/creators/${slug}/playbook/rebuild`),
  viral: (slug: string) => request<ViralInfo>(`/api/creators/${slug}/viral`),
  addViralLink: (slug: string, url: string) => post<{ name: string }>(`/api/creators/${slug}/viral`, { url }),
  addViralFile: async (slug: string, file: File) => {
    // Multipart upload: no JSON content type (the browser sets the boundary)
    const form = new FormData()
    form.append('file', file)
    const res = await fetch(`/api/creators/${slug}/viral/upload`, { method: 'POST', body: form })
    if (!res.ok) throw new Error((await res.json().catch(() => ({}))).detail ?? res.statusText)
    return res.json() as Promise<{ name: string }>
  },
  removeViral: (slug: string, name: string) => request<{ ok: boolean }>(`/api/creators/${slug}/viral/${name}`, { method: 'DELETE' }),
  liveNow: () => request<LiveNow[]>('/api/live/discover'),
  recordLive: (channelId: string) => post<{ id: number }>(`/api/live/discover/${channelId}/record`),
  posts: (status: 'upcoming' | 'done' | 'all', creator?: string) =>
    request<Post[]>(`/api/posts?status=${status}${creator ? `&creator=${encodeURIComponent(creator)}` : ''}`),
  cancelPost: (id: number) => post<{ ok: boolean }>(`/api/posts/${id}/cancel`),
  creator: (slug: string) => request<Creator>(`/api/creators/${encodeURIComponent(slug)}`),
  setCreatorAlerts: (slug: string, on: boolean) =>
    request<{ slug: string; live_alerts: boolean }>(`/api/creators/${encodeURIComponent(slug)}/alerts`, {
      method: 'PUT',
      body: JSON.stringify({ on }),
    }),
  creatorSources: (slug: string) => request<Source[]>(`/api/sources?creator=${encodeURIComponent(slug)}&limit=100`),
  scanCampaigns: () => post<{ job_id: number }>('/api/campaigns/scan'),
  templates: () => request<Templates>('/api/templates'),
  // Stats page (tracker) + pause / resume
  statsSummary: () => request<StatsSummary>('/api/stats/summary'),
  statsViews: (days = 14) => request<{ day: string; views: number }[]>(`/api/stats/views?days=${days}`),
  statsPosts: () => request<TrackedPost[]>('/api/stats/posts'),
  insights: () => request<Insights>('/api/stats/insights'),
  earnings: () => request<Earnings>('/api/stats/earnings'),
  addPayout: (body: { site: string; amount_usd: number; note?: string }) => post<{ id: number }>('/api/stats/payouts', body),
  deletePayout: (id: number) => request<{ ok: boolean }>(`/api/stats/payouts/${id}`, { method: 'DELETE' }),
  trackNow: () => post<{ job_id: number }>('/api/stats/track'),
  control: () => request<ControlState>('/api/control'),
  setControl: (action: 'pause' | 'resume') => post<ControlState>(`/api/control/${action}`),
  // Settings page (also /settings in Telegram)
  settings: () => request<SettingGroup[]>('/api/settings'),
  saveSetting: (key: string, value: unknown) =>
    request<SettingItem>(`/api/settings/${key}`, { method: 'PUT', body: JSON.stringify({ value }) }),
  resetSetting: (key: string) => post<SettingItem>(`/api/settings/${key}/reset`),
}
