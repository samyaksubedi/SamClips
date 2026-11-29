// components/studio/PreviewCanvas.tsx — the live preview (any aspect ratio).
// Every animation frame it draws, from the ONE source <video> element (+ B-roll files):
//   background (card / still backdrop picture from the backend, or a blurred copy of the video)
//   → picture-in-picture ring → each tile (crop of the video or B-roll, rounded corners)
//   → card parts on top (timed for stickers) → headline + text-track blocks (timed) → watermark
//   → captions (all 12 animations, picked-word styles) → 3D emoji above the caption line
// Still pictures come from the backend (the same Pillow code as the export), so they match exactly.
// Dragging on the preview moves things (centered video / PiP window / headline / captions / watermark).
import { useEffect, useRef } from 'react'
import {
  applyCasing, emojiUrl, stripEmoji, studio, toOutput, type Layers, type Plan, type Project, type Word,
} from '@/lib/studio'

export type DragTarget = 'video' | 'pip' | 'headline' | 'captions' | 'watermark' | 'none'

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
function img(url: string | null | undefined): HTMLImageElement | null {
  if (!url) return null
  let el = images.get(url)
  if (!el) {
    el = new Image()
    el.src = url
    images.set(url, el)
  }
  return el.complete && el.naturalWidth ? el : null
}

// B-roll videos by URL (muted, looping, playing / pausing with the main video)
const brollVideos = new Map<string, HTMLVideoElement>()
function brollVideo(url: string): HTMLVideoElement {
  let v = brollVideos.get(url)
  if (!v) {
    v = document.createElement('video')
    v.src = url
    v.muted = true
    v.loop = true
    v.playsInline = true
    v.preload = 'auto'
    brollVideos.set(url, v)
  }
  return v
}
const isImage = (name: string) => /\.(png|jpe?g|webp|gif|bmp)$/i.test(name)

