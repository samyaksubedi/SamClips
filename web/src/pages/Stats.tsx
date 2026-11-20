// pages/Stats.tsx — the Tracker (PLAN 6h): how our posts do, what we earn, and what the learning
// loop sees ("what works"). Numbers come from the worker's tracker (views read on a schedule).
//
// Sections: stat tiles (last 24 h) → views gained per day (column chart) → top posts table →
// "what works" (average views by detector / length / platform / creator + reject reasons) →
// earnings per campaign + payouts you received (add / remove).
import { ExternalLink, RefreshCw, Trash2 } from 'lucide-react'
import { useState, type FormEvent } from 'react'
import { toast } from 'sonner'
import { ColumnChart } from '@/components/charts/ColumnChart'
import { PlatformIcons } from '@/components/campaign/bits'
import { PageHeader } from '@/components/PageHeader'
import { StatTile } from '@/components/StatTile'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Skeleton } from '@/components/ui/skeleton'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import {
  useEarnings,
  useInsights,
  usePayoutChange,
  useStatsPosts,
  useStatsSummary,
  useStatsViews,
  useTrackNow,
} from '@/hooks/queries'
import type { GroupRow } from '@/lib/api'
import { ago, compact, full } from '@/lib/format'

/** $12.50 */
const usd = (n: number) => `$${n.toLocaleString('en', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`

/** Sites a payout can come from (same keys as Campaign Scout) */
const SITES = ['contentrewards', 'vyro', 'promotefun', 'clipster', 'clipstake']

/**
 * "Average views by …" as a ranked list: a single-hue bar per row (magnitude = one series, so one
 * colour, chart slot 1) with the exact number written next to it in text ink — nothing is hidden
 * behind hover or colour, so the list is its own table.
 */
function GroupBars({ title, rows }: { title: string; rows: GroupRow[] }) {
  const max = Math.max(1, ...rows.map((r) => r.avg_views))
  return (
    <div className="grid gap-2">
      <h3 className="text-sm font-medium">{title}</h3>
      {rows.length === 0 && <p className="text-muted-foreground text-sm">Not enough posts yet.</p>}
      {rows.map((r) => (
        <div key={r.name} className="grid grid-cols-[minmax(0,7rem)_1fr_auto] items-center gap-3 text-sm" title={`${r.name}: ${full(r.avg_views)} average views over ${r.posts} posts`}>
          <span className="truncate capitalize">{r.name}</span>
          {/* Bar: 4px rounded data end, anchored at the left baseline */}
          <div className="bg-muted h-2.5 rounded-r">
            <div className="h-full rounded-r-[4px]" style={{ width: `${(r.avg_views / max) * 100}%`, background: 'var(--chart-1)' }} />
          </div>
          <span className="text-muted-foreground tabular-nums">
            {compact(r.avg_views)} <span className="text-xs">· {r.posts} posts</span>
          </span>
        </div>
      ))}
    </div>
  )
}

/** Form: record money a site paid you */
function AddPayout() {
  const { add } = usePayoutChange()
  const [site, setSite] = useState(SITES[0])
  const [amount, setAmount] = useState('')
  const [note, setNote] = useState('')
  const submit = (e: FormEvent) => {
    e.preventDefault()
    const value = Number(amount)
    if (!(value > 0)) return toast.error('Type the amount you received')
    add.mutate(
      { site, amount_usd: value, note },
      {
        onSuccess: () => {
          toast.success(`Saved ${usd(value)} from ${site}`)
          setAmount('')
          setNote('')
        },
        onError: (err) => toast.error(String(err)),
      },
    )
  }
  return (
    <form onSubmit={submit} className="flex flex-wrap items-center gap-2">
      <select
        aria-label="Site"
        value={site}
        onChange={(e) => setSite(e.target.value)}
        className="border-input bg-background h-9 rounded-md border px-2 text-sm"
      >
        {SITES.map((s) => (
          <option key={s} value={s}>
            {s}
          </option>
        ))}
      </select>
      <Input aria-label="Amount in USD" placeholder="Amount $" inputMode="decimal" value={amount} onChange={(e) => setAmount(e.target.value)} className="w-28" />
      <Input aria-label="Note" placeholder="Note (optional)" value={note} onChange={(e) => setNote(e.target.value)} className="w-56" />
      <Button type="submit" size="sm" className="rounded-full" disabled={add.isPending}>
        Add payout
      </Button>
    </form>
  )
}

