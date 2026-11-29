// components/studio/Inspector.tsx — the editor's right-hand panel, one tab per kind of setting:
//   Framing   aspect ratio, layout, crop boxes, centered scale/position, backdrop, corners, speed
//   Headline  hook text with inline styles, font, box, position, timing
//   Captions  source (Whisper / .srt / none), look, animation, stroke / shadow / glow / banner
//   Template  whole-video cards (post, comment, podcast, news, …) and their texts
//   Brand     watermark (handle badge / own logo) + second watermark
//   Audio     background music + outro
import { AlertTriangle, Loader2, Sparkles } from 'lucide-react'
import type { ReactNode } from 'react'
import { cn } from 'cn'
import { ColorField, FileField, Section, Seg, Slider, Switch, TextField, Choice, Row } from '@/components/studio/controls'
import { boxesFor, studio, type Casing, type FontInfo, type Project } from '@/lib/studio'

export type InspectorTab = 'framing' | 'headline' | 'captions' | 'template' | 'brand' | 'audio'
export const TABS: { key: InspectorTab; label: string }[] = [
  { key: 'framing', label: 'Framing' },
  { key: 'headline', label: 'Headline' },
  { key: 'captions', label: 'Captions' },
  { key: 'template', label: 'Template' },
  { key: 'brand', label: 'Brand' },
  { key: 'audio', label: 'Audio' },
]

type Props = {
  tab: InspectorTab
  setTab: (t: InspectorTab) => void
  project: Project
  update: (mutate: (d: Project) => void, key?: string) => void
  fonts: FontInfo[]
  overlap: boolean
  words: { count: number; loading: boolean; error: string | null; needsRun: boolean; run: () => void }
  onTemplates: () => void
}

const CASINGS: { value: Casing; label: string }[] = [
  { value: 'as_is', label: 'As typed' }, { value: 'upper', label: 'UPPER' }, { value: 'lower', label: 'lower' },
  { value: 'title', label: 'Title' }, { value: 'camel', label: 'Camel' }, { value: 'sentence', label: 'Sentence' },
]
const PLATFORMS = ['none', 'youtube', 'tiktok', 'instagram', 'x', 'twitch', 'kick', 'facebook', 'discord', 'snapchat', 'threads', 'telegram', 'whatsapp', 'reddit', 'linkedin', 'spotify', 'github']

export function Inspector({ tab, setTab, project: p, update, fonts, overlap, words, onTemplates }: Props) {
  const fontOptions = fonts.map((f) => ({ value: f.family, label: f.family }))
  /** Upload a file into the project and store its name with `set`. */
  const uploader = (set: (d: Project, name: string) => void) => async (f: File, progress: (x: number) => void) => {
    const { name } = await studio.uploadMedia(p.id, f, progress)
    update((d) => set(d, name))
  }

  return (
    <div className="bg-card flex h-full min-h-0 flex-col overflow-hidden rounded-xl border">
      {/* Tab strip */}
      <div className="flex flex-wrap gap-0.5 border-b p-1.5">
        {TABS.map((t, i) => (
          <button key={t.key} onClick={() => setTab(t.key)} title={`${t.label} (Alt+${i + 1})`}
            className={cn('rounded-full px-3 py-1.5 text-xs font-medium whitespace-nowrap',
              tab === t.key ? 'bg-foreground text-background' : 'text-muted-foreground hover:bg-muted')}>
            {t.label}
          </button>
        ))}
      </div>
      <div className="min-h-0 flex-1 overflow-x-hidden overflow-y-auto">
        {tab === 'framing' && <Framing p={p} update={update} uploader={uploader} />}
        {tab === 'headline' && <HeadlinePanel p={p} update={update} fonts={fontOptions} overlap={overlap} />}
        {tab === 'captions' && <CaptionsPanel p={p} update={update} fonts={fontOptions} uploader={uploader} words={words} overlap={overlap} />}
        {tab === 'template' && <TemplatePanel p={p} update={update} uploader={uploader} onTemplates={onTemplates} />}
        {tab === 'brand' && <BrandPanel p={p} update={update} uploader={uploader} />}
        {tab === 'audio' && <AudioPanel p={p} update={update} uploader={uploader} />}
      </div>
    </div>
  )
}

type PanelProps = {
  p: Project
  update: Props['update']
  uploader: (set: (d: Project, name: string) => void) => (f: File, progress: (x: number) => void) => Promise<void>
}

// ----------------------------------------------------------------- Framing

