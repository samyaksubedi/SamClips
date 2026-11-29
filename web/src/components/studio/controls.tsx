// components/studio/controls.tsx — the small inputs the Studio inspector is built from:
// Section (titled group), Row (label + control), Slider (range + number), ColorField,
// Seg (segmented buttons), Switch, Choice (dropdown), TextField, FileField (upload a media file).
import { Upload, X } from 'lucide-react'
import { useRef, useState, type ReactNode } from 'react'
import { cn } from 'cn'

/** A titled group of settings with an optional on/off switch in the title row. */
export function Section({ title, hint, children, toggle }: { title: string; hint?: string; children?: ReactNode; toggle?: ReactNode }) {
  return (
    <section className="border-b px-4 py-4 last:border-b-0">
      <div className="mb-3 flex items-center justify-between gap-2">
        <div>
          <h3 className="text-[13px] font-semibold">{title}</h3>
          {hint && <p className="text-muted-foreground mt-0.5 text-xs">{hint}</p>}
        </div>
        {toggle}
      </div>
      <div className="grid gap-3">{children}</div>
    </section>
  )
}

/** Label on the left, control on the right (or below when `stack`). */
export function Row({ label, children, stack }: { label: string; children: ReactNode; stack?: boolean }) {
  return (
    <div className={cn('gap-2', stack ? 'grid' : 'flex items-center justify-between')}>
      <span className="text-muted-foreground shrink-0 text-xs">{label}</span>
      <div className={cn(stack ? '' : 'flex min-w-0 flex-1 justify-end')}>{children}</div>
    </div>
  )
}

/** Range slider with the value as an editable number next to it. */
export function Slider({ label, value, min, max, step = 1, onChange, unit = '' }: {
  label: string; value: number; min: number; max: number; step?: number; onChange: (v: number) => void; unit?: string
}) {
  const clamp = (v: number) => Math.min(max, Math.max(min, v))
  return (
    <div className="grid gap-1.5">
      <div className="flex items-center justify-between">
        <span className="text-muted-foreground text-xs">{label}</span>
        <span className="flex items-center gap-1">
          <input
            type="number" value={Number(value.toFixed(3))} step={step} min={min} max={max}
            onChange={(e) => e.target.value !== '' && onChange(clamp(Number(e.target.value)))}
            className="bg-muted w-16 rounded-md px-1.5 py-0.5 text-right text-xs tabular-nums outline-none focus:ring-1"
          />
          {unit && <span className="text-muted-foreground text-xs">{unit}</span>}
        </span>
      </div>
      <input
        type="range" min={min} max={max} step={step} value={value}
        onChange={(e) => onChange(Number(e.target.value))}
        className="accent-primary h-1.5 w-full cursor-pointer"
      />
    </div>
  )
}

/** Colour swatch + hex text box. */
export function ColorField({ label, value, onChange }: { label: string; value: string; onChange: (v: string) => void }) {
  return (
    <Row label={label}>
      <span className="flex items-center gap-1.5">
        <input type="color" value={/^#[0-9a-f]{6}$/i.test(value) ? value : '#000000'} onChange={(e) => onChange(e.target.value.toUpperCase())}
          className="size-7 cursor-pointer rounded-md border bg-transparent p-0.5" />
        <input value={value} onChange={(e) => onChange(e.target.value)} className="bg-muted w-20 rounded-md px-2 py-1 font-mono text-xs uppercase outline-none focus:ring-1" />
      </span>
    </Row>
  )
}

/** Segmented buttons (one choice). */
export function Seg<T extends string>({ value, options, onChange, small }: {
  value: T; options: { value: T; label: ReactNode; title?: string }[]; onChange: (v: T) => void; small?: boolean
}) {
  return (
    <div className="bg-muted inline-flex w-full flex-wrap gap-0.5 rounded-lg p-0.5">
      {options.map((o) => (
        <button
          key={o.value} type="button" title={o.title} onClick={() => onChange(o.value)}
          className={cn('flex-1 rounded-md px-2 font-medium transition-colors', small ? 'py-1 text-[11px]' : 'py-1.5 text-xs',
            value === o.value ? 'bg-background text-foreground shadow-sm' : 'text-muted-foreground hover:text-foreground')}
        >
          {o.label}
        </button>
      ))}
    </div>
  )
}

/** On/off switch. */
export function Switch({ checked, onChange, label }: { checked: boolean; onChange: (v: boolean) => void; label?: string }) {
  const sw = (
    <button type="button" role="switch" aria-checked={checked} onClick={() => onChange(!checked)}
      className={cn('relative h-5 w-9 shrink-0 rounded-full transition-colors', checked ? 'bg-primary' : 'bg-muted-foreground/30')}>
      <span className={cn('absolute top-0.5 size-4 rounded-full bg-white shadow transition-all', checked ? 'left-[18px]' : 'left-0.5')} />
    </button>
  )
  return label ? <Row label={label}>{sw}</Row> : sw
}

/** Native dropdown (fast, keyboard friendly). */
export function Choice<T extends string>({ label, value, options, onChange }: {
  label: string; value: T; options: { value: T; label: string }[]; onChange: (v: T) => void
}) {
  return (
    <Row label={label}>
      <select value={value} onChange={(e) => onChange(e.target.value as T)}
        className="bg-muted max-w-[180px] rounded-md px-2 py-1 text-xs outline-none focus:ring-1">
        {options.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
      </select>
    </Row>
  )
}

/** One-line or multi-line text input. */
export function TextField({ label, value, onChange, multiline, placeholder, mono }: {
  label?: string; value: string; onChange: (v: string) => void; multiline?: boolean; placeholder?: string; mono?: boolean
}) {
  const cls = cn('bg-muted w-full rounded-md px-2.5 py-1.5 text-sm outline-none focus:ring-1', mono && 'font-mono text-xs')
  const input = multiline
    ? <textarea rows={3} value={value} placeholder={placeholder} onChange={(e) => onChange(e.target.value)} className={cn(cls, 'resize-y')} />
    : <input value={value} placeholder={placeholder} onChange={(e) => onChange(e.target.value)} className={cls} />
  return label ? <Row label={label} stack>{input}</Row> : input
}

/** Pick a file → upload it to the project → report its stored name. Shows the current file + remove. */
export function FileField({ label, value, accept, onUpload, onClear }: {
  label: string; value: string; accept: string; onUpload: (f: File, progress: (p: number) => void) => Promise<void>; onClear: () => void
}) {
  const ref = useRef<HTMLInputElement>(null)
  const [busy, setBusy] = useState<number | null>(null)
  return (
    <Row label={label} stack>
      <div className="flex items-center gap-2">
        <button type="button" onClick={() => ref.current?.click()} disabled={busy !== null}
          className="bg-muted hover:bg-muted/70 flex min-w-0 flex-1 items-center gap-2 rounded-md border border-dashed px-2.5 py-2 text-left text-xs">
          <Upload className="size-3.5 shrink-0" />
          <span className="truncate">{busy !== null ? `Uploading… ${Math.round(busy * 100)}%` : value || 'Choose a file…'}</span>
        </button>
        {value && (
          <button type="button" onClick={onClear} title="Remove" className="text-muted-foreground hover:text-foreground rounded-md p-1.5">
            <X className="size-3.5" />
          </button>
        )}
      </div>
      <input ref={ref} type="file" accept={accept} hidden onChange={async (e) => {
        const f = e.target.files?.[0]
        e.target.value = ''
        if (!f) return
        setBusy(0)
        try { await onUpload(f, setBusy) } finally { setBusy(null) }
      }} />
    </Row>
  )
}