export function StatsPage() {
  const summary = useStatsSummary()
  const views = useStatsViews(14)
  const posts = useStatsPosts()
  const insights = useInsights()
  const earnings = useEarnings()
  const track = useTrackNow()
  const { remove } = usePayoutChange()
  const s = summary.data
  const ins = insights.data
  const e = earnings.data

  return (
    <div className="mx-auto grid max-w-7xl gap-6">
      <PageHeader
        title="Stats"
        description="How our posts do and what they earn. The worker reads every post's views on a schedule (every 30 min at first, then every 3 h, then daily for a month)."
      >
        <Button
          variant="secondary"
          className="rounded-full"
          disabled={track.isPending}
          onClick={() => track.mutate(undefined, { onSuccess: () => toast.success('Reading views now — refreshes in a minute') })}
        >
          <RefreshCw /> Read views now
        </Button>
      </PageHeader>

      {/* Last 24 hours */}
      {s ? (
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-5">
          <StatTile label="Views today" value={`+${compact(s.views_gained)}`} hint={`${full(s.views_total)} in total`} />
          <StatTile label="Posted today" value={s.posted} hint={`${s.scheduled_next} scheduled next`} />
          <StatTile
            label="Approval rate"
            value={ins?.approval_rate != null ? `${Math.round(ins.approval_rate * 100)}%` : '—'}
            hint={`${s.approved} approved · ${s.rejected} rejected today`}
          />
          <StatTile label="Earned (estimate)" value={usd(s.estimated_usd)} hint="views × campaign rate − site fee" />
          <StatTile label="Paid out" value={usd(s.paid_usd)} hint="payouts you recorded below" />
        </div>
      ) : (
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-5">
          {Array.from({ length: 5 }, (_, i) => <Skeleton key={i} className="h-[118px] rounded-xl" />)}
        </div>
      )}

      {/* Views over time */}
      <ColumnChart
        title="Views gained per day"
        description="All posts, last 14 days"
        valueName="Views"
        data={(views.data ?? []).map((d) => ({ day: d.day, value: d.views }))}
        refreshing={views.isFetching && !views.isLoading}
      />

      {/* Top posts */}
      <Card className="py-0">
        <CardHeader className="pt-6">
          <CardTitle>Posts</CardTitle>
          <CardDescription>Most viewed first · estimated pay for per-view campaigns</CardDescription>
        </CardHeader>
        <CardContent className="px-0">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead className="pl-4">Clip</TableHead>
                <TableHead>Where</TableHead>
                <TableHead className="text-right">Views</TableHead>
                <TableHead className="text-right">Likes</TableHead>
                <TableHead>Campaign</TableHead>
                <TableHead className="text-right">Est. pay</TableHead>
                <TableHead className="pr-4">Read</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {(posts.data ?? []).map((p) => (
                <TableRow key={p.id}>
                  <TableCell className="max-w-[320px] truncate pl-4" title={p.hook}>
                    <span className="text-muted-foreground tabular-nums">#{p.clip_id}</span> {p.hook}
                  </TableCell>
                  <TableCell>
                    <span className="inline-flex items-center gap-1.5 capitalize">
                      <PlatformIcons platforms={[p.platform]} />
                      {p.platform}
                    </span>
                    {p.post_url && (
                      <a href={p.post_url} target="_blank" rel="noreferrer" className="text-muted-foreground ml-2 inline-flex" aria-label="Open post">
                        <ExternalLink className="size-3.5" />
                      </a>
                    )}
                  </TableCell>
                  <TableCell className="text-right tabular-nums">{p.views != null ? full(p.views) : '—'}</TableCell>
                  <TableCell className="text-right tabular-nums">{p.likes != null ? full(p.likes) : '—'}</TableCell>
                  <TableCell className="max-w-[200px] truncate" title={p.campaign ?? ''}>
                    {p.campaign ?? <span className="text-muted-foreground">—</span>}
                    {p.review_status && (
                      <Badge variant={p.review_status === 'rejected' ? 'destructive' : 'secondary'} className="ml-2">
                        {p.review_status}
                      </Badge>
                    )}
                  </TableCell>
                  <TableCell className="text-right tabular-nums">{p.estimated_usd != null ? usd(p.estimated_usd) : '—'}</TableCell>
                  <TableCell className="text-muted-foreground pr-4 text-xs" title={p.stats_error ?? ''}>
                    {p.stats_error ? "couldn't read" : p.stats_at ? ago(p.stats_at) : 'not yet'}
                  </TableCell>
                </TableRow>
              ))}
              {!posts.isLoading && !posts.data?.length && (
                <TableRow>
                  <TableCell colSpan={7} className="text-muted-foreground py-8 text-center">
                    No posted clips yet — numbers appear here once posts go live (dry run posts don't count).
                  </TableCell>
                </TableRow>
              )}
            </TableBody>
          </Table>
        </CardContent>
      </Card>

      {/* What works — the learning loop */}
      <Card>
        <CardHeader>
          <CardTitle>What works</CardTitle>
          <CardDescription>
            Average views of posts older than a day ({ins?.judged_posts ?? 0} so far). The best and worst hooks also go into Claude's clip-picking prompt.
          </CardDescription>
        </CardHeader>
        <CardContent className="grid gap-6 md:grid-cols-2">
          <GroupBars title="By how the moment was found" rows={ins?.by_detector ?? []} />
          <GroupBars title="By clip length" rows={ins?.by_length ?? []} />
          <GroupBars title="By platform" rows={ins?.by_platform ?? []} />
          <GroupBars title="By creator" rows={ins?.by_creator ?? []} />
          <div className="grid gap-2 md:col-span-2">
            <h3 className="text-sm font-medium">Why clips were rejected</h3>
            {ins?.reject_reasons.length ? (
              <div className="flex flex-wrap gap-2">
                {ins.reject_reasons.map((r) => (
                  <Badge key={r.reason} variant="secondary">
                    {r.reason} · {r.count}
                  </Badge>
                ))}
              </div>
            ) : (
              <p className="text-muted-foreground text-sm">No rejected clips yet.</p>
            )}
          </div>
        </CardContent>
      </Card>

      {/* Earnings */}
      <Card>
        <CardHeader>
          <CardTitle>Earnings</CardTitle>
          <CardDescription>
            {e
              ? `${usd(e.estimated_usd)} estimated · ${usd(e.paid_usd)} paid${e.pool_views ? ` · ${full(e.pool_views)} views on pool campaigns (paid when the pool ends)` : ''}`
              : 'Loading…'}
          </CardDescription>
        </CardHeader>
        <CardContent className="grid gap-5">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Campaign</TableHead>
                <TableHead>Site</TableHead>
                <TableHead className="text-right">Posts</TableHead>
                <TableHead className="text-right">Views</TableHead>
                <TableHead className="text-right">Estimated</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {(e?.campaigns ?? []).map((c) => (
                <TableRow key={c.campaign_id}>
                  <TableCell className="max-w-[360px] truncate">{c.title}</TableCell>
                  <TableCell>{c.site}</TableCell>
                  <TableCell className="text-right tabular-nums">{c.posts}</TableCell>
                  <TableCell className="text-right tabular-nums">{full(c.views)}</TableCell>
                  <TableCell className="text-right tabular-nums">{c.pay_model === 'pool' ? 'pool' : usd(c.estimated_usd)}</TableCell>
                </TableRow>
              ))}
              {e && !e.campaigns.length && (
                <TableRow>
                  <TableCell colSpan={5} className="text-muted-foreground py-6 text-center">
                    No posts made for a campaign yet.
                  </TableCell>
                </TableRow>
              )}
            </TableBody>
          </Table>

          <div className="grid gap-3">
            <h3 className="text-sm font-medium">Payouts received</h3>
            <AddPayout />
            {(e?.payouts ?? []).map((p) => (
              <div key={p.id} className="flex items-center justify-between gap-3 text-sm">
                <span>
                  <span className="font-medium tabular-nums">{usd(p.amount_usd)}</span> from {p.site}
                  {p.note && <span className="text-muted-foreground"> · {p.note}</span>}
                  <span className="text-muted-foreground"> · {ago(p.paid_at)}</span>
                </span>
                <Button
                  variant="ghost"
                  size="icon"
                  aria-label={`Remove payout #${p.id}`}
                  onClick={() => remove.mutate(p.id, { onSuccess: () => toast.success('Payout removed') })}
                >
                  <Trash2 />
                </Button>
              </div>
            ))}
          </div>
        </CardContent>
      </Card>
    </div>
  )
}