function Framing({ p, update }: PanelProps) {
  const f = p.framing
  const b = p.backdrop
  return (
    <>
      <Section title="Aspect ratio" hint="9:16 for TikTok / Shorts / Reels">
        <Seg value={f.aspect} onChange={(v) => update((d) => (d.framing.aspect = v))}
          options={[{ value: '9:16', label: '9:16' }, { value: '1:1', label: '1:1' }, { value: '4:5', label: '4:5' }, { value: '16:9', label: '16:9' }, { value: '4:3', label: '4:3' }]} />
      </Section>
      <Section title="Layout" hint={boxesFor(f.layout) ? 'Drag the numbered boxes on the source video to frame each speaker.' : 'The whole picture on a backdrop — drag it in the preview.'}>
        <Seg value={f.layout} onChange={(v) => update((d) => (d.framing.layout = v))}
          options={[{ value: 'solo', label: 'Solo' }, { value: 'split', label: 'Split (2)' }, { value: 'trio', label: 'Trio (3)' }, { value: 'centered', label: 'Centered' }]} />
        {f.layout === 'split' && <Slider label="Top / bottom split" value={f.split_ratio * 100} min={20} max={80} unit="%" onChange={(v) => update((d) => (d.framing.split_ratio = v / 100), 'split')} />}
        {f.layout === 'centered' && (
          <>
            <Slider label="Scale" value={f.scale * 100} min={30} max={160} unit="%" onChange={(v) => update((d) => (d.framing.scale = v / 100), 'scale')} />
            <Slider label="Position X" value={f.pos_x * 100} min={0} max={100} unit="%" onChange={(v) => update((d) => (d.framing.pos_x = v / 100), 'posx')} />
            <Slider label="Position Y" value={f.pos_y * 100} min={0} max={100} unit="%" onChange={(v) => update((d) => (d.framing.pos_y = v / 100), 'posy')} />
            <button className="text-primary justify-self-start text-xs font-medium" onClick={() => update((d) => { d.framing.scale = 1; d.framing.pos_x = 0.5; d.framing.pos_y = 0.5 })}>Reset position & scale</button>
          </>
        )}
      </Section>
      <Section title="Backdrop" hint="Fills the empty space behind a centered or padded video.">
        <Seg value={b.kind} small onChange={(v) => update((d) => (d.backdrop.kind = v))}
          options={[{ value: 'blur', label: 'Blur' }, { value: 'color', label: 'Color' }, { value: 'gradient', label: 'Gradient' }, { value: 'image', label: 'Image' }, { value: 'black', label: 'Black' }]} />
        {b.kind === 'blur' && (
          <>
            <Seg value={String(b.blur)} small onChange={(v) => update((d) => (d.backdrop.blur = Number(v)))}
              options={[{ value: '10', label: 'Subtle' }, { value: '20', label: 'Medium' }, { value: '35', label: 'Heavy' }]} />
            <Slider label="Blur radius" value={b.blur} min={0} max={60} onChange={(v) => update((d) => (d.backdrop.blur = v), 'blur')} />
            <Slider label="Darken" value={b.dim * 100} min={0} max={90} unit="%" onChange={(v) => update((d) => (d.backdrop.dim = v / 100), 'dim')} />
          </>
        )}
        {b.kind === 'color' && <ColorField label="Color" value={b.color} onChange={(v) => update((d) => (d.backdrop.color = v), 'bgc')} />}
        {b.kind === 'gradient' && (
          <>
            <div className="flex flex-wrap gap-1.5">
              {GRADIENTS.map((g) => (
                <button key={g.name} title={g.name} onClick={() => update((d) => { d.backdrop.gradient.start = g.start; d.backdrop.gradient.end = g.end })}
                  className="size-8 rounded-md ring-1 ring-black/10" style={{ background: `linear-gradient(135deg, ${g.start}, ${g.end})` }} />
              ))}
            </div>
            <ColorField label="Start" value={b.gradient.start} onChange={(v) => update((d) => (d.backdrop.gradient.start = v), 'gs')} />
            <ColorField label="End" value={b.gradient.end} onChange={(v) => update((d) => (d.backdrop.gradient.end = v), 'ge')} />
            <Seg value={b.gradient.flow} small onChange={(v) => update((d) => (d.backdrop.gradient.flow = v))}
              options={[{ value: 'vertical', label: '↓' , title: 'Vertical' }, { value: 'horizontal', label: '→', title: 'Horizontal' }, { value: 'diagonal', label: '↘', title: 'Diagonal' }, { value: 'radial', label: '◉', title: 'Radial' }]} />
          </>
        )}
        {b.kind === 'image' && <ImageBackdrop p={p} update={update} />}
      </Section>
      <Section title="Frame & corners">
        <Slider label="Corner radius" value={p.frame.radius} min={0} max={120} unit="px" onChange={(v) => update((d) => (d.frame.radius = v), 'radius')} />
        <Slider label="Padding" value={p.frame.padding} min={0} max={160} unit="px" onChange={(v) => update((d) => (d.frame.padding = v), 'pad')} />
      </Section>
      <Section title="Playback speed">
        <Seg value={String(p.speed)} small onChange={(v) => update((d) => (d.speed = Number(v)))}
          options={['1', '1.25', '1.5', '1.75', '2'].map((v) => ({ value: v, label: `${v}×` }))} />
        <Slider label="Custom" value={p.speed} min={0.5} max={2} step={0.05} unit="×" onChange={(v) => update((d) => (d.speed = v), 'speed')} />
      </Section>
    </>
  )
}

