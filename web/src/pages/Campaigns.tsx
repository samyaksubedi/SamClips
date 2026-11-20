// pages/Campaigns.tsx — Campaign Scout: clipping campaigns from all logged-in sites, best fit first.
// Data: GET /api/campaigns (scored 0–100: niche fit, kind, pay after the site's fee, budget left,
// freshness; gambling hidden). "Scan now" queues a scan in the worker (hub bot browser).
import { ExternalLink, FileText, RefreshCw } from 'lucide-react'
import { useMemo, useState } from 'react'
import { toast } from 'sonner'
import { CampaignSheet } from '@/components/CampaignSheet'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { ToggleGroup, ToggleGroupItem } from '@/components/ui/toggle-group'
import { useCampaigns, useScanCampaigns } from '@/hooks/queries'
import type { Campaign } from '@/lib/api'
import { ago, compact } from '@/lib/format'

/** "$10K pool" or "$2/1K" (+ how much budget is left) */
function pay(c: Campaign): { main: string; sub: string } {
  const main =
    c.pay_model === 'pool' && c.pool_usd
      ? `$${compact(c.pool_usd)} pool`
      : c.rate_per_1k
        ? `$${c.rate_per_1k}/1K`
        : '—'
  const left = c.budget_usd ? `$${compact(Math.max(0, c.budget_usd - (c.spent_usd ?? 0)))} of $${compact(c.budget_usd)} left` : ''
  const fee = c.fee ? `${Math.round(c.fee * 100)}% fee` : 'no fee'
  return { main, sub: [left, fee].filter(Boolean).join(' · ') }
}

/** All campaigns; with `creator` only that creator's (Creator page → Campaigns tab, no toolbar) */
export function CampaignsPage({ creator }: { creator?: string } = {}) {
  const { data, isLoading } = useCampaigns(creator)
  const scan = useScanCampaigns()
  // Campaign whose rules panel is open
  const [openId, setOpenId] = useState<number | null>(null)
  // Filters: site + free-text search over title / creator / tags
  const [site, setSite] = useState('all')
  const [q, setQ] = useState('')

  const sites = useMemo(() => [...new Set((data ?? []).map((c) => c.site_name))].sort(), [data])
  const rows = useMemo(() => {
    const needle = q.trim().toLowerCase()
    return (data ?? []).filter(
      (c) =>
        (site === 'all' || c.site_name === site) &&
        (!needle || [c.title, c.creator ?? '', c.organizer ?? '', ...c.tags].join(' ').toLowerCase().includes(needle)),
    )
  }, [data, site, q])

  async function scanNow() {
    try {
      await scan.mutateAsync()
      toast.success('Scan queued', { description: 'The worker opens the hub browser and reads all sites (a few minutes).' })
    } catch (err) {
      toast.error('Could not queue a scan', { description: String((err as Error).message) })
    }
  }

  return (
    <div className={creator ? 'grid gap-4' : 'mx-auto grid max-w-7xl gap-4'}>
      {/* Toolbar: search, site filter, scan (main page only) */}
      <div className={creator ? 'hidden' : 'flex flex-wrap items-center gap-2'}>
        <Input className="max-w-xs" placeholder="Search: gta, speed, kai…" value={q} onChange={(e) => setQ(e.target.value)} />
        <ToggleGroup type="single" variant="outline" size="sm" value={site} onValueChange={(v) => setSite(v || 'all')}>
          <ToggleGroupItem value="all">All</ToggleGroupItem>
          {sites.map((s) => (
            <ToggleGroupItem key={s} value={s}>
              {s}
            </ToggleGroupItem>
          ))}
        </ToggleGroup>
        <Button size="sm" variant="outline" className="ml-auto" onClick={scanNow} disabled={scan.isPending}>
          <RefreshCw /> Scan now
        </Button>
      </div>
      <p className={creator ? 'hidden' : 'text-muted-foreground text-sm'}>
        Scanned automatically every 3 hours. Score = fit with your niches + type + pay after fees + budget left + freshness. Gambling is hidden.
      </p>

      <Card className="py-0">
        <CardContent className="px-0">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead className="pl-4 text-right">Score</TableHead>
                <TableHead>Campaign</TableHead>
                <TableHead>Pay</TableHead>
                <TableHead>Type</TableHead>
                <TableHead>Site</TableHead>
                <TableHead>Seen</TableHead>
                <TableHead className="pr-4" />
              </TableRow>
            </TableHeader>
            <TableBody>
              {rows.map((c) => {
                const p = pay(c)
                return (
                  <TableRow key={c.id}>
                    <TableCell className="pl-4 text-right font-semibold tabular-nums" title={c.score_why}>
                      {Math.round(c.score)}
                    </TableCell>
                    <TableCell className="max-w-[460px]">
                      <div className="flex items-center gap-3">
                      {c.image ? (
                        <img src={c.image} alt="" loading="lazy" className="bg-muted size-10 shrink-0 rounded-md object-cover" />
                      ) : (
                        <div className="bg-muted size-10 shrink-0 rounded-md" />
                      )}
                      <div className="min-w-0">
                      <a href={c.url ?? '#'} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1 font-medium hover:underline">
                        <span className="truncate">{c.title}</span>
                        <ExternalLink className="text-muted-foreground size-3 shrink-0" />
                      </a>
                      <div className="text-muted-foreground truncate text-xs">
                        {[c.creator, c.organizer].filter(Boolean).join(' · ')}
                        {c.status !== 'open' && <Badge variant="outline" className="ml-2">{c.status}</Badge>}
                      </div>
                      </div>
                      </div>
                    </TableCell>
                    <TableCell>
                      <div className="font-medium tabular-nums">{p.main}</div>
                      <div className="text-muted-foreground text-xs">{p.sub}</div>
                    </TableCell>
                    <TableCell><Badge variant="secondary">{c.kind}</Badge></TableCell>
                    <TableCell className="text-sm">{c.site_name}</TableCell>
                    <TableCell className="text-muted-foreground text-sm">{c.age_text ?? ago(c.first_seen)}</TableCell>
                    <TableCell className="pr-4 text-right">
                      <Button size="sm" variant="ghost" onClick={() => setOpenId(c.id)}><FileText /> Rules</Button>
                    </TableCell>
                  </TableRow>
                )
              })}
              {!isLoading && rows.length === 0 && (
                <TableRow>
                  <TableCell colSpan={7} className="text-muted-foreground py-8 text-center">
                    No campaigns yet — press “Scan now” (the hub browser must be logged in).
                  </TableCell>
                </TableRow>
              )}
            </TableBody>
          </Table>
        </CardContent>
      </Card>
      <CampaignSheet id={openId} onClose={() => setOpenId(null)} />
    </div>
  )
}
