// lib/studio.ts — types + API calls for the Studio editor (mirror services/studio/schemas.py and
// api/routes/studio.py), and a TypeScript copy of services/studio/geometry.py so dragging crop
// boxes updates the preview instantly (the backend uses the same maths for the export).

// ----------------------------------------------------------------- project types

export type CropBox = { x: number; y: number; w: number }
export type Slot = { kind: 'camera' | 'media'; media: string }
export type Gradient = { start: string; end: string; flow: 'vertical' | 'horizontal' | 'diagonal' | 'radial' }
export type Casing = 'as_is' | 'upper' | 'lower' | 'title' | 'camel' | 'sentence'
export type Stroke = { on: boolean; color: string; width: number }
export type Shadow = { on: boolean; color: string; x: number; y: number; blur: number; opacity: number }
export type Glow = { on: boolean; color: string; intensity: number; opacity: number }
export type Banner = { style: 'none' | 'full' | 'fitted' | 'per_line'; color: string; opacity: number; radius: number; pad_x: number; pad_y: number }
export type CardKind =
  | 'none' | 'post' | 'comment' | 'podcast' | 'news' | 'quote' | 'terminal' | 'insight' | 'notification'
  | 'poll' | 'story_reply' | 'yt_reaction' | 'tiktok_hook' | 'chat' | 'reddit'
export type Animation =
  | 'pop_in' | 'pop_in_full' | 'one_by_one' | 'build_up' | 'highlight' | 'static'
  | 'bounce' | 'karaoke' | 'letters' | 'box_pop' | 'slide_up' | 'fade_in'
export type Layout = 'solo' | 'split' | 'trio' | 'quad' | 'pip' | 'centered'
export type Arrangement = 'stack' | 'wide_top' | 'wide_bottom' | 'columns' | 'cards'
export type WordStyle = { color: string; bold: boolean; italic: boolean; box: boolean; box_color: string; scale: number; emoji: string }
export type Range = { start: number; end: number }

export type TextStyle = {
  text: string; font: string; size: number; color: string; bold: boolean; casing: Casing
  align: 'left' | 'center' | 'right'; y_pct: number; width_pct: number; line_spacing: number
  stroke: Stroke; shadow: Shadow; banner: Banner; start: number; end: number | null
}
export type TextBlock = TextStyle & { id: string }
export type SfxEvent = { id: string; t: number; sound: string; volume: number }

export type Project = {
  id: string
  name: string
  created_at: string
  updated_at: string
  source: { path: string; name: string; width: number; height: number; duration: number; fps: number; has_audio: boolean; source_id: number | null }
  trim: Range
  speed: number
  pieces: Range[]
  pieces_mode: 'join' | 'separate'
  sfx: SfxEvent[]
  texts: TextBlock[]
  framing: {
    aspect: '9:16' | '1:1' | '4:5' | '16:9' | '4:3'
    layout: Layout
    arrangement: Arrangement
    crops: CropBox[]
    slots: Slot[]
    pip: { shape: 'circle' | 'rounded' | 'square'; size: number; x: number; y: number; aspect: number; border: number; border_color: string }
    gap: number
    split_ratio: number
    scale: number
    pos_x: number
    pos_y: number
  }
  backdrop: { kind: 'blur' | 'color' | 'gradient' | 'image' | 'black'; blur: number; dim: number; color: string; gradient: Gradient; image: string; image_blur: number; image_dim: number }
  frame: { radius: number; padding: number }
  headline: TextStyle
  captions: {
    source: 'auto' | 'srt' | 'none'; srt: string; language: string | null; font: string; size: number
    color: string; highlight: string; casing: Casing; spacing: number; max_words: number; animation: Animation
    y_pct: number; stroke: Stroke; shadow: Shadow; glow: Glow; banner: Banner; censor: boolean
    italic: boolean; style_name: string; auto_emoji: boolean; emoji_size: number; word_styles: Record<string, WordStyle>
  }
  card: {
    kind: CardKind; theme: 'light' | 'dark'; name: string; handle: string; avatar: string; verified: boolean; text: string
    secondary: string; accent: string; mode: 'frame' | 'sticker'; sticker_y: number; sticker_scale: number; sticker_end: number | null; options: string[]
  }
  watermark: {
    on: boolean; platform: string; handle: string; image: string; size: number; opacity: number; x_pct: number; y_pct: number
    second_on: boolean; second_text: string; second_x_pct: number; second_y_pct: number
  }
  music: { file: string; volume: number; offset: number; duck: boolean; auto_level: boolean; rise_into_outro: boolean; peak_volume: number; rise_sec: number }
  outro: { on: boolean; kind: 'template' | 'file'; file: string; duration: number; text: string; bg: string; text_color: string; logo: string; logo_radius: number; anim_sec: number }
  export: { resolution: '720' | '1080' | '1440' | '2160' | 'source'; encoder: 'auto' | 'nvenc' | 'amf' | 'qsv' | 'cpu'; fps: '30' | '60' | 'source'; folder: string; name: string }
}