const GRADIENTS = [
  { name: 'Midnight', start: '#0F172A', end: '#312E81' },
  { name: 'Obsidian', start: '#0B0B10', end: '#27272A' },
  { name: 'Studio', start: '#1F2937', end: '#6B7280' },
  { name: 'Sunset', start: '#F97316', end: '#DB2777' },
  { name: 'Cyber', start: '#06B6D4', end: '#7C3AED' },
  { name: 'Aurora', start: '#10B981', end: '#3B82F6' },
]

function ImageBackdrop({ p, update }: Pick<PanelProps, 'p' | 'update'>) {
  const b = p.backdrop
  return (
    <>
      <FileField label="Background picture" value={b.image} accept="image/*"
        onUpload={async (f, prog) => { const { name } = await studio.uploadMedia(p.id, f, prog); update((d) => (d.backdrop.image = name)) }}
        onClear={() => update((d) => (d.backdrop.image = ''))} />
      <Slider label="Blur" value={b.image_blur} min={0} max={60} onChange={(v) => update((d) => (d.backdrop.image_blur = v), 'ib')} />
      <Slider label="Dim" value={b.image_dim * 100} min={0} max={90} unit="%" onChange={(v) => update((d) => (d.backdrop.image_dim = v / 100), 'id')} />
    </>
  )
}

// ----------------------------------------------------------------- shared text effects

