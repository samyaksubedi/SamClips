// pages/Campaigns.tsx — the campaigns you JOINED (like Content Rewards' own "Campaigns" page; everything
// else is on Discover). One wide card each: picture, pay + budget, required tags, warnings (rules we
// can't follow, platforms we can't post to), the campaign's progress (videos → clips → posts →
// submissions → views) and its actions: Make clips · Read rules again · Open on the site.
// Data: GET /api/campaigns/mine (refreshes every few seconds while the worker is busy).
import { AlertTriangle, ArrowRight, Clapperboard, Compass, ExternalLink, FileText, Loader2, Target } from 'lucide-react'
import type { ReactNode } from 'react'
import { Link } from 'react-router'
import { toast } from 'sonner'
import { CampaignImage, Chip, PlatformIcons, SiteMark, moneyLeft, payText } from '@/components/campaign/bits'
import { LeaveButton } from '@/components/campaign/LeaveButton'
import { Button } from '@/components/ui/button'
import { Skeleton } from '@/components/ui/skeleton'
import { useCampaignAction, useMyCampaigns } from '@/hooks/queries'
import type { MyCampaign } from '@/lib/api'
import { ago, compact } from '@/lib/format'
import { cn } from '@/lib/utils'

const ACTION_TEXT = {
  rules: 'Reading the rules again — about 1–2 minutes',
  clips: 'Getting the footage — clip previews arrive on Telegram',
} as const

/** One number in the progress strip ("3 · Clips waiting"); `tone` highlights what needs you */
function Step({ value, label, tone }: { value: number; label: string; tone?: 'orange' | 'green' }) {
  return (
    <div className="min-w-0 px-3 py-2.5">
      <div
        className={cn(
          'text-lg font-semibold tabular-nums',
          tone === 'orange' && value > 0 && 'text-tint-orange-fg',
          tone === 'green' && value > 0 && 'text-tint-green-fg',
        )}
      >
        {compact(value)}
      </div>
      <div className="text-muted-foreground truncate text-xs">{label}</div>
    </div>
  )
}

/** A yellow warning line under the title (blockers, platforms we can't post to) */
function Warning({ children }: { children: ReactNode }) {
  return (
    <p className="bg-tint-orange text-tint-orange-fg flex items-start gap-2 rounded-xl px-3 py-2 text-xs">
      <AlertTriangle className="mt-0.5 size-3.5 shrink-0" /> <span>{children}</span>
    </p>
  )
}

