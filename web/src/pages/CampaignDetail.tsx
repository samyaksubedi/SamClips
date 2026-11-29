// pages/CampaignDetail.tsx — one campaign (/campaigns/<id>): hero banner with title + summary,
// info chips, the orange main action (Join → Make clips), then pay, fit, rules, Do / Don't and footage
// in cards. Actions run as worker jobs in the hub bot browser (same as the Telegram buttons).
import { ArrowLeft, Ban, CalendarDays, Check, Clapperboard, ExternalLink, Eye, FileText, LogIn, Paperclip, Sparkles, Users, Video, X } from 'lucide-react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import type { ReactNode } from 'react'
import { Link, useNavigate, useParams } from 'react-router'
import { toast } from 'sonner'
import { CampaignImage, Chip, PlatformIcons, SiteMark, moneyLeft, payText } from '@/components/campaign/bits'
import { LeaveButton } from '@/components/campaign/LeaveButton'
import { Button } from '@/components/ui/button'
import { Skeleton } from '@/components/ui/skeleton'
import { useCampaign, useCampaignAction } from '@/hooks/queries'
import { api } from '@/lib/api'
import { ago, compact } from '@/lib/format'
import { cn } from '@/lib/utils'

const ACTION_TEXT = {
  rules: 'Reading the rules — about 1–2 minutes',
  join: 'Joining on the site — the rules are read again after',
  clips: 'Getting the footage — clip previews arrive on Telegram',
  leave: 'Leaving the campaign — a confirmation arrives on Telegram',
} as const

/** White rounded card with a small header row (icon + title, optional right side) */
function Box({ icon, title, right, children, className }: { icon?: ReactNode; title: string; right?: ReactNode; children: ReactNode; className?: string }) {
  return (
    <section className={cn('bg-card overflow-hidden rounded-2xl border', className)}>
      <header className="flex items-center gap-2 border-b px-5 py-3.5 text-[15px] font-medium [&_svg]:size-4">
        {icon}
        {title}
        {right && <span className="ml-auto text-sm font-normal">{right}</span>}
      </header>
      <div className="px-5 py-4 text-sm">{children}</div>
    </section>
  )
}

/**
 * Pin the campaign to channels (PLAN scaling C). Nothing ticked = automatic: the channel whose niche
 * fits, the one with the most room today. One clip always goes to ONE channel.
 */
function ChannelPicker({ id }: { id: number }) {
  const qc = useQueryClient()
  const { data } = useQuery({ queryKey: ['campaign-channels', id], queryFn: () => api.campaignChannels(id) })
  const save = useMutation({
    mutationFn: (slugs: string[]) => api.setCampaignChannels(id, slugs),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['campaign-channels', id] }),
    onError: (e) => toast.error(String(e)),
  })
  if (!data || data.channels.length < 2) return null
  const toggle = (slug: string, on: boolean) =>
    save.mutate(on ? [...data.pinned, slug] : data.pinned.filter((s) => s !== slug))
  return (
    <div className="flex flex-wrap items-center gap-3 text-sm">
      <span className="text-muted-foreground">Post on:</span>
      {data.channels.map((ch) => (
        <label key={ch.slug} className="inline-flex items-center gap-1.5">
          <input type="checkbox" checked={data.pinned.includes(ch.slug)} disabled={save.isPending}
            onChange={(e) => toggle(ch.slug, e.target.checked)} />
          {ch.name}{ch.niche ? <span className="text-muted-foreground text-xs">({ch.niche})</span> : null}
        </label>
      ))}
      {!data.pinned.length && <span className="text-muted-foreground text-xs">automatic — the channel that fits, with the most room today</span>}
    </div>
  )
}

/** Labelled number in the pay card */
function Figure({ label, value }: { label: string; value: string }) {
  return (
    <div className="min-w-0">
      <div className="text-muted-foreground text-xs">{label}</div>
      <div className="mt-1 truncate text-lg font-semibold tabular-nums">{value}</div>
    </div>
  )
}