function Effects({ prefix, value, update, glow }: {
  prefix: 'headline' | 'captions'; value: Project['captions'] | Project['headline']; update: Props['update']; glow?: boolean
}) {
  const set = (fn: (t: Project['captions'] | Project['headline']) => void, key: string) => update((d) => fn(d[prefix]), `${prefix}.${key}`)
  return (
    <>
      <Section title="Stroke" toggle={<Switch checked={value.stroke.on} onChange={(v) => set((t) => (t.stroke.on = v), 'son')} />}>
        {value.stroke.on && (
          <>
            <ColorField label="Color" value={value.stroke.color} onChange={(v) => set((t) => (t.stroke.color = v), 'sc')} />
            <Slider label="Width" value={value.stroke.width} min={0} max={20} step={0.5} onChange={(v) => set((t) => (t.stroke.width = v), 'sw')} />
          </>
        )}
      </Section>
      <Section title="Drop shadow" toggle={<Switch checked={value.shadow.on} onChange={(v) => set((t) => (t.shadow.on = v), 'shon')} />}>
        {value.shadow.on && (
          <>
            <ColorField label="Color" value={value.shadow.color} onChange={(v) => set((t) => (t.shadow.color = v), 'shc')} />
            <Slider label="X" value={value.shadow.x} min={-20} max={20} onChange={(v) => set((t) => (t.shadow.x = v), 'shx')} />
            <Slider label="Y" value={value.shadow.y} min={-20} max={20} onChange={(v) => set((t) => (t.shadow.y = v), 'shy')} />
            <Slider label="Softness" value={value.shadow.blur} min={0} max={20} onChange={(v) => set((t) => (t.shadow.blur = v), 'shb')} />
            <Slider label="Opacity" value={value.shadow.opacity * 100} min={0} max={100} unit="%" onChange={(v) => set((t) => (t.shadow.opacity = v / 100), 'sho')} />
          </>
        )}
      </Section>
      {glow && 'glow' in value && (
        <Section title="Glow" toggle={<Switch checked={value.glow.on} onChange={(v) => update((d) => (d.captions.glow.on = v))} />}>
          {value.glow.on && (
            <>
              <ColorField label="Color" value={value.glow.color} onChange={(v) => update((d) => (d.captions.glow.color = v), 'gc')} />
              <Slider label="Intensity" value={value.glow.intensity} min={1} max={30} onChange={(v) => update((d) => (d.captions.glow.intensity = v), 'gi')} />
              <Slider label="Opacity" value={value.glow.opacity * 100} min={0} max={100} unit="%" onChange={(v) => update((d) => (d.captions.glow.opacity = v / 100), 'go')} />
            </>
          )}
        </Section>
      )}
      <Section title="Background box">
        <Seg value={value.banner.style} small onChange={(v) => set((t) => (t.banner.style = v), 'bs')}
          options={[{ value: 'none', label: 'None' }, { value: 'fitted', label: 'Fitted' }, { value: 'per_line', label: 'Per line' }, { value: 'full', label: 'Full width' }]} />
        {value.banner.style !== 'none' && (
          <>
            <ColorField label="Color" value={value.banner.color} onChange={(v) => set((t) => (t.banner.color = v), 'bc')} />
            <Slider label="Opacity" value={value.banner.opacity * 100} min={0} max={100} unit="%" onChange={(v) => set((t) => (t.banner.opacity = v / 100), 'bo')} />
            {prefix === 'headline' && <Slider label="Corner radius" value={value.banner.radius} min={0} max={80} onChange={(v) => set((t) => (t.banner.radius = v), 'br')} />}
            <Slider label="Padding X" value={value.banner.pad_x} min={0} max={120} onChange={(v) => set((t) => (t.banner.pad_x = v), 'bpx')} />
            <Slider label="Padding Y" value={value.banner.pad_y} min={0} max={120} onChange={(v) => set((t) => (t.banner.pad_y = v), 'bpy')} />
          </>
        )}
      </Section>
    </>
  )
}

function OverlapWarning({ show }: { show: boolean }) {
  if (!show) return null
  return (
    <div className="mx-4 mt-3 flex items-start gap-2 rounded-lg bg-amber-500/15 px-3 py-2 text-xs text-amber-700 dark:text-amber-300">
      <AlertTriangle className="mt-0.5 size-3.5 shrink-0" /> The headline and the captions are at the same height — move one of them.
    </div>
  )
}

function PositionPresets({ value, onChange, presets }: { value: number; onChange: (v: number) => void; presets: [string, number][] }) {
  return (
    <>
      <Seg value={String(presets.find(([, v]) => v === value)?.[1] ?? 'custom')} small onChange={(v) => v !== 'custom' && onChange(Number(v))}
        options={[...presets.map(([label, v]) => ({ value: String(v), label })), { value: 'custom', label: 'Custom' }]} />
      <Slider label="Vertical position" value={value} min={0} max={100} unit="%" onChange={onChange} />
    </>
  )
}

// ----------------------------------------------------------------- Headline