export type ProjectSummary = {
  id: string; name: string; updated_at: string; source_name: string; source_missing: boolean
  duration: number; aspect: string; layout: string; exports: number
}
export type Rect = { x: number; y: number; w: number; h: number }
export type Tile = { crop: [number, number, number, number]; rect: Rect; radius: number; slot: number; media: string; border: number; border_color: string }
export type Plan = { width: number; height: number; scale: number; content: Rect; tiles: Tile[]; needs_background: boolean; fps: number }
export type Layers = Record<string, string | null>
export type Preview = { plan: Plan; layers: Layers; headline_box: [number, number, number, number] | null }
/** A caption word on the output timeline + its key (start time on the source, e.g. "123.45") */
export type Word = { text: string; start: number; end: number; key?: string; auto?: string }
export type ExportJob = { project_id?: string; status: string; progress?: number; message?: string; output?: string; outputs?: string[]; error?: string }
export type TemplateInfo = { key: string; name: string; category: string; description: string }
export type FontInfo = { family: string; url: string | null }
export type LibraryVideo = { id: number; title: string; duration: number | null; creator: string | null }
export type CaptionStyleInfo = {
  key: string; name: string; look: string; accent: string; font: string; animation: Animation; casing: Casing
  color: string; highlight: string; stroke: boolean; banner: string; banner_color: string
}
export type Kit = { key: string; name: string; accent: string; handle: string }
export type LinkDownload = { id: string; url: string; status: string; progress: number; message: string; project_id: string; error: string }
export type ProxyState = { state: 'none' | 'making' | 'ready' | 'error'; progress: number; suggested: boolean; error?: string }

// ----------------------------------------------------------------- API

async function call<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(path, init)
  if (!res.ok) {
    const body = await res.json().catch(() => ({}))
    throw new Error(body.detail ?? `${res.status} ${res.statusText}`)
  }
  return res.json() as Promise<T>
}
const json = (method: string, body: unknown): RequestInit => ({ method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
const base = '/api/studio'

/** Upload one file with a progress callback (fetch can't report upload progress, XHR can). */
function upload<T>(url: string, file: File, onProgress?: (p: number) => void): Promise<T> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest()
    xhr.open('POST', url)
    xhr.upload.onprogress = (e) => e.lengthComputable && onProgress?.(e.loaded / e.total)
    xhr.onload = () => {
      const body = JSON.parse(xhr.responseText || '{}')
      if (xhr.status >= 200 && xhr.status < 300) resolve(body as T)
      else reject(new Error(body.detail ?? `Upload failed (${xhr.status})`))
    }
    xhr.onerror = () => reject(new Error('Upload failed'))
    const form = new FormData()
    form.append('file', file)
    xhr.send(form)
  })
}

/** What the Post panel offers (PLAN scaling I) */
export type PostOptions = {
  creators: { slug: string; name: string }[]
  campaigns: { id: number; title: string; creator_slug: string | null; platforms: string[]; logo: boolean }[]
  channels: { id: number; name: string; niche: string | null; platforms: string[] }[]
}
export type PostBody = {
  file?: string; channel_id: number | null; platforms: string[]; creator_slug: string | null; new_creator?: string
  campaign_id: number | null; title: string; caption: string; hashtags: string[]; review_first: boolean
}
export type PostResult = {
  clip_id: number; status: string
  posts: { platform: string; status: string; error: string | null; scheduled_at: string | null }[]
}

