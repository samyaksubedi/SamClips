// pages/Live.tsx — Phase 5: the live watchlist + recordings.
//   Watchlist  channels checked every few minutes; recorded automatically when they go live
//   Sessions   each recording with chat volume, chat spikes found and clips queued, plus its
//              strongest spikes (chat ratio + top words) — every spike became a clip job
// The loop itself runs in a terminal: `uv run samclips live run` (+ `samclips worker`).
import { Pause, Play, Plus, Radio } from 'lucide-react'
import { useState, type FormEvent } from 'react'
import { toast } from 'sonner'
import { StatusBadge } from '@/components/StatusBadge'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { useAddLiveChannel, useLiveChannels, useLiveNow, useLiveSessions, useRecordLive, useToggleLiveChannel } from '@/hooks/queries'
import { ago, duration, full } from '@/lib/format'
import { PageHeader } from '@/components/PageHeader'

/** Small form: channel URL + optional creator style + language. */
function AddChannel() {
  const [url, setUrl] = useState('')
  const [creator, setCreator] = useState('')
  const [lang, setLang] = useState('')
  const add = useAddLiveChannel()

  async function submit(e: FormEvent) {
    e.preventDefault()
    try {
      await add.mutateAsync({ url: url.trim(), creator: creator || undefined, language: lang || undefined })
      toast.success('Channel added to the watchlist')
      setUrl('')
    } catch (err) {
      toast.error('Could not add channel', { description: (err as Error).message })
    }
  }

  return (
    <form onSubmit={submit} className="flex flex-wrap gap-2">
      <Input className="min-w-[260px] flex-1" required value={url} onChange={(e) => setUrl(e.target.value)} placeholder="https://www.twitch.tv/name · https://www.youtube.com/@name" />
      <Input className="w-36" value={creator} onChange={(e) => setCreator(e.target.value)} placeholder="creator style" />
      <Input className="w-24" value={lang} onChange={(e) => setLang(e.target.value)} placeholder="lang" />
      <Button type="submit" disabled={add.isPending}>
        <Plus /> Watch
      </Button>
    </form>
  )
}

/** "Live now in GTA 6": streams with open campaigns first, one tap to record */
function LiveNowCard() {
  const { data, isLoading } = useLiveNow()
  const record = useRecordLive()
  const list = (data ?? []).slice(0, 8)
  return (
    <Card className="gap-3">
      <CardHeader>
        <CardTitle className="flex items-center gap-2 text-base"><Radio className="size-4" /> Live now in GTA 6</CardTitle>
        <CardDescription>YouTube, refreshed every 5 min. Creators with an open campaign first.</CardDescription>
      </CardHeader>
      <CardContent className="grid gap-2">
        {isLoading && <p className="text-muted-foreground text-sm">Searching…</p>}
        {list.map((s) => (
          <div key={s.channel_id} className="flex items-center justify-between gap-3 text-sm">
            <div className="min-w-0">
              <div className="flex items-center gap-2">
                <a className="truncate font-medium hover:underline" href={s.video_url} target="_blank" rel="noreferrer">{s.channel}</a>
                {s.campaigns > 0 && <Badge>campaign</Badge>}
              </div>
              <div className="text-muted-foreground truncate text-xs">{s.title}</div>
            </div>
            <div className="flex shrink-0 items-center gap-3">
              <span className="text-muted-foreground tabular-nums">{full(s.viewers)}</span>
              {s.watching ? (
                <Badge variant="secondary">on watchlist</Badge>
              ) : (
                <Button size="sm" variant="outline" disabled={record.isPending}
                  onClick={() => record.mutate(s.channel_id, { onSuccess: () => toast.success(`${s.channel} added — recording starts within ~3 min`) })}>
                  <Radio /> Record
                </Button>
              )}
            </div>
          </div>
        ))}
      </CardContent>
    </Card>
  )
}