function HeadlinePanel({ p, update, fonts, overlap }: Pick<PanelProps, 'p' | 'update'> & { fonts: { value: string; label: string }[]; overlap: boolean }) {
  const h = p.headline
  return (
    <>
      <OverlapWarning show={overlap} />
      <Section title="Headline / hook" hint="Style single words: [c=#FF3B30]red[/c] [b]bold[/b] [s=130]bigger[/s] [f=Anton]font[/f]. Enter = new line.">
        <TextField multiline value={h.text} placeholder="The #1 secret nobody tells you…" onChange={(v) => update((d) => (d.headline.text = v), 'htext')} />
        <div className="flex flex-wrap gap-1">
          {[['Red', '[c=#FF3B30]', '[/c]'], ['Yellow', '[c=#FFE600]', '[/c]'], ['Bold', '[b]', '[/b]'], ['Bigger', '[s=130]', '[/s]']].map(([label, a, z]) => (
            <button key={label} className="bg-muted hover:bg-muted/70 rounded-md px-2 py-1 text-[11px]"
              title="Wraps the last word" onClick={() => update((d) => (d.headline.text = d.headline.text.replace(/(\S+)\s*$/, `${a}$1${z}`)))}>
              {label} last word
            </button>
          ))}
        </div>
      </Section>
      <Section title="Text">
        <Choice label="Font" value={h.font} options={fonts} onChange={(v) => update((d) => (d.headline.font = v))} />
        <Slider label="Size" value={h.size} min={12} max={200} unit="px" onChange={(v) => update((d) => (d.headline.size = v), 'hs')} />
        <ColorField label="Color" value={h.color} onChange={(v) => update((d) => (d.headline.color = v), 'hc')} />
        <Switch label="Bold" checked={h.bold} onChange={(v) => update((d) => (d.headline.bold = v))} />
        <Choice label="Casing" value={h.casing} options={CASINGS} onChange={(v) => update((d) => (d.headline.casing = v))} />
        <Row label="Alignment"><Seg value={h.align} small onChange={(v) => update((d) => (d.headline.align = v))}
          options={[{ value: 'left', label: 'Left' }, { value: 'center', label: 'Center' }, { value: 'right', label: 'Right' }]} /></Row>
        <Slider label="Wrap width" value={h.width_pct} min={30} max={100} unit="%" onChange={(v) => update((d) => (d.headline.width_pct = v), 'hw')} />
        <Slider label="Line spacing" value={h.line_spacing} min={0.8} max={2} step={0.05} onChange={(v) => update((d) => (d.headline.line_spacing = v), 'hl')} />
      </Section>
      <Section title="Position" hint="Or drag it in the preview while this tab is open.">
        <PositionPresets value={h.y_pct} onChange={(v) => update((d) => (d.headline.y_pct = v), 'hy')} presets={[['Top', 12], ['Center', 50], ['Bottom', 85]]} />
      </Section>
      <Section title="Show" hint="Seconds into the clip. Leave 'until' empty to keep it to the end.">
        <div className="grid grid-cols-2 gap-2">
          <Row label="From" stack><input type="number" min={0} step={0.1} value={h.start} onChange={(e) => update((d) => (d.headline.start = Math.max(0, Number(e.target.value))), 'hst')} className="bg-muted rounded-md px-2 py-1 text-sm" /></Row>
          <Row label="Until" stack><input type="number" min={0} step={0.1} value={h.end ?? ''} placeholder="end" onChange={(e) => update((d) => (d.headline.end = e.target.value === '' ? null : Number(e.target.value)), 'hen')} className="bg-muted rounded-md px-2 py-1 text-sm" /></Row>
        </div>
      </Section>
      <Effects prefix="headline" value={h} update={update} />
    </>
  )
}

// ----------------------------------------------------------------- Captions

function CaptionsPanel({ p, update, fonts, uploader, words, overlap }: PanelProps & { fonts: { value: string; label: string }[]; words: Props['words']; overlap: boolean }) {
  const c = p.captions
  return (
    <>
      <OverlapWarning show={overlap} />
      <Section title="Captions from">
        <Seg value={c.source} onChange={(v) => update((d) => (d.captions.source = v))}
          options={[{ value: 'auto', label: 'Auto (Whisper)' }, { value: 'srt', label: 'Import .srt' }, { value: 'none', label: 'None' }]} />
        {c.source === 'auto' && (
          <>
            <Choice label="Language" value={c.language ?? ''} onChange={(v) => update((d) => (d.captions.language = v || null))}
              options={[{ value: '', label: 'Detect' }, { value: 'en', label: 'English' }, { value: 'hi', label: 'Hindi / Hinglish' }, { value: 'es', label: 'Spanish' }, { value: 'pt', label: 'Portuguese' }, { value: 'fr', label: 'French' }, { value: 'de', label: 'German' }, { value: 'ar', label: 'Arabic' }]} />
            <CaptionStatus words={words} />
          </>
        )}
        {c.source === 'srt' && (
          <FileField label="Subtitle file (.srt)" value={c.srt} accept=".srt" onUpload={uploader((d, n) => (d.captions.srt = n))} onClear={() => update((d) => (d.captions.srt = ''))} />
        )}
      </Section>
      <Section title="Animation">
        <Choice label="Word animation" value={c.animation} onChange={(v) => update((d) => (d.captions.animation = v))}
          options={[
            { value: 'pop_in', label: 'Pop-in word (80% → 100%)' }, { value: 'pop_in_full', label: 'Pop-in full line' },
            { value: 'one_by_one', label: 'One word at a time' }, { value: 'build_up', label: 'Word-by-word build-up' },
            { value: 'highlight', label: 'Active word highlight' }, { value: 'static', label: 'Full line (static)' },
          ]} />
        <Slider label="Words on screen" value={c.max_words} min={1} max={10} onChange={(v) => update((d) => (d.captions.max_words = v), 'mw')} />
      </Section>
      <Section title="Text">
        <Choice label="Font" value={c.font} options={fonts} onChange={(v) => update((d) => (d.captions.font = v))} />
        <Slider label="Size" value={c.size} min={12} max={200} unit="px" onChange={(v) => update((d) => (d.captions.size = v), 'cs')} />
        <ColorField label="Text color" value={c.color} onChange={(v) => update((d) => (d.captions.color = v), 'cc')} />
        <ColorField label="Highlight color" value={c.highlight} onChange={(v) => update((d) => (d.captions.highlight = v), 'ch')} />
        <Choice label="Casing" value={c.casing} options={CASINGS} onChange={(v) => update((d) => (d.captions.casing = v))} />
        <Slider label="Letter spacing" value={c.spacing} min={-5} max={20} step={0.5} onChange={(v) => update((d) => (d.captions.spacing = v), 'csp')} />
        <Switch label="Mask swear words (f**k)" checked={c.censor} onChange={(v) => update((d) => (d.captions.censor = v))} />
      </Section>
      <Section title="Position" hint="Or drag them in the preview while this tab is open.">
        <PositionPresets value={c.y_pct} onChange={(v) => update((d) => (d.captions.y_pct = v), 'cy')} presets={[['Upper ⅓', 30], ['Center', 50], ['Lower ⅓', 72], ['Bottom', 85]]} />
      </Section>
      <Effects prefix="captions" value={c} update={update} glow />
    </>
  )
}

