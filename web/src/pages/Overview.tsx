// pages/Overview.tsx — the home screen.
//   hero number: clips waiting for review (the one thing to act on)
//   stat tiles:  approved, videos processing, Claude calls today, disk free
//   charts:      clips made per day · Claude calls per day (separate charts — never two axes)
//                screen time per layout (segmented bar)
//   recent videos with their pipeline status
import { ArrowRight, Bot, CheckCircle2, HardDrive, Loader2 } from 'lucide-react'
import { Link } from 'react-router'
import { AddVideoDialog } from '@/components/AddVideoDialog'
import { ColumnChart } from '@/components/charts/ColumnChart'
import { SegmentedBar } from '@/components/charts/SegmentedBar'
import { StatTile } from '@/components/StatTile'
import { StatusBadge } from '@/components/StatusBadge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Skeleton } from '@/components/ui/skeleton'
import { useDaily, useLayouts, useOverview, useSources } from '@/hooks/queries'
import { ago, compact } from '@/lib/format'

export function OverviewPage() {
  const overview = useOverview()
  const daily = useDaily(14)
  const layouts = useLayouts()
  const sources = useSources()
  const o = overview.data

  return (
    <div className="mx-auto grid max-w-7xl gap-4">
      {/* Page actions */}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-muted-foreground text-sm">Everything SamClips is doing, at a glance.</p>
        <AddVideoDialog />
      </div>

      {/* Figures: one hero number + four tiles */}
      {o ? (
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-5">
          <StatTile
            hero
            className="sm:col-span-2 lg:col-span-1 lg:row-span-1"
            label="Waiting for review"
            value={compact(o.pending_review)}
            hint={
              <Link to="/review" className="inline-flex items-center gap-1 underline-offset-4 hover:underline">
                Open review queue <ArrowRight className="size-3" />
              </Link>
            }
          />
          <StatTile icon={<CheckCircle2 className="size-4" />} label="Approved clips" value={compact(o.approved)} hint={`${o.rejected} rejected`} />
          <StatTile
            icon={<Loader2 className={`size-4 ${o.videos_processing ? 'animate-spin' : ''}`} />}
            label="Videos processing"
            value={o.videos_processing}
            hint={`${o.jobs_waiting} jobs in queue`}
          />
          <StatTile icon={<Bot className="size-4" />} label="Claude calls today" value={o.claude_calls_today} hint={`≈ $${o.claude_cost_today} API-equivalent`} />
          <StatTile icon={<HardDrive className="size-4" />} label="Disk free" value={`${o.disk_free_gb} GB`} hint={`of ${o.disk_total_gb} GB`} />
        </div>
      ) : (
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-5">
          {Array.from({ length: 5 }, (_, i) => <Skeleton key={i} className="h-32" />)}
        </div>
      )}

      {/* Charts: one measure per chart */}
      <div className="grid gap-4 lg:grid-cols-2">
        <ColumnChart
          title="Clips made per day"
          description="Last 14 days"
          valueName="Clips"
          data={(daily.data ?? []).map((d) => ({ day: d.day, value: d.clips }))}
          refreshing={daily.isFetching && !daily.isLoading}
        />
        <ColumnChart
          title="Claude calls per day"
          description="Last 14 days · moment picking, facecam checks, indexing"
          valueName="Calls"
          data={(daily.data ?? []).map((d) => ({ day: d.day, value: d.claude_calls }))}
          refreshing={daily.isFetching && !daily.isLoading}
        />
      </div>

      <SegmentedBar
        title="Screen time per layout"
        description="Across all rendered clips — how the smart cropping framed them"
        parts={(layouts.data ?? []).map((l) => ({ key: l.layout, value: l.seconds }))}
        refreshing={layouts.isFetching && !layouts.isLoading}
      />

      {/* Recent videos */}
      <Card>
        <CardHeader>
          <CardTitle>Recent videos</CardTitle>
          <CardDescription>Latest sources and where they are in the pipeline</CardDescription>
        </CardHeader>
        <CardContent className="grid gap-1">
          {(sources.data ?? []).slice(0, 6).map((s) => (
            <div key={s.id} className="flex items-center justify-between gap-3 rounded-md px-2 py-2 hover:bg-muted/50">
              <div className="min-w-0">
                <p className="truncate text-sm font-medium">{s.title}</p>
                <p className="text-muted-foreground text-xs">
                  #{s.id} · {s.clips} clips · {ago(s.created_at)}
                </p>
              </div>
              <StatusBadge status={s.status} />
            </div>
          ))}
          {sources.data?.length === 0 && <p className="text-muted-foreground text-sm">No videos yet — add one with “Make clips”.</p>}
          <Button variant="ghost" size="sm" asChild className="justify-self-start">
            <Link to="/videos">
              All videos <ArrowRight />
            </Link>
          </Button>
        </CardContent>
      </Card>
    </div>
  )
}
