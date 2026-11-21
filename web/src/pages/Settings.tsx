// pages/Settings.tsx — change SamClips' settings without editing .env (also /settings in Telegram).
//
// Layout: header + search · group pills (jump to a group) · one card per group, a row per setting:
//   label · "Changed" badge · one-line help            [control]
// Controls save on their own: switches and dropdowns at once, numbers / text on Enter or leaving
// the box, keys with a Save button (never shown again). Turning real posting ON asks first.
// Saved values apply within a minute everywhere (worker + live recorder re-read .env).
import { RotateCcw, Search } from 'lucide-react'
import { useMemo, useState, type KeyboardEvent } from 'react'
import { toast } from 'sonner'
import { PageHeader } from '@/components/PageHeader'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Skeleton } from '@/components/ui/skeleton'
import { useSettingChange, useSettings } from '@/hooks/queries'
import type { SettingItem } from '@/lib/api'
import { cn } from '@/lib/utils'

/** Accessible on/off switch (button with role="switch"), in the dashboard's orange accent. */
function Switch({ checked, onChange, label, disabled }: { checked: boolean; onChange: (v: boolean) => void; label: string; disabled?: boolean }) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={checked}
      aria-label={label}
      disabled={disabled}
      onClick={() => onChange(!checked)}
      className={cn(
        'relative inline-flex h-6 w-11 shrink-0 items-center rounded-full transition-colors focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none disabled:opacity-50',
        checked ? 'bg-primary' : 'bg-muted-foreground/30',
      )}
    >
      <span className={cn('bg-background inline-block size-5 rounded-full shadow transition-transform', checked ? 'translate-x-5' : 'translate-x-0.5')} />
    </button>
  )
}