function CaptionStatus({ words }: { words: Props['words'] }) {
  if (words.loading) return <p className="text-muted-foreground flex items-center gap-2 text-xs"><Loader2 className="size-3.5 animate-spin" /> Listening with Whisper… (first time for this part can take a minute)</p>
  if (words.error) return <p className="text-destructive text-xs">{words.error}</p>
  if (words.needsRun)
    return (
      <button onClick={words.run} className="bg-primary text-primary-foreground flex items-center justify-center gap-2 rounded-full px-3 py-2 text-xs font-medium">
        <Sparkles className="size-3.5" /> Make captions for this part
      </button>
    )
  return (
    <div className="flex items-center justify-between text-xs">
      <span className="text-muted-foreground">{words.count} words ready</span>
      <button onClick={words.run} className="text-primary font-medium">Redo</button>
    </div>
  )
}

// ----------------------------------------------------------------- Template (cards)

function TemplatePanel({ p, update, uploader, onTemplates }: PanelProps & { onTemplates: () => void }) {
  const c = p.card
  const kinds: { value: Project['card']['kind']; label: string }[] = [
    { value: 'none', label: 'None' }, { value: 'post', label: 'Social post' }, { value: 'comment', label: 'Comment reply' },
    { value: 'podcast', label: 'Podcast bar' }, { value: 'news', label: 'Breaking news' }, { value: 'quote', label: 'Quote' },
    { value: 'terminal', label: 'Terminal' }, { value: 'insight', label: 'Creator insight' }, { value: 'notification', label: 'Phone notification' },
  ]
  // What each card calls its text fields
  const labels: Record<string, [string, string, string]> = {
    post: ['Display name', 'Post text', 'Footer line (e.g. 9:41 PM · 2M views)'],
    comment: ['Commenter name', 'Comment', '—'],
    podcast: ['Show name', 'Topic line', 'Episode pill'],
    news: ['Label (BREAKING NEWS)', 'Headline', 'Ticker line'],
    quote: ['—', 'Quote', 'Author'],
    terminal: ['—', 'Command', 'Output line'],
    insight: ['Label', 'Title', 'Note under the video'],
    notification: ['App name', 'Message', '—'],
  }
  const [nameL, textL, secL] = labels[c.kind] ?? ['', '', '']
  return (
    <>
      <Section title="Whole-video template" hint="A designed card around the video. Pick a ready-made look, then edit the texts.">
        <button onClick={onTemplates} className="bg-primary text-primary-foreground rounded-full px-3 py-2 text-xs font-medium">Browse templates…</button>
        <Choice label="Card" value={c.kind} options={kinds} onChange={(v) => update((d) => (d.card.kind = v))} />
      </Section>
      {c.kind !== 'none' && (
        <Section title="Card settings">
          {['post', 'comment', 'insight', 'notification'].includes(c.kind) && (
            <Row label="Theme"><Seg value={c.theme} small onChange={(v) => update((d) => (d.card.theme = v))} options={[{ value: 'dark', label: 'Dark' }, { value: 'light', label: 'Light' }]} /></Row>
          )}
          {nameL !== '—' && <TextField label={nameL} value={c.name} onChange={(v) => update((d) => (d.card.name = v), 'cn')} />}
          {['post', 'comment', 'terminal'].includes(c.kind) && <TextField label={c.kind === 'terminal' ? 'Window title' : 'Handle'} value={c.handle} onChange={(v) => update((d) => (d.card.handle = v), 'ch')} />}
          <TextField label={textL} multiline value={c.text} onChange={(v) => update((d) => (d.card.text = v), 'ct')} />
          {secL !== '—' && <TextField label={secL} value={c.secondary} onChange={(v) => update((d) => (d.card.secondary = v), 'cse')} />}
          {['post', 'comment'].includes(c.kind) && (
            <>
              <Switch label="Verified tick" checked={c.verified} onChange={(v) => update((d) => (d.card.verified = v))} />
              <FileField label="Profile picture" value={c.avatar} accept="image/*" onUpload={uploader((d, n) => (d.card.avatar = n))} onClear={() => update((d) => (d.card.avatar = ''))} />
            </>
          )}
          <ColorField label="Accent color" value={c.accent} onChange={(v) => update((d) => (d.card.accent = v), 'ca')} />
        </Section>
      )}
    </>
  )
}

