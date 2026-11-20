// components/campaign/bits.tsx — small shared pieces of the campaign UI:
// Chip (rounded info pill), PlatformIcons (Instagram/TikTok/YouTube/X glyphs), SiteMark (site initial),
// CampaignImage (card picture with a gradient fallback), and money helpers (pay text, $ left).
import type { ReactNode } from 'react'
import type { Campaign } from '@/lib/api'
import { compact } from '@/lib/format'
import { cn } from '@/lib/utils'

/** Rounded info pill: "Accepting clips", "$10K pool", "Streamer" … `tone` tints it. */
export function Chip({ children, tone, className }: { children: ReactNode; tone?: 'orange' | 'purple' | 'blue' | 'green'; className?: string }) {
  const tones = {
    orange: 'bg-tint-orange text-tint-orange-fg',
    purple: 'bg-tint-purple text-tint-purple-fg',
    blue: 'bg-tint-blue text-tint-blue-fg',
    green: 'bg-tint-green text-tint-green-fg',
  }
  return (
    <span className={cn('inline-flex items-center gap-1.5 rounded-full px-2.5 py-1 text-xs font-medium whitespace-nowrap [&_svg]:size-3.5', tone ? tones[tone] : 'bg-secondary text-foreground', className)}>
      {children}
    </span>
  )
}

// Brand glyphs as simple 24×24 paths (lucide has no brand icons)
const GLYPHS: Record<string, ReactNode> = {
  youtube: (
    <path d="M23.5 6.2a3 3 0 0 0-2.1-2.1C19.5 3.6 12 3.6 12 3.6s-7.5 0-9.4.5A3 3 0 0 0 .5 6.2 31 31 0 0 0 0 12a31 31 0 0 0 .5 5.8 3 3 0 0 0 2.1 2.1c1.9.5 9.4.5 9.4.5s7.5 0 9.4-.5a3 3 0 0 0 2.1-2.1A31 31 0 0 0 24 12a31 31 0 0 0-.5-5.8zM9.6 15.6V8.4l6.2 3.6-6.2 3.6z" />
  ),
  tiktok: (
    <path d="M19.6 6.7a4.8 4.8 0 0 1-3.8-4.2V2h-3.4v13.7a2.9 2.9 0 0 1-5.2 1.7 2.9 2.9 0 0 1 3.2-4.4V9.5a6.3 6.3 0 0 0-5.4 10.7 6.3 6.3 0 0 0 10.8-4.4V8.9a8.2 8.2 0 0 0 4.8 1.5V7a4.8 4.8 0 0 1-1-.3z" />
  ),
  x: <path d="M18.9 2H22l-7.6 8.7L23 22h-6.8l-5.3-6.9L4.8 22H1.7l8.1-9.3L1 2h7l4.8 6.3L18.9 2zm-1.2 18h1.7L6.4 3.9H4.6L17.7 20z" />,
  instagram: (
    <>
      <rect x="2.5" y="2.5" width="19" height="19" rx="5.5" fill="none" stroke="currentColor" strokeWidth="2.2" />
      <circle cx="12" cy="12" r="4.3" fill="none" stroke="currentColor" strokeWidth="2.2" />
      <circle cx="17.6" cy="6.4" r="1.3" />
    </>
  ),
}

/** Normalise the site's platform names ("YouTube Shorts", "Twitter") to our glyph keys */
function platformKey(p: string): string | null {
  const s = p.toLowerCase()
  if (s.includes('insta')) return 'instagram'
  if (s.includes('tik')) return 'tiktok'
  if (s.includes('you')) return 'youtube'
  if (s === 'x' || s.includes('twitter')) return 'x'
  return null
}

/** Row of platform glyphs (unknown names are skipped, duplicates merged) */
export function PlatformIcons({ platforms, className }: { platforms: string[]; className?: string }) {
  const keys = [...new Set(platforms.map(platformKey).filter((k): k is string => !!k))]
  if (!keys.length) return null
  return (
    <span className={cn('inline-flex items-center gap-1.5', className)}>
      {keys.map((k) => (
        <svg key={k} viewBox="0 0 24 24" className="size-3.5 fill-current" role="img" aria-label={k}>
          {GLYPHS[k]}
        </svg>
      ))}
    </span>
  )
}

/** Tiny coloured square with the site's first letter (stands in for the organiser logo) */
export function SiteMark({ name, className }: { name: string; className?: string }) {
  const tints = ['bg-tint-orange text-tint-orange-fg', 'bg-tint-purple text-tint-purple-fg', 'bg-tint-blue text-tint-blue-fg', 'bg-tint-green text-tint-green-fg']
  const pick = tints[[...name].reduce((a, ch) => a + ch.charCodeAt(0), 0) % tints.length]
  return <span className={cn('grid size-5 shrink-0 place-items-center rounded-md text-[10px] font-bold', pick, className)}>{name[0]?.toUpperCase()}</span>
}

/** The campaign's card picture, or a soft orange→purple gradient with the title when there's none */
export function CampaignImage({ c, className }: { c: Pick<Campaign, 'image' | 'title'>; className?: string }) {
  if (c.image) return <img src={c.image} alt="" loading="lazy" className={cn('bg-muted size-full object-cover', className)} />
  return (
    <div className={cn('from-tint-orange to-tint-purple grid size-full place-items-center bg-gradient-to-br p-4 text-center', className)}>
      <span className="text-tint-orange-fg line-clamp-2 text-lg font-bold">{c.title}</span>
    </div>
  )
}

/** Headline pay: "$10K pool", "$2/1K" or "—" */
export function payText(c: Campaign) {
  if (c.pay_model === 'pool' && c.pool_usd) return `$${compact(c.pool_usd)} pool`
  if (c.rate_per_1k) return `$${c.rate_per_1k}/1K`
  return c.pay_model === 'per_post' ? 'Per post' : '—'
}

/** Money still available: budget − spent, or the whole pool */
export function moneyLeft(c: Campaign) {
  if (c.budget_usd) return Math.max(0, c.budget_usd - (c.spent_usd ?? 0))
  return c.pool_usd ?? 0
}
