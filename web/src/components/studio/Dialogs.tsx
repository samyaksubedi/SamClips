// components/studio/Dialogs.tsx — the editor's pop-ups:
//   ExportDialog     resolution, encoder, folder, file name → progress bar → play / show in folder
//   TemplatesDialog  gallery of whole-video templates with category filter + search
//   ShortcutsDialog  every keyboard shortcut
import { CheckCircle2, FolderOpen, Loader2, Search, XCircle } from 'lucide-react'
import { useEffect, useState } from 'react'
import { cn } from 'cn'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Choice, Row, Seg } from '@/components/studio/controls'
import { canvasSize, clipLength, studio, tc, type ExportJob, type PostOptions, type PostResult, type Project, type TemplateInfo } from '@/lib/studio'
import { dayTime } from '@/lib/format'

// ----------------------------------------------------------------- export

export function ExportDialog({ open, onOpenChange, project, update, quick }: {
  open: boolean; onOpenChange: (v: boolean) => void; project: Project; update: (m: (d: Project) => void) => void; quick: number
}) {
  const [job, setJob] = useState<ExportJob | null>(null)
  const running = !!job && ['starting', 'captions', 'outro', 'rendering'].includes(job.status)
  const [w, h] = canvasSize(project)

  const start = async () => {
    setJob({ status: 'starting', progress: 0, message: 'Starting…' })
    try {
      setJob(await studio.startExport(project))
    } catch (e) {
      setJob({ status: 'failed', error: String(e) })
    }
  }

  // Quick export (Ctrl+Shift+M): open + start right away
  useEffect(() => {
    if (quick > 0) void start()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [quick])

  // Poll the progress while it runs
  useEffect(() => {
    if (!running) return
    const id = window.setInterval(async () => setJob(await studio.exportStatus(project.id)), 600)
    return () => window.clearInterval(id)
  }, [running, project.id])

  const e = project.export
  return (
    <Dialog open={open} onOpenChange={(v) => !running && onOpenChange(v)}>
      {/* Scrolls: the Post panel under a finished export makes it taller than small screens */}
      <DialogContent className="max-h-[90vh] overflow-y-auto sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>Export video</DialogTitle>
          <DialogDescription>
            {w} × {h} · {project.framing.aspect} · {tc(clipLength(project))}{project.outro.on ? ` + ${project.outro.duration}s outro` : ''} · {project.music.file ? 'with music' : 'no music'}
          </DialogDescription>
        </DialogHeader>

        {!job || job.status === 'idle' ? (
          <div className="grid gap-4">
            <Row label="Resolution" stack>
              <Seg value={e.resolution} small onChange={(v) => update((d) => (d.export.resolution = v))}
                options={[{ value: '720', label: '720p' }, { value: '1080', label: '1080p ★' }, { value: '1440', label: '1440p' }, { value: '2160', label: '4K' }, { value: 'source', label: 'Source' }]} />
            </Row>
            <Choice label="Encoder" value={e.encoder} onChange={(v) => update((d) => (d.export.encoder = v))}
              options={[
                { value: 'auto', label: 'Auto (graphics card when available)' }, { value: 'nvenc', label: 'NVIDIA NVENC' },
                { value: 'amf', label: 'AMD AMF (Radeon)' }, { value: 'qsv', label: 'Intel QuickSync' }, { value: 'cpu', label: 'CPU (x264, slower)' },
              ]} />
            <Row label="Frame rate" stack>
              <Seg value={e.fps} small onChange={(v) => update((d) => (d.export.fps = v))}
                options={[{ value: '30', label: '30 fps' }, { value: '60', label: '60 fps' }, { value: 'source', label: `Source (${Math.round(project.source.fps)} fps)` }]} />
            </Row>
            {project.pieces.length > 1 && (
              <p className="text-muted-foreground text-xs">
                {project.pieces.length} pieces · {project.pieces_mode === 'separate' ? 'each piece becomes its own file' : 'joined into one clip'} (change it on the timeline)
              </p>
            )}
            <Row label="Folder" stack>
              <input value={e.folder} onChange={(ev) => update((d) => (d.export.folder = ev.target.value))} placeholder="Default: the project's exports folder"
                className="bg-muted rounded-md px-2.5 py-1.5 font-mono text-xs outline-none focus:ring-1" />
            </Row>
            <Row label="File name" stack>
              <input value={e.name} onChange={(ev) => update((d) => (d.export.name = ev.target.value))} placeholder={project.name}
                className="bg-muted rounded-md px-2.5 py-1.5 text-sm outline-none focus:ring-1" />
            </Row>
            <Button onClick={start} className="rounded-full">Export now</Button>
          </div>
        ) : (
          <div className="grid gap-4">
            {running && (
              <>
                <div className="flex items-center gap-2 text-sm"><Loader2 className="size-4 animate-spin" /> {job.message}</div>
                <div className="bg-muted h-2 overflow-hidden rounded-full">
                  <div className="bg-primary h-full transition-all" style={{ width: `${Math.round((job.progress ?? 0) * 100)}%` }} />
                </div>
                <Button variant="outline" className="rounded-full" onClick={() => studio.cancelExport(project.id)}>Cancel export</Button>
              </>
            )}
            {job.status === 'done' && job.output && (
              <>
                <div className="flex items-center gap-2 text-sm font-medium text-emerald-600"><CheckCircle2 className="size-4" /> Export complete</div>
                <p className="text-muted-foreground font-mono text-xs break-all">{job.output}</p>
                {(job.outputs?.length ?? 0) > 1 && (
                  <ul className="text-muted-foreground grid gap-0.5 font-mono text-[11px]">
                    {job.outputs!.map((o) => <li key={o} className="truncate">{o.split(/[\\/]/).pop()}</li>)}
                  </ul>
                )}
                {!project.export.folder && <video src={studio.exportUrl(project.id, job.output)} controls className="max-h-[50vh] rounded-lg bg-black" />}
                <div className="flex gap-2">
                  <Button variant="outline" className="flex-1 rounded-full" onClick={() => studio.reveal(project.id)}><FolderOpen /> Show in folder</Button>
                  <Button variant="outline" className="flex-1 rounded-full" onClick={() => setJob(null)}>Export again</Button>
                </div>
                {/* Studio → post: the same queue, limits, campaign rules and tracking as automatic clips */}
                <PostPanel project={project} files={job.outputs?.length ? job.outputs : [job.output]} />
              </>
            )}
            {(job.status === 'failed' || job.status === 'cancelled') && (
              <>
                <div className={cn('flex items-center gap-2 text-sm font-medium', job.status === 'failed' ? 'text-destructive' : 'text-muted-foreground')}>
                  <XCircle className="size-4" /> {job.status === 'failed' ? 'Export failed' : 'Export cancelled'}
                </div>
                {job.error && <pre className="bg-muted max-h-48 overflow-auto rounded-md p-2 text-[11px] whitespace-pre-wrap">{job.error}</pre>}
                <Button variant="outline" className="rounded-full" onClick={() => setJob(null)}>Back</Button>
              </>
            )}
          </div>
        )}
      </DialogContent>
    </Dialog>
  )
}

// ----------------------------------------------------------------- post (PLAN scaling I)

/** Post panel under a finished export: creator, campaign, channel + platforms, AI text, Add to queue */
function PostPanel({ project, files }: { project: Project; files: string[] }) {
  const [opts, setOpts] = useState<PostOptions | null>(null)
  const [file, setFile] = useState(files[0])
  const [creator, setCreator] = useState<string>('')
  const [newCreator, setNewCreator] = useState('')
  const [campaign, setCampaign] = useState<string>('')
  const [channel, setChannel] = useState<string>('')
  const [platforms, setPlatforms] = useState<string[]>([])
  const [title, setTitle] = useState('')
  const [caption, setCaption] = useState('')
  const [tags, setTags] = useState('')
  const [reviewFirst, setReviewFirst] = useState(false)
  const [busy, setBusy] = useState<'suggest' | 'post' | null>(null)
  const [result, setResult] = useState<PostResult | null>(null)
  const [error, setError] = useState('')

  // Load the choices once; default channel = the first one, all its platforms ticked
  useEffect(() => {
    studio.postOptions().then((o) => {
      setOpts(o)
      if (o.channels[0]) {
        setChannel(String(o.channels[0].id))
        setPlatforms(o.channels[0].platforms)
      }
    }).catch((e) => setError(String(e)))
  }, [])

  const ch = opts?.channels.find((c) => String(c.id) === channel)
  const creatorName = newCreator.trim() || opts?.creators.find((c) => c.slug === creator)?.name

  const suggest = async () => {
    setBusy('suggest'); setError('')
    try {
      const s = await studio.suggestPost(project, creatorName)
      setTitle(s.title); setCaption(s.caption); setTags(s.hashtags.map((h) => `#${h}`).join(' '))
    } catch (e) { setError(String(e)) } finally { setBusy(null) }
  }

  const send = async () => {
    setBusy('post'); setError('')
    try {
      setResult(await studio.post(project.id, {
        file, channel_id: channel ? Number(channel) : null, platforms, creator_slug: creator || null,
        new_creator: newCreator.trim() || undefined, campaign_id: campaign ? Number(campaign) : null,
        title, caption, hashtags: tags.split(/[\s,]+/).map((t) => t.replace(/^#/, '')).filter(Boolean), review_first: reviewFirst,
      }))
    } catch (e) { setError(String(e)) } finally { setBusy(null) }
  }

  if (result) {
    return (
      <div className="grid gap-1.5 rounded-xl border p-3 text-sm">
        <div className="flex items-center gap-2 font-medium text-emerald-600"><CheckCircle2 className="size-4" />
          {result.status === 'pending_review' ? `Clip #${result.clip_id} sent to Review` : `Clip #${result.clip_id} added to the queue`}
        </div>
        {result.posts.map((p) => (
          <p key={p.platform} className="text-muted-foreground text-xs">
            <span className="capitalize">{p.platform}</span>: {p.status === 'scheduled' && p.scheduled_at ? `scheduled ${dayTime(p.scheduled_at)}` : `${p.status} — ${p.error ?? ''}`}
          </p>
        ))}
      </div>
    )
  }

  const input = 'bg-muted rounded-md px-2.5 py-1.5 text-sm outline-none focus:ring-1'
  return (
    <div className="grid gap-3 rounded-xl border p-3">
      <div className="text-sm font-semibold">Post it</div>
      {files.length > 1 && (
        <Choice label="File" value={file} onChange={setFile} options={files.map((f) => ({ value: f, label: f.split(/[\\/]/).pop() ?? f }))} />
      )}
      <Choice label="Creator" value={creator} onChange={setCreator}
        options={[{ value: '', label: '— none / new —' }, ...(opts?.creators ?? []).map((c) => ({ value: c.slug, label: c.name }))]} />
      {!creator && <input className={input} placeholder="New creator name (optional)" value={newCreator} onChange={(e) => setNewCreator(e.target.value)} />}
      <Choice label="Campaign" value={campaign} onChange={setCampaign}
        options={[{ value: '', label: '— no campaign —' }, ...(opts?.campaigns ?? []).map((c) => ({ value: String(c.id), label: c.logo ? ` · logo` : c.title }))]} />
      {opts?.campaigns.find((c) => String(c.id) === campaign)?.logo && <p className="text-muted-foreground text-xs">Logo campaign: its logo is added in the required corner and checked before posting.</p>}
      <Choice label="Channel" value={channel} onChange={(v) => { setChannel(v); setPlatforms(opts?.channels.find((c) => String(c.id) === v)?.platforms ?? []) }}
        options={(opts?.channels ?? []).map((c) => ({ value: String(c.id), label: c.name }))} />
      {ch && (
        <div className="flex flex-wrap gap-3 text-sm">
          {ch.platforms.map((pf) => (
            <label key={pf} className="inline-flex items-center gap-1.5 capitalize">
              <input type="checkbox" checked={platforms.includes(pf)}
                onChange={(e) => setPlatforms((cur) => (e.target.checked ? [...cur, pf] : cur.filter((x) => x !== pf)))} />
              {pf}
            </label>
          ))}
        </div>
      )}
      <div className="flex items-center justify-between">
        <span className="text-muted-foreground text-xs">Post text</span>
        <Button size="sm" variant="ghost" className="rounded-full" disabled={busy !== null} onClick={suggest}>
          {busy === 'suggest' ? <Loader2 className="animate-spin" /> : null} AI suggestion
        </Button>
      </div>
      <input className={input} placeholder="Title (YouTube)" value={title} onChange={(e) => setTitle(e.target.value)} maxLength={100} />
      <textarea className={cn(input, 'min-h-16')} placeholder="Caption" value={caption} onChange={(e) => setCaption(e.target.value)} />
      <input className={input} placeholder="#hashtags" value={tags} onChange={(e) => setTags(e.target.value)} />
      <label className="inline-flex items-center gap-2 text-sm">
        <input type="checkbox" checked={reviewFirst} onChange={(e) => setReviewFirst(e.target.checked)} /> Send to Review first
      </label>
      <p className="text-muted-foreground text-xs">Uses the next free slot within each account's safe daily limit. A campaign's rules (exact caption, tags) are applied for you.</p>
      {error && <p className="text-destructive text-xs">{error}</p>}
      <Button className="rounded-full" disabled={busy !== null || (!reviewFirst && (!channel || !platforms.length))} onClick={send}>
        {busy === 'post' ? <Loader2 className="animate-spin" /> : null} {reviewFirst ? 'Send to Review' : 'Add to queue'}
      </Button>
    </div>
  )
}

// ----------------------------------------------------------------- templates

export function TemplatesDialog({ open, onOpenChange, onPick }: { open: boolean; onOpenChange: (v: boolean) => void; onPick: (key: string) => void }) {
  const [all, setAll] = useState<TemplateInfo[]>([])
  const [cat, setCat] = useState('All')
  const [q, setQ] = useState('')
  useEffect(() => {
    if (open && !all.length) void studio.templates().then(setAll)
  }, [open, all.length])
  const cats = ['All', ...Array.from(new Set(all.map((t) => t.category)))]
  const shown = all.filter((t) => (cat === 'All' || t.category === cat) && `${t.name} ${t.description}`.toLowerCase().includes(q.toLowerCase()))
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-3xl">
        <DialogHeader>
          <DialogTitle>Choose a video template</DialogTitle>
          <DialogDescription>{all.length} styles · click one to set the card, framing and text positions. Texts are placeholders — edit them after.</DialogDescription>
        </DialogHeader>
        <div className="flex flex-wrap items-center gap-2">
          {cats.map((c) => (
            <button key={c} onClick={() => setCat(c)} className={cn('rounded-full px-3 py-1 text-xs font-medium', cat === c ? 'bg-foreground text-background' : 'bg-muted text-muted-foreground')}>{c}</button>
          ))}
          <label className="bg-muted ml-auto flex items-center gap-1.5 rounded-full px-3 py-1">
            <Search className="size-3.5" />
            <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search" className="w-28 bg-transparent text-xs outline-none" />
          </label>
        </div>
        <div className="grid max-h-[60vh] grid-cols-2 gap-3 overflow-y-auto sm:grid-cols-3">
          {shown.map((t) => (
            <button key={t.key} onClick={() => { onPick(t.key); onOpenChange(false) }}
              className="hover:border-primary bg-card grid gap-2 rounded-xl border p-3 text-left transition-colors">
              <TemplateThumb kind={t.key} />
              <div>
                <p className="text-sm font-medium">{t.name}</p>
                <p className="text-muted-foreground text-xs">{t.description}</p>
              </div>
            </button>
          ))}
          {!shown.length && <p className="text-muted-foreground col-span-full py-8 text-center text-sm">No templates found matching your search.</p>}
        </div>
      </DialogContent>
    </Dialog>
  )
}

/** A tiny schematic of each template (grey = video, colours = card parts). */
function TemplateThumb({ kind }: { kind: string }) {
  const video = 'bg-gradient-to-br from-sky-400 to-indigo-500'
  const box = 'relative mx-auto aspect-[9/16] w-20 overflow-hidden rounded-md bg-zinc-900 ring-1 ring-black/10'
  const parts: Record<string, React.ReactNode> = {
    clean: <div className={cn('absolute inset-0', video)} />,
    post_dark: <><div className="absolute top-[12%] left-[8%] h-[3%] w-1/2 rounded bg-white/80" /><div className="absolute top-[20%] left-[8%] h-[3%] w-3/4 rounded bg-white/50" /><div className={cn('absolute top-[30%] left-[6%] h-1/2 w-[88%] rounded', video)} /></>,
    post_light: <><div className="absolute inset-0 bg-zinc-100" /><div className="absolute top-[12%] left-[8%] h-[3%] w-1/2 rounded bg-zinc-800" /><div className={cn('absolute top-[30%] left-[6%] h-1/2 w-[88%] rounded', video)} /></>,
    comment: <><div className="absolute top-[8%] left-[6%] h-[24%] w-[88%] rounded bg-white" /><div className={cn('absolute bottom-0 h-[64%] w-full', video)} /></>,
    hook_top: <><div className={cn('absolute inset-0', video)} /><div className="absolute top-[10%] left-[15%] h-[5%] w-[70%] rounded bg-white" /></>,
    notification: <><div className={cn('absolute inset-0', video)} /><div className="absolute top-[6%] left-[4%] h-[10%] w-[92%] rounded bg-white/90" /></>,
    podcast: <><div className={cn('absolute top-0 h-[80%] w-full', video)} /><div className="absolute bottom-0 h-[20%] w-full border-t-2 border-red-500 bg-zinc-950" /></>,
    podcast_split: <><div className="absolute top-0 h-1/2 w-full bg-gradient-to-br from-orange-300 to-rose-400" /><div className="absolute bottom-0 h-1/2 w-full bg-gradient-to-br from-sky-400 to-indigo-500" /></>,
    news: <><div className={cn('absolute top-0 h-[78%] w-full', video)} /><div className="absolute bottom-[14%] h-[5%] w-1/2 bg-red-600" /><div className="absolute bottom-[4%] h-[8%] w-full bg-white" /></>,
    quote: <><div className="absolute top-[6%] left-[8%] text-lg leading-none font-bold text-red-500">“</div><div className="absolute top-[18%] left-[8%] h-[3%] w-3/4 rounded bg-white/70" /><div className={cn('absolute top-[40%] left-[8%] h-[42%] w-[84%] rounded', video)} /></>,
    terminal: <><div className="absolute top-[18%] left-[6%] h-[16%] w-[88%] rounded-t bg-zinc-700"><div className="mt-1 ml-1 flex gap-0.5"><span className="size-1 rounded-full bg-red-400" /><span className="size-1 rounded-full bg-yellow-400" /><span className="size-1 rounded-full bg-green-400" /></div></div><div className={cn('absolute top-[34%] left-[6%] h-1/2 w-[88%]', video)} /></>,
    insight: <><div className="absolute top-[7%] left-[8%] h-[4%] w-1/3 rounded-full bg-red-500" /><div className={cn('absolute top-[24%] left-[6%] h-[56%] w-[88%] rounded', video)} /></>,
    centered_blur: <><div className={cn('absolute inset-0 opacity-50 blur-sm', video)} /><div className={cn('absolute top-[38%] left-[4%] h-[24%] w-[92%] rounded', video)} /></>,
    poll: <><div className={cn('absolute top-0 h-[56%] w-full', video)} /><div className="absolute top-[64%] left-[8%] h-[7%] w-[84%] rounded bg-red-500" /><div className="absolute top-[75%] left-[8%] h-[7%] w-[84%] rounded bg-zinc-600" /></>,
    story_reply: <><div className={cn('absolute top-[10%] left-[7%] h-[62%] w-[86%] rounded-lg', video)} /><div className="absolute top-[80%] right-[6%] h-[8%] w-1/2 rounded-full bg-red-500" /></>,
    yt_reaction: <><div className="absolute top-[8%] left-[8%] h-[4%] w-3/4 rounded bg-white/80" /><div className="absolute top-[17%] right-[6%] h-[4%] w-1/4 rounded-full bg-red-600" /><div className={cn('absolute top-[26%] h-[46%] w-full', video)} /></>,
    tiktok_hook: <><div className={cn('absolute inset-0', video)} /><div className="absolute top-[10%] left-[10%] h-[6%] w-[80%] rounded bg-white" /><div className="absolute top-[19%] left-[30%] h-[4%] w-[40%] rounded-full bg-red-500" /></>,
    chat: <><div className="absolute top-[6%] left-[6%] h-[8%] w-1/2 rounded-xl bg-zinc-600" /><div className="absolute top-[18%] right-[6%] h-[8%] w-1/2 rounded-xl bg-red-500" /><div className={cn('absolute bottom-0 h-[56%] w-full', video)} /></>,
    reddit: <><div className="absolute top-[10%] left-[6%] size-3 rounded-full bg-orange-500" /><div className="absolute top-[18%] left-[6%] h-[4%] w-3/4 rounded bg-white/80" /><div className={cn('absolute top-[30%] left-[5%] h-[52%] w-[90%] rounded', video)} /></>,
  }
  return <div className={box}>{parts[kind]}</div>
}

// ----------------------------------------------------------------- shortcuts

const SHORTCUTS: [string, [string, string][]][] = [
  ['Playback', [['Space', 'Play / pause'], ['← / →', 'Step 1 frame (Shift: 5 frames)'], ['Home / End', 'Go to in / out point'], ['Shift+L', 'Loop the in–out range']]],
  ['Timeline', [['I', 'Set in point at playhead'], ['O', 'Set out point at playhead'], ['Alt+X', 'Clear in / out (whole video)'], ['Ctrl + wheel', 'Zoom the timeline'], ['Enter', 'Fit timeline']]],
  ['Project', [['Ctrl+S', 'Save'], ['Ctrl+Z / Ctrl+Y', 'Undo / redo'], ['Ctrl+M', 'Export dialog'], ['Ctrl+Shift+M', 'Quick export (skip the dialog)']]],
  ['Panels', [['Alt+1 … Alt+7', 'Framing · Headline · Captions · Texts · Template · Brand · Audio'], ['Ctrl+L', 'Show / hide safe zones'], ['?', 'This sheet'], ['Esc', 'Close a dialog']]],
]

export function ShortcutsDialog({ open, onOpenChange }: { open: boolean; onOpenChange: (v: boolean) => void }) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-2xl">
        <DialogHeader><DialogTitle>Keyboard shortcuts</DialogTitle></DialogHeader>
        <div className="grid gap-5 sm:grid-cols-2">
          {SHORTCUTS.map(([group, rows]) => (
            <div key={group}>
              <p className="text-muted-foreground mb-2 text-xs font-semibold tracking-wide uppercase">{group}</p>
              <div className="grid gap-1.5">
                {rows.map(([k, label]) => (
                  <div key={k} className="flex items-center justify-between gap-3 text-sm">
                    <span>{label}</span>
                    <kbd className="bg-muted rounded px-1.5 py-0.5 font-mono text-[11px] whitespace-nowrap">{k}</kbd>
                  </div>
                ))}
              </div>
            </div>
          ))}
        </div>
      </DialogContent>
    </Dialog>
  )
}
