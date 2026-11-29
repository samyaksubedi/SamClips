// lib/studio.ts — types + API calls for the Studio editor (mirror services/studio/schemas.py and
// api/routes/studio.py), and a TypeScript copy of services/studio/geometry.py so dragging crop
// boxes updates the preview instantly (the backend uses the same maths for the export).

// ----------------------------------------------------------------- project types

export type CropBox = { x: number; y: number; w: number }
export type Gradient = { start: string; end: string; flow: 'vertical' | 'horizontal' | 'diagonal' | 'radial' }
export type Casing = 'as_is' | 'upper' | 'lower' | 'title' | 'camel' | 'sentence'
export type Stroke = { on: boolean; color: string; width: number }
export type Shadow = { on: boolean; color: string; x: number; y: number; blur: number; opacity: number }
export type Glow = { on: boolean; color: string; intensity: number; opacity: number }
export type Banner = { style: 'none' | 'full' | 'fitted' | 'per_line'; color: string; opacity: number; radius: number; pad_x: number; pad_y: number }
export type CardKind = 'none' | 'post' | 'comment' | 'podcast' | 'news' | 'quote' | 'terminal' | 'insight' | 'notification'
export type Animation = 'pop_in' | 'pop_in_full' | 'one_by_one' | 'build_up' | 'highlight' | 'static'

export type Project = {
  id: string
  name: string
  created_at: string
  updated_at: string
  source: { path: string; name: string; width: number; height: number; duration: number; fps: number; has_audio: boolean; source_id: number | null }
  trim: { start: number; end: number }
  speed: number
  framing: {
    aspect: '9:16' | '1:1' | '4:5' | '16:9' | '4:3'
    layout: 'solo' | 'split' | 'trio' | 'centered'
    crops: CropBox[]
    split_ratio: number
    scale: number
    pos_x: number
    pos_y: number
  }
  backdrop: { kind: 'blur' | 'color' | 'gradient' | 'image' | 'black'; blur: number; dim: number; color: string; gradient: Gradient; image: string; image_blur: number; image_dim: number }
  frame: { radius: number; padding: number }
  headline: {
    text: string; font: string; size: number; color: string; bold: boolean; casing: Casing
    align: 'left' | 'center' | 'right'; y_pct: number; width_pct: number; line_spacing: number
    stroke: Stroke; shadow: Shadow; banner: Banner; start: number; end: number | null
  }
  captions: {
    source: 'auto' | 'srt' | 'none'; srt: string; language: string | null; font: string; size: number
    color: string; highlight: string; casing: Casing; spacing: number; max_words: number; animation: Animation
    y_pct: number; stroke: Stroke; shadow: Shadow; glow: Glow; banner: Banner; censor: boolean
  }
  card: { kind: CardKind; theme: 'light' | 'dark'; name: string; handle: string; avatar: string; verified: boolean; text: string; secondary: string; accent: string }
  watermark: {
    on: boolean; platform: string; handle: string; image: string; size: number; opacity: number; x_pct: number; y_pct: number
    second_on: boolean; second_text: string; second_x_pct: number; second_y_pct: number
  }
  music: { file: string; volume: number; offset: number; duck: boolean; rise_into_outro: boolean; peak_volume: number; rise_sec: number }
  outro: { on: boolean; kind: 'template' | 'file'; file: string; duration: number; text: string; bg: string; text_color: string; logo: string; logo_radius: number; anim_sec: number }
  export: { resolution: '720' | '1080' | '1440' | '2160' | 'source'; encoder: 'auto' | 'nvenc' | 'cpu'; folder: string; name: string }
}

export type ProjectSummary = {
  id: string; name: string; updated_at: string; source_name: string; source_missing: boolean
  duration: number; aspect: string; layout: string; exports: number
}
export type Rect = { x: number; y: number; w: number; h: number }
export type Tile = { crop: [number, number, number, number]; rect: Rect; radius: number }
export type Plan = { width: number; height: number; scale: number; content: Rect; tiles: Tile[]; needs_background: boolean }
export type Layers = Record<'background' | 'card_back' | 'card_over' | 'headline' | 'watermark' | 'mask0' | 'mask1' | 'mask2', string | null>
export type Preview = { plan: Plan; layers: Layers; headline_box: [number, number, number, number] | null }
export type Word = { text: string; start: number; end: number }
export type ExportJob = { project_id?: string; status: string; progress?: number; message?: string; output?: string; error?: string }
export type TemplateInfo = { key: string; name: string; category: string; description: string }
export type FontInfo = { family: string; url: string | null }
export type LibraryVideo = { id: number; title: string; duration: number | null; creator: string | null }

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

