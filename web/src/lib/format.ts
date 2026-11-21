// lib/format.ts — small display helpers shared by pages and charts.

/** 12900 → "12.9K" (compact numbers for tiles and axes). */
export const compact = (n: number) =>
  new Intl.NumberFormat('en', { notation: 'compact', maximumFractionDigits: 1 }).format(n)

/** 1284 → "1,284". */
export const full = (n: number) => new Intl.NumberFormat('en').format(n)

/** 95.4 → "1:35" (clip lengths). */
export function duration(seconds: number | null | undefined): string {
  if (seconds == null) return '–'
  const s = Math.round(seconds)
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`
}

/** ISO date → "Nov 19" (chart axis). */
export const shortDay = (iso: string) =>
  new Date(iso + 'T00:00:00').toLocaleDateString('en', { month: 'short', day: 'numeric' })

/** Backend timestamps are UTC, sometimes without a zone suffix → a Date. */
const parseUtc = (iso: string) => new Date(iso.endsWith('Z') || iso.includes('+') ? iso : iso + 'Z')

/** ISO timestamp → "Sat 1:05 PM" in the viewer's time zone (12-hour clock everywhere). */
export const dayTime = (iso: string) =>
  parseUtc(iso).toLocaleString('en-US', { weekday: 'short', hour: 'numeric', minute: '2-digit', hour12: true })

/** ISO timestamp → "1:05 PM". */
export const clockTime = (iso: string) =>
  parseUtc(iso).toLocaleTimeString('en-US', { hour: 'numeric', minute: '2-digit', hour12: true })

/** ISO timestamp → "5 min ago" style relative time. */
export function ago(iso: string): string {
  // Timestamps from the backend are UTC without a zone suffix
  const then = parseUtc(iso).getTime()
  const sec = Math.max(0, (Date.now() - then) / 1000)
  if (sec < 60) return 'just now'
  if (sec < 3600) return `${Math.floor(sec / 60)} min ago`
  if (sec < 86400) return `${Math.floor(sec / 3600)} h ago`
  return `${Math.floor(sec / 86400)} d ago`
}

/** Pipeline status → friendly words. */
export const statusLabel = (s: string) => s.replaceAll('_', ' ')

/** Layout id → human name (same order everywhere so colours follow the layout, not its rank). */
export const LAYOUTS: Record<string, string> = {
  facecam_split: 'Facecam + gameplay',
  face_track: 'Face tracking',
  fit_blur: 'Full frame on blur',
  dual: 'Two people',
  center_crop: 'Centre crop',
}
