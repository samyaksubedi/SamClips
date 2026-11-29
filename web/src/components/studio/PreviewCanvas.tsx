// components/studio/PreviewCanvas.tsx — the live 9:16 (or other aspect) preview.
// Every animation frame it draws, from the ONE source <video> element:
//   background (card / still backdrop picture from the backend, or a blurred copy of the video)
//   → each tile (crop of the video, rounded corners) → card parts on top → headline → watermark
//   → captions (animated like the export: pop-in, build-up, one-by-one, highlight, …)
// Still pictures come from the backend (the same Pillow code as the export), so they match exactly.
// Dragging on the preview moves things (centered video / headline / captions / watermark).
import { useEffect, useRef } from 'react'
import { applyCasing, type Layers, type Plan, type Project, type Word } from '@/lib/studio'

type DragTarget = 'video' | 'headline' | 'captions' | 'watermark' | 'none'

type Props = {
  video: HTMLVideoElement | null
  project: Project
  plan: Plan
  layers: Layers | null
  words: Word[]
  dragTarget: DragTarget
  onDrag: (target: DragTarget, fx: number, fy: number) => void
  safeZones: boolean
}

// Pictures by URL, loaded once
const images = new Map<string, HTMLImageElement>()
function img(url: string | null): HTMLImageElement | null {
  if (!url) return null
  let el = images.get(url)
  if (!el) {
    el = new Image()
    el.src = url
    images.set(url, el)
  }
  return el.complete && el.naturalWidth ? el : null
}

/** Group words like the backend (services/render/captions.py group_words). */
export function groupWords(words: Word[], maxWords: number, maxGap = 0.6): Word[][] {
  const groups: Word[][] = []
  for (const w of words) {
    const g = groups[groups.length - 1]
    if (!g || g.length >= maxWords || w.start - g[g.length - 1].end > maxGap || /[.?!]$/.test(g[g.length - 1].text)) groups.push([w])
    else g.push(w)
  }
  return groups
}

const rgbaHex = (hex: string, a: number) => {
  const h = hex.replace('#', '')
  const n = parseInt(h.length === 3 ? h.split('').map((c) => c + c).join('') : h, 16) || 0
  return `rgba(${(n >> 16) & 255},${(n >> 8) & 255},${n & 255},${a})`
}