// ----------------------------------------------------------------- Brand (watermark)

function BrandPanel({ p, update, uploader }: PanelProps) {
  const w = p.watermark
  const snap: [string, number, number][] = [['Top left', 6, 5], ['Top right', 62, 5], ['Bottom left', 6, 90], ['Bottom right', 62, 90]]
  return (
    <>
      <Section title="Watermark" hint="Your handle with a platform badge, or your own logo. Drag it in the preview while this tab is open."
        toggle={<Switch checked={w.on} onChange={(v) => update((d) => (d.watermark.on = v))} />}>
        {w.on && (
          <>
            <Choice label="Badge" value={w.platform} onChange={(v) => update((d) => (d.watermark.platform = v))}
              options={PLATFORMS.map((x) => ({ value: x, label: x === 'none' ? 'None (text only)' : x === 'x' ? 'X / Twitter' : x[0].toUpperCase() + x.slice(1) }))} />
            <TextField label="Handle" value={w.handle} onChange={(v) => update((d) => (d.watermark.handle = v), 'wh')} />
            <FileField label="Own logo (replaces the badge)" value={w.image} accept="image/png,image/jpeg,image/webp" onUpload={uploader((d, n) => (d.watermark.image = n))} onClear={() => update((d) => (d.watermark.image = ''))} />
            <Slider label="Size" value={w.size} min={12} max={120} onChange={(v) => update((d) => (d.watermark.size = v), 'ws')} />
            <Slider label="Opacity" value={w.opacity * 100} min={5} max={100} unit="%" onChange={(v) => update((d) => (d.watermark.opacity = v / 100), 'wo')} />
            <div className="grid grid-cols-2 gap-1.5">
              {snap.map(([label, x, y]) => (
                <button key={label} className="bg-muted hover:bg-muted/70 rounded-md px-2 py-1.5 text-xs" onClick={() => update((d) => { d.watermark.x_pct = x; d.watermark.y_pct = y })}>{label}</button>
              ))}
            </div>
            <p className="text-muted-foreground text-xs">Position: X {w.x_pct.toFixed(0)}% · Y {w.y_pct.toFixed(0)}%</p>
          </>
        )}
      </Section>
      <Section title="Second watermark" hint="E.g. a hashtag in another corner." toggle={<Switch checked={w.second_on} onChange={(v) => update((d) => (d.watermark.second_on = v))} />}>
        {w.second_on && (
          <>
            <TextField label="Text" value={w.second_text} onChange={(v) => update((d) => (d.watermark.second_text = v), 'w2t')} />
            <Slider label="X" value={w.second_x_pct} min={0} max={100} unit="%" onChange={(v) => update((d) => (d.watermark.second_x_pct = v), 'w2x')} />
            <Slider label="Y" value={w.second_y_pct} min={0} max={100} unit="%" onChange={(v) => update((d) => (d.watermark.second_y_pct = v), 'w2y')} />
          </>
        )}
      </Section>
    </>
  )
}

// ----------------------------------------------------------------- Audio (music + outro)

