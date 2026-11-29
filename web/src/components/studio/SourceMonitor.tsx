// components/studio/SourceMonitor.tsx — the source video (the editor's master player) with the
// crop boxes on top: drag a box to move it, drag its corner to resize it. Each box keeps the
// shape of the tile it fills, so the picture is never stretched.
import { useEffect, useRef, useState } from 'react'
import { boxesFor, type Plan, type Project } from '@/lib/studio'

const COLORS = ['#FF7A1A', '#2F80ED', '#27AE60', '#C026D3']
const LABELS: Record<string, string[]> = {
  solo: ['Crop'],
  split: ['Cam 1', 'Cam 2'],
  trio: ['Cam 1', 'Cam 2', 'Cam 3'],
  quad: ['Top left', 'Top right', 'Bottom left', 'Bottom right'],
  pip: ['Main', 'Window'],
}

type Props = {
  src: string
  project: Project
  plan: Plan
  onVideo: (el: HTMLVideoElement | null) => void
  onCrop: (index: number, box: { x: number; y: number; w: number }) => void
}

export function SourceMonitor({ src, project, plan, onVideo, onCrop }: Props) {
  const wrap = useRef<HTMLDivElement>(null)
  const [size, setSize] = useState({ w: 0, h: 0 })
  const srcW = project.source.width || 1920
  const srcH = project.source.height || 1080

  // Fit the video (object-contain) into the available space; boxes are placed on that size
  useEffect(() => {
    const el = wrap.current
    if (!el) return
    const ro = new ResizeObserver(() => {
      const r = el.getBoundingClientRect()
      const scale = Math.min(r.width / srcW, r.height / srcH)
      setSize({ w: srcW * scale, h: srcH * scale })
    })
    ro.observe(el)
    return () => ro.disconnect()
  }, [srcW, srcH])

  const count = boxesFor(project.framing.layout)
  const drag = useRef<{ i: number; mode: 'move' | 'size'; px: number; py: number; box: { x: number; y: number; w: number } } | null>(null)

  const onDown = (e: React.PointerEvent, i: number, mode: 'move' | 'size') => {
    e.stopPropagation()
    e.currentTarget.setPointerCapture(e.pointerId)
    const [sx, sy, sw] = plan.tiles[i].crop
    // Start from the box as it is really used (after keeping it inside the frame)
    drag.current = { i, mode, px: e.clientX, py: e.clientY, box: { x: sx / srcW, y: sy / srcH, w: sw / srcW } }
  }
  const onMove = (e: React.PointerEvent) => {
    const d = drag.current
    if (!d || !size.w) return
    const dx = (e.clientX - d.px) / size.w
    const dy = (e.clientY - d.py) / size.h
    if (d.mode === 'move') onCrop(d.i, { x: Math.max(0, Math.min(1, d.box.x + dx)), y: Math.max(0, Math.min(1, d.box.y + dy)), w: d.box.w })
    else onCrop(d.i, { x: d.box.x, y: d.box.y, w: Math.max(0.05, Math.min(1, d.box.w + dx)) })
  }

  return (
    <div ref={wrap} className="relative grid h-full w-full place-items-center overflow-hidden rounded-xl bg-black">
      <div className="relative" style={{ width: size.w, height: size.h }} onPointerMove={onMove} onPointerUp={() => (drag.current = null)}>
        <video ref={onVideo} src={src} className="absolute inset-0 h-full w-full" preload="auto" playsInline crossOrigin="anonymous" />
        {/* Darken everything outside the crop boxes a little */}
        {count > 0 && <div className="pointer-events-none absolute inset-0 bg-black/35" />}
        {Array.from({ length: count }, (_, i) => {
          const t = plan.tiles[i]
          // No crop box for a slot filled with B-roll (it isn't cut from this video)
          if (!t || t.media) return null
          const [sx, sy, sw, sh] = t.crop
          const color = COLORS[i]
          return (
            <div
              key={i}
              onPointerDown={(e) => onDown(e, i, 'move')}
              className="absolute cursor-move touch-none"
              style={{
                left: `${(sx / srcW) * 100}%`, top: `${(sy / srcH) * 100}%`, width: `${(sw / srcW) * 100}%`, height: `${(sh / srcH) * 100}%`,
                outline: `2px solid ${color}`, boxShadow: '0 0 0 9999px rgba(0,0,0,0)', backdropFilter: 'brightness(1.55)',
              }}
            >
              <span className="absolute top-1 left-1 rounded px-1.5 py-0.5 text-[10px] font-semibold text-white" style={{ background: color }}>
                {i + 1} · {LABELS[project.framing.layout]?.[i]}
              </span>
              {/* Corner handle: drag to make the box bigger / smaller */}
              <span
                onPointerDown={(e) => onDown(e, i, 'size')}
                className="absolute -right-1.5 -bottom-1.5 size-3.5 cursor-nwse-resize rounded-sm border-2 border-white"
                style={{ background: color }}
              />
            </div>
          )
        })}
        {project.framing.layout === 'centered' && (
          <span className="pointer-events-none absolute top-2 left-2 rounded bg-black/60 px-2 py-0.5 text-[11px] text-white">
            Centered: the whole picture is used — move / scale it in the preview or the Framing panel
          </span>
        )}
      </div>
    </div>
  )
}