/** Bullet list with a tinted check / cross per line */
function Rules({ items, good }: { items: string[]; good: boolean }) {
  if (!items.length) return <p className="text-muted-foreground">Nothing listed.</p>
  return (
    <ul className="grid gap-2.5">
      {items.map((x) => (
        <li key={x} className="flex gap-2.5">
          <span className={cn('mt-0.5 grid size-5 shrink-0 place-items-center rounded-full', good ? 'bg-tint-green text-tint-green-fg' : 'bg-tint-orange text-tint-orange-fg')}>
            {good ? <Check className="size-3" /> : <X className="size-3" />}
          </span>
          <span>{x}</span>
        </li>
      ))}
    </ul>
  )
}

export function CampaignPage() {
  const id = Number(useParams().id)
  const navigate = useNavigate()
  const { data: c, isLoading, isError } = useCampaign(id)
  const act = useCampaignAction()

  function run(action: 'rules' | 'join' | 'clips' | 'leave') {
    act.mutate({ id, action }, { onSuccess: () => toast.info(ACTION_TEXT[action]), onError: (e) => toast.error(String(e.message)) })
  }

  if (isLoading) {
    return (
      <div className="mx-auto grid max-w-5xl gap-4 pt-2">
        <Skeleton className="h-[300px] rounded-3xl" />
        <Skeleton className="h-40 rounded-2xl" />
      </div>
    )
  }
  if (isError || !c) {
    return (
      <div className="text-muted-foreground mx-auto max-w-5xl py-16 text-center">
        Campaign not found. <Link to="/campaigns" className="text-foreground underline">Back to campaigns</Link>
      </div>
    )
  }

  const b = c.brief
  const spentPct = c.budget_usd ? Math.min(100, ((c.spent_usd ?? 0) / c.budget_usd) * 100) : null

  return (
    <div className="mx-auto grid max-w-5xl gap-5 pt-1">
      <Button variant="secondary" size="sm" className="w-fit rounded-full" onClick={() => navigate(-1)}>
        <ArrowLeft /> Back
      </Button>

      {/* Hero banner */}
      <section className="relative h-[280px] overflow-hidden rounded-3xl md:h-[320px]">
        <CampaignImage c={c} />
        <div className="absolute inset-0 bg-gradient-to-t from-black/80 via-black/30 to-black/5" />
        {c.url && (
          <Button asChild size="sm" className="absolute top-4 right-4 rounded-full bg-white/90 text-neutral-900 hover:bg-white">
            <a href={c.url} target="_blank" rel="noreferrer">
              Open on {c.site_name} <ExternalLink />
            </a>
          </Button>
        )}
        <div className="absolute inset-x-0 bottom-0 flex flex-wrap items-end justify-between gap-4 p-5 text-white md:p-7">
          <div className="min-w-0 max-w-xl">
            <span className="mb-2 inline-flex items-center gap-1.5 rounded-full bg-white/15 px-2.5 py-1 text-xs font-medium backdrop-blur">
              <SiteMark name={c.site_name} className="size-4" /> {c.organizer || c.site_name}
            </span>
            <h1 className="text-2xl leading-tight font-semibold tracking-tight md:text-3xl">{c.title}</h1>
          </div>
          {b?.summary && <p className="line-clamp-4 hidden max-w-sm text-sm text-white/85 md:block">{b.summary}</p>}
        </div>
      </section>

      {/* What the campaign is about (the site's own description) */}
      {c.description && <p className="text-muted-foreground max-w-3xl text-[15px] leading-relaxed whitespace-pre-line">{c.description}</p>}

      {/* Chips + main action */}
      <div className="flex flex-wrap items-center gap-3 border-b pb-5">
        <div className="flex flex-1 flex-wrap items-center gap-2">
          <Chip tone={c.status === 'open' ? 'green' : undefined}><Eye /> {c.status === 'open' ? 'Accepting clips' : c.status}</Chip>
          <Chip><CalendarDays /> {c.launched_at ? `Launched ${ago(c.launched_at)}` : (c.age_text ?? `Seen ${ago(c.first_seen)}`)}</Chip>
          {c.clippers != null && <Chip><Users /> {c.clippers.toLocaleString('en')} clippers</Chip>}
          {c.platforms.length > 0 && <Chip><PlatformIcons platforms={c.platforms} /></Chip>}
          {c.creator && (
            <Chip>{c.creator_slug ? <Link to={`/creators/${c.creator_slug}`} className="hover:underline">{c.creator}</Link> : c.creator}</Chip>
          )}
          <Chip>{c.kind}</Chip>
          <Chip tone={c.pay_model === 'pool' ? 'purple' : 'green'}>{payText(c)}</Chip>
          {c.joined && <Chip tone="orange"><Check /> Joined</Chip>}
        </div>
        <div className="flex gap-2">
          <Button variant="secondary" className="rounded-full" onClick={() => run('rules')} disabled={act.isPending}>
            <FileText /> {b ? 'Read again' : 'Read rules'}
          </Button>
          {c.joined ? (
            <>
              <Button className="rounded-full" onClick={() => run('clips')} disabled={act.isPending || !b} title={b ? '' : 'Read the rules first'}>
                <Clapperboard /> Make clips
              </Button>
              {/* Hidden rules you don't like after joining → leave (confirm first), back to your list */}
              <LeaveButton id={c.id} title={c.title} onLeft={() => navigate('/campaigns')} />
            </>
          ) : (
            <Button className="rounded-full" onClick={() => run('join')} disabled={act.isPending}>
              <LogIn /> Join campaign
            </Button>
          )}
        </div>
      </div>

      {/* Which of your channels posts this campaign's clips (only shown with 2+ channels) */}
      <ChannelPicker id={c.id} />

      {/* Pay + fit */}
      <div className="grid gap-5 md:grid-cols-[2fr_1fr]">
        <Box
          icon={<span className="text-tint-purple-fg">●</span>}
          title={payText(c)}
          right={<span className="text-muted-foreground">{c.fee ? `${Math.round(c.fee * 100)}% site fee` : 'No site fee'}</span>}
        >
          <div className="grid grid-cols-3 gap-4">
            <Figure label={c.pay_model === 'pool' ? 'Pool' : 'Budget'} value={c.budget_usd ? `$${compact(c.budget_usd)}` : c.pool_usd ? `$${compact(c.pool_usd)}` : '—'} />
            <Figure label="Paid out" value={c.spent_usd != null ? `$${compact(c.spent_usd)}` : '—'} />
            <Figure label="Left" value={moneyLeft(c) ? `$${compact(moneyLeft(c))}` : '—'} />
          </div>
          {c.clippers != null && (
            <p className="text-muted-foreground mt-3 text-sm">
              <span className="text-foreground font-semibold tabular-nums">{c.clippers.toLocaleString('en')}</span> clippers joined
              {c.pay_model === 'pool' && c.pool_usd ? ` · ≈ $${compact(c.pool_usd / c.clippers)} each if split evenly` : ''}
            </p>
          )}
          {spentPct !== null && (
            <div className="bg-muted mt-4 h-2 overflow-hidden rounded-full" role="progressbar" aria-valuenow={Math.round(spentPct)} aria-label="Budget used">
              <div className="bg-primary h-full rounded-full" style={{ width: `${spentPct}%` }} />
            </div>
          )}
          {b && (b.min_views_per_clip || b.qualify_total_views) && (
            <p className="text-muted-foreground mt-3">
              {[b.min_views_per_clip && `Each clip needs ${compact(b.min_views_per_clip)} views to count`, b.qualify_total_views && `reach ${compact(b.qualify_total_views)} total views to qualify`]
                .filter(Boolean)
                .join(' · ')}
            </p>
          )}
        </Box>
        <Box icon={<Sparkles className="text-tint-orange-fg" />} title="Fit for you" right={<span className="text-lg font-semibold tabular-nums">{Math.round(c.score)}</span>}>
          <p className="text-muted-foreground">{c.score_why || 'No notes.'}</p>
        </Box>
      </div>

      {/* Rules */}
      {!b ? (
        <section className="bg-card grid place-items-center gap-3 rounded-2xl border px-6 py-10 text-center">
          <span className="bg-tint-orange text-tint-orange-fg grid size-12 place-items-center rounded-full"><FileText className="size-5" /></span>
          <div>
            <p className="font-medium">Rules not read yet</p>
            <p className="text-muted-foreground text-sm">“Read rules” opens the campaign page and its rules doc in the hub browser (needs the worker running).</p>
          </div>
          <Button className="rounded-full" onClick={() => run('rules')} disabled={act.isPending}>Read rules</Button>
        </section>
      ) : (
        <>
          <Box icon={<FileText />} title="The brief" right={c.brief_at && <span className="text-muted-foreground">read {ago(c.brief_at)}</span>}>
            <p>{b.summary}</p>
            <div className="mt-4 flex flex-wrap gap-2">
              {b.platforms.length > 0 && <Chip><PlatformIcons platforms={b.platforms} /> {b.platforms.join(', ')}</Chip>}
              {(b.min_clip_sec || b.max_clip_sec) && <Chip>{b.min_clip_sec ?? '?'}–{b.max_clip_sec ?? '?'} s long</Chip>}
              {b.required_tags.map((t) => <Chip key={t} tone="blue">{t}</Chip>)}
              {b.disclosure && <Chip tone="orange">Disclose: {b.disclosure}</Chip>}
            </div>
          </Box>
          {/* Rules the site hides until you join: this brief is incomplete until then */}
          {!c.joined && ((b.hidden_rules ?? 0) > 0 || (b.hidden_files ?? 0) > 0) && (
            <div className="bg-tint-orange text-tint-orange-fg rounded-2xl px-5 py-3.5 text-sm">
              🔒 <b>{[b.hidden_rules ? `${b.hidden_rules} rules` : '', b.hidden_files ? `${b.hidden_files} files` : ''].filter(Boolean).join(' and ')}</b>{' '}
              are only visible after joining — this list is incomplete. They're read automatically after you join.
            </div>
          )}
          {/* Rules SamClips can't follow by itself (watermark, a set song …): clips made anyway would break them */}
          {(b.blockers?.length ?? 0) > 0 && (
            <Box icon={<Ban className="text-destructive" />} title="SamClips can't do these" className="border-destructive/40"
              right={<span className="text-muted-foreground">you'd do them by hand, or skip this campaign</span>}>
              <ul className="grid gap-2">
                {b.blockers!.map((x) => (
                  <li key={x.rule} className="grid gap-0.5">
                    <span className="font-medium">{x.rule}</span>
                    <span className="text-muted-foreground text-sm">{x.why}{x.you_can ? ` · You: ${x.you_can}` : ''}</span>
                  </li>
                ))}
              </ul>
            </Box>
          )}
          <div className="grid gap-5 md:grid-cols-2">
            <Box icon={<Check className="text-tint-green-fg" />} title="Do"><Rules items={b.must_do} good /></Box>
            <Box icon={<X className="text-tint-orange-fg" />} title="Don't"><Rules items={b.must_not} good={false} /></Box>
          </div>
          {b.source_videos.length > 0 && (
            <Box icon={<Video />} title="Footage" right={<span className="text-muted-foreground">{b.source_videos.length} links</span>}>
              <div className="grid gap-1">
                {b.source_videos.map((u) => (
                  <a key={u} className="hover:bg-muted flex items-center gap-2 truncate rounded-lg px-2 py-1.5" href={u.startsWith('http') ? u : `https://${u}`} target="_blank" rel="noreferrer">
                    <ExternalLink className="text-muted-foreground size-3.5 shrink-0" /> <span className="truncate">{u}</span>
                  </a>
                ))}
              </div>
            </Box>
          )}
          {(b.resources?.length ?? 0) > 0 && (
            <Box
              icon={<Paperclip />}
              title="Files & links"
              right={<span className="text-muted-foreground">{b.resources!.filter((r) => !r.handled).length} to check yourself</span>}
            >
              {/* Shared by the campaign: what SamClips uses by itself, and what needs a human look */}
              <ul className="grid gap-1">
                {[...b.resources!].sort((x, y) => Number(x.handled) - Number(y.handled)).map((r, i) => (
                  <li key={`${r.url ?? r.what}-${i}`} className="flex items-start gap-2 rounded-lg px-2 py-1.5">
                    <Chip tone={r.handled ? 'green' : 'orange'} className="mt-0.5 shrink-0">{r.handled ? 'Used' : 'Check yourself'}</Chip>
                    <div className="min-w-0">
                      {r.url ? (
                        <a href={r.url} target="_blank" rel="noreferrer" className="font-medium hover:underline">{r.what}</a>
                      ) : (
                        <span className="font-medium">{r.what}</span>
                      )}
                      <p className="text-muted-foreground text-xs">{[r.purpose, r.status].filter(Boolean).join(' · ')}</p>
                    </div>
                  </li>
                ))}
              </ul>
            </Box>
          )}
        </>
      )}
    </div>
  )
}
