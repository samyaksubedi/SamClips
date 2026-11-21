// components/campaign/CampaignCard.tsx — a campaign as a discover-style card:
// big picture on top (joined / score badges), then site · age · platforms, title, spent of budget, pay chips.
// Click → /campaigns/<id>.
import { Check, Sparkles, Users } from 'lucide-react'
import { Link } from 'react-router'
import { CampaignImage, Chip, PlatformIcons, SiteMark, payText } from '@/components/campaign/bits'
import type { Campaign } from '@/lib/api'
import { ago, compact } from '@/lib/format'
import { cn } from '@/lib/utils'

export function CampaignCard({ c, className }: { c: Campaign; className?: string }) {
  return (
    <Link
      to={`/campaigns/${c.id}`}
      className={cn('group focus-visible:ring-ring block min-w-0 rounded-2xl focus-visible:ring-2 focus-visible:outline-none', className)}
    >
      <article className="bg-card h-full overflow-hidden rounded-2xl border transition-shadow group-hover:shadow-lg group-hover:shadow-black/5">
        {/* Picture + badges */}
        <div className="relative aspect-[16/9] overflow-hidden">
          <CampaignImage c={c} className="transition-transform duration-300 group-hover:scale-[1.03]" />
          {c.joined && (
            <span className="bg-primary text-primary-foreground absolute top-2.5 left-2.5 inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-xs font-medium">
              <Check className="size-3" /> Joined
            </span>
          )}
          <span
            className="absolute top-2.5 right-2.5 inline-flex items-center gap-1 rounded-full bg-white/90 px-2 py-0.5 text-xs font-semibold text-neutral-900 tabular-nums"
            title={c.score_why}
          >
            <Sparkles className="size-3 text-[#f26b1d]" /> {Math.round(c.score)}
          </span>
        </div>

        {/* Text */}
        <div className="grid gap-2 p-3.5">
          <div className="text-muted-foreground flex min-w-0 items-center gap-2 text-xs">
            <SiteMark name={c.site_name} />
            <span className="truncate">
              {c.organizer || c.site_name} · {c.age_text ?? ago(c.first_seen)}
            </span>
            <PlatformIcons platforms={c.platforms} className="text-foreground/70 ml-auto shrink-0" />
          </div>
          <h3 className="truncate text-[15px] font-semibold" title={c.title}>
            {c.title}
          </h3>
          <div className="flex flex-wrap items-center gap-1.5">
            {c.budget_usd ? (
              <span className="text-muted-foreground mr-1 text-xs tabular-nums">
                ${compact(c.spent_usd ?? 0)} / ${compact(c.budget_usd)}
              </span>
            ) : null}
            <Chip tone={c.pay_model === 'pool' ? 'purple' : 'green'}>{payText(c)}</Chip>
            {c.clippers != null && (
              <span className="text-muted-foreground inline-flex items-center gap-1 text-xs tabular-nums" title="Clippers who joined">
                <Users className="size-3.5" /> {compact(c.clippers)}
              </span>
            )}
            {c.status !== 'open' && <Chip>{c.status}</Chip>}
            {c.fee > 0 && <Chip>{Math.round(c.fee * 100)}% fee</Chip>}
          </div>
        </div>
      </article>
    </Link>
  )
}