export function PreviewCanvas({ video, project, plan, layers, words, dragTarget, onDrag, safeZones }: Props) {
  const canvasRef = useRef<HTMLCanvasElement>(null)
  // The draw loop reads the newest props through this ref (no restart on every change)
  const state = useRef({ project, plan, layers, words, safeZones })
  state.current = { project, plan, layers, words, safeZones }
  const groupsRef = useRef<Word[][]>([])
  useEffect(() => {
    groupsRef.current = groupWords(words, project.captions.max_words)
  }, [words, project.captions.max_words])

  // Internal drawing size: ~half of the export size (sharp on screen, light on the CPU)
  const k = Math.min(1, 960 / plan.height)
  const cw = Math.round(plan.width * k)
  const ch = Math.round(plan.height * k)

  useEffect(() => {
    let raf = 0
    const draw = () => {
      raf = requestAnimationFrame(draw)
      const c = canvasRef.current
      const ctx = c?.getContext('2d')
      if (!c || !ctx) return
      const { project: p, plan: pl, layers: ly, safeZones: zones } = state.current
      const W = c.width
      const H = c.height
      const s = W / pl.width // canvas px per export px
      const ready = !!video && video.readyState >= 2
      ctx.clearRect(0, 0, W, H)
      ctx.filter = 'none'

      // --- 1. Background ---
      const back = img(ly?.card_back ?? null) ?? img(ly?.background ?? null)
      if (back) ctx.drawImage(back, 0, 0, W, H)
      else if (pl.needs_background && p.backdrop.kind === 'blur' && p.card.kind === 'none' && ready) {
        // Blurred, darkened copy of the video, covering the whole canvas
        const vr = video!.videoWidth / video!.videoHeight
        const dw = Math.max(W, H * vr)
        const dh = dw / vr
        ctx.filter = `blur(${p.backdrop.blur * pl.scale * s}px) brightness(${1 - p.backdrop.dim})`
        ctx.drawImage(video!, (W - dw) / 2, (H - dh) / 2, dw, dh)
        ctx.filter = 'none'
      } else {
        ctx.fillStyle = '#000'
        ctx.fillRect(0, 0, W, H)
      }

      // --- 2. Tiles (crop of the video → its rectangle, rounded corners) ---
      if (ready) {
        for (const t of pl.tiles) {
          const [sx, sy, sw, sh] = t.crop
          const r = t.rect
          ctx.save()
          ctx.beginPath()
          ctx.roundRect(r.x * s, r.y * s, r.w * s, r.h * s, t.radius * s)
          ctx.clip()
          ctx.drawImage(video!, sx, sy, sw, sh, r.x * s, r.y * s, r.w * s, r.h * s)
          ctx.restore()
        }
      }

      // --- 3–5. Card on top, headline (only while it shows), watermark ---
      const over = img(ly?.card_over ?? null)
      if (over) ctx.drawImage(over, 0, 0, W, H)
      const t = video ? (video.currentTime - p.trim.start) / (p.speed || 1) : 0
      const head = img(ly?.headline ?? null)
      if (head && t >= p.headline.start && (p.headline.end === null || t <= p.headline.end)) ctx.drawImage(head, 0, 0, W, H)
      const wm = img(ly?.watermark ?? null)
      if (wm) ctx.drawImage(wm, 0, 0, W, H)

      // --- 6. Captions ---
      drawCaptions(ctx, p, groupsRef.current, t, W, H, s * pl.scale)

      // --- Platform safe zones (where TikTok / Reels put their buttons and texts) ---
      if (zones) {
        ctx.fillStyle = 'rgba(255,59,48,0.18)'
        ctx.fillRect(0, 0, W, H * 0.09)
        ctx.fillRect(0, H * 0.8, W, H * 0.2)
        ctx.fillRect(W * 0.86, H * 0.45, W * 0.14, H * 0.35)
      }
    }
    raf = requestAnimationFrame(draw)
    return () => cancelAnimationFrame(raf)
  }, [video])

  // Pointer drag → fraction of the canvas → the editor moves the chosen item
  const dragging = useRef(false)
  const toFrac = (e: React.PointerEvent) => {
    const r = canvasRef.current!.getBoundingClientRect()
    return [Math.min(1, Math.max(0, (e.clientX - r.left) / r.width)), Math.min(1, Math.max(0, (e.clientY - r.top) / r.height))] as const
  }

  return (
    <canvas
      ref={canvasRef}
      width={cw}
      height={ch}
      // Scales down (keeping its shape) to fit the column it sits in
      className={`absolute inset-0 m-auto max-h-full max-w-full rounded-xl bg-black shadow-lg ring-1 ring-black/10 ${dragTarget !== 'none' ? 'cursor-move' : ''}`}
      onPointerDown={(e) => {
        if (dragTarget === 'none') return
        dragging.current = true
        e.currentTarget.setPointerCapture(e.pointerId)
        onDrag(dragTarget, ...toFrac(e))
      }}
      onPointerMove={(e) => dragging.current && onDrag(dragTarget, ...toFrac(e))}
      onPointerUp={() => (dragging.current = false)}
    />
  )
}

