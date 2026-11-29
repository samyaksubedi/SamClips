// pages/CreatorDetail.tsx — one creator: KPI tiles + tabs (Campaigns · Clips · Posts · Videos).
// The tab lives in the URL (?tab=clips) so links and the back button work.
import { ArrowLeft, Bell, BellOff, BookOpen, CheckCircle2, Clapperboard, Eye, Send, Target } from 'lucide-react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { toast } from 'sonner'
import { Link, useParams, useSearchParams } from 'react-router'
import { Button } from '@/components/ui/button'
import { Chip } from '@/components/campaign/bits'
import { CreatorAvatar } from '@/components/CreatorAvatar'
import { StatTile } from '@/components/StatTile'
import { StatusBadge } from '@/components/StatusBadge'
import { Badge } from '@/components/ui/badge'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Skeleton } from '@/components/ui/skeleton'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { useCreator, useCreatorAlerts, useCreatorSources } from '@/hooks/queries'
import { api, type PlaybookRow } from '@/lib/api'
import { ago, compact, duration } from '@/lib/format'
import { DiscoverPage } from '@/pages/Discover'
import { PostsTable } from '@/pages/Posting'
import { ReviewPage } from '@/pages/Review'

const TABS = ['campaigns', 'clips', 'posts', 'videos', 'playbook'] as const

/** Videos tab: this creator's source videos and live cuts */
function VideosTab({ slug }: { slug: string }) {
  const { data, isLoading } = useCreatorSources(slug)
  return (
    <Card className="py-0">
      <CardContent className="px-0">
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead className="pl-4">Video</TableHead>
              <TableHead>Length</TableHead>
              <TableHead className="text-right">Clips</TableHead>
              <TableHead>Status</TableHead>
              <TableHead className="pr-4">Added</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {(data ?? []).map((v) => (
              <TableRow key={v.id}>
                <TableCell className="max-w-[460px] truncate pl-4 font-medium" title={v.title}>#{v.id} {v.title}</TableCell>
                <TableCell className="tabular-nums">{duration(v.duration_sec)}</TableCell>
                <TableCell className="text-right tabular-nums">{v.clips}</TableCell>
                <TableCell><StatusBadge status={v.status} /></TableCell>
                <TableCell className="text-muted-foreground pr-4 text-sm">{ago(v.created_at)}</TableCell>
              </TableRow>
            ))}
            {!isLoading && !data?.length && (
              <TableRow><TableCell colSpan={5} className="text-muted-foreground py-8 text-center">No videos of this creator yet.</TableCell></TableRow>
            )}
          </TableBody>
        </Table>
      </CardContent>
    </Card>
  )
}

/** One playbook table: label · posts · median views, best first */
function PlaybookTable({ title, rows }: { title: string; rows?: PlaybookRow[] }) {
  return (
    <Card className="gap-2">
      <CardHeader><CardTitle className="text-sm">{title}</CardTitle></CardHeader>
      <CardContent className="grid gap-1 text-sm">
        {(rows ?? []).map((r, i) => (
          <div key={r.label} className="flex justify-between gap-2">
            <span className={i === 0 ? 'font-medium' : ''}>{r.label}</span>
            <span className="text-muted-foreground tabular-nums">{compact(r.median)} median · {r.posts} posts</span>
          </div>
        ))}
        {!rows?.length && <p className="text-muted-foreground text-xs">Not enough posts yet (needs 3 per group).</p>}
      </CardContent>
    </Card>
  )
}