/** Hook: save one setting with toasts (+ the "are you sure?" step for risky values). */
function useSave() {
  const { save, reset } = useSettingChange()
  const [confirm, setConfirm] = useState<{ item: SettingItem; value: unknown } | null>(null)

  const commit = (item: SettingItem, value: unknown) =>
    save.mutate(
      { key: item.key, value },
      {
        onSuccess: (saved) => toast.success(`${item.label}: ${saved.display}`, { description: 'Saved — used within a minute.' }),
        onError: (err) => toast.error(`${item.label} not saved`, { description: String((err as Error).message) }),
      },
    )
  // Risky direction (e.g. dry run → off) → open the confirm dialog instead of saving
  const request = (item: SettingItem, value: unknown) =>
    item.danger_on !== null && item.danger_on !== undefined && value === item.danger_on ? setConfirm({ item, value }) : commit(item, value)
  const resetTo = (item: SettingItem) =>
    reset.mutate(item.key, { onSuccess: (saved) => toast.success(`${item.label}: back to ${saved.display}`) })

  const dialog = (
    <Dialog open={!!confirm} onOpenChange={(o) => !o && setConfirm(null)}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>Are you sure?</DialogTitle>
          <DialogDescription>{confirm?.item.danger_text}</DialogDescription>
        </DialogHeader>
        <DialogFooter>
          <Button variant="secondary" className="rounded-full" onClick={() => setConfirm(null)}>
            Cancel
          </Button>
          <Button
            className="rounded-full"
            onClick={() => {
              if (confirm) commit(confirm.item, confirm.value)
              setConfirm(null)
            }}
          >
            Yes, do it
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
  return { request, resetTo, busy: save.isPending || reset.isPending, dialog }
}

/** Number / text box that saves on Enter or when you leave it (only if the value changed). */
function SaveOnBlurInput({ item, onSave, type }: { item: SettingItem; onSave: (v: string) => void; type: 'number' | 'text' }) {
  const initial = String(item.value ?? '')
  const [draft, setDraft] = useState(initial)
  const [seen, setSeen] = useState(initial)
  // The server value changed (saved here or in Telegram) → show it
  if (initial !== seen) {
    setSeen(initial)
    setDraft(initial)
  }
  const commit = () => {
    if (draft.trim() !== initial) onSave(draft.trim())
  }
  return (
    <div className="flex items-center gap-2">
      <Input
        aria-label={item.label}
        type={type}
        inputMode={type === 'number' ? 'decimal' : undefined}
        min={item.min ?? undefined}
        max={item.max ?? undefined}
        step={item.step ?? (item.kind === 'float' ? 'any' : 1)}
        value={draft}
        onChange={(e) => setDraft(e.target.value)}
        onBlur={commit}
        onKeyDown={(e: KeyboardEvent<HTMLInputElement>) => {
          if (e.key === 'Enter') e.currentTarget.blur() // Enter = save (through onBlur)
        }}
        className={type === 'number' ? 'w-24 text-right tabular-nums' : 'w-full sm:w-80'}
      />
      {item.unit && <span className="text-muted-foreground text-sm">{item.unit}</span>}
    </div>
  )
}

/** Private key: paste + Save; shows only whether one is set; Remove deletes it. */
function SecretInput({ item, onSave }: { item: SettingItem; onSave: (v: string) => void }) {
  const [draft, setDraft] = useState('')
  const isSet = item.display === 'set'
  return (
    <div className="flex flex-wrap items-center gap-2">
      <Badge variant={isSet ? 'default' : 'outline'}>{isSet ? 'Saved' : 'Not set'}</Badge>
      <Input
        aria-label={item.label}
        type="password"
        autoComplete="off"
        placeholder={isSet ? 'Paste to replace' : 'Paste here'}
        value={draft}
        onChange={(e) => setDraft(e.target.value)}
        className="w-48"
      />
      <Button
        size="sm"
        className="rounded-full"
        disabled={!draft.trim()}
        onClick={() => {
          onSave(draft.trim())
          setDraft('')
        }}
      >
        Save
      </Button>
      {isSet && (
        <Button size="sm" variant="ghost" className="rounded-full" onClick={() => onSave('')}>
          Remove
        </Button>
      )}
    </div>
  )
}

/** One setting row: text on the left, its control on the right. */
function SettingRow({ item, save }: { item: SettingItem; save: ReturnType<typeof useSave> }) {
  const set = (v: unknown) => save.request(item, v)
  let control
  if (item.kind === 'bool') {
    control = <Switch checked={!!item.value} onChange={set} label={item.label} disabled={save.busy} />
  } else if (item.kind === 'choice') {
    // Select works with strings → the option's index is the value
    const idx = item.options.findIndex((o) => String(o.value) === String(item.value))
    control = (
      <Select value={idx >= 0 ? String(idx) : undefined} onValueChange={(i) => set(item.options[Number(i)].value)}>
        <SelectTrigger aria-label={item.label} className="w-40">
          <SelectValue placeholder={item.display} />
        </SelectTrigger>
        <SelectContent>
          {item.options.map((o, i) => (
            <SelectItem key={i} value={String(i)}>
              {o.label}
            </SelectItem>
          ))}
        </SelectContent>
      </Select>
    )
  } else if (item.kind === 'int' || item.kind === 'float') {
    control = <SaveOnBlurInput item={item} onSave={set} type="number" />
  } else if (item.kind === 'text') {
    control = <SaveOnBlurInput item={item} onSave={set} type="text" />
  } else {
    control = <SecretInput item={item} onSave={set} />
  }
  const wide = item.kind === 'text' || item.kind === 'secret'
  return (
    <div className={cn('flex gap-x-6 gap-y-3 py-4', wide ? 'flex-col' : 'flex-col sm:flex-row sm:items-center sm:justify-between')}>
      <div className="min-w-0">
        <div className="flex items-center gap-2">
          <span className="font-medium">{item.label}</span>
          {item.changed && item.kind !== 'secret' && (
            <>
              <Badge variant="secondary" className="text-[11px]">
                Changed
              </Badge>
              <button
                type="button"
                className="text-muted-foreground hover:text-foreground inline-flex items-center gap-1 text-xs"
                onClick={() => save.resetTo(item)}
                title={`Back to the default (${String(item.default)})`}
              >
                <RotateCcw className="size-3" /> Reset
              </button>
            </>
          )}
        </div>
        <p className="text-muted-foreground mt-0.5 max-w-xl text-sm">{item.help}</p>
      </div>
      <div className="shrink-0">{control}</div>
    </div>
  )
}

export function SettingsPage() {
  const { data, isLoading } = useSettings()
  const save = useSave()
  const [query, setQuery] = useState('')

  // Search filters settings by label / help; groups with no match disappear
  const groups = useMemo(() => {
    const q = query.trim().toLowerCase()
    return (data ?? [])
      .map((g) => ({ ...g, items: q ? g.items.filter((i) => `${i.label} ${i.help} ${g.title}`.toLowerCase().includes(q)) : g.items }))
      .filter((g) => g.items.length)
  }, [data, query])
  const dry = data?.flatMap((g) => g.items).find((i) => i.key === 'posting_dry_run')

  return (
    <div className="mx-auto grid max-w-4xl gap-6">
      <PageHeader
        title="Settings"
        description="Changes save on their own and are used everywhere within a minute — no restart. The same settings are in Telegram: /settings."
      >
        <div className="relative">
          <Search className="text-muted-foreground absolute top-1/2 left-3 size-4 -translate-y-1/2" />
          <Input aria-label="Search settings" placeholder="Search settings" value={query} onChange={(e) => setQuery(e.target.value)} className="w-56 rounded-full pl-9" />
        </div>
      </PageHeader>

      {/* The most important switch, always visible at the top */}
      {dry && !query && (
        <div className={cn('flex items-center justify-between gap-4 rounded-2xl border p-4', dry.value ? 'bg-tint-orange/40' : 'bg-tint-green/40')}>
          <div>
            <p className="font-medium">{dry.value ? '🧪 Dry run — nothing is published' : '✅ Live posting — approved clips are really posted'}</p>
            <p className="text-muted-foreground text-sm">{dry.help}</p>
          </div>
          <Switch checked={!!dry.value} onChange={(v) => save.request(dry, v)} label="Dry run" disabled={save.busy} />
        </div>
      )}

      {/* Jump to a group */}
      {!query && (
        <nav className="flex flex-wrap gap-2" aria-label="Setting groups">
          {(data ?? []).map((g) => (
            <a key={g.key} href={`#${g.key}`} className="bg-card hover:bg-muted rounded-full border px-3 py-1.5 text-sm">
              {g.icon} {g.title}
            </a>
          ))}
        </nav>
      )}

      {isLoading && Array.from({ length: 3 }, (_, i) => <Skeleton key={i} className="h-48 rounded-xl" />)}

      {groups.map((g) => (
        <Card key={g.key} id={g.key} className="scroll-mt-20 gap-0">
          <CardHeader>
            <CardTitle className="text-base">
              {g.icon} {g.title}
            </CardTitle>
            <CardDescription>{g.description}</CardDescription>
          </CardHeader>
          <CardContent className="divide-y">
            {g.items.map((item) => (
              <SettingRow key={item.key} item={item} save={save} />
            ))}
          </CardContent>
        </Card>
      ))}

      {data && !groups.length && <p className="text-muted-foreground py-8 text-center text-sm">No setting matches “{query}”.</p>}
      {save.dialog}
    </div>
  )
}
