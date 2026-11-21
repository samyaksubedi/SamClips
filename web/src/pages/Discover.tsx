// pages/Discover.tsx — Campaign Scout as a discover feed (campaigns you have NOT joined — joined ones live
// on the Campaigns page, like Content Rewards): a banner carousel of the 3 best campaigns,
// then one sideways-scrolling row per theme ("GTA 6 campaigns · 25 live, $94K left", Streamer clipping, Music, Brand & UGC).
// Data: GET /api/campaigns (scored 0–100, gambling hidden). "Scan now" queues a scan in the worker.
// With `creator` (Creator page → Campaigns tab) it's just that creator's cards.
import { ArrowDownUp, ArrowLeft, ArrowRight, RefreshCw, Search } from 'lucide-react'
import { useEffect, useMemo, useState } from 'react'
import { Link } from 'react-router'
import { toast } from 'sonner'
import { CampaignCard } from '@/components/campaign/CampaignCard'
import { CampaignImage, Chip, PlatformIcons, SiteMark, moneyLeft, payText } from '@/components/campaign/bits'
import { CreatorAvatar } from '@/components/CreatorAvatar'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Skeleton } from '@/components/ui/skeleton'
import { useCampaigns, useScanCampaigns } from '@/hooks/queries'
import type { Campaign } from '@/lib/api'
import { compact } from '@/lib/format'
import { cn } from '@/lib/utils'

/** Sort orders (same as Telegram /campaigns): label + compare function (unknown values last) */
const last = (v: number | null | undefined, dir: 1 | -1) => (v == null ? Infinity : dir * v)
const SORTS: Record<string, { label: string; cmp: (a: Campaign, b: Campaign) => number }> = {
  score: { label: 'Best fit', cmp: (a, b) => b.score - a.score },
  new: {
    label: 'Newest',
    cmp: (a, b) => Date.parse(b.launched_at ?? b.first_seen) - Date.parse(a.launched_at ?? a.first_seen),
  },
  quiet: { label: 'Fewest clippers', cmp: (a, b) => last(a.clippers, 1) - last(b.clippers, 1) },
  crowded: { label: 'Most clippers', cmp: (a, b) => last(a.clippers, -1) - last(b.clippers, -1) },
  budget: {
    label: 'Biggest budget / pool',
    cmp: (a, b) => last(a.pool_usd ?? a.budget_usd, -1) - last(b.pool_usd ?? b.budget_usd, -1),
  },
  left: { label: 'Most money left', cmp: (a, b) => moneyLeft(b) - moneyLeft(a) },
  pay: { label: 'Highest $ per 1K', cmp: (a, b) => last(a.rate_per_1k, -1) - last(b.rate_per_1k, -1) },
}
const SORT_KEY = 'samclips.campaigns.sort'

/** Responsive card grid */
const GRID = 'grid gap-4 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4'

/** Big banner carousel of the best campaigns (auto-advances every 7 s, arrows + dots) */
function Hero({ items }: { items: Campaign[] }) {
  const [i, setI] = useState(0)
  useEffect(() => {
    if (items.length < 2) return
    const t = setInterval(() => setI((x) => (x + 1) % items.length), 7000)
    return () => clearInterval(t)
  }, [items.length])
  const c = items[i % items.length]
  if (!c) return null
  return (
    <section className="relative h-[260px] overflow-hidden rounded-3xl md:h-[320px]">
      <CampaignImage c={c} />
      {/* Darken the bottom so the white text reads on any picture */}
      <div className="absolute inset-0 bg-gradient-to-t from-black/80 via-black/25 to-transparent" />
      <div className="absolute inset-x-0 bottom-0 flex flex-wrap items-end justify-between gap-4 p-5 md:p-7">
        <div className="min-w-0 text-white">
          <span className="mb-2 inline-flex items-center gap-1.5 rounded-full bg-white/15 px-2.5 py-1 text-xs font-medium backdrop-blur">
            <SiteMark name={c.site_name} className="size-4" /> {c.organizer || c.site_name}
          </span>
          <h2 className="line-clamp-2 max-w-2xl text-2xl font-semibold tracking-tight md:text-3xl">{c.title}</h2>
          <div className="mt-2 flex flex-wrap items-center gap-2 text-sm text-white/85">
            <span className="font-semibold text-white">{payText(c)}</span>
            {moneyLeft(c) > 0 && <span>· ${compact(moneyLeft(c))} left</span>}
            <PlatformIcons platforms={c.platforms} className="ml-1" />
          </div>
        </div>
        <Button asChild className="rounded-full bg-white/90 text-neutral-900 hover:bg-white">
          <Link to={`/campaigns/${c.id}`}>View campaign</Link>
        </Button>
      </div>
      {/* Dots + arrows */}
      {items.length > 1 && (
        <div className="absolute top-4 right-4 flex items-center gap-1.5 rounded-full bg-white/90 px-2 py-1.5">
          {items.map((x, k) => (
            <button
              key={x.id}
              aria-label={`Show campaign ${k + 1}`}
              onClick={() => setI(k)}
              className={cn('h-1.5 rounded-full transition-all', k === i ? 'w-5 bg-neutral-900' : 'w-1.5 bg-neutral-400')}
            />
          ))}
        </div>
      )}
    </section>
  )
}