/** One joined campaign: picture left (top on phones), details + progress + actions right */
function JoinedCard({ c }: { c: MyCampaign }) {
  const act = useCampaignAction()
  const p = c.progress
  const spentPct = c.budget_usd ? Math.min(100, ((c.spent_usd ?? 0) / c.budget_usd) * 100) : null
  const busy = p.videos_working > 0

  function run(action: 'rules' | 'clips') {
    act.mutate(
      { id: c.id, action },
      { onSuccess: () => toast.info(ACTION_TEXT[action], { description: c.title }), onError: (e) => toast.error(String(e.message)) },
    )
  }

  return (
    <article className="bg-card overflow-hidden rounded-2xl border">
      <div className="grid md:grid-cols-[300px_1fr]">
        {/* Picture — always the whole 16:9 banner (stretching it to the card's height cut the text off) */}
        <div className="md:p-4 md:pr-0">
          <Link to={`/campaigns/${c.id}`} className="relative block aspect-[16/9] overflow-hidden md:rounded-xl">
            <CampaignImage c={c} className="transition-transform duration-300 hover:scale-[1.03]" />
            {c.status !== 'open' && (
              <span className="absolute top-2.5 left-2.5 rounded-full bg-black/70 px-2 py-0.5 text-xs font-medium text-white capitalize">
                {c.status}
              </span>
            )}
          </Link>
        </div>

        {/* Details */}
        <div className="grid min-w-0 gap-3 p-4">
          <div className="text-muted-foreground flex min-w-0 items-center gap-2 text-xs">
            <SiteMark name={c.site_name} />
            <span className="truncate">
              {c.organizer || c.site_name} · joined {ago(c.joined_at)}
            </span>
            <PlatformIcons platforms={c.platforms} className="text-foreground/70 ml-auto shrink-0" />
          </div>
          <Link to={`/campaigns/${c.id}`} className="hover:underline">
            <h2 className="line-clamp-2 text-lg font-semibold tracking-tight">{c.title}</h2>
          </Link>

          {/* Pay, money left, deadline, tags */}
          <div className="flex flex-wrap items-center gap-1.5">
            <Chip tone={c.pay_model === 'pool' ? 'purple' : 'green'}>{payText(c)}</Chip>
            {moneyLeft(c) > 0 && <Chip>${compact(moneyLeft(c))} left</Chip>}
            {c.min_views_per_clip ? <Chip>{compact(c.min_views_per_clip)} views / clip to count</Chip> : null}
            {/* A date → "Ends 2026-12-21"; a sentence ("Campaign ends when the marathon ends") as written */}
            {c.deadline && <Chip>{/^\d/.test(c.deadline) ? `Ends ${c.deadline}` : c.deadline}</Chip>}
            {c.required_tags.map((t) => (
              <Chip key={t} tone="blue">{t}</Chip>
            ))}
            {!c.has_rules && <Chip tone="orange">Rules not read yet</Chip>}
          </div>

          {/* Budget used */}
          {spentPct !== null && (
            <div className="grid gap-1">
              <div className="bg-muted h-1.5 overflow-hidden rounded-full">
                <div className="bg-primary h-full rounded-full" style={{ width: `${spentPct}%` }} />
              </div>
              <span className="text-muted-foreground text-xs tabular-nums">
                ${compact(c.spent_usd ?? 0)} of ${compact(c.budget_usd ?? 0)} paid out ({Math.round(spentPct)}%)
              </span>
            </div>
          )}

          {/* Warnings */}
          {!c.usable && (
            <Warning>
              Only accepts posts on {c.platforms.join(', ')} — SamClips posts to YouTube, Instagram and TikTok, so it won't make clips for it.
            </Warning>
          )}
          {c.blockers.filter((b) => c.usable || !/only accepts/i.test(b)).map((b) => (
            <Warning key={b}>Can't do by itself: {b}</Warning>
          ))}

          {/* Progress: videos → clips → posts → submissions → views */}
          <div className="bg-muted/50 grid grid-cols-3 rounded-xl sm:grid-cols-6 sm:divide-x">
            <Step value={p.videos} label={busy ? `Videos · ${p.videos_working} working` : 'Videos'} />
            <Step value={p.clips_waiting} label="Clips to review" tone="orange" />
            <Step value={p.clips_approved} label="Approved" />
            <Step value={p.posts_scheduled} label="Scheduled" />
            <Step value={p.posts_live} label="Posted" tone="green" />
            <Step value={p.views} label="Views" />
          </div>
          {(p.submitted > 0 || p.submit_by_hand > 0) && (
            <p className="text-muted-foreground text-xs">
              {p.submitted} submitted automatically
              {p.submit_by_hand > 0 && <span className="text-tint-orange-fg"> · {p.submit_by_hand} to submit by hand (see Telegram)</span>}
            </p>
          )}

          {/* Actions */}
          <div className="flex flex-wrap items-center gap-2">
            <Button
              className="rounded-full"
              onClick={() => run('clips')}
              disabled={act.isPending || !c.has_rules || !c.usable}
              title={!c.has_rules ? 'Read the rules first' : !c.usable ? "None of our platforms is accepted" : ''}
            >
              {busy ? <Loader2 className="animate-spin" /> : <Clapperboard />} {busy ? 'Making clips…' : 'Make clips'}
            </Button>
            <Button variant="secondary" className="rounded-full" onClick={() => run('rules')} disabled={act.isPending}>
              <FileText /> Read rules again
            </Button>
            {c.url && (
              <Button asChild variant="ghost" className="rounded-full">
                <a href={c.url} target="_blank" rel="noreferrer">
                  <ExternalLink /> Open on {c.site_name}
                </a>
              </Button>
            )}
            <LeaveButton id={c.id} title={c.title} />
            <Button asChild variant="ghost" className="ml-auto rounded-full">
              <Link to={`/campaigns/${c.id}`}>
                Details <ArrowRight />
              </Link>
            </Button>
          </div>
        </div>
      </div>
    </article>
  )
}

export function CampaignsPage() {
  const { data, isLoading } = useMyCampaigns()
  const live = (data ?? []).filter((c) => c.status !== 'gone' && c.status !== 'ended')
  const over = (data ?? []).filter((c) => c.status === 'gone' || c.status === 'ended')

  return (
    <div className="mx-auto grid max-w-5xl gap-5 pt-2">
      {/* Header */}
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight">Your campaigns</h1>
          <p className="text-muted-foreground text-sm">
            {data ? `${live.length} joined` : 'Loading…'} · Make clips here; new ones are on Discover.
          </p>
        </div>
        <Button asChild variant="secondary" className="rounded-full">
          <Link to="/discover">
            <Compass /> Discover campaigns
          </Link>
        </Button>
      </div>

      {isLoading ? (
        Array.from({ length: 3 }, (_, i) => <Skeleton key={i} className="h-56 rounded-2xl" />)
      ) : live.length === 0 && over.length === 0 ? (
        <div className="bg-card grid place-items-center gap-3 rounded-2xl border px-6 py-14 text-center">
          <Target className="text-muted-foreground size-8" />
          <p className="font-medium">No campaigns joined yet</p>
          <p className="text-muted-foreground max-w-sm text-sm">Find one on Discover and tap Join — its rules are read right after, then you can make clips for it.</p>
          <Button asChild className="rounded-full">
            <Link to="/discover">
              <Compass /> Go to Discover
            </Link>
          </Button>
        </div>
      ) : (
        <>
          {live.map((c) => <JoinedCard key={c.id} c={c} />)}
          {over.length > 0 && (
            <>
              <h2 className="text-muted-foreground mt-4 text-sm font-medium">Ended</h2>
              {over.map((c) => <JoinedCard key={c.id} c={c} />)}
            </>
          )}
        </>
      )}
    </div>
  )
}
