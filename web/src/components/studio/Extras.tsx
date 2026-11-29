// components/studio/Extras.tsx — bigger pieces used by the inspector:
//   EmojiPicker         grid of 3D emoji (click = insert / choose)
//   CaptionStylesDialog the 66 caption styles as moving-looking tiles, filter by look + search
//   WordPicker          the caption words of the clip; click one to give it its own style
import { Search, Smile, X } from 'lucide-react'
import { useEffect, useMemo, useState } from 'react'
import { cn } from 'cn'
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { DropdownMenu, DropdownMenuContent, DropdownMenuTrigger } from '@/components/ui/dropdown-menu'
import { ColorField, Slider, Switch } from '@/components/studio/controls'
import { emojiUrl, studio, tc, type CaptionStyleInfo, type Project, type Word, type WordStyle } from '@/lib/studio'

// ----------------------------------------------------------------- emoji

let emojiCache: string[] | null = null

/** A button that opens a grid of 3D emoji; `onPick` gets the chosen emoji. */
export function EmojiPicker({ onPick, label = 'Emoji' }: { onPick: (e: string) => void; label?: string }) {
  const [list, setList] = useState<string[]>(emojiCache ?? [])
  return (
    <DropdownMenu onOpenChange={(o) => o && !emojiCache && void studio.emojiList().then((l) => { emojiCache = l; setList(l) })}>
      <DropdownMenuTrigger asChild>
        <button type="button" className="bg-muted hover:bg-muted/70 flex items-center gap-1 rounded-md px-2 py-1 text-[11px]">
          <Smile className="size-3.5" /> {label}
        </button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="start" className="w-72 p-2">
        <div className="grid max-h-64 grid-cols-8 gap-1 overflow-y-auto">
          {list.map((e) => (
            <button key={e} type="button" onClick={() => onPick(e)} title={e} className="hover:bg-muted grid aspect-square place-items-center rounded-md">
              <img src={emojiUrl(e)} alt={e} loading="lazy" className="size-6" onError={(ev) => (ev.currentTarget.style.display = 'none')} />
            </button>
          ))}
        </div>
        <p className="text-muted-foreground mt-2 text-[10px]">3D emoji by Microsoft Fluent (MIT) — downloaded once when first used.</p>
      </DropdownMenuContent>
    </DropdownMenu>
  )
}

// ----------------------------------------------------------------- caption styles

export function CaptionStylesDialog({ open, onOpenChange, onPick, current }: {
  open: boolean; onOpenChange: (v: boolean) => void; onPick: (key: string) => void; current: string
}) {
  const [all, setAll] = useState<CaptionStyleInfo[]>([])
  const [look, setLook] = useState('All')
  const [q, setQ] = useState('')
  useEffect(() => { if (open && !all.length) void studio.captionStyles().then(setAll) }, [open, all.length])
  const looks = useMemo(() => ['All', ...Array.from(new Set(all.map((s) => s.look)))], [all])
  const shown = all.filter((s) => (look === 'All' || s.look === look) && s.name.toLowerCase().includes(q.toLowerCase()))
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-4xl">
        <DialogHeader>
          <DialogTitle>Caption styles</DialogTitle>
          <DialogDescription>{all.length} styles · click one to use it. Your captions, picked words and emoji stay.</DialogDescription>
        </DialogHeader>
        <div className="flex flex-wrap items-center gap-1.5">
          {looks.map((l) => (
            <button key={l} onClick={() => setLook(l)} className={cn('rounded-full px-2.5 py-1 text-[11px] font-medium', look === l ? 'bg-foreground text-background' : 'bg-muted text-muted-foreground')}>{l}</button>
          ))}
          <label className="bg-muted ml-auto flex items-center gap-1.5 rounded-full px-3 py-1">
            <Search className="size-3.5" />
            <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search" className="w-24 bg-transparent text-xs outline-none" />
          </label>
        </div>
        <div className="grid max-h-[60vh] grid-cols-2 gap-2 overflow-y-auto sm:grid-cols-4">
          {shown.map((s) => (
            <button key={s.key} onClick={() => { onPick(s.key); onOpenChange(false) }}
              className={cn('group grid gap-1.5 rounded-xl border p-2 text-left transition-colors hover:border-primary', current === s.name && 'border-primary')}>
              <StyleTile s={s} />
              <span className="text-xs font-medium">{s.name}</span>
            </button>
          ))}
        </div>
      </DialogContent>
    </Dialog>
  )
}

