// pages/Review.tsx — the review queue.
//   Cards: thumbnail (click → big player window), hook, score/length/cold open, quick actions.
//   Player window (components/ClipPlayer): full-height uncropped clip + details, keyboard review
//   (← → next/previous, A approve, R reject, C copy caption) — fast to go through a whole queue.
// Tabs filter by status. Reject asks for an optional reason (Claude avoids similar moments next time).
import { Check, Clapperboard, Copy, Play, RefreshCw, WandSparkles, X } from 'lucide-react'
import { useCallback, useEffect, useState } from 'react'
import { useSearchParams } from 'react-router'
import { toast } from 'sonner'
import { ClipPlayer } from '@/components/ClipPlayer'
import { StatusBadge } from '@/components/StatusBadge'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardFooter } from '@/components/ui/card'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Skeleton } from '@/components/ui/skeleton'
import { Tabs, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { Textarea } from '@/components/ui/textarea'
import { useApprove, useClips, useOverview, useRerender, useReject } from '@/hooks/queries'
import type { Clip } from '@/lib/api'
import { studio } from '@/lib/studio'

/** Short labels for the live detector that found a clip */
const DETECTOR_LABEL: Record<string, string> = { chat: 'Chat spike', audio: 'Audio spike', sweep: 'Claude sweep' }
import { duration } from '@/lib/format'
import { EmptyState, PageHeader } from '@/components/PageHeader'

// Tabs shown above the grid (count = key in the overview numbers)
const FILTERS = [
  { value: 'pending_review', label: 'To review', count: 'pending_review' },
  { value: 'approved', label: 'Approved', count: 'approved' },
  { value: 'rejected', label: 'Rejected', count: 'rejected' },
  { value: 'failed', label: 'Failed', count: 'failed' },
  { value: 'all', label: 'All', count: null },
] as const

/** A tab's number: its status count, or the total for "All" (null = counts not known yet) */
function tabCount(key: string | null, counts?: Record<string, number>): number | null {
  if (!counts) return null
  if (key === null) return Object.entries(counts).filter(([k]) => k !== 'rendering').reduce((a, [, n]) => a + n, 0)
  return counts[key] ?? 0
}

/** Copy the caption + hashtags, ready to paste into TikTok/IG/YouTube. */
function copyCaption(clip: Clip) {
  const text = `${clip.caption}\n\n${clip.hashtags.map((h) => `#${h}`).join(' ')}`
  navigator.clipboard.writeText(text).then(() => toast.success('Caption copied'))
}

type CardProps = {
  clip: Clip
  onOpen: () => void
  onApprove: (c: Clip) => void
  onReject: (c: Clip) => void
  onRerender: (c: Clip) => void
}

function ClipCard({ clip, onOpen, onApprove, onReject, onRerender }: CardProps) {
  return (
    <Card className="overflow-hidden pt-0">
      {/* Thumbnail → opens the big player (no tiny cropped inline video) */}
      <button
        type="button"
        onClick={onOpen}
        className="group relative block aspect-[9/16] w-full overflow-hidden bg-black text-left focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none"
        aria-label={`Play clip ${clip.id}: ${clip.hook}`}
      >
        {clip.thumb ? (
          <img src={clip.thumb} alt="" className="h-full w-full object-contain transition-transform group-hover:scale-[1.02]" loading="lazy" />
        ) : (
          <span className="text-destructive grid h-full place-items-center p-4 text-center text-sm">{clip.error ?? 'No file yet'}</span>
        )}
        {clip.url && (
          <span className="absolute inset-0 grid place-items-center bg-black/0 transition-colors group-hover:bg-black/30">
            <span className="grid size-14 place-items-center rounded-full bg-black/60 text-white opacity-90 group-hover:opacity-100">
              <Play className="ml-0.5 size-6 fill-current" />
            </span>
          </span>
        )}
        <span className="absolute right-2 bottom-2 rounded bg-black/70 px-1.5 py-0.5 text-xs text-white tabular-nums">{duration(clip.duration)}</span>
      </button>

      <CardContent className="grid gap-2">
        <p className="leading-snug font-semibold">{clip.hook}</p>
        <div className="flex flex-wrap items-center gap-1.5">
          <StatusBadge status={clip.status} />
          <Badge variant="secondary">Score {Math.round(clip.score)}</Badge>
          {clip.cold_open && <Badge variant="secondary">Cold open</Badge>}
          {/* Live clips: which detector found it (chat spike / audio spike / Claude sweep) */}
          {clip.detector && <Badge variant="outline">{DETECTOR_LABEL[clip.detector]}</Badge>}
          {/* Moments proposed by YouTube's Ask (Gemini watched the video) */}
          {clip.picked_by === 'gemini' && <Badge variant="outline">Gemini pick</Badge>}
        </div>
        <p className="text-muted-foreground line-clamp-2 text-sm">{clip.caption}</p>
        <p className="text-muted-foreground truncate text-xs">
          #{clip.source_id} {clip.source_title}
        </p>
        {clip.reject_reason && <p className="text-destructive text-xs">Rejected: {clip.reject_reason}</p>}
      </CardContent>

      {/* One row: Approve / Reject share the width, small icon buttons at the end */}
      <CardFooter className="mt-auto flex gap-1.5">
        {clip.status === 'pending_review' && (
          <>
            <Button size="sm" className="min-w-0 flex-1" onClick={() => onApprove(clip)}>
              <Check /> Approve
            </Button>
            <Button size="sm" variant="outline" className="min-w-0 flex-1" onClick={() => onReject(clip)}>
              <X /> Reject
            </Button>
          </>
        )}
        <Button size="icon-sm" variant="ghost" className={clip.status === 'pending_review' ? '' : 'ml-auto'} onClick={() => copyCaption(clip)} aria-label="Copy caption" title="Copy caption + hashtags">
          <Copy />
        </Button>
        <Button size="icon-sm" variant="ghost" onClick={() => onRerender(clip)} title="Re-render with the current style" aria-label="Re-render">
          <RefreshCw />
        </Button>
        {/* Open this clip's moment in Studio to edit it by hand (same video, times, hook, transcript) */}
        <Button size="icon-sm" variant="ghost" title="Edit in Studio" aria-label="Edit in Studio" onClick={async () => {
          try {
            const p = await studio.create({ clip_id: clip.id })
            window.location.assign(`/studio/${p.id}`)
          } catch (e) {
            toast.error(String(e instanceof Error ? e.message : e))
          }
        }}>
          <WandSparkles />
        </Button>
      </CardFooter>
    </Card>
  )
}

/** The Review page; with `creator` it shows only that creator's clips (Creator page → Clips tab, with
 * that creator's own per-status `counts`) */
export function ReviewPage({ creator, counts }: { creator?: string; counts?: Record<string, number> } = {}) {
  const [status, setStatus] = useState<string>('pending_review')
  const { data: clips, isLoading } = useClips(status, creator)
  const { data: overview } = useOverview()
  const approve = useApprove()
  const reject = useReject()
  const rerender = useRerender()
  // Which clip is open in the big player (index into the current list)
  const [openIndex, setOpenIndex] = useState<number | null>(null)
  // Clip whose reject dialog is open + the typed reason
  const [rejecting, setRejecting] = useState<Clip | null>(null)
  const [reason, setReason] = useState('')

  const list = clips ?? []
  const openClip = openIndex !== null ? (list[openIndex] ?? null) : null

  // Deep link: /review?clip=21 opens that clip in the player (e.g. from a notification)
  const [params, setParams] = useSearchParams()
  useEffect(() => {
    const wanted = Number(params.get('clip'))
    if (!wanted || !list.length) return
    const i = list.findIndex((c) => c.id === wanted)
    if (i >= 0) setOpenIndex(i)
    params.delete('clip')
    setParams(params, { replace: true })
  }, [list, params, setParams])

  // After approve/reject in the player, stay on the same position (the list shrinks under it)
  const keepPosition = useCallback(() => {
    setOpenIndex((i) => (i === null ? null : list.length <= 1 ? null : Math.min(i, list.length - 2)))
  }, [list.length])

  const doApprove = useCallback(
    (clip: Clip) =>
      approve.mutate(clip.id, {
        onSuccess: () => {
          toast.success(`Clip #${clip.id} approved`)
          if (openIndex !== null && status === 'pending_review') keepPosition()
        },
      }),
    [approve, openIndex, status, keepPosition],
  )
  const doRerender = useCallback(
    (clip: Clip) =>
      rerender.mutate(clip.id, { onSuccess: () => toast.info(`Re-render queued for #${clip.id}`, { description: 'Needs `samclips worker` running.' }) }),
    [rerender],
  )
  const askReject = useCallback((clip: Clip) => {
    setRejecting(clip)
    setReason('')
  }, [])

  return (
    <div className={creator ? 'grid gap-4' : 'mx-auto grid max-w-7xl gap-5'}>
      {!creator && <PageHeader title="Review" description="Watch each clip, then approve it (it gets scheduled for posting) or reject it with a reason (SamClips learns from it)." />}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <Tabs value={status} onValueChange={(v) => { setStatus(v); setOpenIndex(null) }}>
          <TabsList>
            {FILTERS.map((f) => (
              <TabsTrigger key={f.value} value={f.value}>
                {f.label}
                {/* Main page: app-wide counts · creator page: that creator's own counts */}
                {(() => {
                  const n = tabCount(f.count, creator ? counts : overview ? { pending_review: overview.pending_review, approved: overview.approved, rejected: overview.rejected, failed: overview.failed } : undefined)
                  return n === null ? null : <span className="text-muted-foreground ml-1 tabular-nums">{n}</span>
                })()}
              </TabsTrigger>
            ))}
          </TabsList>
        </Tabs>
        {list.length > 0 && (
          <Button variant="outline" size="sm" onClick={() => setOpenIndex(0)}>
            <Play /> Review in player
          </Button>
        )}
      </div>

      {/* Clip grid */}
      {isLoading ? (
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
          {Array.from({ length: 4 }, (_, i) => <Skeleton key={i} className="aspect-[9/16]" />)}
        </div>
      ) : list.length ? (
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
          {list.map((c, i) => (
            <ClipCard key={c.id} clip={c} onOpen={() => setOpenIndex(i)} onApprove={doApprove} onReject={askReject} onRerender={doRerender} />
          ))}
        </div>
      ) : (
        <EmptyState
          icon={<Clapperboard />}
          title={status === 'pending_review' ? 'All caught up' : 'Nothing here'}
          hint={status === 'pending_review' ? 'New clips show up here (and on Telegram) as soon as they are rendered.' : 'No clips with this status yet.'}
        />
      )}

      {/* Big player window */}
      <ClipPlayer
        clip={rejecting ? null : openClip}
        hasPrev={openIndex !== null && openIndex > 0}
        hasNext={openIndex !== null && openIndex < list.length - 1}
        onPrev={() => setOpenIndex((i) => (i === null ? null : Math.max(0, i - 1)))}
        onNext={() => setOpenIndex((i) => (i === null ? null : Math.min(list.length - 1, i + 1)))}
        onClose={() => setOpenIndex(null)}
        onApprove={doApprove}
        onReject={askReject}
        onRerender={doRerender}
        onCopy={copyCaption}
      />

      {/* Reject dialog: the reason teaches Claude what to avoid for this creator */}
      <Dialog open={rejecting !== null} onOpenChange={(o) => !o && setRejecting(null)}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Reject clip #{rejecting?.id}</DialogTitle>
            <DialogDescription>Why? (optional — helps SamClips learn what you don’t want)</DialogDescription>
          </DialogHeader>
          <Textarea autoFocus value={reason} onChange={(e) => setReason(e.target.value)} placeholder="e.g. boring start, wrong moment, bad crop" />
          <DialogFooter>
            <Button variant="outline" onClick={() => setRejecting(null)}>Cancel</Button>
            <Button
              variant="destructive"
              onClick={() =>
                rejecting &&
                reject.mutate(
                  { id: rejecting.id, reason },
                  {
                    onSuccess: () => {
                      toast(`Clip #${rejecting.id} rejected`)
                      setRejecting(null)
                      if (openIndex !== null && status === 'pending_review') keepPosition()
                    },
                  },
                )
              }
            >
              Reject
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  )
}
