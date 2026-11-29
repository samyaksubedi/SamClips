// pages/StudioEditor.tsx — the Studio editor (/studio/:id), a manual 9:16 editor like YIZERGE:
//   top bar      back · project name · save state · undo / redo · templates · presets · shortcuts · Export
//   middle       source video with crop boxes │ live preview │ inspector tabs
//   bottom       transport (play, frame step, in / out, loop) + timeline
// The source <video> is the one clock: the preview canvas and the timeline read its time.
import {
  ArrowLeft, Check, ChevronLeft, ChevronRight, CircleAlert, Keyboard, LayoutTemplate, Loader2, Pause, Play,
  Redo2, Repeat, Save, Scissors, ShieldAlert, SlidersHorizontal, Undo2, Upload,
} from 'lucide-react'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useNavigate, useParams } from 'react-router'
import { toast } from 'sonner'
import { cn } from 'cn'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import {
  DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuLabel, DropdownMenuSeparator, DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import { ExportDialog, ShortcutsDialog, TemplatesDialog } from '@/components/studio/Dialogs'
import { Inspector, TABS, type InspectorTab } from '@/components/studio/Inspector'
import { PreviewCanvas } from '@/components/studio/PreviewCanvas'
import { SourceMonitor } from '@/components/studio/SourceMonitor'
import { Timeline } from '@/components/studio/Timeline'
import { useProject } from '@/components/studio/useProject'
import {
  planFor, ranges, studio, toOutput, toSource, type FontInfo, type Layers, type Project, type ProjectSummary, type ProxyState, type Word,
} from '@/lib/studio'
import type { DragTarget } from '@/components/studio/PreviewCanvas'

export function StudioEditorPage() {
  const { id = '' } = useParams()
  const [loaded, setLoaded] = useState<{ project: Project; source_missing: boolean } | null>(null)
  const [error, setError] = useState<string | null>(null)
  useEffect(() => {
    setLoaded(null)
    studio.get(id).then(setLoaded).catch((e) => setError(String(e)))
  }, [id])
  if (error) return <p className="text-destructive p-6 text-sm">{error}</p>
  if (!loaded) return <div className="grid h-[60vh] place-items-center"><Loader2 className="text-muted-foreground size-6 animate-spin" /></div>
  if (loaded.source_missing) return <MissingVideo project={loaded.project} onFixed={(p) => setLoaded({ project: p, source_missing: false })} />
  return <Editor key={loaded.project.id} initial={loaded.project} />
}

// Fonts are registered once for the preview canvas (same files the export uses)
let fontsPromise: Promise<FontInfo[]> | null = null
function loadFonts(): Promise<FontInfo[]> {
  fontsPromise ??= studio.fonts().then(async (list) => {
    await Promise.all(list.filter((f) => f.url).map(async (f) => {
      try {
        const face = new FontFace(f.family, `url(${f.url})`)
        document.fonts.add(await face.load())
      } catch { /* a missing font falls back to the browser's font */ }
    }))
    return list
  })
  return fontsPromise
}

function Editor({ initial }: { initial: Project }) {
  const navigate = useNavigate()
  const { project: p, update, replace, undo, redo, saveNow, saveState } = useProject(initial)
  const [video, setVideo] = useState<HTMLVideoElement | null>(null)
  const [tab, setTab] = useState<InspectorTab>('framing')
  const [fonts, setFonts] = useState<FontInfo[]>([])
  const [layers, setLayers] = useState<Layers | null>(null)
  const [headlineBox, setHeadlineBox] = useState<[number, number, number, number] | null>(null)
  const [playing, setPlaying] = useState(false)
  const [loop, setLoop] = useState(true)
  const [safeZones, setSafeZones] = useState(false)
  const [dialog, setDialog] = useState<'export' | 'templates' | 'shortcuts' | 'preset' | 'import' | null>(null)
  const [quickExport, setQuickExport] = useState(0)
  const plan = useMemo(() => planFor(p), [p])
  const trimEnd = p.trim.end || p.source.duration
  void trimEnd // (kept for the End key)

  useEffect(() => { void loadFonts().then(setFonts) }, [])

  // --- Overlay pictures from the backend, refreshed shortly after a look-changing edit ---
  const lookKey = JSON.stringify([p.framing.aspect, p.framing.layout, p.framing.arrangement, p.framing.split_ratio, p.framing.scale,
    p.framing.pos_x, p.framing.pos_y, p.framing.gap, p.framing.pip, p.backdrop, p.frame, p.headline, p.texts, p.card, p.watermark, p.export.resolution])
  useEffect(() => {
    const t = window.setTimeout(() => {
      studio.preview(p).then((r) => { setLayers(r.layers); setHeadlineBox(r.headline_box) }).catch(() => {})
    }, 160)
    return () => window.clearTimeout(t)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [lookKey])

  // --- Caption words for the current part (Whisper only on request; .srt / SamClips videos load by themselves) ---
  const wordsKey = JSON.stringify([p.captions.source, p.captions.srt, p.captions.language, p.trim, p.pieces, p.speed])
  const [words, setWords] = useState<Word[]>([])
  const [wordsState, setWordsState] = useState<{ loading: boolean; error: string | null; ran: string }>({ loading: false, error: null, ran: '' })
  const fetchWords = useCallback(() => {
    const key = wordsKey
    setWordsState({ loading: true, error: null, ran: key })
    studio.words(p).then((w) => { setWords(w); setWordsState({ loading: false, error: null, ran: key }) })
      .catch((e) => setWordsState({ loading: false, error: String(e.message ?? e), ran: key }))
  }, [p, wordsKey])
  useEffect(() => {
    setWords([])
    const automatic = p.captions.source === 'srt' || (p.captions.source === 'auto' && p.source.source_id !== null)
    if (p.captions.source !== 'none' && automatic) {
      const t = window.setTimeout(fetchWords, 500)
      return () => window.clearTimeout(t)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [wordsKey])
  const needsRun = p.captions.source === 'auto' && wordsState.ran !== wordsKey && !wordsState.loading

  // --- Light preview copy: suggested for 4K / very long videos; used by the player when ready ---
  const [proxy, setProxy] = useState<ProxyState | null>(null)
  useEffect(() => { void studio.proxyStatus(p.id).then(setProxy) }, [p.id])
  useEffect(() => {
    if (proxy?.state !== 'making') return
    const id = window.setInterval(async () => setProxy(await studio.proxyStatus(p.id)), 1500)
    return () => window.clearInterval(id)
  }, [proxy?.state, p.id])
  const light = proxy?.state === 'ready'
  // Switching to the light copy reloads the player → keep the playhead where it was
  const keepTime = useRef(0)
  useEffect(() => {
    if (!video) return
    const restore = () => { if (keepTime.current) video.currentTime = keepTime.current }
    video.addEventListener('loadedmetadata', restore)
    return () => { keepTime.current = video.currentTime; video.removeEventListener('loadedmetadata', restore) }
  }, [video, light])

  // --- Playback: speed, stay inside the used part(s), jump from piece to piece, loop ---
  const parts = useMemo(() => ranges(p), [p])
  useEffect(() => { if (video) video.playbackRate = p.speed || 1 }, [video, p.speed])
  useEffect(() => {
    if (!video) return
    const onPlay = () => setPlaying(true)
    const onPause = () => setPlaying(false)
    video.addEventListener('play', onPlay)
    video.addEventListener('pause', onPause)
    // Jump to the in point once the video is ready
    const onReady = () => { if (!keepTime.current && video.currentTime < parts[0][0]) video.currentTime = parts[0][0] }
    video.addEventListener('loadedmetadata', onReady)
    let raf = 0
    const guard = () => {
      raf = requestAnimationFrame(guard)
      if (video.paused) return
      const now = video.currentTime
      const i = parts.findIndex(([a, b]) => now >= a - 0.05 && now < b)
      if (i >= 0) return
      // Past the end of a piece: on to the next piece, or back to the start / stop at the end
      const next = parts.find(([a]) => a > now - 0.05)
      if (next && parts.length > 1 && now < parts[parts.length - 1][1]) video.currentTime = next[0]
      else if (loop) video.currentTime = parts[0][0]
      else { video.pause(); video.currentTime = parts[parts.length - 1][1] }
    }
    raf = requestAnimationFrame(guard)
    return () => {
      cancelAnimationFrame(raf)
      video.removeEventListener('play', onPlay)
      video.removeEventListener('pause', onPause)
      video.removeEventListener('loadedmetadata', onReady)
    }
  }, [video, loop, parts])

  const togglePlay = useCallback(() => {
    if (!video) return
    if (video.paused) {
      // Playing from outside the kept part starts at the in point
      if (toOutput(p, video.currentTime) === null) video.currentTime = parts[0][0]
      void video.play()
    } else video.pause()
  }, [video, p, parts])
  const seek = useCallback((t: number) => { if (video) video.currentTime = Math.max(0, Math.min(p.source.duration, t)) }, [video, p.source.duration])
  const step = useCallback((frames: number) => { if (video) { video.pause(); seek(video.currentTime + frames / (p.source.fps || 30)) } }, [video, seek, p.source.fps])
  const setIn = useCallback(() => video && update((d) => (d.trim.start = Math.min(video.currentTime, (d.trim.end || d.source.duration) - 0.5))), [video, update])
  const setOut = useCallback(() => video && update((d) => (d.trim.end = Math.max(video.currentTime, d.trim.start + 0.5))), [video, update])
  const clearTrim = useCallback(() => update((d) => { d.trim.start = 0; d.trim.end = 0 }), [update])

  // --- Keyboard shortcuts (ignored while typing in a field) ---
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const el = e.target as HTMLElement
      if (el.closest('input, textarea, select, [contenteditable]') || dialog) return
      const ctrl = e.ctrlKey || e.metaKey
      const k = e.key.toLowerCase()
      const handled = (() => {
        if (ctrl && k === 's') { void saveNow(); toast.success('Saved'); return true }
        if (ctrl && k === 'z' && !e.shiftKey) { undo(); return true }
        if (ctrl && (k === 'y' || (k === 'z' && e.shiftKey))) { redo(); return true }
        if (ctrl && k === 'm') { if (e.shiftKey) setQuickExport((n) => n + 1); setDialog('export'); return true }
        if (ctrl && k === 'l') { setSafeZones((v) => !v); return true }
        if (e.altKey && k === 'x') { clearTrim(); return true }
        if (e.altKey && /^[1-7]$/.test(e.key)) { setTab(TABS[Number(e.key) - 1].key); return true }
        if (ctrl || e.altKey) return false
        if (e.key === ' ') { togglePlay(); return true }
        if (k === 'i') { setIn(); return true }
        if (k === 'o') { setOut(); return true }
        if (e.key === 'ArrowLeft') { step(e.shiftKey ? -5 : -1); return true }
        if (e.key === 'ArrowRight') { step(e.shiftKey ? 5 : 1); return true }
        if (e.key === 'Home') { seek(p.trim.start); return true }
        if (e.key === 'End') { seek(trimEnd); return true }
        if (e.shiftKey && k === 'l') { setLoop((v) => !v); return true }
        if (e.key === '?') { setDialog('shortcuts'); return true }
        return false
      })()
      if (handled) e.preventDefault()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [dialog, saveNow, undo, redo, clearTrim, togglePlay, setIn, setOut, step, seek, p.trim.start, trimEnd])

  // --- Dragging in the preview moves what the open tab is about ---
  const dragTarget: DragTarget = tab === 'framing' && p.framing.layout === 'centered' ? 'video'
    : tab === 'framing' && p.framing.layout === 'pip' ? 'pip'
    : tab === 'headline' && p.headline.text.trim() ? 'headline'
      : tab === 'captions' && p.captions.source !== 'none' ? 'captions'
        : tab === 'brand' && p.watermark.on ? 'watermark' : 'none'
  const onDrag = (target: string, fx: number, fy: number) => {
    if (target === 'video') {
      const c = plan.content
      update((d) => { d.framing.pos_x = Math.min(1, Math.max(0, (fx * plan.width - c.x) / c.w)); d.framing.pos_y = Math.min(1, Math.max(0, (fy * plan.height - c.y) / c.h)) }, 'dragvideo')
    } else if (target === 'pip') update((d) => { d.framing.pip.x = fx; d.framing.pip.y = fy }, 'dragpip')
    else if (target === 'headline') update((d) => (d.headline.y_pct = Math.round(fy * 1000) / 10), 'draghead')
    else if (target === 'captions') update((d) => (d.captions.y_pct = Math.round(fy * 1000) / 10), 'dragcap')
    else if (target === 'watermark') update((d) => { d.watermark.x_pct = Math.round(fx * 100); d.watermark.y_pct = Math.round(fy * 100) }, 'dragwm')
  }

  // Headline and captions at the same height? (warning in both tabs)
  const overlap = useMemo(() => {
    if (!headlineBox || p.captions.source === 'none' || !p.headline.text.trim()) return false
    const cy = (plan.height * p.captions.y_pct) / 100
    const half = p.captions.size * plan.scale * 0.75
    return cy + half > headlineBox[1] && cy - half < headlineBox[1] + headlineBox[3]
  }, [headlineBox, p.captions.source, p.captions.y_pct, p.captions.size, p.headline.text, plan])

  const applyTemplate = async (key: string) => {
    try { replace(await studio.applyTemplate(key, p)); toast.success('Template applied') } catch (e) { toast.error(String(e)) }
  }

  // Middle area height: leave room for the top bar and the timeline
  const middleH = 'h-[calc(100svh-56px-48px-232px-24px)] min-h-[360px]'
  return (
    <div className="-mx-2 grid min-w-0 grid-cols-[minmax(0,1fr)] gap-3 md:-mx-3">
      {/* ---------------- top bar ---------------- */}
      <div className="flex h-12 items-center gap-2">
        <Button variant="ghost" size="icon" className="rounded-full" title="Back to projects" onClick={async () => { await saveNow(); navigate('/studio') }}><ArrowLeft /></Button>
        <input value={p.name} onChange={(e) => update((d) => (d.name = e.target.value), 'name')}
          className="hover:bg-muted focus:bg-muted min-w-0 rounded-md px-2 py-1 text-base font-semibold outline-none" />
        <SaveBadge state={saveState} />
        <div className="ml-auto flex items-center gap-1">
          <Button variant="ghost" size="icon" title="Undo (Ctrl+Z)" onClick={undo}><Undo2 /></Button>
          <Button variant="ghost" size="icon" title="Redo (Ctrl+Y)" onClick={redo}><Redo2 /></Button>
          <Button variant="ghost" size="sm" className="rounded-full" onClick={() => setDialog('templates')}><LayoutTemplate /> Templates</Button>
          <PresetsMenu project={p} replace={replace} onSave={() => setDialog('preset')} onImport={() => setDialog('import')} />
          <Button variant="ghost" size="icon" title="Show safe zones (Ctrl+L)" onClick={() => setSafeZones((v) => !v)} className={cn(safeZones && 'text-primary')}><ShieldAlert /></Button>
          <Button variant="ghost" size="icon" title="Keyboard shortcuts (?)" onClick={() => setDialog('shortcuts')}><Keyboard /></Button>
          <Button className="rounded-full" onClick={() => setDialog('export')} title="Export (Ctrl+M)"><Upload /> Export</Button>
        </div>
      </div>

      {/* ---------------- middle: source │ preview │ inspector ---------------- */}
      <div className={cn('grid grid-cols-[minmax(0,1.15fr)_minmax(0,0.85fr)_340px] gap-3', middleH)}>
        <SourceMonitor src={studio.videoUrl(p.id, light)} project={p} plan={plan} onVideo={setVideo}
          onCrop={(i, box) => update((d) => { d.framing.crops[i] = box }, `crop${i}`)} />
        <div className="relative h-full min-h-0 overflow-hidden">
          <PreviewCanvas video={video} project={p} plan={plan} layers={layers} words={words}
            dragTarget={dragTarget} onDrag={onDrag} safeZones={safeZones} />
        </div>
        <Inspector tab={tab} setTab={setTab} project={p} update={update} fonts={fonts} overlap={overlap}
          onTemplates={() => setDialog('templates')} replace={replace} wordList={words}
          playhead={() => (video ? toOutput(p, video.currentTime) ?? 0 : 0)} onSeek={(t) => seek(toSource(p, t))}
          words={{ count: words.length, loading: wordsState.loading, error: wordsState.error, needsRun, run: fetchWords }} />
      </div>

      {/* ---------------- bottom: transport + timeline ---------------- */}
      <div className="grid h-[232px] min-w-0 grid-cols-[minmax(0,1fr)] grid-rows-[auto_1fr] gap-2">
        <div className="flex items-center gap-1">
          <Button variant="ghost" size="icon" title="Back 1 frame (←, Shift = 5)" onClick={() => step(-1)}><ChevronLeft /></Button>
          <Button size="icon" className="rounded-full" title="Play / pause (Space)" onClick={togglePlay}>{playing ? <Pause /> : <Play />}</Button>
          <Button variant="ghost" size="icon" title="Forward 1 frame (→, Shift = 5)" onClick={() => step(1)}><ChevronRight /></Button>
          <div className="bg-border mx-2 h-5 w-px" />
          <Button variant="outline" size="sm" className="rounded-full" title="Set in point (I)" onClick={setIn}>[ In</Button>
          <Button variant="outline" size="sm" className="rounded-full" title="Set out point (O)" onClick={setOut}>Out ]</Button>
          <Button variant="ghost" size="sm" className="rounded-full" title="Clear in / out (Alt+X)" onClick={clearTrim}><Scissors /> Clear</Button>
          <Button variant="ghost" size="sm" title="Loop the in–out range (Shift+L)" onClick={() => setLoop((v) => !v)} className={cn('rounded-full', loop && 'text-primary')}><Repeat /> Loop</Button>
          <span className="text-muted-foreground ml-auto flex items-center gap-3 text-xs">
            {proxy?.suggested && proxy.state === 'none' && (
              <button className="text-primary font-medium" title="Big video: make a light copy so scrubbing is instant (the export still uses the original)"
                onClick={async () => setProxy(await studio.proxyStart(p.id))}>Make smooth-scrub copy</button>
            )}
            {proxy?.state === 'making' && <span>Making smooth-scrub copy… {Math.round(proxy.progress * 100)}%</span>}
            {proxy?.state === 'ready' && <span title="The player uses a light 540p copy; the export uses the original">⚡ Smooth scrubbing</span>}
            {proxy?.state === 'error' && <button className="text-destructive" onClick={async () => setProxy(await studio.proxyStart(p.id))}>Copy failed — retry</button>}
            <span>Speed {p.speed}× · {plan.width}×{plan.height} · {plan.fps} fps</span>
          </span>
        </div>
        <Timeline project={p} video={video} words={words} filmstrip={studio.filmstripUrl(p.id)}
          onSeek={seek} onTrim={(start, end) => update((d) => { d.trim.start = Math.max(0, start); d.trim.end = Math.min(d.source.duration, end) }, 'trim')}
          onPieces={(pieces, mode) => update((d) => { d.pieces = pieces; if (mode) d.pieces_mode = mode })} />
      </div>

      {/* ---------------- dialogs ---------------- */}
      <ExportDialog open={dialog === 'export'} onOpenChange={(v) => setDialog(v ? 'export' : null)} project={p} update={update} quick={quickExport} />
      <TemplatesDialog open={dialog === 'templates'} onOpenChange={(v) => setDialog(v ? 'templates' : null)} onPick={applyTemplate} />
      <ShortcutsDialog open={dialog === 'shortcuts'} onOpenChange={(v) => setDialog(v ? 'shortcuts' : null)} />
      <SavePresetDialog open={dialog === 'preset'} onOpenChange={(v) => setDialog(v ? 'preset' : null)} project={p} />
      <ImportDialog open={dialog === 'import'} onOpenChange={(v) => setDialog(v ? 'import' : null)} project={p} replace={replace} saveNow={saveNow} />
    </div>
  )
}

function SaveBadge({ state }: { state: string }) {
  const map: Record<string, [string, React.ReactNode]> = {
    saved: ['Saved', <Check key="i" className="size-3" />],
    saving: ['Saving…', <Loader2 key="i" className="size-3 animate-spin" />],
    unsaved: ['Edited', <Save key="i" className="size-3" />],
    error: ['Not saved', <CircleAlert key="i" className="size-3" />],
  }
  const [label, icon] = map[state] ?? map.saved
  return <span className={cn('flex items-center gap-1 text-xs', state === 'error' ? 'text-destructive' : 'text-muted-foreground')}>{icon}{label}</span>
}

/** Presets: apply a saved look, save the current look, import from another project. */
function PresetsMenu({ project, replace, onSave, onImport }: { project: Project; replace: (p: Project) => void; onSave: () => void; onImport: () => void }) {
  const [presets, setPresets] = useState<{ key: string; name: string }[]>([])
  return (
    <DropdownMenu onOpenChange={(o) => o && void studio.presets().then(setPresets)}>
      <DropdownMenuTrigger asChild>
        <Button variant="ghost" size="sm" className="rounded-full"><SlidersHorizontal /> Presets</Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end" className="w-60">
        <DropdownMenuLabel>Style presets</DropdownMenuLabel>
        {presets.length === 0 && <DropdownMenuItem disabled>No saved presets…</DropdownMenuItem>}
        {presets.map((pr) => (
          <DropdownMenuItem key={pr.key} onClick={async () => { replace(await studio.applyPreset(pr.key, project)); toast.success(`Applied "${pr.name}"`) }}>{pr.name}</DropdownMenuItem>
        ))}
        <DropdownMenuSeparator />
        <DropdownMenuItem onClick={onSave}>Save current look as preset…</DropdownMenuItem>
        <DropdownMenuItem onClick={onImport}>Import settings from another project…</DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  )
}

function SavePresetDialog({ open, onOpenChange, project }: { open: boolean; onOpenChange: (v: boolean) => void; project: Project }) {
  const [name, setName] = useState('')
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-sm">
        <DialogHeader>
          <DialogTitle>Save style preset</DialogTitle>
          <DialogDescription>Saves the look (framing, captions, headline, card, watermark, music, outro) — not the video.</DialogDescription>
        </DialogHeader>
        <input autoFocus value={name} onChange={(e) => setName(e.target.value)} placeholder="Preset name" className="bg-muted rounded-md px-3 py-2 text-sm outline-none focus:ring-1" />
        <Button className="rounded-full" disabled={!name.trim()} onClick={async () => { await studio.savePreset(name, project); toast.success('Preset saved'); setName(''); onOpenChange(false) }}>Save preset</Button>
      </DialogContent>
    </Dialog>
  )
}

const IMPORT_GROUPS = [
  { value: 'everything', label: 'Everything', hint: 'Framing, captions, headline, card, watermark, music, outro, export' },
  { value: 'styling', label: 'Styling only', hint: 'Captions, headline, backdrop, corners, card' },
  { value: 'music', label: 'Music + outro', hint: 'Background music and the end card' },
  { value: 'branding', label: 'Branding', hint: 'Watermark and outro' },
]

function ImportDialog({ open, onOpenChange, project, replace, saveNow }: {
  open: boolean; onOpenChange: (v: boolean) => void; project: Project; replace: (p: Project) => void; saveNow: () => Promise<void>
}) {
  const [list, setList] = useState<ProjectSummary[]>([])
  const [from, setFrom] = useState('')
  const [group, setGroup] = useState('everything')
  useEffect(() => {
    if (open) void studio.projects().then((l) => { const others = l.filter((x) => x.id !== project.id); setList(others); setFrom(others[0]?.id ?? '') })
  }, [open, project.id])
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>Import settings from a project</DialogTitle>
          <DialogDescription>Copies the chosen settings (and their pictures / music). Your crop boxes stay.</DialogDescription>
        </DialogHeader>
        {list.length === 0 ? <p className="text-muted-foreground text-sm">No other projects yet.</p> : (
          <div className="grid gap-3">
            <select value={from} onChange={(e) => setFrom(e.target.value)} className="bg-muted rounded-md px-3 py-2 text-sm">
              {list.map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}
            </select>
            <div className="grid gap-1.5">
              {IMPORT_GROUPS.map((g) => (
                <label key={g.value} className={cn('flex cursor-pointer gap-2 rounded-lg border p-2.5', group === g.value && 'border-primary bg-primary/5')}>
                  <input type="radio" checked={group === g.value} onChange={() => setGroup(g.value)} className="accent-primary mt-0.5" />
                  <span><span className="block text-sm font-medium">{g.label}</span><span className="text-muted-foreground text-xs">{g.hint}</span></span>
                </label>
              ))}
            </div>
            <Button className="rounded-full" onClick={async () => {
              await saveNow()
              replace(await studio.importFrom(project.id, from, group))
              toast.success('Settings imported')
              onOpenChange(false)
            }}>Import</Button>
          </div>
        )}
      </DialogContent>
    </Dialog>
  )
}

/** The project's video was moved or deleted: point it at the new place, or delete the project. */
function MissingVideo({ project, onFixed }: { project: Project; onFixed: (p: Project) => void }) {
  const navigate = useNavigate()
  const [path, setPath] = useState('')
  const [err, setErr] = useState<string | null>(null)
  return (
    <div className="mx-auto mt-16 grid max-w-lg gap-4 rounded-2xl border bg-card p-6">
      <div className="flex items-center gap-2 font-semibold"><CircleAlert className="text-destructive size-5" /> Main video missing</div>
      <p className="text-muted-foreground text-sm">The video for <b>{project.name}</b> isn't at its saved place any more:</p>
      <p className="bg-muted rounded-md p-2 font-mono text-xs break-all">{project.source.path}</p>
      <input value={path} onChange={(e) => setPath(e.target.value)} placeholder="Paste the video's new full path (e.g. D:\Videos\clip.mp4)" className="bg-muted rounded-md px-3 py-2 text-sm outline-none focus:ring-1" />
      {err && <p className="text-destructive text-xs">{err}</p>}
      <div className="flex gap-2">
        <Button className="flex-1 rounded-full" disabled={!path.trim()} onClick={async () => { try { onFixed(await studio.locate(project.id, path)) } catch (e) { setErr(String(e)) } }}>Locate file</Button>
        <Button variant="outline" className="rounded-full" onClick={async () => { await studio.remove(project.id); navigate('/studio') }}>Delete project</Button>
      </div>
    </div>
  )
}