/** A small dark tile showing "WATCH THIS" in the style's font / colours; hover makes it move. */
function StyleTile({ s }: { s: CaptionStyleInfo }) {
  const sample = s.casing === 'upper' ? ['WATCH', 'THIS'] : s.casing === 'lower' ? ['watch', 'this'] : ['Watch', 'this']
  const anim: Record<string, string> = {
    pop_in: 'group-hover:animate-pulse', bounce: 'group-hover:animate-bounce', box_pop: 'group-hover:animate-pulse',
    fade_in: 'group-hover:animate-pulse', slide_up: 'group-hover:-translate-y-1', pop_in_full: 'group-hover:scale-110',
  }
  return (
    <div className="grid h-16 place-items-center overflow-hidden rounded-lg bg-zinc-900 bg-[radial-gradient(circle_at_30%_20%,#334155,#0b0b10)]">
      <div className={cn('flex gap-1.5 px-2 transition-transform', anim[s.animation])}
        style={s.banner !== 'none' ? { background: s.banner_color, padding: '2px 8px', borderRadius: 4 } : undefined}>
        {sample.map((w, i) => {
          const active = i === 1
          const box = active && s.animation === 'box_pop'
          return (
            <span key={w} style={{
              fontFamily: `"${s.font}", Anton, sans-serif`, fontWeight: 700, fontSize: 17,
              color: box ? s.color : active && s.animation !== 'static' ? s.highlight : s.color,
              background: box ? s.highlight : undefined, padding: box ? '0 4px' : undefined, borderRadius: 3,
              WebkitTextStroke: s.stroke && !box ? '1.5px #000' : undefined, paintOrder: 'stroke',
            }}>{w}</span>
          )
        })}
      </div>
    </div>
  )
}

// ----------------------------------------------------------------- picked words

const EMPTY: WordStyle = { color: '', bold: false, italic: false, box: false, box_color: '#FF3B30', scale: 1, emoji: '' }

/** Caption words of the clip; click one to style it (colour, bold, italic, box, size, emoji). */
export function WordPicker({ words, project, update, onSeek }: {
  words: Word[]; project: Project; update: (m: (d: Project) => void, key?: string) => void; onSeek: (outT: number) => void
}) {
  const [sel, setSel] = useState<string | null>(null)
  const styles = project.captions.word_styles
  const cur = sel ? styles[sel] ?? EMPTY : null
  const set = (patch: Partial<WordStyle>) => sel && update((d) => {
    const next = { ...(d.captions.word_styles[sel] ?? EMPTY), ...patch }
    // A style with nothing set is removed again
    const empty = !next.color && !next.bold && !next.italic && !next.box && next.scale === 1 && !next.emoji
    if (empty) delete d.captions.word_styles[sel]
    else d.captions.word_styles[sel] = next
  }, `ws${sel}${Object.keys(patch)[0]}`)
  if (!words.length) return <p className="text-muted-foreground text-xs">Make or import captions first — then click any word here to style it.</p>
  return (
    <div className="grid gap-2">
      <div className="bg-muted/50 flex max-h-36 flex-wrap gap-1 overflow-y-auto rounded-lg p-2">
        {words.map((w, i) => {
          const k = w.key ?? String(i)
          const st = styles[k]
          return (
            <button key={k + i} type="button" title={tc(w.start)}
              onClick={() => { setSel(k); onSeek(w.start) }}
              className={cn('rounded px-1 text-[11px]', sel === k ? 'bg-primary text-primary-foreground' : st ? 'bg-amber-500/25' : 'hover:bg-muted')}
              style={st?.color && sel !== k ? { color: st.color } : undefined}>
              {st?.emoji}{w.text}
            </button>
          )
        })}
      </div>
      {cur && sel && (
        <div className="grid gap-2 rounded-lg border p-2.5">
          <div className="flex items-center justify-between">
            <span className="text-xs font-semibold">Style for "{words.find((w) => w.key === sel)?.text}"</span>
            <button className="text-muted-foreground hover:text-foreground" title="Remove this word's style"
              onClick={() => update((d) => { delete d.captions.word_styles[sel] })}><X className="size-3.5" /></button>
          </div>
          <ColorField label="Colour" value={cur.color || project.captions.color} onChange={(v) => set({ color: v })} />
          <Switch label="Bold (thicker)" checked={cur.bold} onChange={(v) => set({ bold: v })} />
          <Switch label="Italic" checked={cur.italic} onChange={(v) => set({ italic: v })} />
          <Switch label="Box behind the word" checked={cur.box} onChange={(v) => set({ box: v })} />
          {cur.box && <ColorField label="Box colour" value={cur.box_color} onChange={(v) => set({ box_color: v })} />}
          <Slider label="Size" value={cur.scale * 100} min={50} max={200} unit="%" onChange={(v) => set({ scale: v / 100 })} />
          <div className="flex items-center justify-between">
            <span className="text-muted-foreground text-xs">Emoji above the line</span>
            <span className="flex items-center gap-1.5">
              {cur.emoji && <img src={emojiUrl(cur.emoji)} className="size-6" alt={cur.emoji} />}
              <EmojiPicker label={cur.emoji ? 'Change' : 'Add'} onPick={(e) => set({ emoji: e })} />
              {cur.emoji && <button className="text-muted-foreground text-[11px]" onClick={() => set({ emoji: '' })}>Remove</button>}
            </span>
          </div>
        </div>
      )}
    </div>
  )
}