export const studio = {
  postOptions: () => call<PostOptions>(`${base}/post-options`),
  suggestPost: (p: Project, creatorName?: string) =>
    call<{ title: string; caption: string; hashtags: string[] }>(`${base}/projects/${p.id}/post/suggest`, json('POST', { project: p, creator_name: creatorName ?? null })),
  post: (id: string, body: PostBody) => call<PostResult>(`${base}/projects/${id}/post`, json('POST', body)),
  autoframe: (p: Project) => call<{ project: Project; people: number }>(`${base}/projects/${p.id}/autoframe`, json('POST', p)),
  projects: () => call<ProjectSummary[]>(`${base}/projects`),
  create: (body: { path?: string; source_id?: number; clip_id?: number; name?: string; import_from?: string; import_group?: string }) =>
    call<Project>(`${base}/projects`, json('POST', body)),
  uploadVideo: (file: File, importFrom?: string, group?: string, onProgress?: (p: number) => void) =>
    upload<Project>(`${base}/projects/upload?${new URLSearchParams({ ...(importFrom ? { import_from: importFrom } : {}), import_group: group ?? 'everything' })}`, file, onProgress),
  get: (id: string) => call<{ project: Project; source_missing: boolean }>(`${base}/projects/${id}`),
  save: (p: Project) => call<Project>(`${base}/projects/${p.id}`, json('PUT', p)),
  remove: (id: string) => call<{ ok: boolean }>(`${base}/projects/${id}`, { method: 'DELETE' }),
  locate: (id: string, path: string) => call<Project>(`${base}/projects/${id}/locate`, json('POST', { path })),
  importFrom: (id: string, fromId: string, group: string) => call<Project>(`${base}/projects/${id}/import`, json('POST', { from_id: fromId, group })),
  preview: (p: Project) => call<Preview>(`${base}/projects/${p.id}/preview`, json('POST', p)),
  words: (p: Project) => call<Word[]>(`${base}/projects/${p.id}/words`, json('POST', p)),
  uploadMedia: (id: string, file: File, onProgress?: (p: number) => void) => upload<{ name: string }>(`${base}/projects/${id}/media`, file, onProgress),
  startExport: (p: Project) => call<ExportJob>(`${base}/projects/${p.id}/export`, json('POST', p)),
  exportStatus: (id: string) => call<ExportJob>(`${base}/projects/${id}/export`),
  cancelExport: (id: string) => call<{ cancelled: boolean }>(`${base}/projects/${id}/export/cancel`, { method: 'POST' }),
  reveal: (id: string) => call<{ ok: boolean }>(`${base}/projects/${id}/reveal`, { method: 'POST' }),
  templates: () => call<TemplateInfo[]>(`${base}/templates`),
  applyTemplate: (key: string, project: Project) => call<Project>(`${base}/templates/apply`, json('POST', { key, project })),
  presets: () => call<{ key: string; name: string }[]>(`${base}/presets`),
  savePreset: (name: string, project: Project) => call<{ key: string }>(`${base}/presets`, json('POST', { name, project })),
  applyPreset: (key: string, project: Project) => call<Project>(`${base}/presets/apply`, json('POST', { key, project })),
  captionStyles: () => call<CaptionStyleInfo[]>(`${base}/caption-styles`),
  applyCaptionStyle: (key: string, project: Project) => call<Project>(`${base}/caption-styles/apply`, json('POST', { key, project })),
  kits: () => call<Kit[]>(`${base}/kits`),
  saveKit: (name: string, project: Project) => call<{ key: string }>(`${base}/kits`, json('POST', { name, project })),
  applyKit: (key: string, project: Project) => call<Project>(`${base}/kits/apply`, json('POST', { key, project })),
  deleteKit: (key: string) => call<{ ok: boolean }>(`${base}/kits/${key}`, { method: 'DELETE' }),
  sfxNames: () => call<string[]>(`${base}/sfx`),
  emojiList: () => call<string[]>(`${base}/emoji`),
  proxyStatus: (id: string) => call<ProxyState>(`${base}/projects/${id}/proxy`),
  proxyStart: (id: string) => call<ProxyState>(`${base}/projects/${id}/proxy`, { method: 'POST' }),
  fonts: () => call<FontInfo[]>(`${base}/fonts`),
  library: () => call<LibraryVideo[]>(`${base}/library`),
  /** Download a video from a link → poll linkStatus until it gives the new project's id */
  startLink: (body: { url: string; name?: string; import_from?: string; import_group?: string }) =>
    call<LinkDownload>(`${base}/links`, json('POST', body)),
  linkStatus: (id: string) => call<LinkDownload>(`${base}/links/${id}`),
  videoUrl: (id: string, light = false) => `${base}/projects/${id}/video${light ? '?light=1' : ''}`,
  filmstripUrl: (id: string) => `${base}/projects/${id}/filmstrip`,
  mediaUrl: (id: string, name: string) => `${base}/projects/${id}/media/${encodeURIComponent(name)}`,
  sfxUrl: (name: string) => `${base}/sfx/${name}`,
  exportUrl: (id: string, output: string) => `${base}/projects/${id}/exports/${encodeURIComponent(output.split(/[\\/]/).pop() ?? '')}`,
}

