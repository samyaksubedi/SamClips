// hooks/queries.ts — TanStack Query hooks: caching, auto-refresh and refetch-after-change.
// Pages call these instead of fetch() so data stays fresh and loading/error states are handled.
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, type NewSource } from '@/lib/api'

// How often live data refreshes (the worker changes things in the background)
const LIVE = 5_000
const SLOW = 30_000

export const useOverview = () => useQuery({ queryKey: ['overview'], queryFn: api.overview, refetchInterval: LIVE })
export const useSetup = () => useQuery({ queryKey: ['setup'], queryFn: api.setup, refetchInterval: SLOW })
export const useDaily = (days = 14) =>
  useQuery({ queryKey: ['daily', days], queryFn: () => api.daily(days), refetchInterval: SLOW })
export const useLayouts = () => useQuery({ queryKey: ['layouts'], queryFn: api.layouts, refetchInterval: SLOW })
export const useSources = () => useQuery({ queryKey: ['sources'], queryFn: api.sources, refetchInterval: LIVE })
export const useClips = (status: string, creator?: string) =>
  useQuery({ queryKey: ['clips', status, creator ?? ''], queryFn: () => api.clips(status, creator), refetchInterval: LIVE })
export const useJobs = () => useQuery({ queryKey: ['jobs'], queryFn: api.jobs, refetchInterval: LIVE })
export const useCampaigns = (creator?: string) =>
  useQuery({ queryKey: ['campaigns', creator ?? ''], queryFn: () => api.campaigns(creator), refetchInterval: SLOW })
export const useMyCampaigns = () =>
  useQuery({ queryKey: ['my-campaigns'], queryFn: api.myCampaigns, refetchInterval: LIVE })
export const useCampaign = (id: number) =>
  useQuery({ queryKey: ['campaign', id], queryFn: () => api.campaign(id), refetchInterval: LIVE })
export const useCampaignBrief = (id: number | null) =>
  useQuery({ queryKey: ['campaign-brief', id], queryFn: () => api.campaignBrief(id!), enabled: id !== null, refetchInterval: LIVE })
export function useCampaignAction() {
  return useMutation({ mutationFn: (v: { id: number; action: 'rules' | 'join' | 'clips' | 'leave' }) => api.campaignAction(v.id, v.action) })
}
export const useLiveNow = () => useQuery({ queryKey: ['live-now'], queryFn: api.liveNow, refetchInterval: 5 * 60_000 })
export function useRecordLive() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (channelId: string) => api.recordLive(channelId),
    onSuccess: () => {
      for (const key of ['live-now', 'live-channels']) qc.invalidateQueries({ queryKey: [key] })
    },
  })
}
export const useChannels = () => useQuery({ queryKey: ['channels'], queryFn: api.channels, refetchInterval: SLOW })
// Per-account counter + pace (Posting page) — same numbers as Telegram /accounts
export const useAccounts = () => useQuery({ queryKey: ['accounts'], queryFn: api.accounts, refetchInterval: SLOW })
export const usePosts = (status: 'upcoming' | 'done' | 'all', creator?: string) =>
  useQuery({ queryKey: ['posts', status, creator ?? ''], queryFn: () => api.posts(status, creator), refetchInterval: LIVE })
export function useCancelPost() {
  const qc = useQueryClient()
  return useMutation({ mutationFn: (id: number) => api.cancelPost(id), onSuccess: () => qc.invalidateQueries({ queryKey: ['posts'] }) })
}
// --- Stats page (tracker) + pause / resume ---
export const useStatsSummary = () => useQuery({ queryKey: ['stats-summary'], queryFn: api.statsSummary, refetchInterval: SLOW })
export const useStatsViews = (days = 14) =>
  useQuery({ queryKey: ['stats-views', days], queryFn: () => api.statsViews(days), refetchInterval: SLOW })