/** Viral examples: clips you hand in → measured → the creator's viral signature (PLAN H) */
function ViralExamples({ slug }: { slug: string }) {
  const qc = useQueryClient()
  // Poll while something is still being measured by the worker
  const { data } = useQuery({
    queryKey: ['viral', slug], queryFn: () => api.viral(slug),
    refetchInterval: (q) => (q.state.data?.examples.some((e) => e.status === 'queued') ? 5000 : false),
  })
  const [url, setUrl] = useState('')
  const refresh = () => qc.invalidateQueries({ queryKey: ['viral', slug] })
  const addLink = useMutation({
    mutationFn: () => api.addViralLink(slug, url),
    onSuccess: () => { setUrl(''); refresh(); toast.success('Added — the worker measures it (a minute or two)') },
    onError: (e) => toast.error(String(e)),
  })
  const addFile = useMutation({
    mutationFn: (f: File) => api.addViralFile(slug, f),
    onSuccess: () => { refresh(); toast.success('Uploaded — the worker measures it') },
    onError: (e) => toast.error(String(e)),
  })
  const remove = useMutation({ mutationFn: (name: string) => api.removeViral(slug, name), onSuccess: refresh })
  return (
    <Card className="gap-2">
      <CardHeader><CardTitle className="text-sm">Viral examples</CardTitle></CardHeader>
      <CardContent className="grid gap-3 text-sm">
        <p className="text-muted-foreground text-xs">Hand in clips of this creator that went viral. Each is measured (loudness jump, screaming, movement, face size, words and timing of the peak); together they make the creator's viral signature, which Claude uses to pick moments.</p>
        <div className="flex gap-2">
          <input className="bg-muted flex-1 rounded-md px-3 py-1.5 text-sm outline-none focus:ring-1" placeholder="https://www.tiktok.com/@…/video/…"
            value={url} onChange={(e) => setUrl(e.target.value)} />
          <Button size="sm" disabled={!url.trim() || addLink.isPending} onClick={() => addLink.mutate()}>Add link</Button>
          <label className="bg-secondary hover:bg-secondary/80 inline-flex cursor-pointer items-center rounded-md px-3 text-xs font-medium">
            Upload
            <input type="file" accept="video/*" className="hidden" onChange={(e) => { const f = e.target.files?.[0]; if (f) addFile.mutate(f); e.target.value = '' }} />
          </label>
        </div>
        {data?.text && <pre className="bg-muted rounded-md p-2 text-xs whitespace-pre-wrap">{data.text.replace('## Viral signature\n', '')}</pre>}
        <div className="grid gap-1.5">
          {(data?.examples ?? []).map((e) => (
            <div key={e.name} className="flex items-center justify-between gap-2 rounded-md border px-2.5 py-1.5 text-xs">
              <span className="min-w-0 truncate" title={e.url ?? e.file}>{e.url ?? e.file ?? e.name}</span>
              <span className="text-muted-foreground flex shrink-0 items-center gap-2">
                {e.status === 'done'
                  ? `peak ${e.peak_sec ?? '?'} s · +${e.loud_jump_db ?? 0} dB${e.screaming ? ' · scream' : ''} · move ×${e.motion_ratio ?? 1}`
                  : e.status === 'failed' ? `failed: ${e.error ?? ''}` : 'measuring…'}
                <button className="hover:text-destructive" title="Remove" onClick={() => remove.mutate(e.name)}>✕</button>
              </span>
            </div>
          ))}
          {!data?.examples.length && <p className="text-muted-foreground text-xs">No examples yet.</p>}
        </div>
      </CardContent>
    </Card>
  )
}