/** Draw the caption line for clip time `t` (same rules as services/studio/captions.py). */
function drawCaptions(ctx: CanvasRenderingContext2D, p: Project, groups: Word[][], t: number, W: number, H: number, s: number) {
  const c = p.captions
  if (c.source === 'none' || !groups.length) return
  // Which group is on screen, and which word in it is being spoken
  let gi = -1
  for (let i = 0; i < groups.length; i++) {
    const g = groups[i]
    const next = groups[i + 1]?.[0].start ?? Infinity
    const end = Math.min(next, g[g.length - 1].end + 0.35)
    if (t >= g[0].start && t < end) { gi = i; break }
  }
  if (gi < 0) return
  const g = groups[gi]
  let wi = 0
  for (let i = 0; i < g.length; i++) if (g[i].start <= t) wi = i
  const words = c.animation === 'one_by_one' ? [g[wi]] : g
  const active = c.animation === 'one_by_one' ? 0 : wi
  const texts = words.map((w) => applyCasing(c.censor ? w.text.replace(/(f)u(c)(k)/gi, '$1**$3') : w.text, c.casing))

  const size = c.size * s
  ctx.font = `700 ${size}px "${c.font}", Anton, Impact, sans-serif`
  ctx.textBaseline = 'middle'
  ctx.lineJoin = 'round'
  const space = ctx.measureText(' ').width + c.spacing * s
  const widths = texts.map((tx) => ctx.measureText(tx).width + c.spacing * s * Math.max(0, tx.length - 1))
  const total = widths.reduce((a, b) => a + b, 0) + space * (texts.length - 1)
  const y = (H * c.y_pct) / 100
  let x = (W - total) / 2

  // Whole-line pop (pop_in_full) or single-word pop timing
  const ease = (q: number) => 1 - Math.pow(1 - Math.min(1, Math.max(0, q)), 3)
  const lineScale = c.animation === 'pop_in_full' ? 0.8 + 0.2 * ease((t - g[0].start) / 0.15) : 1

  ctx.save()
  ctx.translate(W / 2, y)
  ctx.scale(lineScale, lineScale)
  ctx.translate(-W / 2, -y)

  // --- Banner behind the visible words ---
  if (c.banner.style !== 'none') {
    const visible = c.animation === 'build_up' ? widths.slice(0, active + 1).reduce((a, b) => a + b, 0) + space * active : total
    const padX = c.banner.pad_x * s
    const padY = c.banner.pad_y * s * 0.6
    ctx.fillStyle = rgbaHex(c.banner.color, c.banner.opacity)
    ctx.beginPath()
    if (c.banner.style === 'full') ctx.rect(0, y - size * 0.65 - padY, W, size * 1.3 + 2 * padY)
    else ctx.rect(x - padX / 2, y - size * 0.62 - padY, visible + padX, size * 1.24 + 2 * padY)
    ctx.fill()
  }

  texts.forEach((tx, i) => {
    const hidden = c.animation === 'build_up' && i > active
    const isActive = i === active && c.animation !== 'static'
    const cx = x + widths[i] / 2
    x += widths[i] + space
    if (hidden) return
    // Spoken word pops from 80% → 100% in 120 ms (pop_in / one_by_one)
    const pop = isActive && (c.animation === 'pop_in' || c.animation === 'one_by_one') ? 0.8 + 0.2 * ease((t - words[i].start) / 0.12) : 1
    ctx.save()
    ctx.translate(cx, y)
    ctx.scale(pop, pop)
    ctx.textAlign = 'center'
    // Glow: a blurred copy in the glow colour under the letters
    if (c.glow.on) {
      ctx.shadowColor = rgbaHex(c.glow.color, c.glow.opacity)
      ctx.shadowBlur = c.glow.intensity * s * 2
      ctx.fillStyle = rgbaHex(c.glow.color, c.glow.opacity)
      ctx.fillText(tx, 0, 0)
    }
    // Drop shadow
    ctx.shadowColor = c.shadow.on ? rgbaHex(c.shadow.color, c.shadow.opacity) : 'transparent'
    ctx.shadowBlur = c.shadow.on ? c.shadow.blur * s * 2 : 0
    ctx.shadowOffsetX = c.shadow.on ? c.shadow.x * s : 0
    ctx.shadowOffsetY = c.shadow.on ? c.shadow.y * s : 0
    if (c.stroke.on && c.stroke.width > 0) {
      ctx.strokeStyle = c.stroke.color
      ctx.lineWidth = c.stroke.width * s * 2
      ctx.strokeText(tx, 0, 0)
      ctx.shadowColor = 'transparent'
    }
    // One-word-at-a-time keeps the normal colour (like the export); the others highlight the spoken word
    ctx.fillStyle = isActive && c.animation !== 'one_by_one' ? c.highlight : c.color
    ctx.fillText(tx, 0, 0)
    ctx.restore()
  })
  ctx.restore()
}