export const studio = {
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
  fonts: () => call<FontInfo[]>(`${base}/fonts`),
  library: () => call<LibraryVideo[]>(`${base}/library`),
  videoUrl: (id: string) => `${base}/projects/${id}/video`,
  filmstripUrl: (id: string) => `${base}/projects/${id}/filmstrip`,
  mediaUrl: (id: string, name: string) => `${base}/projects/${id}/media/${encodeURIComponent(name)}`,
  exportUrl: (id: string, output: string) => `${base}/projects/${id}/exports/${encodeURIComponent(output.split(/[\\/]/).pop() ?? '')}`,
}

// ----------------------------------------------------------------- geometry (copy of services/studio/geometry.py)

const ASPECTS: Record<string, [number, number]> = { '9:16': [9, 16], '1:1': [1, 1], '4:5': [4, 5], '16:9': [16, 9], '4:3': [4, 3] }
// Card kind → video window as fractions of the canvas (same numbers as CARD_WINDOWS in Python)
export const CARD_WINDOWS: Record<string, [number, number, number, number]> = {
  post: [0.06, 0.3, 0.88, 0.5], comment: [0, 0.36, 1, 0.64], podcast: [0, 0, 1, 0.8], news: [0, 0, 1, 0.78],
  quote: [0.08, 0.4, 0.84, 0.42], terminal: [0.06, 0.34, 0.88, 0.5], insight: [0.06, 0.24, 0.88, 0.56], notification: [0, 0, 1, 1],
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

/** Canvas, video area and tiles — the same plan the export uses. */
export function planFor(p: Project): Plan {
  const [W, H] = canvasSize(p)
  const scale = Math.min(W, H) / 1080
  const f = p.framing
  const srcW = p.source.width || 1920
  const srcH = p.source.height || 1080
  const radius = Math.round(p.frame.radius * scale)
  let content: Rect
  if (p.card.kind !== 'none') {
    const [fx, fy, fw, fh] = CARD_WINDOWS[p.card.kind]
    content = { x: fx * W, y: fy * H, w: fw * W, h: fh * H }
  } else {
    const pad = p.frame.padding ? even(p.frame.padding * scale) : 0
    content = { x: pad, y: pad, w: W - 2 * pad, h: H - 2 * pad }
  }
  let needs = p.card.kind !== 'none' || content.w < W || content.h < H
  const tiles: Tile[] = []
  if (f.layout === 'centered') {
    const tw = content.w * f.scale
    const th = (tw * srcH) / srcW
    const cx = content.x + f.pos_x * content.w
    const cy = content.y + f.pos_y * content.h
    tiles.push({ crop: [0, 0, srcW, srcH], rect: { x: cx - tw / 2, y: cy - th / 2, w: tw, h: th }, radius })
    needs = true
  } else {
    const heights =
      f.layout === 'solo' ? [content.h]
        : f.layout === 'split' ? [content.h * f.split_ratio, content.h * (1 - f.split_ratio)]
          : [content.h / 3, content.h / 3, content.h / 3]
    let y = content.y
    heights.forEach((h, i) => {
      const box = f.crops[i] ?? f.crops[f.crops.length - 1]
      const rect = { x: content.x, y, w: content.w, h }
      tiles.push({ crop: cropFor(box.x, box.y, box.w, srcW, srcH, rect.w / rect.h), rect, radius })
      y += h
    })
  }
  return { width: W, height: H, scale, content, tiles, needs_background: needs }
}

/** How many crop boxes a layout uses. */
export const boxesFor = (layout: Project['framing']['layout']) => (layout === 'solo' ? 1 : layout === 'split' ? 2 : layout === 'trio' ? 3 : 0)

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

/** Seconds → "m:ss.d" for the timeline. */
export function tc(sec: number): string {
  const s = Math.max(0, sec)
  const m = Math.floor(s / 60)
  return `${m}:${(s - m * 60).toFixed(1).padStart(4, '0')}`
}

/** Length of the trimmed part after the speed change (what the export's main part lasts). */
export const clipLength = (p: Project) => ((p.trim.end || p.source.duration) - p.trim.start) / (p.speed || 1)
