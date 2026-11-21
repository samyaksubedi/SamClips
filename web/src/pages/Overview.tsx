// pages/Overview.tsx — Home: greeting, "Finish setting up" checklist (from the app's real state),
// tinted stat tiles, then activity (clips per day, Claude calls, layouts) and recent videos.
import { ArrowRight, Check, CheckCircle2, Clapperboard, Copy, Eye, Send, Video } from 'lucide-react'
import type { ReactNode } from 'react'
import { Link } from 'react-router'
import { toast } from 'sonner'
import { AddVideoDialog } from '@/components/AddVideoDialog'
import { ColumnChart } from '@/components/charts/ColumnChart'
import { SegmentedBar } from '@/components/charts/SegmentedBar'
import { StatusBadge } from '@/components/StatusBadge'
import { Button } from '@/components/ui/button'
import { Skeleton } from '@/components/ui/skeleton'
import { useDaily, useLayouts, useOverview, useSetup, useSources } from '@/hooks/queries'
import type { SetupStep } from '@/lib/api'
import { ago, compact } from '@/lib/format'
import { cn } from '@/lib/utils'

/** "Good morning / afternoon / evening" by the viewer's clock */
function greeting() {
  const h = new Date().getHours()
  return h < 12 ? 'Good morning' : h < 18 ? 'Good afternoon' : 'Good evening'
}

/** White rounded panel (the page's building block) */
function Panel({ title, description, children, className }: { title?: string; description?: string; children: ReactNode; className?: string }) {
  return (
    <section className={cn('bg-card rounded-2xl border p-5', className)}>
      {title && (
        <div className="mb-4">
          <h2 className="text-[15px] font-semibold">{title}</h2>
          {description && <p className="text-muted-foreground text-sm">{description}</p>}
        </div>
      )}
      {children}
    </section>
  )
}

/** One checklist row: round state icon, label + hint, and its action (a link or a command to copy) */
function StepRow({ step }: { step: SetupStep }) {
  const isPage = step.action.startsWith('/')
  return (
    <div className="flex items-center gap-4 py-3">
      <div
        className={cn(
          'grid size-10 shrink-0 place-items-center rounded-full',
          step.done ? 'bg-primary text-primary-foreground' : 'bg-muted text-muted-foreground',
        )}
      >
        {step.done ? <Check className="size-5" /> : <span className="size-2 rounded-full bg-current" />}
      </div>
      <div className="min-w-0 flex-1">
        <p className={cn('font-medium', step.done && 'text-muted-foreground')}>
          {step.label}
          {/* Optional steps: a small pill, so they don't read as "still to do" */}
          {step.optional && (
            <span className="bg-muted text-muted-foreground ml-2 rounded-full px-2 py-0.5 align-middle text-xs font-normal">
              Optional
            </span>
          )}
        </p>
        <p className="text-muted-foreground text-sm">{step.done ? "You're all set!" : step.hint}</p>
      </div>
      {!step.done &&
        (isPage ? (
          <Button asChild variant="secondary" size="sm" className="rounded-full">
            <Link to={step.action}>Open</Link>
          </Button>
        ) : (
          <Button
            variant="secondary"
            size="sm"
            className="max-w-[260px] rounded-full"
            title={step.action}
            onClick={() => {
              navigator.clipboard.writeText(step.action.replace(/^samclips/, 'uv run samclips'))
              toast.success('Copied — paste it in your terminal')
            }}
          >
            <Copy /> <span className="truncate">{step.action.startsWith('samclips') ? 'Copy command' : step.action}</span>
          </Button>
        ))}
    </div>
  )
}

/** Stat tile: tinted icon square + big number + label */
function Tile({ icon, tint, value, label, to }: { icon: ReactNode; tint: string; value: ReactNode; label: string; to?: string }) {
  const body = (
    <div className="bg-card hover:border-foreground/15 flex items-center gap-3 rounded-2xl border p-3 transition-colors">
      <div className={cn('grid size-12 shrink-0 place-items-center rounded-xl', tint)}>{icon}</div>
      <div className="min-w-0">
        <div className="text-lg font-semibold tabular-nums">{value}</div>
        <div className="text-muted-foreground text-sm">{label}</div>
      </div>
    </div>
  )
  return to ? <Link to={to}>{body}</Link> : body
}