/** URL of a 3D emoji picture (code points in hex, the variation selector dropped). */
export const emojiUrl = (ch: string) =>
  `${base}/emoji/${Array.from(ch.replace(/️/g, '')).map((c) => c.codePointAt(0)!.toString(16)).join('-')}.png`

// ----------------------------------------------------------------- geometry (copy of services/studio/geometry.py)

const ASPECTS: Record<string, [number, number]> = { '9:16': [9, 16], '1:1': [1, 1], '4:5': [4, 5], '16:9': [16, 9], '4:3': [4, 3] }
// Card kind → video window as fractions of the canvas (same numbers as CARD_WINDOWS in Python)
export const CARD_WINDOWS: Record<string, [number, number, number, number]> = {
  post: [0.06, 0.3, 0.88, 0.5], comment: [0, 0.36, 1, 0.64], podcast: [0, 0, 1, 0.8], news: [0, 0, 1, 0.78],
  quote: [0.08, 0.4, 0.84, 0.42], terminal: [0.06, 0.34, 0.88, 0.5], insight: [0.06, 0.24, 0.88, 0.56], notification: [0, 0, 1, 1],
  poll: [0, 0, 1, 0.56], story_reply: [0.07, 0.1, 0.86, 0.62], yt_reaction: [0, 0.26, 1, 0.46], tiktok_hook: [0, 0, 1, 1],
  chat: [0, 0.44, 1, 0.56], reddit: [0.05, 0.3, 0.9, 0.52],
}

const even = (v: number) => Math.max(2, Math.round(v / 2) * 2)

export function canvasSize(p: Project): [number, number] {
  const [aw, ah] = ASPECTS[p.framing.aspect]
  const res = p.export.resolution
  const short = res === 'source' ? Math.max(480, Math.min(p.source.width || 1080, p.source.height || 1920)) : Number(res)
  return aw <= ah ? [even(short), even((short * ah) / aw)] : [even((short * aw) / ah), even(short)]
}

/** Source crop for a crop box (fractions) with the shape `aspect` (w / h); stays inside the frame. */
export function cropFor(bx: number, by: number, bw: number, srcW: number, srcH: number, aspect: number): [number, number, number, number] {
  let sw = bw * srcW
  let sh = sw / aspect
  if (sh > srcH) { sh = srcH; sw = sh * aspect }
  if (sw > srcW) { sw = srcW; sh = sw / aspect }
  const sx = Math.min(Math.max(0, bx * srcW), srcW - sw)
  const sy = Math.min(Math.max(0, by * srcH), srcH - sh)
  return [sx, sy, sw, sh]
}

