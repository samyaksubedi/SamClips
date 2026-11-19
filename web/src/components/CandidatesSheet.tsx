// components/CandidatesSheet.tsx — side panel listing every moment Claude found in one video.
// Rendered moments show their clip's status; saved candidates get a "Render" button
// (queued for the worker), e.g. when a new campaign needs fresh clips from an old stream.
import { Clapperboard, Loader2 } from 'lucide-react'
import { toast } from 'sonner'
import { StatusBadge } from '@/components/StatusBadge'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { ScrollArea } from '@/components/ui/scroll-area'
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from '@/components/ui/sheet'
import { useCandidates, useRenderMoment } from '@/hooks/queries'
import type { Source } from '@/lib/api'
import { duration } from '@/lib/format'

type Props = { source: Source | null; onClose: () => void }

export function CandidatesSheet({ source, onClose }: Props) {
  const { data: moments, isLoading } = useCandidates(source?.id ?? null)
  const render = useRenderMoment()
  const saved = moments?.filter((m) => !m.clip).length ?? 0

  return (
    <Sheet open={source !== null} onOpenChange={(open) => !open && onClose()}>
      <SheetContent className="w-full sm:max-w-xl">
        <SheetHeader>
          <SheetTitle className="truncate pr-6">{source?.title}</SheetTitle>
          <SheetDescription>
            {moments ? `${moments.length} moments found · ${moments.length - saved} rendered · ${saved} saved candidates` : ' '}
          </SheetDescription>
        </SheetHeader>

        <ScrollArea className="h-[calc(100vh-8rem)] px-4">
          <div className="grid gap-2 pb-6">
            {isLoading && <p className="text-muted-foreground text-sm">Loading…</p>}
            {moments?.map((m) => (
              <div key={m.id} className="grid gap-1.5 rounded-lg border p-3">
                <div className="flex items-start justify-between gap-2">
                  <p className="leading-snug font-medium">{m.hook}</p>
                  {/* Score as a plain number badge (not a colour) */}
                  <Badge variant="secondary" className="shrink-0 tabular-nums">{Math.round(m.score)}</Badge>
                </div>
                <p className="text-muted-foreground text-xs">
                  {duration(m.start)} – {duration(m.end)} · {Math.round(m.end - m.start)}s{m.cold_open ? ' · cold open' : ''}
                </p>
                {m.reason && <p className="text-muted-foreground text-xs">{m.reason}</p>}
                <div className="flex items-center gap-2 pt-1">
                  {m.clip ? (
                    <>
                      <StatusBadge status={m.clip.status} />
                      <span className="text-muted-foreground text-xs">clip #{m.clip.id}</span>
                    </>
                  ) : (
                    <Button
                      size="sm"
                      variant="outline"
                      disabled={render.isPending}
                      onClick={() =>
                        render.mutate(m.id, {
                          onSuccess: () => toast.info('Render queued', { description: 'Needs `samclips worker` running.' }),
                        })
                      }
                    >
                      {render.isPending && render.variables === m.id ? <Loader2 className="animate-spin" /> : <Clapperboard />}
                      Render
                    </Button>
                  )}
                </div>
              </div>
            ))}
          </div>
        </ScrollArea>
      </SheetContent>
    </Sheet>
  )
}
