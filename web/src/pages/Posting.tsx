// pages/Posting.tsx — our channels + their accounts, and the queue of scheduled / finished posts.
// Approving a clip (Review or Telegram) schedules it here; the posters (Phase 6d–f) publish them.
import { Ban } from 'lucide-react'
import { useState } from 'react'
import { toast } from 'sonner'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { Tabs, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { useCancelPost, useChannels, usePosts } from '@/hooks/queries'
import { PlatformIcons } from '@/components/campaign/bits'
import { PageHeader } from '@/components/PageHeader'

/** "Sat 19:40" in the viewer's time zone */
const when = (iso: string) =>
  new Date(iso).toLocaleString(undefined, { weekday: 'short', hour: '2-digit', minute: '2-digit' })

const STATUS_VARIANT: Record<string, 'default' | 'secondary' | 'outline' | 'destructive'> = {
  scheduled: 'secondary',
  posting: 'default',
  posted: 'default',
  failed: 'destructive',
  blocked: 'outline',
  cancelled: 'outline',
}

/** Post queue table (also used on the Creator page's Posts tab) */
export function PostsTable({ creator }: { creator?: string }) {
  const [tab, setTab] = useState<'upcoming' | 'done'>('upcoming')
  const { data, isLoading } = usePosts(tab, creator)
  const cancel = useCancelPost()
  return (
    <div className="grid gap-3">
      <Tabs value={tab} onValueChange={(v) => setTab(v as 'upcoming' | 'done')}>
        <TabsList>
          <TabsTrigger value="upcoming">Upcoming</TabsTrigger>
          <TabsTrigger value="done">Done</TabsTrigger>
        </TabsList>
      </Tabs>
      <Card className="py-0">
        <CardContent className="px-0">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead className="pl-4">When</TableHead>
                <TableHead>Clip</TableHead>
                <TableHead>Where</TableHead>
                <TableHead>Status</TableHead>
                <TableHead className="pr-4 text-right" />
              </TableRow>
            </TableHeader>
            <TableBody>
              {(data ?? []).map((p) => (
                <TableRow key={p.id}>
                  <TableCell className="pl-4 tabular-nums">{when(p.posted_at ?? p.scheduled_at)}</TableCell>
                  <TableCell className="max-w-[360px] truncate" title={p.hook}>
                    <span className="text-muted-foreground tabular-nums">#{p.clip_id}</span> {p.hook}
                  </TableCell>
                  <TableCell>
                    <span className="inline-flex items-center gap-1.5 font-medium capitalize"><PlatformIcons platforms={[p.platform]} />{p.platform}</span> <span className="text-muted-foreground text-sm">{p.account}</span>
                  </TableCell>
                  <TableCell>
                    <Badge variant={STATUS_VARIANT[p.status] ?? 'outline'}>{p.status}</Badge>
                    {p.error && <div className="text-muted-foreground mt-1 max-w-[260px] truncate text-xs" title={p.error}>{p.error}</div>}
                    {p.post_url && <a className="mt-1 block text-xs underline" href={p.post_url} target="_blank" rel="noreferrer">open post</a>}
                    {/* Tracker numbers (PLAN 6h) once the first reading is in */}
                    {p.views != null && <div className="text-muted-foreground mt-1 text-xs tabular-nums">{p.views.toLocaleString('en')} views</div>}
                  </TableCell>
                  <TableCell className="pr-4 text-right">
                    {p.status === 'scheduled' && (
                      <Button
                        size="sm"
                        variant="ghost"
                        onClick={() => cancel.mutate(p.id, { onSuccess: () => toast.success(`Post #${p.id} cancelled`) })}
                      >
                        <Ban /> Cancel
                      </Button>
                    )}
                  </TableCell>
                </TableRow>
              ))}
              {!isLoading && !data?.length && (
                <TableRow>
                  <TableCell colSpan={5} className="text-muted-foreground py-8 text-center">
                    {tab === 'upcoming' ? 'Nothing scheduled — approve clips in Review or on Telegram.' : 'No finished posts yet.'}
                  </TableCell>
                </TableRow>
              )}
            </TableBody>
          </Table>
        </CardContent>
      </Card>
    </div>
  )
}

export function PostingPage() {
  const { data: channels, isLoading } = useChannels()
  return (
    <div className="mx-auto grid max-w-7xl gap-6">
      <PageHeader title="Posting" description="Approved clips are scheduled into your audience's best hours, spaced out per account, then posted and submitted to the campaign." />
      {/* Channels + accounts */}
      <section className="grid gap-3">
        <h2 className="text-lg font-semibold tracking-tight">Channels</h2>
        {!isLoading && !channels?.length && (
          <Card>
            <CardContent className="text-muted-foreground grid gap-1 py-6 text-sm">
              <p>No channels yet. Create one and add its accounts:</p>
              <code className="bg-muted rounded px-2 py-1">uv run samclips channel add "GTA 6 Moments" --niche gta</code>
              <code className="bg-muted rounded px-2 py-1">uv run samclips channel account gta-6-moments tiktok @handle</code>
            </CardContent>
          </Card>
        )}
        <div className="grid gap-4 md:grid-cols-2">
          {(channels ?? []).map((ch) => (
            <Card key={ch.id} className="gap-3">
              <CardHeader>
                <CardTitle className="flex items-center gap-2 text-base">
                  {ch.name} {ch.niche && <Badge variant="secondary">{ch.niche}</Badge>}
                </CardTitle>
                <CardDescription>
                  {ch.posts_per_day} posts/day per account · ≥ {ch.min_gap_min} min apart · posts for {ch.audience}
                </CardDescription>
              </CardHeader>
              <CardContent className="grid gap-2">
                {ch.accounts.map((a) => (
                  <div key={a.id} className="flex items-center justify-between gap-2 text-sm">
                    <span className="inline-flex items-center gap-1.5"><PlatformIcons platforms={[a.platform]} /><span className="font-medium capitalize">{a.platform}</span> <span className="text-muted-foreground">{a.handle}</span></span>
                    <span className="flex items-center gap-2">
                      <span className="text-muted-foreground tabular-nums">{a.scheduled} scheduled · {a.posted} posted</span>
                      <Badge variant="outline">{a.status}</Badge>
                    </span>
                  </div>
                ))}
                {!ch.accounts.length && <p className="text-muted-foreground text-sm">No accounts yet.</p>}
              </CardContent>
            </Card>
          ))}
        </div>
      </section>

      {/* Post queue */}
      <section className="grid gap-3">
        <h2 className="text-lg font-semibold tracking-tight">Posts</h2>
        <PostsTable />
      </section>
    </div>
  )
}