export function LivePage() {
  const { data: channels } = useLiveChannels()
  const { data: sessions } = useLiveSessions()
  const toggle = useToggleLiveChannel()
  const [showAll, setShowAll] = useState(false)

  return (
    <div className="mx-auto grid max-w-7xl gap-5">
      <PageHeader
        title="Live"
        description={<>Run <code className="bg-muted rounded px-1">uv run samclips live run</code> and <code className="bg-muted rounded px-1">uv run samclips worker</code>: watched streams are recorded and their big moments (chat + audio spikes) become clips in Review.</>}
      />
      <LiveNowCard />

      {/* Watchlist */}
      <Card>
        <CardHeader>
          <CardTitle>Watchlist</CardTitle>
          <CardDescription>Twitch and YouTube (live chat supported). Kick records, but its chat is not supported yet.</CardDescription>
        </CardHeader>
        <CardContent className="grid gap-3">
          <AddChannel />
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Channel</TableHead>
                <TableHead>Platform</TableHead>
                <TableHead>Status</TableHead>
                <TableHead>Style</TableHead>
                <TableHead>Last check</TableHead>
                <TableHead className="text-right">Watching</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {(channels ?? []).map((c) => (
                <TableRow key={c.id} className={c.enabled ? '' : 'opacity-50'}>
                  <TableCell className="font-medium">
                    <a href={c.url} target="_blank" rel="noreferrer" className="underline-offset-4 hover:underline">{c.handle}</a>
                  </TableCell>
                  <TableCell className="capitalize">{c.platform}</TableCell>
                  <TableCell>
                    {c.status === 'recording' ? (
                      <Badge variant="outline" className="gap-1.5"><Radio style={{ color: 'var(--status-critical)' }} /> Recording</Badge>
                    ) : (
                      <StatusBadge status={c.status === 'live' ? 'running' : c.status === 'error' ? 'failed' : 'idle'} />
                    )}
                  </TableCell>
                  <TableCell className="text-muted-foreground text-sm">{[c.creator, c.niche, c.language].filter(Boolean).join(' · ') || '–'}</TableCell>
                  <TableCell className="text-muted-foreground text-sm">{c.last_checked ? ago(c.last_checked) : 'never'}</TableCell>
                  <TableCell className="text-right">
                    <Button size="icon-sm" variant="ghost" aria-label={c.enabled ? 'Pause' : 'Resume'} title={c.enabled ? 'Pause watching' : 'Resume watching'} onClick={() => toggle.mutate(c.id)}>
                      {c.enabled ? <Pause /> : <Play />}
                    </Button>
                  </TableCell>
                </TableRow>
              ))}
              {channels?.length === 0 && (
                <TableRow><TableCell colSpan={6} className="text-muted-foreground py-6 text-center">No channels yet — add one above.</TableCell></TableRow>
              )}
            </TableBody>
          </Table>
        </CardContent>
      </Card>

      {/* Sessions */}
      <Card>
        <CardHeader>
          <CardTitle>Recordings</CardTitle>
          <CardDescription>Each chat spike above the threshold was cut (45 s before → 12 s after) and sent to the worker as a clip.</CardDescription>
        </CardHeader>
        <CardContent className="grid gap-3">
          {(sessions ?? []).slice(0, showAll ? undefined : 5).map((s) => (
            <div key={s.id} className="grid gap-2 rounded-xl border p-3.5">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="min-w-0">
                  <p className="truncate font-medium">#{s.id} · {s.channel} <span className="text-muted-foreground font-normal">— {s.title}</span></p>
                  <p className="text-muted-foreground text-xs">started {ago(s.started_at)}{s.ended_at ? ` · ended ${ago(s.ended_at)}` : ''}</p>
                </div>
                <StatusBadge status={s.status === 'recording' ? 'running' : s.status === 'ended' ? 'done' : s.status === 'stopped' ? 'stopped' : 'failed'} />
              </div>
              <div className="flex flex-wrap gap-1.5">
                <Badge variant="secondary">{full(s.chat_messages)} chat messages</Badge>
                <Badge variant="secondary">{s.spikes} spikes</Badge>
                <Badge variant="secondary">{s.clips_queued} clips queued</Badge>
              </div>
              {s.top_spikes.length > 0 && (
                <div className="text-muted-foreground grid gap-0.5 text-xs">
                  {s.top_spikes.map((sp) => (
                    <p key={sp.start}>
                      <span className="tabular-nums">{duration(sp.start)}</span> · chat {sp.ratio}× normal · {sp.messages} msgs · {Math.round(sp.hype_share * 100)}% hype · {sp.top.slice(0, 4).join(' ')}
                    </p>
                  ))}
                </div>
              )}
            </div>
          ))}
          {sessions?.length === 0 && <p className="text-muted-foreground text-sm">No recordings yet.</p>}
          {/* Long history → first 5, the rest on request */}
          {(sessions?.length ?? 0) > 5 && (
            <Button variant="secondary" size="sm" className="justify-self-start" onClick={() => setShowAll((v) => !v)}>
              {showAll ? 'Show fewer' : `Show all ${sessions!.length} recordings`}
            </Button>
          )}
        </CardContent>
      </Card>
    </div>
  )
}