export function OverviewPage() {
  const { data: o } = useOverview()
  const { data: steps } = useSetup()
  const daily = useDaily(14)
  const layouts = useLayouts()
  const sources = useSources()
  // Progress counts only the required steps (optional ones never keep the panel open)
  const required = (steps ?? []).filter((s) => !s.optional)
  const open = required.filter((s) => !s.done).length

  return (
    <div className="mx-auto grid max-w-5xl gap-5">
      {/* Greeting */}
      <div className="flex flex-wrap items-end justify-between gap-3 pt-4">
        <div>
          <h1 className="text-3xl font-semibold tracking-tight">{greeting()}, Samyak</h1>
          <p className="text-muted-foreground mt-1">Pick up where you left off.</p>
        </div>
        <AddVideoDialog />
      </div>

      {/* Finish setting up (hidden once everything is done) */}
      {steps && open > 0 && (
        <Panel title="Finish setting up" description={`${required.length - open} of ${required.length} done — a few steps to get posting and earning.`}>
          <div className="divide-y">{steps.map((s) => <StepRow key={s.key} step={s} />)}</div>
        </Panel>
      )}

      {/* Numbers */}
      <Panel title="Your clips" description={o ? `${compact(o.pending_review)} waiting for review` : undefined}>
        {o ? (
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
            <Tile to="/review" icon={<Clapperboard className="size-5" />} tint="bg-tint-orange text-tint-orange-fg" value={compact(o.pending_review)} label="To review" />
            <Tile icon={<CheckCircle2 className="size-5" />} tint="bg-tint-green text-tint-green-fg" value={compact(o.approved)} label="Approved" />
            <Tile to="/posting" icon={<Send className="size-5" />} tint="bg-tint-blue text-tint-blue-fg" value={compact(o.posted_total)} label="Posted" />
            <Tile to="/videos" icon={<Video className="size-5" />} tint="bg-tint-purple text-tint-purple-fg" value={o.videos_processing} label="Videos processing" />
          </div>
        ) : (
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
            {Array.from({ length: 4 }, (_, i) => <Skeleton key={i} className="h-[74px] rounded-2xl" />)}
          </div>
        )}
      </Panel>

      {/* Activity */}
      <div className="grid gap-5 lg:grid-cols-2">
        <ColumnChart
          title="Clips made per day"
          description="Last 14 days"
          valueName="Clips"
          data={(daily.data ?? []).map((d) => ({ day: d.day, value: d.clips }))}
          refreshing={daily.isFetching && !daily.isLoading}
        />
        <ColumnChart
          title="AI calls per day"
          description={o ? `Last 14 days · ${o.claude_calls_today} today` : 'Last 14 days'}
          valueName="Calls"
          data={(daily.data ?? []).map((d) => ({ day: d.day, value: d.claude_calls }))}
          refreshing={daily.isFetching && !daily.isLoading}
        />
      </div>
      <SegmentedBar
        title="Screen time per layout"
        description="How the smart cropping framed the clips"
        parts={(layouts.data ?? []).map((l) => ({ key: l.layout, value: l.seconds }))}
        refreshing={layouts.isFetching && !layouts.isLoading}
      />

      {/* Recent videos */}
      <Panel title="Recent videos" description="Latest sources and where they are in the pipeline">
        <div className="grid gap-1">
          {(sources.data ?? []).slice(0, 6).map((s) => (
            <div key={s.id} className="hover:bg-muted/60 flex items-center justify-between gap-3 rounded-xl px-3 py-2.5">
              <div className="min-w-0">
                <p className="truncate text-sm font-medium">{s.title}</p>
                <p className="text-muted-foreground text-xs">
                  #{s.id} · {s.clips} clips · {ago(s.created_at)}
                </p>
              </div>
              <StatusBadge status={s.status} />
            </div>
          ))}
          {sources.data?.length === 0 && (
            <div className="text-muted-foreground flex flex-col items-center gap-2 py-6 text-sm">
              <Eye className="size-5" /> No videos yet — add one with “Make clips”.
            </div>
          )}
          <Button variant="ghost" size="sm" asChild className="justify-self-start rounded-full">
            <Link to="/videos">
              All videos <ArrowRight />
            </Link>
          </Button>
        </div>
      </Panel>
    </div>
  )
}
