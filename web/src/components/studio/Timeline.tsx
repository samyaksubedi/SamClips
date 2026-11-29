// components/studio/Timeline.tsx — the editor's timeline across the WHOLE source video:
//   ruler · V1 (thumbnails + the kept part with in/out handles + pieces) · CC (caption groups) ·
//   HL (headline) · TX (text track) · FX (sound effects) · A1 (music) · the outro after the end.
// Pieces ("cut many pieces"): set in / out, press "Add piece"; repeat. Pieces play one after another
// (or export as separate clips).
// Click / drag anywhere to move the playhead; drag the orange handles to set in / out.
// Zoom with the buttons or Ctrl + mouse wheel; "Fit" shows the whole video again.
import { Minus, Plus, Scan, Scissors, X } from 'lucide-react'
import { useEffect, useMemo, useRef, useState } from 'react'
import { cn } from 'cn'
import { groupWords } from '@/components/studio/PreviewCanvas'
import { ranges, tc, toOutput, toSource, type Project, type Range, type Word } from '@/lib/studio'

type Props = {
  project: Project
  video: HTMLVideoElement | null
  words: Word[]
  filmstrip: string
  onTrim: (start: number, end: number) => void
  onSeek: (t: number) => void
  onPieces: (pieces: Range[], mode?: Project['pieces_mode']) => void
}

const LABEL_W = 44 // the track-name column