/** Playbook tab — what works for this creator (rebuilt weekly) + your notes for Claude */
function PlaybookTab({ slug }: { slug: string }) {
  const qc = useQueryClient()
  const { data } = useQuery({ queryKey: ['playbook', slug], queryFn: () => api.playbook(slug) })
  const [notes, setNotes] = useState<string | null>(null)
  const save = useMutation({
    mutationFn: (text: string) => api.setPlaybookNotes(slug, text),
    onSuccess: (p) => { qc.setQueryData(['playbook', slug], p); setNotes(null); toast.success('Notes saved — Claude reads them with every video of this creator') },
    onError: (e) => toast.error(String(e)),
  })
  const rebuild = useMutation({
    mutationFn: () => api.rebuildPlaybook(slug),
    onSuccess: (p) => { qc.setQueryData(['playbook', slug], p); toast.success('Playbook rebuilt') },
  })
  const d = data?.data ?? {}
  const text = notes ?? data?.notes ?? ''
  return (
    <div className="grid gap-4">
      <Card className="gap-2">
        <CardHeader><CardTitle className="text-sm">Your notes for Claude</CardTitle></CardHeader>
        <CardContent className="grid gap-2">
          <textarea className="bg-muted min-h-20 rounded-md px-3 py-2 text-sm outline-none focus:ring-1" value={text}
            placeholder="e.g. Only clips where he talks to chat; skip menus and loading screens"
            onChange={(e) => setNotes(e.target.value)} />
          <div className="flex items-center justify-between">
            <span className="text-muted-foreground text-xs">
              {d.built_at ? `Numbers from ${d.posts ?? 0} posts · rebuilt ${ago(d.built_at)}` : 'Numbers not built yet'}
              {d.approval?.rate != null && ` · you approve ${Math.round(d.approval.rate * 100)}%`}
            </span>
            <div className="flex gap-2">
              <Button size="sm" variant="ghost" disabled={rebuild.isPending} onClick={() => rebuild.mutate()}>Rebuild now</Button>
              <Button size="sm" disabled={notes === null || save.isPending} onClick={() => save.mutate(text)}>Save notes</Button>
            </div>
          </div>
        </CardContent>
      </Card>
      <ViralExamples slug={slug} />
      <div className="grid gap-4 md:grid-cols-2">
        <PlaybookTable title="Clip length" rows={d.length} />
        <PlaybookTable title="Look" rows={d.looks} />
        <PlaybookTable title="Posting hour (your time)" rows={d.hours} />
        <PlaybookTable title="Platform" rows={d.platforms} />
      </div>
    </div>
  )
}

/** Posts tab — this creator's scheduled + finished posts (reach per platform comes with tracking) */
function PostsTab({ slug }: { slug: string }) {
  return <PostsTable creator={slug} />
}