// Feed themes, in order; each campaign goes in the first theme it matches
const THEMES: { key: string; title: string; test: (c: Campaign) => boolean }[] = [
  { key: 'gta', title: 'GTA 6 campaigns', test: (c) => /gta|grand theft/i.test([c.title, ...c.tags].join(' ')) },
  { key: 'stream', title: 'Streamer clipping', test: (c) => c.kind === 'clipping' },
  { key: 'music', title: 'Music campaigns', test: (c) => c.kind === 'music' },
  { key: 'brand', title: 'Brand & UGC', test: () => true },
]

/** "GTA 6 campaigns · 25 live, $94K left" + a row of cards (scrolls sideways, arrows on wide screens) */
function ThemeRow({ name, slug, items }: { name: string; slug: string | null; items: Campaign[] }) {
  const left = items.reduce((a, c) => a + moneyLeft(c), 0)
  const id = `row-${slug ?? name}`
  const scroll = (dir: number) => document.getElementById(id)?.scrollBy({ left: dir * 340, behavior: 'smooth' })
  return (
    <section className="grid gap-3">
      <div className="flex items-center gap-3">
        {slug && <CreatorAvatar name={name} src={`/avatars/${slug}.jpg`} className="size-9" />}
        <div className="min-w-0">
          <h2 className="truncate text-lg font-semibold tracking-tight">
            {slug ? <Link to={`/creators/${slug}`} className="hover:underline">{name}</Link> : name}
          </h2>
          <p className="text-muted-foreground text-sm">
            {items.length} live{left > 0 && `, $${compact(left)} left`}
          </p>
        </div>
        <div className="ml-auto hidden gap-1.5 md:flex">
          <Button size="icon" variant="secondary" className="size-8 rounded-full" onClick={() => scroll(-1)} aria-label="Scroll left"><ArrowLeft /></Button>
          <Button size="icon" variant="secondary" className="size-8 rounded-full" onClick={() => scroll(1)} aria-label="Scroll right"><ArrowRight /></Button>
        </div>
      </div>
      <div id={id} className="-mx-1 flex snap-x gap-4 overflow-x-auto px-1 pb-2 [scrollbar-width:none]">
        {items.map((c) => <CampaignCard key={c.id} c={c} className="w-[300px] shrink-0 snap-start" />)}
      </div>
    </section>
  )
}

