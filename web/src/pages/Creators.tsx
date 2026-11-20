// pages/Creators.tsx — every creator we clip (or could clip), as cards. Click → /creators/<slug>.
// Two sections: "Your creators" (we have videos/clips of them) and "From campaigns" (creators with
// campaigns on the clipping sites but no videos yet — candidates to start clipping).
import { Search } from 'lucide-react'
import { useMemo, useState } from 'react'
import { Link } from 'react-router'
import { CreatorAvatar } from '@/components/CreatorAvatar'
import { Chip } from '@/components/campaign/bits'
import { Input } from '@/components/ui/input'
import { Skeleton } from '@/components/ui/skeleton'
import { useCreators } from '@/hooks/queries'
import type { Creator } from '@/lib/api'
import { PageHeader } from '@/components/PageHeader'

/** One number + its label, used in the card's stat row */
function Stat({ value, label }: { value: string | number; label: string }) {
  return (
    <div className="min-w-0">
      <div className="text-base font-semibold tabular-nums">{value}</div>
      <div className="text-muted-foreground truncate text-xs">{label}</div>
    </div>
  )
}

/** Creator card: banner (their best campaign's picture), round avatar overlapping it, stats, best pay */
function CreatorCard({ c }: { c: Creator }) {
  const banner = c.best_campaign?.image
  return (
    <Link to={`/creators/${c.slug}`} className="group focus-visible:ring-ring block min-w-0 rounded-2xl focus-visible:ring-2 focus-visible:outline-none">
      <article className="bg-card h-full overflow-hidden rounded-2xl border transition-shadow group-hover:shadow-lg group-hover:shadow-black/5">
        {/* Banner */}
        <div className="from-tint-orange to-tint-purple relative h-24 overflow-hidden bg-gradient-to-br">
          {banner && <img src={banner} alt="" loading="lazy" className="size-full object-cover opacity-90 transition-transform duration-300 group-hover:scale-[1.04]" />}
          {c.niche && <span className="absolute top-2.5 right-2.5 rounded-full bg-white/90 px-2 py-0.5 text-xs font-medium text-neutral-900">{c.niche}</span>}
        </div>
        <div className="grid gap-3 px-4 pb-4">
          {/* Avatar overlaps the banner */}
          <div className="-mt-7">
            <CreatorAvatar name={c.name} src={c.avatar} className="ring-card size-14 ring-4" />
            <h3 className="mt-1.5 truncate text-[15px] font-semibold">{c.name}</h3>
          </div>
          <div className="grid grid-cols-3 gap-2">
            <Stat value={c.clips} label="clips" />
            <Stat value={c.approval_rate === null ? '—' : `${Math.round(c.approval_rate * 100)}%`} label="approved" />
            <Stat value={c.campaigns} label="campaigns" />
          </div>
          {/* Best open campaign for this creator */}
          {c.best_campaign ? (
            <div className="flex min-w-0 items-center gap-2">
              {c.best_campaign.pay && <Chip tone={c.best_campaign.pay.includes('pool') ? 'purple' : 'green'}>{c.best_campaign.pay}</Chip>}
              <span className="text-muted-foreground truncate text-xs">{c.best_campaign.title}</span>
            </div>
          ) : (
            <span className="text-muted-foreground text-xs">No open campaign right now</span>
          )}
        </div>
      </article>
    </Link>
  )
}

export function CreatorsPage() {
  const { data, isLoading } = useCreators()
  const [q, setQ] = useState('')

  // Search over name + aliases, then split into the two sections
  const [mine, others] = useMemo(() => {
    const needle = q.trim().toLowerCase()
    const hit = (c: Creator) => !needle || [c.name, ...c.aliases].join(' ').toLowerCase().includes(needle)
    const list = (data ?? []).filter(hit)
    return [list.filter((c) => c.mine), list.filter((c) => !c.mine)]
  }, [data, q])

  return (
    <div className="mx-auto grid max-w-7xl gap-8">
      <PageHeader title="Creators" description="Everyone you clip, and creators with open campaigns you could start clipping." />
      <div className="relative -mt-3 max-w-xs">
        <Search className="text-muted-foreground pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2" />
        <Input className="bg-card rounded-full pl-9" placeholder="Search creators" value={q} onChange={(e) => setQ(e.target.value)} aria-label="Search creators" />
      </div>

      {isLoading ? (
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
          {Array.from({ length: 4 }, (_, i) => <Skeleton key={i} className="h-56 rounded-2xl" />)}
        </div>
      ) : (
        <>
          <section className="grid gap-3">
            <div><h2 className="text-lg font-semibold tracking-tight">Your creators</h2><p className="text-muted-foreground text-sm">{mine.length} you clip</p></div>
            {mine.length ? (
              <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
                {mine.map((c) => <CreatorCard key={c.slug} c={c} />)}
              </div>
            ) : (
              <p className="text-muted-foreground text-sm">No creators yet — add a video or live channel with a creator style.</p>
            )}
          </section>

          <section className="grid gap-3">
            <div>
              <h2 className="text-lg font-semibold tracking-tight">From campaigns</h2>
              <p className="text-muted-foreground text-sm">{others.length} creators with open campaigns you don't clip yet</p>
            </div>
            <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
              {others.map((c) => <CreatorCard key={c.slug} c={c} />)}
            </div>
          </section>
        </>
      )}
    </div>
  )
}