export function CreatorPage() {
  const { slug = '' } = useParams()
  const { data: c, isLoading, isError } = useCreator(slug)
  const alerts = useCreatorAlerts(slug)
  const [params, setParams] = useSearchParams()
  const tab = (TABS as readonly string[]).includes(params.get('tab') ?? '') ? params.get('tab')! : 'campaigns'

  if (isError) {
    return (
      <div className="mx-auto max-w-7xl">
        <p className="text-muted-foreground">Creator not found. <Link className="underline" to="/creators">Back to creators</Link></p>
      </div>
    )
  }

  return (
    <div className="mx-auto grid max-w-7xl gap-6">
      {/* Header: back, banner (best campaign picture or soft gradient), big avatar overlapping it, name + chips */}
      <div className="grid gap-3 pt-1">
        <Button asChild variant="secondary" size="sm" className="w-fit">
          <Link to="/creators"><ArrowLeft /> Creators</Link>
        </Button>
        {isLoading || !c ? (
          <Skeleton className="h-48 rounded-3xl" />
        ) : (
          <section className="bg-card overflow-hidden rounded-3xl border">
            <div className="from-tint-orange to-tint-purple h-32 bg-gradient-to-br md:h-40">
              {c.best_campaign?.image && <img src={c.best_campaign.image} alt="" className="size-full object-cover" />}
            </div>
            <div className="flex flex-wrap items-end gap-4 px-5 pb-5 md:px-7">
              <CreatorAvatar name={c.name} src={c.avatar} className="ring-card -mt-10 size-24 ring-4" />
              <div className="min-w-0 flex-1 pb-1">
                <h1 className="text-2xl font-semibold tracking-tight">{c.name}</h1>
                <div className="mt-1.5 flex flex-wrap items-center gap-1.5">
                  {c.niche && <Chip tone="orange">{c.niche}</Chip>}
                  {c.best_campaign?.pay && <Chip tone={c.best_campaign.pay.includes('pool') ? 'purple' : 'green'}>Best: {c.best_campaign.pay}</Chip>}
                  {c.aliases.length > 0 && <span className="text-muted-foreground text-xs">also: {c.aliases.slice(0, 4).join(', ')}</span>}
                </div>
              </div>
              {/* Live alerts: Telegram "🔴 <name> is live → Record?" (same switch as Telegram /alerts) */}
              <div className="grid justify-items-end gap-1 pb-1">
                <Button
                  size="sm"
                  variant={c.live_alerts ? 'default' : 'secondary'}
                  disabled={alerts.isPending}
                  aria-pressed={c.live_alerts}
                  onClick={() =>
                    alerts.mutate(!c.live_alerts, {
                      onSuccess: (r) => toast.success(r.live_alerts ? `Live alerts on for ${c.name}` : `Live alerts off for ${c.name}`),
                      onError: (e) => toast.error(String(e)),
                    })
                  }
                >
                  {c.live_alerts ? <Bell /> : <BellOff />} {c.live_alerts ? 'Live alerts on' : 'Live alerts off'}
                </Button>
                {(c.stream_channels?.length ?? 0) > 0 && (
                  <span className="text-muted-foreground max-w-[320px] truncate text-xs" title={c.stream_channels!.join('\n')}>
                    Watching {c.stream_channels!.map((u) => u.replace(/^https:\/\/(www\.)?/, '')).join(' · ')}
                  </span>
                )}
              </div>
            </div>
          </section>
        )}
      </div>

      {/* KPI tiles */}
      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <StatTile icon={<Clapperboard className="size-4" />} label="Clips" value={c ? c.clips : '—'} hint={c ? `${c.pending} waiting for review${c.cleared ? ` · ${c.cleared} cleared in bulk` : ''}` : undefined} />
        <StatTile
          icon={<CheckCircle2 className="size-4" />}
          label="Approval rate"
          value={c?.approval_rate == null ? '—' : `${Math.round(c.approval_rate * 100)}%`}
          // Rate over clips YOU judged; bulk-cleared ones were never reviewed, so they're listed apart
          hint={c ? `${c.approved} approved · ${c.rejected} rejected${c.cleared ? ` · ${c.cleared} cleared in bulk (not reviewed)` : ''}` : undefined}
        />
        <StatTile icon={<Target className="size-4" />} label="Open campaigns" value={c ? c.campaigns : '—'} hint={c?.best_campaign ? `best: ${c.best_campaign.pay}` : undefined} />
        <StatTile icon={<Eye className="size-4" />} label="Views" value={c ? compact(c.views) : '—'} hint={c ? `${c.posted} posts live · views read by the tracker` : undefined} />
      </div>

      {/* Why clips get rejected (feeds Claude's moment picking) */}
      {c && c.reject_reasons.length > 0 && (
        <Card className="gap-3">
          <CardHeader><CardTitle className="text-sm">Why clips were rejected</CardTitle></CardHeader>
          <CardContent className="flex flex-wrap gap-2">
            {c.reject_reasons.map((r) => (
              <Badge key={r.reason} variant="outline">{r.reason} · {r.count}</Badge>
            ))}
          </CardContent>
        </Card>
      )}

      {/* Tabs (URL-synced) */}
      <Tabs value={tab} onValueChange={(v) => setParams({ tab: v }, { replace: true })}>
        <TabsList>
          <TabsTrigger value="campaigns"><Target /> Campaigns{c ? <span className="text-muted-foreground ml-1 tabular-nums">{c.campaigns}</span> : null}</TabsTrigger>
          <TabsTrigger value="clips"><Clapperboard /> Clips{c ? <span className="text-muted-foreground ml-1 tabular-nums">{c.clips}</span> : null}</TabsTrigger>
          <TabsTrigger value="posts"><Send /> Posts</TabsTrigger>
          <TabsTrigger value="videos">Videos{c ? <span className="text-muted-foreground ml-1 tabular-nums">{c.videos}</span> : null}</TabsTrigger>
          <TabsTrigger value="playbook"><BookOpen /> Playbook</TabsTrigger>
        </TabsList>
        <TabsContent value="campaigns" className="mt-4"><DiscoverPage creator={slug} /></TabsContent>
        <TabsContent value="clips" className="mt-4"><ReviewPage creator={slug} counts={c?.by_status} /></TabsContent>
        <TabsContent value="posts" className="mt-4"><PostsTab slug={slug} /></TabsContent>
        <TabsContent value="videos" className="mt-4"><VideosTab slug={slug} /></TabsContent>
        <TabsContent value="playbook" className="mt-4"><PlaybookTab slug={slug} /></TabsContent>
      </Tabs>
    </div>
  )
}
