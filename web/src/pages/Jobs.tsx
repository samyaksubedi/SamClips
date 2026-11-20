// pages/Jobs.tsx — the background job queue (what `samclips worker` is doing / will do).
import { StatusBadge } from '@/components/StatusBadge'
import { Card, CardContent } from '@/components/ui/card'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { useJobs } from '@/hooks/queries'
import { ago } from '@/lib/format'
import { PageHeader } from '@/components/PageHeader'

export function JobsPage() {
  const { data: jobs, isLoading } = useJobs()

  return (
    <div className="mx-auto grid max-w-7xl gap-5">
      <PageHeader
        title="Jobs"
        description={<>Run by <code className="bg-muted rounded px-1">uv run samclips worker</code>. Failed jobs retry automatically; Claude limit pauses wait 30 min.</>}
      />
      <Card className="py-0">
        <CardContent className="px-0">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead className="pl-4">#</TableHead>
                <TableHead>Type</TableHead>
                <TableHead>Target</TableHead>
                <TableHead>Status</TableHead>
                <TableHead className="text-right">Attempts</TableHead>
                <TableHead>Last error</TableHead>
                <TableHead className="pr-4">Created</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {(jobs ?? []).map((j) => (
                <TableRow key={j.id}>
                  <TableCell className="pl-4 tabular-nums">{j.id}</TableCell>
                  <TableCell className="font-medium">{j.type.replaceAll('_', ' ')}</TableCell>
                  {/* Payload like {"source_id": 4} → "source 4" */}
                  <TableCell className="text-muted-foreground text-sm">
                    {Object.entries(j.payload).map(([k, v]) => `${k.replace('_id', '')} ${v}`).join(', ')}
                  </TableCell>
                  <TableCell><StatusBadge status={j.status} /></TableCell>
                  <TableCell className="text-right tabular-nums">{j.attempts}/{j.max_attempts}</TableCell>
                  <TableCell className="text-destructive max-w-[280px] truncate text-xs" title={j.error ?? ''}>{j.error}</TableCell>
                  <TableCell className="text-muted-foreground pr-4 text-sm">{ago(j.created_at)}</TableCell>
                </TableRow>
              ))}
              {!isLoading && jobs?.length === 0 && (
                <TableRow><TableCell colSpan={7} className="text-muted-foreground py-8 text-center">No jobs yet — videos added from the dashboard show up here.</TableCell></TableRow>
              )}
            </TableBody>
          </Table>
        </CardContent>
      </Card>
    </div>
  )
}
