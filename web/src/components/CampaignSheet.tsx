// components/CampaignSheet.tsx — side panel with a campaign's rules + its actions
// (Read rules · Join · Make clips). The actions run as worker jobs in the `hub` bot browser.
import { CheckCircle2, Clapperboard, FileText, LogIn } from 'lucide-react'
import { toast } from 'sonner'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from '@/components/ui/sheet'
import { useCampaignAction, useCampaignBrief } from '@/hooks/queries'

const ACTION_TEXT = {
  rules: 'Reading the rules — about 1–2 minutes',
  join: 'Joining on the site — the rules are read again after',
  clips: 'Getting the footage — clip previews arrive on Telegram',
} as const

/** A titled bullet list (skipped when empty) */
function List({ title, items }: { title: string; items: string[] }) {
  if (!items.length) return null
  return (
    <div className="grid gap-1">
      <div className="text-sm font-medium">{title}</div>
      <ul className="text-muted-foreground list-disc space-y-1 pl-5 text-sm">
        {items.map((x) => <li key={x}>{x}</li>)}
      </ul>
    </div>
  )
}

export function CampaignSheet({ id, onClose }: { id: number | null; onClose: () => void }) {
  const { data } = useCampaignBrief(id)
  const act = useCampaignAction()
  const b = data?.brief

  function run(action: 'rules' | 'join' | 'clips') {
    if (id === null) return
    act.mutate({ id, action }, { onSuccess: () => toast.info(ACTION_TEXT[action]), onError: (e) => toast.error(String(e.message)) })
  }

  return (
    <Sheet open={id !== null} onOpenChange={(o) => !o && onClose()}>
      <SheetContent className="w-full overflow-y-auto sm:max-w-lg">
        <SheetHeader>
          <SheetTitle className="pr-6 leading-snug">{data?.title ?? 'Campaign'}</SheetTitle>
          <SheetDescription>
            {data?.joined ? <Badge>joined</Badge> : <Badge variant="outline">not joined</Badge>}
            {data?.brief_at && <span className="ml-2">rules read {new Date(data.brief_at).toLocaleDateString()}</span>}
          </SheetDescription>
        </SheetHeader>

        <div className="grid gap-5 px-4 pb-6">
          {/* Actions */}
          <div className="flex flex-wrap gap-2">
            <Button size="sm" variant="outline" onClick={() => run('rules')} disabled={act.isPending}><FileText /> {b ? 'Read again' : 'Read rules'}</Button>
            {!data?.joined && <Button size="sm" variant="outline" onClick={() => run('join')} disabled={act.isPending}><LogIn /> Join</Button>}
            <Button size="sm" onClick={() => run('clips')} disabled={act.isPending || !b}><Clapperboard /> Make clips</Button>
          </div>

          {!b ? (
            <p className="text-muted-foreground text-sm">Rules not read yet. “Read rules” opens the campaign page and its rules doc (needs the worker running).</p>
          ) : (
            <>
              <p className="text-sm">{b.summary}</p>
              <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-2 text-sm">
                <dt className="text-muted-foreground">Platforms</dt><dd>{b.platforms.join(', ') || '—'}</dd>
                <dt className="text-muted-foreground">Tags</dt><dd>{b.required_tags.join(' ') || '—'}</dd>
                {b.disclosure && (<><dt className="text-muted-foreground">Disclosure</dt><dd>{b.disclosure}</dd></>)}
                {(b.min_clip_sec || b.max_clip_sec) && (<><dt className="text-muted-foreground">Length</dt><dd>{b.min_clip_sec ?? '?'}–{b.max_clip_sec ?? '?'} s</dd></>)}
                {b.min_views_per_clip && (<><dt className="text-muted-foreground">Min views</dt><dd>{b.min_views_per_clip.toLocaleString()} per clip</dd></>)}
                {b.qualify_total_views && (<><dt className="text-muted-foreground">To qualify</dt><dd>{b.qualify_total_views.toLocaleString()} total views</dd></>)}
              </dl>
              <List title="✅ Do" items={b.must_do} />
              <List title="🚫 Don't" items={b.must_not} />
              {b.source_videos.length > 0 && (
                <div className="grid gap-1">
                  <div className="flex items-center gap-1 text-sm font-medium"><CheckCircle2 className="size-4" /> Footage</div>
                  {b.source_videos.map((u) => (
                    <a key={u} className="truncate text-sm underline" href={u.startsWith('http') ? u : `https://${u}`} target="_blank" rel="noreferrer">{u}</a>
                  ))}
                </div>
              )}
            </>
          )}
        </div>
      </SheetContent>
    </Sheet>
  )
}
