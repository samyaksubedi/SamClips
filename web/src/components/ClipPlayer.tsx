// components/ClipPlayer.tsx — big player window for reviewing one clip.
//
// Why: the small in-card <video> used object-cover; in browser fullscreen that crops a tall 9:16
// clip into a thin strip on a wide screen. Here the clip is shown at full window height with
// object-contain (never cropped, black bars at the sides), autoplaying, with everything needed to
// decide right next to it.
//
// Keyboard: ← / → previous / next clip · A approve · R reject · C copy caption · Esc close
import { Check, ChevronLeft, ChevronRight, Copy, RefreshCw, X } from 'lucide-react'
import { useEffect, useRef } from 'react'
import { StatusBadge } from '@/components/StatusBadge'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogTitle } from '@/components/ui/dialog'
import type { Clip } from '@/lib/api'
import { duration, LAYOUTS } from '@/lib/format'

type Props = {
  clip: Clip | null
  hasPrev: boolean
  hasNext: boolean
  onPrev: () => void
  onNext: () => void
  onClose: () => void
  onApprove: (clip: Clip) => void
  onReject: (clip: Clip) => void
  onRerender: (clip: Clip) => void
  onCopy: (clip: Clip) => void
}

export function ClipPlayer({ clip, hasPrev, hasNext, onPrev, onNext, onClose, onApprove, onReject, onRerender, onCopy }: Props) {
  const videoRef = useRef<HTMLVideoElement>(null)

  // Keyboard shortcuts while the player is open (ignored while typing in a text field)
  useEffect(() => {
    if (!clip) return
    const onKey = (e: KeyboardEvent) => {
      const tag = (e.target as HTMLElement)?.tagName
      if (tag === 'INPUT' || tag === 'TEXTAREA') return
      if (e.key === 'ArrowLeft' && hasPrev) onPrev()
      else if (e.key === 'ArrowRight' && hasNext) onNext()
      else if (e.key.toLowerCase() === 'a' && clip.status === 'pending_review') onApprove(clip)
      else if (e.key.toLowerCase() === 'r' && clip.status === 'pending_review') onReject(clip)
      else if (e.key.toLowerCase() === 'c') onCopy(clip)
      else return
      e.preventDefault()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [clip, hasPrev, hasNext, onPrev, onNext, onApprove, onReject, onCopy])

  const layouts = Object.entries(clip?.layouts ?? {}).sort((a, b) => b[1] - a[1])

  return (
    <Dialog open={clip !== null} onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="flex max-h-[96vh] w-[96vw] max-w-[96vw] gap-0 overflow-hidden p-0 sm:max-w-5xl" showCloseButton>
        {clip && (
          <div className="flex w-full flex-col md:flex-row">
            {/* Video: full available height, 9:16, never cropped */}
            <div className="relative flex items-center justify-center bg-black md:h-[92vh]">
              {clip.url ? (
                <video
                  key={clip.id}
                  ref={videoRef}
                  src={clip.url}
                  poster={clip.thumb ?? undefined}
                  controls
                  autoPlay
                  playsInline
                  className="aspect-[9/16] max-h-[70vh] w-auto object-contain md:h-full md:max-h-none"
                />
              ) : (
                <div className="text-destructive p-6 text-sm">{clip.error ?? 'No file'}</div>
              )}
              {/* Previous / next arrows over the video edges */}
              {hasPrev && (
                <Button size="icon" variant="secondary" className="absolute top-1/2 left-2 -translate-y-1/2 opacity-80" onClick={onPrev} aria-label="Previous clip">
                  <ChevronLeft />
                </Button>
              )}
              {hasNext && (
                <Button size="icon" variant="secondary" className="absolute top-1/2 right-2 -translate-y-1/2 opacity-80" onClick={onNext} aria-label="Next clip">
                  <ChevronRight />
                </Button>
              )}
            </div>

            {/* Details + actions */}
            <div className="flex min-w-0 flex-1 flex-col gap-3 overflow-y-auto p-5 md:max-h-[92vh] md:w-[360px]">
              <DialogTitle className="text-lg leading-snug">{clip.hook}</DialogTitle>
              <DialogDescription className="sr-only">Clip #{clip.id} details and review actions</DialogDescription>
              <div className="flex flex-wrap gap-1.5">
                <StatusBadge status={clip.status} />
                <Badge variant="secondary">Score {Math.round(clip.score)}</Badge>
                <Badge variant="secondary">{duration(clip.duration)}</Badge>
                {clip.cold_open && <Badge variant="secondary">Cold open</Badge>}
              </div>
              <div className="grid gap-1">
                <p className="text-muted-foreground text-xs">Title</p>
                <p className="text-sm">{clip.title}</p>
              </div>
              <div className="grid gap-1">
                <p className="text-muted-foreground text-xs">Caption</p>
                <p className="text-sm">{clip.caption}</p>
                <p className="text-muted-foreground text-xs">{clip.hashtags.map((h) => `#${h}`).join(' ')}</p>
              </div>
              {clip.reason && (
                <div className="grid gap-1">
                  <p className="text-muted-foreground text-xs">Why Claude picked it</p>
                  <p className="text-sm">{clip.reason}</p>
                </div>
              )}
              <p className="text-muted-foreground text-xs">
                {layouts.map(([k]) => LAYOUTS[k] ?? k).join(' · ')}
                {layouts.length ? ' · ' : ''}from #{clip.source_id} {clip.source_title} @ {duration(clip.start)}
              </p>
              {clip.reject_reason && <p className="text-destructive text-xs">Rejected: {clip.reject_reason}</p>}

              <div className="mt-auto grid gap-2 pt-2">
                {clip.status === 'pending_review' && (
                  <div className="flex gap-2">
                    <Button className="flex-1" onClick={() => onApprove(clip)}>
                      <Check /> Approve <kbd className="ml-1 text-xs opacity-60">A</kbd>
                    </Button>
                    <Button className="flex-1" variant="outline" onClick={() => onReject(clip)}>
                      <X /> Reject <kbd className="ml-1 text-xs opacity-60">R</kbd>
                    </Button>
                  </div>
                )}
                <div className="flex gap-2">
                  <Button className="flex-1" variant="ghost" onClick={() => onCopy(clip)}>
                    <Copy /> Copy caption <kbd className="ml-1 text-xs opacity-60">C</kbd>
                  </Button>
                  <Button variant="ghost" onClick={() => onRerender(clip)} title="Re-render with the current style">
                    <RefreshCw /> Re-render
                  </Button>
                </div>
                <p className="text-muted-foreground text-center text-xs">← → previous / next · Esc close</p>
              </div>
            </div>
          </div>
        )}
      </DialogContent>
    </Dialog>
  )
}