/** Tile rectangles of solo / split / trio / quad inside the content area (same as _rects in Python). */
function rects(p: Project, c: Rect, scale: number): Rect[] {
  const f = p.framing
  const gap = f.gap ? even(f.gap * scale) : 0
  const { x, y, w, h } = c
  const rows = (heights: number[]) => {
    const out: Rect[] = []
    let cur = y
    for (const hh of heights) { out.push({ x, y: cur, w, h: hh }); cur += hh + gap }
    return out
  }
  if (f.layout === 'solo') return [{ x, y, w, h }]
  if (f.layout === 'quad') {
    const cw = (w - gap) / 2, ch = (h - gap) / 2
    return [{ x, y, w: cw, h: ch }, { x: x + cw + gap, y, w: cw, h: ch }, { x, y: y + ch + gap, w: cw, h: ch }, { x: x + cw + gap, y: y + ch + gap, w: cw, h: ch }]
  }
  const wide = Math.min(h * 0.6, (w * 9) / 16)
  if (f.layout === 'split') {
    if (f.arrangement === 'wide_top') return rows([wide, h - wide - gap])
    if (f.arrangement === 'wide_bottom') return rows([h - wide - gap, wide])
    if (f.arrangement === 'columns') { const cw = (w - gap) / 2; return [{ x, y, w: cw, h }, { x: x + cw + gap, y, w: cw, h }] }
    if (f.arrangement === 'cards') {
      const cw = w * 0.92
      const g = Math.max(gap, 24 * scale)
      const ch = Math.min((cw * 9) / 16, (h - Math.max(gap, 24)) / 2)
      const top = y + (h - 2 * ch - g) / 2
      const cx = x + (w - cw) / 2
      return [{ x: cx, y: top, w: cw, h: ch }, { x: cx, y: top + ch + g, w: cw, h: ch }]
    }
    const top = (h - gap) * f.split_ratio
    return rows([top, h - gap - top])
  }
  // trio
  if (f.arrangement === 'wide_top' || f.arrangement === 'wide_bottom') {
    const cw = (w - gap) / 2
    const rest = h - wide - gap
    if (f.arrangement === 'wide_top') return [{ x, y, w, h: wide }, { x, y: y + wide + gap, w: cw, h: rest }, { x: x + cw + gap, y: y + wide + gap, w: cw, h: rest }]
    return [{ x, y, w: cw, h: rest }, { x: x + cw + gap, y, w: cw, h: rest }, { x, y: y + rest + gap, w, h: wide }]
  }
  const third = (h - 2 * gap) / 3
  return rows([third, third, h - 2 * gap - 2 * third])
}

/** Canvas, video area and tiles — the same plan the export uses. */
export function planFor(p: Project): Plan {
  const [W, H] = canvasSize(p)
  const scale = Math.min(W, H) / 1080
  const f = p.framing
  const srcW = p.source.width || 1920
  const srcH = p.source.height || 1080
  const radius = Math.round(p.frame.radius * scale)
  const framed = p.card.kind !== 'none' && p.card.mode === 'frame'
  let content: Rect
  if (framed) {
    const [fx, fy, fw, fh] = CARD_WINDOWS[p.card.kind]
    content = { x: fx * W, y: fy * H, w: fw * W, h: fh * H }
  } else {
    const pad = p.frame.padding ? even(p.frame.padding * scale) : 0
    content = { x: pad, y: pad, w: W - 2 * pad, h: H - 2 * pad }
  }
  let needs = framed || content.w < W || content.h < H || !!f.gap || (f.layout === 'split' && f.arrangement === 'cards')
  const make = (rect: Rect, i: number, rad: number): Tile => {
    const slot = f.slots[i]
    if (slot?.kind === 'media' && slot.media) return { crop: [0, 0, 0, 0], rect, radius: rad, slot: i, media: slot.media, border: 0, border_color: '#FFFFFF' }
    const box = f.crops[i] ?? f.crops[f.crops.length - 1]
    return { crop: cropFor(box.x, box.y, box.w, srcW, srcH, rect.w / Math.max(1, rect.h)), rect, radius: rad, slot: i, media: '', border: 0, border_color: '#FFFFFF' }
  }
  const tiles: Tile[] = []
  if (f.layout === 'centered') {
    const tw = content.w * f.scale
    const th = (tw * srcH) / srcW
    const rect = { x: content.x + f.pos_x * content.w - tw / 2, y: content.y + f.pos_y * content.h - th / 2, w: tw, h: th }
    const slot = f.slots[0]
    tiles.push(slot?.kind === 'media' && slot.media
      ? { crop: [0, 0, 0, 0], rect, radius, slot: 0, media: slot.media, border: 0, border_color: '#FFFFFF' }
      : { crop: [0, 0, srcW, srcH], rect, radius, slot: 0, media: '', border: 0, border_color: '#FFFFFF' })
    needs = true
  } else if (f.layout === 'pip') {
    tiles.push(make(content, 0, radius))
    const pp = f.pip
    const pw = W * pp.size
    const ph = pp.shape === 'circle' ? pw : pw / pp.aspect
    const rad = pp.shape === 'circle' ? pw / 2 : pp.shape === 'rounded' ? pw * 0.16 : 0
    const t = make({ x: pp.x * W - pw / 2, y: pp.y * H - ph / 2, w: pw, h: ph }, 1, rad)
    t.border = pp.border * scale
    t.border_color = pp.border_color
    tiles.push(t)
  } else {
    rects(p, content, scale).forEach((r, i) => tiles.push(make(r, i, radius)))
  }
  const fps = p.export.fps === 'source' ? Math.max(24, Math.min(60, Math.round(p.source.fps || 30))) : Number(p.export.fps)
  return { width: W, height: H, scale, content, tiles, needs_background: needs, fps }
}