/** Group words like the backend (services/render/captions.py group_words; one_by_one = one per line). */
export function groupWords(words: Word[], maxWords: number, oneByOne = false, maxGap = 0.6): Word[][] {
  if (oneByOne) return words.map((w) => [w])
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

/** Draw `src` scaled to cover the rectangle (B-roll fills its tile like the export). */
function drawCover(ctx: CanvasRenderingContext2D, src: CanvasImageSource, sw: number, sh: number, x: number, y: number, w: number, h: number) {
  const r = Math.max(w / sw, h / sh)
  const cw = w / r
  const ch = h / r
  ctx.drawImage(src, (sw - cw) / 2, (sh - ch) / 2, cw, ch, x, y, w, h)
}

export function PreviewCanvas({ video, project, plan, layers, words, dragTarget, onDrag, safeZones }: Props) {
  const canvasRef = useRef<HTMLCanvasElement>(null)
  // The draw loop reads the newest props through this ref (no restart on every change)
  const state = useRef({ project, plan, layers, words, safeZones })
  useEffect(() => {
    state.current = { project, plan, layers, words, safeZones }
  })
  const groupsRef = useRef<Word[][]>([])
  useEffect(() => {
    groupsRef.current = groupWords(words, project.captions.max_words, project.captions.animation === 'one_by_one')
  }, [words, project.captions.max_words, project.captions.animation])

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
      // The player may be the light preview copy: crops are in ORIGINAL pixels → scale them
      const vk = ready ? video!.videoWidth / (p.source.width || video!.videoWidth) : 1
      // Clip time (pieces joined, speed applied); -1 = the playhead is outside the used parts
      const t = video ? toOutput(p, video.currentTime) ?? -1 : 0
      ctx.clearRect(0, 0, W, H)
      ctx.filter = 'none'

      // --- 1. Background ---
      const back = img(ly?.card_back) ?? img(ly?.background)
      const framed = p.card.kind !== 'none' && p.card.mode === 'frame'
      if (back) ctx.drawImage(back, 0, 0, W, H)
      else if (pl.needs_background && p.backdrop.kind === 'blur' && !framed && ready) {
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

      // --- 2. Tiles: PiP ring, then the picture (camera crop or B-roll), rounded corners ---
      for (const tile of pl.tiles) {
        const r = tile.rect
        if (tile.border > 0) {
          ctx.fillStyle = tile.border_color
          ctx.beginPath()
          ctx.roundRect((r.x - tile.border) * s, (r.y - tile.border) * s, (r.w + 2 * tile.border) * s, (r.h + 2 * tile.border) * s, (tile.radius + tile.border) * s)
          ctx.fill()
        }
        ctx.save()
        ctx.beginPath()
        ctx.roundRect(r.x * s, r.y * s, r.w * s, r.h * s, tile.radius * s)
        ctx.clip()
        if (tile.media) {
          const url = studio.mediaUrl(p.id, tile.media)
          if (isImage(tile.media)) {
            const pic = img(url)
            if (pic) drawCover(ctx, pic, pic.naturalWidth, pic.naturalHeight, r.x * s, r.y * s, r.w * s, r.h * s)
          } else {
            const bv = brollVideo(url)
            // Follow the main player: play / pause together
            if (video && !video.paused && bv.paused) void bv.play().catch(() => {})
            if (video?.paused && !bv.paused) bv.pause()
            if (bv.readyState >= 2) drawCover(ctx, bv, bv.videoWidth, bv.videoHeight, r.x * s, r.y * s, r.w * s, r.h * s)
          }
        } else if (ready) {
          const [sx, sy, sw, sh] = tile.crop
          ctx.drawImage(video!, sx * vk, sy * vk, sw * vk, sh * vk, r.x * s, r.y * s, r.w * s, r.h * s)
        }
        ctx.restore()
      }

      // --- 3–5. Card on top (sticker: until its end), headline + text blocks (timed), watermark ---
      const over = img(ly?.card_over)
      const stickerEnd = p.card.mode === 'sticker' ? p.card.sticker_end : null
      if (over && (stickerEnd === null || t <= stickerEnd)) ctx.drawImage(over, 0, 0, W, H)
      const shown = (start: number, end: number | null) => t >= start && (end === null || t <= end)
      const head = img(ly?.headline)
      if (head && shown(p.headline.start, p.headline.end)) ctx.drawImage(head, 0, 0, W, H)
      p.texts.forEach((b, i) => {
        const pic = img(ly?.[`text${i}`])
        if (pic && shown(b.start, b.end)) ctx.drawImage(pic, 0, 0, W, H)
      })
      const wm = img(ly?.watermark)
      if (wm) ctx.drawImage(wm, 0, 0, W, H)

      // --- 6. Captions + emoji ---
      if (t >= 0) drawCaptions(ctx, p, groupsRef.current, t, W, H, s * pl.scale)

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
  // Which line is on screen, and which word in it is being spoken
  let gi = -1
  let gEnd = 0
  for (let i = 0; i < groups.length; i++) {
    const g = groups[i]
    const next = groups[i + 1]?.[0].start ?? Infinity
    const end = Math.max(g[0].start + 0.1, Math.min(next, g[g.length - 1].end + 0.35))
    if (t >= g[0].start && t < end) { gi = i; gEnd = end; break }
  }
  if (gi < 0) return
  const words = groups[gi]
  let active = 0
  for (let i = 0; i < words.length; i++) if (words[i].start <= t) active = i
  const texts = words.map((w) => stripEmoji(applyCasing(c.censor ? w.text.replace(/(f)u(c)(k)/gi, '$1**$3') : w.text, c.casing)))
  const styles = words.map((w) => (w.key ? c.word_styles[w.key] : undefined))

  const size = c.size * s
  const fontFor = (i: number) => `${c.italic || styles[i]?.italic ? 'italic ' : ''}700 ${size * (styles[i]?.scale ?? 1)}px "${c.font}", Anton, Impact, sans-serif`
  ctx.textBaseline = 'middle'
  ctx.lineJoin = 'round'
  ctx.font = fontFor(0)
  const space = ctx.measureText(' ').width + c.spacing * s
  const widths = texts.map((tx, i) => { ctx.font = fontFor(i); return ctx.measureText(tx).width + c.spacing * s * Math.max(0, tx.length - 1) })
  const total = widths.reduce((a, b) => a + b, 0) + space * (texts.length - 1)
  const ease = (q: number) => 1 - Math.pow(1 - Math.min(1, Math.max(0, q)), 3)
  const lineAge = t - words[0].start
  // slide_up: the line rises 40 px and fades in when it appears
  const slide = c.animation === 'slide_up' ? (1 - ease(lineAge / 0.18)) * 40 * s : 0
  const y = (H * c.y_pct) / 100 + slide
  let x = (W - total) / 2
  const lineScale = c.animation === 'pop_in_full' ? 0.8 + 0.2 * ease(lineAge / 0.15) : 1

  ctx.save()
  ctx.globalAlpha = c.animation === 'slide_up' ? Math.min(1, lineAge / 0.14) : 1
  ctx.translate(W / 2, y)
  ctx.scale(lineScale, lineScale)
  ctx.translate(-W / 2, -y)

  // --- Banner behind the visible words ---
  const hidesFuture = c.animation === 'build_up' || c.animation === 'fade_in'
  if (c.banner.style !== 'none') {
    const visible = hidesFuture ? widths.slice(0, active + 1).reduce((a, b) => a + b, 0) + space * active : total
    const padX = c.banner.pad_x * s
    const padY = c.banner.pad_y * s * 0.6
    ctx.fillStyle = rgbaHex(c.banner.color, c.banner.opacity)
    ctx.beginPath()
    if (c.banner.style === 'full') ctx.rect(0, y - size * 0.65 - padY, W, size * 1.3 + 2 * padY)
    else ctx.rect(x - padX / 2, y - size * 0.62 - padY, visible + padX, size * 1.24 + 2 * padY)
    ctx.fill()
  }

  texts.forEach((tx, i) => {
    const w = words[i]
    const st = styles[i]
    const cx = x + widths[i] / 2
    x += widths[i] + space
    if (hidesFuture && i > active) return
    const isActive = i === active && !['static', 'karaoke', 'letters'].includes(c.animation)
    const age = t - w.start
    let pop = 1
    if (isActive && (c.animation === 'pop_in' || c.animation === 'one_by_one')) pop = 0.8 + 0.2 * ease(age / 0.12)
    if (isActive && c.animation === 'box_pop') pop = 0.85 + 0.15 * ease(age / 0.11)
    if (isActive && c.animation === 'bounce') pop = age < 0.09 ? 0.7 + 0.48 * (age / 0.09) : age < 0.17 ? 1.18 - 0.18 * ((age - 0.09) / 0.08) : 1
    ctx.save()
    ctx.font = fontFor(i)
    ctx.translate(cx, y)
    ctx.scale(pop, pop)
    ctx.textAlign = 'center'
    if (isActive && c.animation === 'fade_in') ctx.globalAlpha *= Math.min(1, age / 0.16)
    // Box behind the word: box_pop on the spoken word, or a picked word's own box
    const boxColor = st?.box ? st.box_color : isActive && c.animation === 'box_pop' ? c.highlight : ''
    if (boxColor) {
      const bw = widths[i] + size * 0.36
      ctx.fillStyle = boxColor
      ctx.beginPath()
      ctx.roundRect(-bw / 2, -size * 0.62, bw, size * 1.24, size * 0.18)
      ctx.fill()
    }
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
    if (c.stroke.on && c.stroke.width > 0 && !boxColor) {
      ctx.strokeStyle = c.stroke.color
      ctx.lineWidth = c.stroke.width * s * 2 * (st?.bold ? 1.4 : 1)
      ctx.strokeText(tx, 0, 0)
      ctx.shadowColor = 'transparent'
    }
    // Colour: a picked colour wins; the spoken word takes the highlight (not in one-word / box modes)
    const plainFill = st?.color || (isActive && c.animation !== 'one_by_one' && c.animation !== 'box_pop' ? c.highlight : c.color)
    if (c.animation === 'karaoke' && t >= w.start) {
      // Colour sweep: the spoken part of the word is in the highlight colour
      const q = Math.min(1, (t - w.start) / Math.max(0.05, w.end - w.start))
      const grad = ctx.createLinearGradient(-widths[i] / 2, 0, widths[i] / 2, 0)
      grad.addColorStop(Math.max(0, q - 0.001), c.highlight)
      grad.addColorStop(Math.min(1, q + 0.001), st?.color || c.color)
      ctx.fillStyle = grad
    } else {
      ctx.fillStyle = plainFill
    }
    if (c.animation === 'letters') {
      // Typewriter: only the letters whose moment has come are drawn
      const span = Math.max(0.06, w.end - w.start)
      const n = t < w.start ? 0 : Math.min(tx.length, Math.floor(((t - w.start) / span) * tx.length) + 1)
      ctx.textAlign = 'left'
      ctx.fillText(tx.slice(0, n), -widths[i] / 2, 0)
    } else {
      ctx.fillText(tx, 0, 0)
    }
    ctx.restore()
  })
  ctx.restore()

  // --- 3D emoji above the line: a picked word's emoji, or the first auto emoji in the line ---
  let pick = ''
  for (let i = 0; i < words.length && !pick; i++) pick = styles[i]?.emoji || (c.auto_emoji ? words[i].auto ?? '' : '')
  if (pick && t < gEnd) {
    const pic = img(emojiUrl(pick))
    if (pic) {
      const es = c.emoji_size * s
      ctx.drawImage(pic, (W - es) / 2, (H * c.y_pct) / 100 - size * 0.75 - es, es, es)
    }
  }
}