export const useStatsPosts = () => useQuery({ queryKey: ['stats-posts'], queryFn: api.statsPosts, refetchInterval: SLOW })
export const useInsights = () => useQuery({ queryKey: ['insights'], queryFn: api.insights, refetchInterval: SLOW })
export const useEarnings = () => useQuery({ queryKey: ['earnings'], queryFn: api.earnings, refetchInterval: SLOW })
export function usePayoutChange() {
  const qc = useQueryClient()
  const refresh = () => {
    for (const key of ['earnings', 'stats-summary']) qc.invalidateQueries({ queryKey: [key] })
  }
  return {
    add: useMutation({ mutationFn: api.addPayout, onSuccess: refresh }),
    remove: useMutation({ mutationFn: api.deletePayout, onSuccess: refresh }),
  }
}
export const useTrackNow = () => useMutation({ mutationFn: api.trackNow })
export const useControl = () => useQuery({ queryKey: ['control'], queryFn: api.control, refetchInterval: LIVE })
export function useSetControl() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (action: 'pause' | 'resume') => api.setControl(action),
    onSuccess: (data) => qc.setQueryData(['control'], data),
  })
}
// --- Settings page ---
export const useSettings = () => useQuery({ queryKey: ['settings'], queryFn: api.settings, refetchInterval: SLOW })
export function useSettingChange() {
  const qc = useQueryClient()
  // Settings changed in Telegram show up here too (refetch); the sidebar's dry-run badge follows
  const refresh = () => {
    for (const key of ['settings', 'overview']) qc.invalidateQueries({ queryKey: [key] })
  }
  return {
    save: useMutation({ mutationFn: (v: { key: string; value: unknown }) => api.saveSetting(v.key, v.value), onSuccess: refresh }),
    reset: useMutation({ mutationFn: (key: string) => api.resetSetting(key), onSuccess: refresh }),
  }
}
export const useCreators = () => useQuery({ queryKey: ['creators'], queryFn: api.creators, refetchInterval: SLOW })
export const useCreator = (slug: string) =>
  useQuery({ queryKey: ['creator', slug], queryFn: () => api.creator(slug), refetchInterval: LIVE })
/** Live alerts on/off for one creator (refreshes the creator + list) */
export function useCreatorAlerts(slug: string) {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (on: boolean) => api.setCreatorAlerts(slug, on),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['creator', slug] })
      qc.invalidateQueries({ queryKey: ['creators'] })
    },
  })
}
export const useCreatorSources = (slug: string) =>
  useQuery({ queryKey: ['creator-sources', slug], queryFn: () => api.creatorSources(slug), refetchInterval: SLOW })
export function useScanCampaigns() {
  return useMutation({ mutationFn: api.scanCampaigns })
}
export const useTemplates = () => useQuery({ queryKey: ['templates'], queryFn: api.templates })

/** After any change, refresh the lists that may have changed. */
function useInvalidate() {
  const qc = useQueryClient()
  return () => {
    for (const key of ['clips', 'overview', 'sources', 'jobs']) qc.invalidateQueries({ queryKey: [key] })
  }
}

export function useApprove() {
  const invalidate = useInvalidate()
  return useMutation({ mutationFn: (id: number) => api.approve(id), onSuccess: invalidate })
}

export function useReject() {
  const invalidate = useInvalidate()
  return useMutation({
    mutationFn: ({ id, reason }: { id: number; reason: string }) => api.reject(id, reason),
    onSuccess: invalidate,
  })
}

export function useRerender() {
  const invalidate = useInvalidate()
  return useMutation({ mutationFn: (id: number) => api.rerender(id), onSuccess: invalidate })
}

/** All moments of one video (rendered + saved candidates); only fetched while the panel is open */
export const useCandidates = (sourceId: number | null) =>
  useQuery({
    queryKey: ['candidates', sourceId],
    queryFn: () => api.candidates(sourceId as number),
    enabled: sourceId !== null,
    refetchInterval: LIVE,
  })

export function useRenderMoment() {
  const qc = useQueryClient()
  const invalidate = useInvalidate()
  return useMutation({
    mutationFn: (momentId: number) => api.renderMoment(momentId),
    onSuccess: () => {
      invalidate()
      qc.invalidateQueries({ queryKey: ['candidates'] })
    },
  })
}

export const useLiveChannels = () => useQuery({ queryKey: ['live-channels'], queryFn: api.liveChannels, refetchInterval: LIVE })
export const useLiveSessions = () => useQuery({ queryKey: ['live-sessions'], queryFn: api.liveSessions, refetchInterval: LIVE })

export function useAddLiveChannel() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: api.addLiveChannel,
    onSuccess: () => qc.invalidateQueries({ queryKey: ['live-channels'] }),
  })
}

export function useToggleLiveChannel() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (id: number) => api.toggleLiveChannel(id),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['live-channels'] }),
  })
}

export function useAddSource() {
  const invalidate = useInvalidate()
  return useMutation({ mutationFn: (body: NewSource) => api.addSource(body), onSuccess: invalidate })
}
