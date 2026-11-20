// pages/Creators.tsx — every creator we clip (or could clip), as cards. Click → /creators/<slug>.
// Two sections: "Your creators" (we have videos/clips of them) and "From campaigns" (creators with
// campaigns on the clipping sites but no videos yet — candidates to start clipping).
import { Search } from 'lucide-react'
import { useMemo, useState } from 'react'
import { Link } from 'react-router'
import { Badge } from '@/components/ui/badge'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Skeleton } from '@/components/ui/skeleton'
import { useCreators } from '@/hooks/queries'
import type { Creator } from '@/lib/api'

/** Initials avatar ("Kai Cenat" → "KC") */
function Avatar({ name }: { name: string }) {
  const initials = name
    .split(/\s+/)
    .map((w) => w[0])
    .join('')
    .slice(0, 2)
    .toUpperCase()
  return (
    <div className="bg-muted text-muted-foreground grid size-10 shrink-0 place-items-center rounded-full text-sm font-semibold">
      {initials}
    </div>
  )
}

/** One number + its label, used in the card's stat row */
function Stat({ value, label }: { value: string | number; label: string }) {
  return (
    <div className="min-w-0">
      <div className="text-lg font-semibold tabular-nums">{value}</div>
      <div className="text-muted-foreground truncate text-xs">{label}</div>
    </div>
  )
}

function CreatorCard({ c }: { c: Creator }) {
  return (
    <Link to={`/creators/${c.slug}`} className="focus-visible:ring-ring block min-w-0 rounded-xl focus-visible:ring-2 focus-visible:outline-none">
      <Card className="hover:border-foreground/20 h-full min-w-0 gap-3 overflow-hidden transition-colors">
        <CardHeader className="flex flex-row items-center gap-3">
          <Avatar name={c.name} />
          <div className="min-w-0">
            <CardTitle className="truncate text-base">{c.name}</CardTitle>
            {c.niche && <Badge variant="secondary" className="mt-1">{c.niche}</Badge>}
          </div>
        </CardHeader>
        <CardContent className="grid min-w-0 gap-3">
          <div className="grid grid-cols-3 gap-2">
            <Stat value={c.clips} label="clips" />
            <Stat value={c.approval_rate === null ? '—' : `${Math.round(c.approval_rate * 100)}%`} label="approved" />
            <Stat value={c.campaigns} label="campaigns" />
          </div>
          {/* Best open campaign for this creator */}
          {c.best_campaign ? (
            <div className="bg-muted/50 min-w-0 rounded-md px-3 py-2 text-sm">
              <div className="truncate font-medium">{c.best_campaign.pay || 'Campaign'}</div>
              <div className="text-muted-foreground truncate text-xs">{c.best_campaign.title}</div>
            </div>
          ) : (
            <div className="text-muted-foreground px-1 text-xs">No open campaign right now</div>
          )}
        </CardContent>
      </Card>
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
    <div className="mx-auto grid max-w-7xl gap-6">
      <div className="relative max-w-xs">
        <Search className="text-muted-foreground pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2" />
        <Input className="pl-9" placeholder="Search creators" value={q} onChange={(e) => setQ(e.target.value)} aria-label="Search creators" />
      </div>

      {isLoading ? (
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
          {Array.from({ length: 4 }, (_, i) => <Skeleton key={i} className="h-48" />)}
        </div>
      ) : (
        <>
          <section className="grid gap-3">
            <h2 className="text-sm font-medium">Your creators <span className="text-muted-foreground">· {mine.length}</span></h2>
            {mine.length ? (
              <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
                {mine.map((c) => <CreatorCard key={c.slug} c={c} />)}
              </div>
            ) : (
              <p className="text-muted-foreground text-sm">No creators yet — add a video or live channel with a creator style.</p>
            )}
          </section>

          <section className="grid gap-3">
            <h2 className="text-sm font-medium">
              From campaigns <span className="text-muted-foreground">· {others.length} · creators with open campaigns you don't clip yet</span>
            </h2>
            <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
              {others.map((c) => <CreatorCard key={c.slug} c={c} />)}
            </div>
          </section>
        </>
      )}
    </div>
  )
}
