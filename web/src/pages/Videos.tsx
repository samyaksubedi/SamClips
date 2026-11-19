// pages/Videos.tsx — every source video: pipeline status, clip count, per-video options
// (language / niche / creator), errors. "Make clips" adds a new one.
import { useState } from 'react'
import { AddVideoDialog } from '@/components/AddVideoDialog'
import { CandidatesSheet } from '@/components/CandidatesSheet'
import { StatusBadge } from '@/components/StatusBadge'
import { Badge } from '@/components/ui/badge'
import { Card, CardContent } from '@/components/ui/card'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { useSources } from '@/hooks/queries'
import type { Source } from '@/lib/api'
import { ago, duration } from '@/lib/format'

export function VideosPage() {
  const { data: sources, isLoading } = useSources()
  // Video whose moments panel is open (click a row)
  const [open, setOpen] = useState<Source | null>(null)

  return (
    <div className="mx-auto grid max-w-7xl gap-4">
      <div className="flex items-center justify-between">
        <p className="text-muted-foreground text-sm">Long videos SamClips cuts clips from. Click a video to see every moment found and render saved candidates.</p>
        <AddVideoDialog />
      </div>
      <Card className="py-0">
        <CardContent className="px-0">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead className="pl-4">#</TableHead>
                <TableHead>Video</TableHead>
                <TableHead>Status</TableHead>
                <TableHead className="text-right">Length</TableHead>
                <TableHead className="text-right">Clips</TableHead>
                <TableHead>Style</TableHead>
                <TableHead className="pr-4">Added</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {(sources ?? []).map((s) => (
                <TableRow key={s.id} className="cursor-pointer" onClick={() => setOpen(s)} title="Show all moments">
                  <TableCell className="pl-4 tabular-nums">{s.id}</TableCell>
                  <TableCell className="max-w-[320px]">
                    <p className="truncate font-medium">{s.title}</p>
                    {/* Error message right under the title when a video failed */}
                    {s.error && <p className="text-destructive truncate text-xs" title={s.error}>{s.error}</p>}
                  </TableCell>
                  <TableCell><StatusBadge status={s.status} /></TableCell>
                  <TableCell className="text-right tabular-nums">{duration(s.duration_sec)}</TableCell>
                  <TableCell className="text-right tabular-nums">{s.clips}</TableCell>
                  <TableCell>
                    <div className="flex flex-wrap gap-1">
                      {Object.entries(s.options).map(([k, v]) => (
                        <Badge key={k} variant="secondary">{k}: {v}</Badge>
                      ))}
                    </div>
                  </TableCell>
                  <TableCell className="text-muted-foreground pr-4 text-sm">{ago(s.created_at)}</TableCell>
                </TableRow>
              ))}
              {!isLoading && sources?.length === 0 && (
                <TableRow><TableCell colSpan={7} className="text-muted-foreground py-8 text-center">No videos yet.</TableCell></TableRow>
              )}
            </TableBody>
          </Table>
        </CardContent>
      </Card>
      <CandidatesSheet source={open} onClose={() => setOpen(null)} />
    </div>
  )
}