/** Campaigns to discover (not joined); with `creator` all of that creator's (Creator page tab, no toolbar) */
export function DiscoverPage({ creator }: { creator?: string } = {}) {
  const { data: all, isLoading } = useCampaigns(creator)
  // Joined campaigns have their own page (/campaigns); the creator tab shows them all
  const data = useMemo(() => (creator ? all : all?.filter((c) => !c.joined)), [all, creator])
  const scan = useScanCampaigns()
  // Filters: site + free-text search over title / creator / tags
  const [site, setSite] = useState('all')
  const [q, setQ] = useState('')
  // Sort (remembered in this browser); anything but "Best fit" shows one sorted grid instead of theme rows
  const [sort, setSortState] = useState<string>(() => {
    try {
      return localStorage.getItem(SORT_KEY) ?? 'score'
    } catch {
      return 'score'
    }
  })
  const setSort = (v: string) => {
    setSortState(v)
    try {
      localStorage.setItem(SORT_KEY, v)
    } catch {
      /* private window — fine */
    }
  }

  const sites = useMemo(() => [...new Set((data ?? []).map((c) => c.site_name))].sort(), [data])
  const rows = useMemo(() => {
    const needle = q.trim().toLowerCase()
    const hits = (data ?? []).filter(
      (c) =>
        (site === 'all' || c.site_name === site) &&
        (!needle || [c.title, c.creator ?? '', c.organizer ?? '', ...c.tags].join(' ').toLowerCase().includes(needle)),
    )
    return [...hits].sort((SORTS[sort] ?? SORTS.score).cmp)
  }, [data, site, q, sort])
  const filtering = site !== 'all' || q.trim() !== '' || sort !== 'score'

  // Feed layout: one row per theme (rows keep the best-score-first order from the API)
  const groups = useMemo(() => {
    const by = new Map<string, Campaign[]>(THEMES.map((t) => [t.key, []]))
    for (const c of rows) by.get(THEMES.find((t) => t.test(c))!.key)!.push(c)
    return THEMES.map((t) => ({ ...t, items: by.get(t.key)! })).filter((g) => g.items.length)
  }, [rows])
  const hero = useMemo(() => (data ?? []).filter((c) => c.image && c.status === 'open').slice(0, 3), [data])

  async function scanNow() {
    try {
      await scan.mutateAsync()
      toast.success('Scan queued', { description: 'The worker opens the hub browser and reads all sites (a few minutes).' })
    } catch (err) {
      toast.error('Could not queue a scan', { description: String((err as Error).message) })
    }
  }

  // Creator page tab: plain grid
  if (creator) {
    return (
      <div className={GRID}>
        {rows.map((c) => <CampaignCard key={c.id} c={c} />)}
        {!isLoading && rows.length === 0 && <p className="text-muted-foreground col-span-full text-sm">No open campaigns for this creator right now.</p>}
      </div>
    )
  }

  return (
    <div className="mx-auto grid max-w-7xl gap-8 pt-2">
      {isLoading ? <Skeleton className="h-[320px] rounded-3xl" /> : !filtering && <Hero items={hero} />}

      {/* Toolbar: search, site pills, scan */}
      <div className="flex flex-wrap items-center gap-2">
        <div className="relative w-full max-w-xs">
          <Search className="text-muted-foreground pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2" />
          <Input className="bg-card rounded-full pl-9" placeholder="Search: gta, speed, kai…" value={q} onChange={(e) => setQ(e.target.value)} aria-label="Search campaigns" />
        </div>
        {['all', ...sites].map((s) => (
          <button
            key={s}
            onClick={() => setSite(s)}
            className={cn(
              'rounded-full border px-3 py-1.5 text-sm transition-colors',
              site === s ? 'bg-foreground text-background border-transparent' : 'bg-card hover:bg-muted',
            )}
          >
            {s === 'all' ? 'All sites' : s}
          </button>
        ))}
        <label className="bg-card hover:bg-muted ml-auto inline-flex items-center gap-1.5 rounded-full border px-3 py-1.5 text-sm">
          <ArrowDownUp className="text-muted-foreground size-3.5" />
          <span className="sr-only">Sort campaigns</span>
          <select className="cursor-pointer bg-transparent outline-none" value={sort} onChange={(e) => setSort(e.target.value)}>
            {Object.entries(SORTS).map(([k, s]) => (
              <option key={k} value={k}>{s.label}</option>
            ))}
          </select>
        </label>
        <Button size="sm" variant="secondary" className="rounded-full" onClick={scanNow} disabled={scan.isPending}>
          <RefreshCw /> Scan now
        </Button>
      </div>

      {isLoading ? (
        <div className={GRID}>{Array.from({ length: 8 }, (_, i) => <Skeleton key={i} className="h-64 rounded-2xl" />)}</div>
      ) : rows.length === 0 ? (
        <p className="text-muted-foreground py-10 text-center text-sm">
          {filtering ? 'Nothing matches that search.' : 'No campaigns yet — press “Scan now” (the hub browser must be logged in).'}
        </p>
      ) : filtering ? (
        <>
          <p className="text-muted-foreground -mb-4 text-sm">{rows.length} campaigns · {(SORTS[sort] ?? SORTS.score).label}</p>
          <div className={GRID}>{rows.map((c) => <CampaignCard key={c.id} c={c} />)}</div>
        </>
      ) : (
        <>
          {groups.map((g) => (
            <ThemeRow key={g.key} name={g.title} slug={null} items={g.items} />
          ))}
        </>
      )}

      <p className="text-muted-foreground flex flex-wrap items-center gap-2 text-xs">
        <Chip>Scanned every hour</Chip> Score = niche fit + type + pay after fees + budget left + freshness. Gambling is hidden.
      </p>
    </div>
  )
}
