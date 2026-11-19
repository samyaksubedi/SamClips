// pages/Review.tsx — the review queue: watch each clip, read Claude's hook/title/caption,
// then approve, reject (with a reason) or re-render. Tabs filter by status.
import { Check, Copy, RefreshCw, X } from 'lucide-react'
import { useState } from 'react'
import { toast } from 'sonner'
import { StatusBadge } from '@/components/StatusBadge'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardFooter } from '@/components/ui/card'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Skeleton } from '@/components/ui/skeleton'
import { Tabs, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { Textarea } from '@/components/ui/textarea'
import { useApprove, useClips, useOverview, useRerender, useReject } from '@/hooks/queries'
import type { Clip } from '@/lib/api'
import { duration, LAYOUTS } from '@/lib/format'

// Tabs shown above the grid
const FILTERS = [
  { value: 'pending_review', label: 'To review', count: 'pending_review' },
  { value: 'approved', label: 'Approved', count: 'approved' },
  { value: 'rejected', label: 'Rejected', count: 'rejected' },
  { value: 'failed', label: 'Failed', count: 'failed' },
  { value: 'all', label: 'All', count: null },
] as const

/** Copy the caption + hashtags, ready to paste into TikTok/IG/YouTube. */
function copyCaption(clip: Clip) {
  const text = `${clip.caption}\n\n${clip.hashtags.map((h) => `#${h}`).join(' ')}`
  navigator.clipboard.writeText(text).then(() => toast.success('Caption copied'))
}

function ClipCard({ clip, onReject }: { clip: Clip; onReject: (c: Clip) => void }) {
  const approve = useApprove()
  const rerender = useRerender()
  // Layouts used in this clip, biggest share first
  const layouts = Object.entries(clip.layouts ?? {}).sort((a, b) => b[1] - a[1])

  return (
    <Card className="overflow-hidden pt-0">
      {/* 9:16 player (or the error if the render failed) */}
      {clip.url ? (
        // poster = thumbnail made by the backend, so the card shows a picture before playing
        <video
          src={clip.url}
          poster={clip.thumb ?? undefined}
          controls
          preload="none"
          playsInline
          className="aspect-[9/16] w-full bg-black object-cover"
        />
      ) : (
        <div className="text-destructive grid aspect-[9/16] place-items-center p-4 text-center text-sm">{clip.error ?? 'No file yet'}</div>
      )}

      <CardContent className="grid gap-2">
        {/* Hook = on-screen text Claude wrote */}
        <p className="leading-snug font-semibold">{clip.hook}</p>
        <div className="flex flex-wrap items-center gap-1.5">
          <StatusBadge status={clip.status} />
          <Badge variant="secondary">Score {Math.round(clip.score)}</Badge>
          <Badge variant="secondary">{duration(clip.duration)}</Badge>
          {clip.cold_open && <Badge variant="secondary">Cold open</Badge>}
        </div>
        <p className="text-sm">{clip.title}</p>
        <p className="text-muted-foreground text-sm">{clip.caption}</p>
        <p className="text-muted-foreground text-xs">{clip.hashtags.map((h) => `#${h}`).join(' ')}</p>
        {layouts.length > 0 && (
          <p className="text-muted-foreground text-xs">
            {layouts.map(([k]) => LAYOUTS[k] ?? k).join(' · ')}
          </p>
        )}
        <p className="text-muted-foreground text-xs">
          From #{clip.source_id} {clip.source_title} @ {duration(clip.start)}
        </p>
        {clip.reject_reason && <p className="text-destructive text-xs">Rejected: {clip.reject_reason}</p>}
      </CardContent>

      {/* One row: Approve / Reject share the width, small icon buttons at the end */}
      <CardFooter className="mt-auto flex gap-1.5">
        {clip.status === 'pending_review' && (
          <>
            <Button size="sm" className="min-w-0 flex-1" onClick={() => approve.mutate(clip.id, { onSuccess: () => toast.success(`Clip #${clip.id} approved`) })}>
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
        <Button
          size="icon-sm"
          variant="ghost"
          title="Re-render with the current style"
          aria-label="Re-render"
          onClick={() => rerender.mutate(clip.id, { onSuccess: () => toast.info(`Re-render queued for #${clip.id}`, { description: 'Needs `samclips worker` running.' }) })}
        >
          <RefreshCw />
        </Button>
      </CardFooter>
    </Card>
  )
}

export function ReviewPage() {
  const [status, setStatus] = useState<string>('pending_review')
  const { data: clips, isLoading } = useClips(status)
  const { data: overview } = useOverview()
  const reject = useReject()
  // Clip whose reject dialog is open + the typed reason
  const [rejecting, setRejecting] = useState<Clip | null>(null)
  const [reason, setReason] = useState('')

  return (
    <div className="mx-auto grid max-w-7xl gap-4">
      <Tabs value={status} onValueChange={setStatus}>
        <TabsList>
          {FILTERS.map((f) => (
            <TabsTrigger key={f.value} value={f.value}>
              {f.label}
              {f.count && overview ? <span className="text-muted-foreground ml-1 tabular-nums">{overview[f.count]}</span> : null}
            </TabsTrigger>
          ))}
        </TabsList>
      </Tabs>

      {/* Clip grid */}
      {isLoading ? (
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
          {Array.from({ length: 4 }, (_, i) => <Skeleton key={i} className="aspect-[9/16]" />)}
        </div>
      ) : clips?.length ? (
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
          {clips.map((c) => (
            <ClipCard key={c.id} clip={c} onReject={(clip) => { setRejecting(clip); setReason('') }} />
          ))}
        </div>
      ) : (
        <p className="text-muted-foreground py-12 text-center text-sm">Nothing here.</p>
      )}

      {/* Reject dialog: the reason feeds the learning loop later */}
      <Dialog open={rejecting !== null} onOpenChange={(o) => !o && setRejecting(null)}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Reject clip #{rejecting?.id}</DialogTitle>
            <DialogDescription>Why? (optional — helps SamClips learn what you don’t want)</DialogDescription>
          </DialogHeader>
          <Textarea value={reason} onChange={(e) => setReason(e.target.value)} placeholder="e.g. boring start, wrong moment, bad crop" />
          <DialogFooter>
            <Button variant="outline" onClick={() => setRejecting(null)}>Cancel</Button>
            <Button
              variant="destructive"
              onClick={() =>
                rejecting &&
                reject.mutate({ id: rejecting.id, reason }, { onSuccess: () => { toast(`Clip #${rejecting.id} rejected`); setRejecting(null) } })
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