function AudioPanel({ p, update, uploader }: PanelProps) {
  const m = p.music
  const o = p.outro
  return (
    <>
      <Section title="Background music" hint="Loops when shorter than the clip; fades out at the end.">
        <FileField label="Music file" value={m.file} accept="audio/*,video/mp4" onUpload={uploader((d, n) => (d.music.file = n))} onClear={() => update((d) => (d.music.file = ''))} />
        {m.file && (
          <>
            <audio controls src={studio.mediaUrl(p.id, m.file)} className="h-8 w-full" />
            <Slider label="Volume" value={m.volume * 100} min={0} max={150} unit="%" onChange={(v) => update((d) => (d.music.volume = v / 100), 'mv')} />
            <Slider label="Start the song at" value={m.offset} min={0} max={300} step={0.5} unit="s" onChange={(v) => update((d) => (d.music.offset = v), 'mo')} />
            <Switch label="Lower the music while people talk" checked={m.duck} onChange={(v) => update((d) => (d.music.duck = v))} />
            <Switch label="Rise into the outro" checked={m.rise_into_outro} onChange={(v) => update((d) => (d.music.rise_into_outro = v))} />
            {m.rise_into_outro && (
              <>
                <Slider label="Peak volume" value={m.peak_volume * 100} min={0} max={150} unit="%" onChange={(v) => update((d) => (d.music.peak_volume = v / 100), 'mp')} />
                <Slider label="Rise time" value={m.rise_sec} min={0.5} max={15} step={0.5} unit="s" onChange={(v) => update((d) => (d.music.rise_sec = v), 'mr')} />
              </>
            )}
          </>
        )}
      </Section>
      <Section title="Outro" hint="An end card after the clip." toggle={<Switch checked={o.on} onChange={(v) => update((d) => (d.outro.on = v))} />}>
        {o.on && (
          <>
            <Seg value={o.kind} onChange={(v) => update((d) => (d.outro.kind = v))} options={[{ value: 'template', label: 'Animated template' }, { value: 'file', label: 'My own video / picture' }]} />
            <Slider label="Duration" value={o.duration} min={0.5} max={10} step={0.5} unit="s" onChange={(v) => update((d) => (d.outro.duration = v), 'od')} />
            {o.kind === 'file' ? (
              <FileField label="Outro file" value={o.file} accept="video/*,image/*" onUpload={uploader((d, n) => (d.outro.file = n))} onClear={() => update((d) => (d.outro.file = ''))} />
            ) : (
              <>
                <OutroPreview p={p} />
                <TextField label="Text" value={o.text} onChange={(v) => update((d) => (d.outro.text = v), 'ot')} />
                <ColorField label="Background" value={o.bg} onChange={(v) => update((d) => (d.outro.bg = v), 'ob')} />
                <ColorField label="Text color" value={o.text_color} onChange={(v) => update((d) => (d.outro.text_color = v), 'oc')} />
                <FileField label="Picture" value={o.logo} accept="image/*" onUpload={uploader((d, n) => (d.outro.logo = n))} onClear={() => update((d) => (d.outro.logo = ''))} />
                <Slider label="Picture roundness" value={o.logo_radius * 200} min={0} max={100} unit="%" onChange={(v) => update((d) => (d.outro.logo_radius = v / 200), 'olr')} />
                <Slider label="Animation time" value={o.anim_sec} min={0.1} max={2} step={0.1} unit="s" onChange={(v) => update((d) => (d.outro.anim_sec = v), 'oa')} />
              </>
            )}
          </>
        )}
      </Section>
    </>
  )
}

/** Small CSS preview of the template outro (the real one is drawn by the backend at export). */
function OutroPreview({ p }: { p: Project }): ReactNode {
  const o = p.outro
  const pic = o.logo ? studio.mediaUrl(p.id, o.logo) : p.card.avatar ? studio.mediaUrl(p.id, p.card.avatar) : null
  return (
    <div className="mx-auto grid aspect-[9/16] w-28 place-items-center content-center gap-2 rounded-lg ring-1 ring-black/10" style={{ background: o.bg }}>
      {pic ? <img src={pic} className="size-12 object-cover" style={{ borderRadius: `${o.logo_radius * 100}%` }} />
        : <div className="grid size-12 place-items-center rounded-full text-sm font-bold text-white" style={{ background: p.card.accent }}>{(p.card.name || '?')[0]}</div>}
      <p className="px-2 text-center text-[9px] font-bold" style={{ color: o.text_color }}>{o.text}</p>
    </div>
  )
}