/** How many crop boxes / slots a layout uses. */
export const boxesFor = (layout: Layout) =>
  ({ solo: 1, split: 2, trio: 3, quad: 4, pip: 2, centered: 0 } as Record<Layout, number>)[layout]

// ----------------------------------------------------------------- timeline helpers (copy of schemas.ranges / to_output)

/** The source parts used, in play order: the pieces, or else the trim. */
export function ranges(p: Project): [number, number][] {
  const dur = p.source.duration
  const parts = p.pieces.length ? p.pieces : [p.trim]
  const out: [number, number][] = []
  for (const r of parts) {
    const a = Math.max(0, r.start)
    const b = Math.min(r.end || dur, dur || Infinity)
    if (b - a > 0.05) out.push([a, b])
  }
  return out.length ? out : [[0, dur]]
}

/** Source time → output (clip) time with pieces and speed (null = not in any used part). */
export function toOutput(p: Project, srcT: number): number | null {
  let acc = 0
  for (const [a, b] of ranges(p)) {
    if (srcT >= a && srcT < b) return (acc + srcT - a) / (p.speed || 1)
    acc += b - a
  }
  return null
}

/** Output (clip) time → source time (inverse of toOutput). */
export function toSource(p: Project, outT: number): number {
  let acc = 0
  const t = outT * (p.speed || 1)
  for (const [a, b] of ranges(p)) {
    if (t < acc + (b - a)) return a + (t - acc)
    acc += b - a
  }
  const last = ranges(p).at(-1)!
  return last[1]
}

/** Length of the main part of the export (all pieces, after the speed change). */
export const clipLength = (p: Project) => ranges(p).reduce((s, [a, b]) => s + b - a, 0) / (p.speed || 1)

// ----------------------------------------------------------------- small helpers

/** Same casing rules as the backend (services/studio/overlays.py apply_casing). */
export function applyCasing(text: string, casing: Casing): string {
  if (casing === 'upper') return text.toUpperCase()
  if (casing === 'lower') return text.toLowerCase()
  if (casing === 'title') return text.replace(/\b(\w)(\w*)/g, (_m, a: string, b: string) => a.toUpperCase() + b.toLowerCase())
  if (casing === 'camel') return text.replace(/\b(\w)/g, (m) => m.toUpperCase())
  if (casing === 'sentence') return text.toLowerCase().replace(/(^\s*|[.!?]\s+)(\w)/g, (_m, a: string, b: string) => a + b.toUpperCase())
  return text
}

/** Emoji-ish characters (same ranges as services/studio/emoji.py). */
export const EMOJI_RE = /([\u{1F000}-\u{1FAFF}☀-➿⬀-⯿⌀-⏿←-⇿][️‍\u{1F3FB}-\u{1F3FF}]*)/gu
/** Text without emoji (the subtitle renderer can't draw them; they become pictures). */
export const stripEmoji = (t: string) => t.replace(EMOJI_RE, ' ').replace(/\s+/g, ' ').trim()

/** Seconds → "m:ss.d" for the timeline. */
export function tc(sec: number): string {
  const s = Math.max(0, sec)
  const m = Math.floor(s / 60)
  return `${m}:${(s - m * 60).toFixed(1).padStart(4, '0')}`
}

/** A short random id for new text blocks / sounds. */
export const newId = () => Math.random().toString(36).slice(2, 10)