export function Timeline({ project, video, words, filmstrip, onTrim, onSeek, onPieces }: Props) {
  const duration = project.source.duration || 1
  const scroller = useRef<HTMLDivElement>(null)
  const playhead = useRef<HTMLDivElement>(null)
  const timeLabel = useRef<HTMLSpanElement>(null)
  const [viewW, setViewW] = useState(800)
  const [zoom, setZoom] = useState(1)
  const trimStart = project.trim.start
  const trimEnd = project.trim.end || duration
  const speed = project.speed || 1

  // Width of the visible area → pixels per second (zoom 1 = whole video fits)
  useEffect(() => {
    const el = scroller.current
    if (!el) return
    const ro = new ResizeObserver(() => setViewW(el.clientWidth - LABEL_W))
    ro.observe(el)
    return () => ro.disconnect()
  }, [])
  const pps = (viewW / duration) * zoom
  const totalW = duration * pps
  const xOf = (t: number) => t * pps

  // Playhead follows the video every frame (moved directly, no React re-render)
  useEffect(() => {
    let raf = 0
    const tick = () => {
      raf = requestAnimationFrame(tick)
      if (!video || !playhead.current) return
      playhead.current.style.transform = `translateX(${xOf(video.currentTime)}px)`
      const out = toOutput(project, video.currentTime)
      if (timeLabel.current) timeLabel.current.textContent = `${tc(video.currentTime)} · clip ${out === null ? '—' : tc(out)}`
    }
    raf = requestAnimationFrame(tick)
    return () => cancelAnimationFrame(raf)
  })

  // Pointer → time on the source video
  const timeAt = (clientX: number) => {
    const el = scroller.current!
    const r = el.getBoundingClientRect()
    return Math.min(duration, Math.max(0, (clientX - r.left - LABEL_W + el.scrollLeft) / pps))
  }
  const drag = useRef<'seek' | 'in' | 'out' | null>(null)
  const onDown = (e: React.PointerEvent, what: 'seek' | 'in' | 'out') => {
    e.stopPropagation()
    drag.current = what
    scroller.current!.setPointerCapture(e.pointerId)
    onMoveTo(e.clientX)
  }
  const onMoveTo = (clientX: number) => {
    const t = timeAt(clientX)
    if (drag.current === 'seek') onSeek(t)
    else if (drag.current === 'in') { onTrim(Math.min(t, trimEnd - 0.5), trimEnd); onSeek(Math.min(t, trimEnd - 0.5)) }
    else if (drag.current === 'out') { onTrim(trimStart, Math.max(t, trimStart + 0.5)); onSeek(Math.max(t, trimStart + 0.5)) }
  }

  // Ruler ticks: a "nice" step so labels are ~90 px apart
  const ticks = useMemo(() => {
    const steps = [0.5, 1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 1800]
    const step = steps.find((st) => st * pps >= 90) ?? 3600
    const out: number[] = []
    for (let t = 0; t <= duration; t += step) out.push(t)
    return out
  }, [pps, duration])

  // Caption groups on the source timeline (clip time × speed + in point)
  const groups = useMemo(
    () => groupWords(words, project.captions.max_words, project.captions.animation === 'one_by_one'),
    [words, project.captions.max_words, project.captions.animation],
  )
  const toSrc = (clipT: number) => toSource(project, clipT)
  const h = project.headline
  const outroW = project.outro.on ? project.outro.duration * speed * pps : 0
  const parts = ranges(project)
  const lastEnd = parts[parts.length - 1][1]
  const clipLen = parts.reduce((a, [x, y]) => a + y - x, 0) / speed
  /** A clip-time bar [a, b] drawn on the source timeline */
  const bar = (a: number, b: number) => ({ left: xOf(toSrc(a)), width: Math.max(3, xOf(toSrc(Math.min(b, clipLen))) - xOf(toSrc(a))) })
  const pieces = project.pieces

  const track = 'relative h-7 border-b border-white/5'
  return (
    <div className="flex h-full min-w-0 flex-col overflow-hidden rounded-xl border bg-zinc-950 text-zinc-300 select-none">
      {/* Toolbar: time, zoom */}
      <div className="flex items-center gap-2 border-b border-white/10 px-3 py-1.5 text-[11px]">
        <span ref={timeLabel} className="font-mono tabular-nums text-zinc-100" />
        <span className="text-zinc-500">
          in {tc(trimStart)} · out {tc(trimEnd)} · clip {tc(clipLen)}{project.outro.on ? ` + outro ${project.outro.duration}s` : ''}
        </span>
        {/* Pieces: add the in–out range as a piece; join them or export each separately */}
        <button className="flex items-center gap-1 rounded bg-orange-500/20 px-1.5 py-0.5 text-orange-200 hover:bg-orange-500/30"
          title="Add the in–out range as a piece (cut many pieces)"
          onClick={() => onPieces([...pieces, { start: trimStart, end: trimEnd }])}>
          <Scissors className="size-3" /> Add piece
        </button>
        {pieces.length > 0 && (
          <>
            <span className="text-zinc-400">{pieces.length} piece{pieces.length === 1 ? '' : 's'}</span>
            <button className={cn('rounded px-1.5 py-0.5', project.pieces_mode === 'join' ? 'bg-white/15 text-white' : 'hover:bg-white/10')} onClick={() => onPieces(pieces, 'join')} title="All pieces in one clip">Join</button>
            <button className={cn('rounded px-1.5 py-0.5', project.pieces_mode === 'separate' ? 'bg-white/15 text-white' : 'hover:bg-white/10')} onClick={() => onPieces(pieces, 'separate')} title="Export every piece as its own clip">Separate</button>
            <button className="rounded px-1.5 py-0.5 hover:bg-white/10" onClick={() => onPieces([])} title="Remove all pieces (back to the in–out range)">Clear</button>
          </>
        )}
        <div className="ml-auto flex items-center gap-1">
          <button className="rounded p-1 hover:bg-white/10" title="Zoom out" onClick={() => setZoom((z) => Math.max(1, z / 1.6))}><Minus className="size-3.5" /></button>
          <span className="w-10 text-center tabular-nums">{zoom.toFixed(1)}×</span>
          <button className="rounded p-1 hover:bg-white/10" title="Zoom in" onClick={() => setZoom((z) => Math.min(200, z * 1.6))}><Plus className="size-3.5" /></button>
          <button className="flex items-center gap-1 rounded px-1.5 py-1 hover:bg-white/10" title="Fit the whole video (Enter)" onClick={() => setZoom(1)}>
            <Scan className="size-3.5" /> Fit
          </button>
        </div>
      </div>

      <div
        ref={scroller}
        className="relative flex-1 overflow-x-auto overflow-y-hidden"
        onPointerMove={(e) => drag.current && onMoveTo(e.clientX)}
        onPointerUp={() => (drag.current = null)}
        onWheel={(e) => {
          if (!e.ctrlKey) return
          e.preventDefault()
          setZoom((z) => Math.min(200, Math.max(1, z * (e.deltaY < 0 ? 1.25 : 0.8))))
        }}
      >
        <div className="relative" style={{ width: totalW + LABEL_W + outroW + 40 }}>
          {/* Track names (stay visible while scrolling) */}
          <div className="sticky left-0 z-20 float-left grid bg-zinc-950 text-[10px] font-semibold text-zinc-500" style={{ width: LABEL_W }}>
            <div className="h-6" />
            {['V1', 'CC', 'HL', 'TX', 'FX', 'A1'].map((n) => <div key={n} className="grid h-7 place-items-center border-b border-white/5">{n}</div>)}
          </div>
          <div className="relative" style={{ marginLeft: LABEL_W, width: totalW + outroW + 40 }} onPointerDown={(e) => onDown(e, 'seek')}>
            {/* Ruler */}
            <div className="relative h-6 border-b border-white/10">
              {ticks.map((t) => (
                <div key={t} className="absolute top-0 h-full border-l border-white/15 pl-1 text-[10px] text-zinc-500" style={{ left: xOf(t) }}>{tc(t)}</div>
              ))}
            </div>
            {/* V1: thumbnails across the whole video + the kept part */}
            <div className={track}>
              <div className="absolute inset-y-1 left-0 rounded opacity-40" style={{ width: totalW, backgroundImage: `url(${filmstrip})`, backgroundSize: '100% 100%' }} />
              <div className="absolute inset-y-1 rounded border-2 border-orange-500 bg-orange-500/10" style={{ left: xOf(trimStart), width: xOf(trimEnd) - xOf(trimStart) }}>
                <span className="absolute top-0.5 left-2 truncate text-[10px] font-medium text-orange-200">{project.source.name}</span>
              </div>
              {/* In / out handles */}
              <Handle x={xOf(trimStart)} side="in" onDown={(e) => onDown(e, 'in')} />
              <Handle x={xOf(trimEnd)} side="out" onDown={(e) => onDown(e, 'out')} />
              {/* Pieces (numbered, in play order) */}
              {pieces.map((pc, i) => (
                <div key={i} className="group absolute inset-y-0.5 rounded border border-sky-300 bg-sky-400/25"
                  style={{ left: xOf(pc.start), width: Math.max(6, xOf(pc.end || duration) - xOf(pc.start)) }}
                  title={`Piece ${i + 1}: ${tc(pc.start)}–${tc(pc.end || duration)}`}>
                  <span className="absolute top-0 left-1 text-[10px] font-bold text-sky-100">{i + 1}</span>
                  <button className="absolute -top-1 -right-1 hidden rounded-full bg-zinc-900 p-0.5 group-hover:block"
                    onPointerDown={(e) => e.stopPropagation()} onClick={() => onPieces(pieces.filter((_, j) => j !== i))} title="Remove this piece">
                    <X className="size-2.5" />
                  </button>
                </div>
              ))}
              {project.outro.on && (
                <div className="absolute inset-y-1 grid place-items-center rounded bg-violet-500/30 text-[10px] text-violet-200" style={{ left: xOf(lastEnd) + 2, width: Math.max(24, outroW) }}>OUTRO</div>
              )}
            </div>
            {/* CC: caption groups */}
            <div className={track}>
              {groups.map((g, i) => (
                <div key={i} className="absolute inset-y-1 truncate rounded-sm bg-sky-500/30 px-1 text-[9px] leading-5 text-sky-100" style={bar(g[0].start, g[g.length - 1].end)}>
                  {g.map((w) => w.text).join(' ')}
                </div>
              ))}
            </div>
            {/* HL: headline */}
            <div className={track}>
              {h.text.trim() && (
                <div className="absolute inset-y-1 truncate rounded-sm bg-amber-500/30 px-1.5 text-[10px] leading-5 text-amber-100" style={bar(h.start, h.end ?? clipLen)}>
                  {h.text.replace(/\[[^\]]*\]/g, '')}
                </div>
              )}
            </div>
            {/* TX: text track */}
            <div className={track}>
              {project.texts.map((b) => (
                <div key={b.id} className="absolute inset-y-1 truncate rounded-sm bg-fuchsia-500/30 px-1.5 text-[10px] leading-5 text-fuchsia-100" style={bar(b.start, b.end ?? clipLen)}>
                  {b.text.replace(/\[[^\]]*\]/g, '')}
                </div>
              ))}
            </div>
            {/* FX: sound effects (markers) */}
            <div className={track}>
              {project.sfx.map((ev) => (
                <div key={ev.id} className="absolute inset-y-1 rounded-sm bg-rose-400 px-1 text-[9px] leading-5 text-rose-950" style={{ left: xOf(toSrc(ev.t)) }} title={`${ev.sound} at ${tc(ev.t)}`}>
                  {ev.sound}
                </div>
              ))}
            </div>
            {/* A1: music under the whole clip (+ outro) */}
            <div className={track}>
              {project.music.file && (
                <div className="absolute inset-y-1 truncate rounded-sm bg-emerald-500/30 px-1.5 text-[10px] leading-5 text-emerald-100"
                  style={{ left: xOf(parts[0][0]), width: xOf(lastEnd) - xOf(parts[0][0]) + outroW }}>
                  ♪ {project.music.file}{project.music.duck ? ' · ducks under speech' : ''}
                </div>
              )}
            </div>
            {/* Playhead */}
            <div ref={playhead} className="pointer-events-none absolute top-0 bottom-0 z-10 w-px bg-white">
              <div className="absolute -top-0.5 -left-1.5 size-3 rotate-45 rounded-sm bg-white" />
            </div>
          </div>
        </div>
      </div>
    </div>
  )
}

/** Draggable in / out handle on the V1 track. */
function Handle({ x, side, onDown }: { x: number; side: 'in' | 'out'; onDown: (e: React.PointerEvent) => void }) {
  return (
    <div
      onPointerDown={onDown}
      title={side === 'in' ? 'In point (I)' : 'Out point (O)'}
      className={cn('absolute inset-y-0 z-10 w-2.5 cursor-ew-resize bg-orange-500', side === 'in' ? 'rounded-l' : 'rounded-r')}
      style={{ left: side === 'in' ? x - 10 : x }}
    />
  )
}
