// pages/Studio.tsx — Studio home (/studio): recent projects + "New project".
// A new project starts from: a video file you upload, a file path on this PC, or a video
// SamClips already downloaded. Optionally copy the look of your last project.
import { Clapperboard, FileVideo, FolderOpen, Library, Link2, Loader2, Plus, Trash2, TriangleAlert } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { useNavigate } from 'react-router'
import { toast } from 'sonner'
import { cn } from 'cn'
import { EmptyState, PageHeader } from '@/components/PageHeader'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { ago, duration } from '@/lib/format'
import { studio, type LibraryVideo, type ProjectSummary } from '@/lib/studio'

export function StudioPage() {
  const navigate = useNavigate()
  const [projects, setProjects] = useState<ProjectSummary[] | null>(null)
  const [open, setOpen] = useState(false)
  const refresh = () => void studio.projects().then(setProjects)
  useEffect(refresh, [])

  // Ctrl+N = new project (like a desktop editor)
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'n') { e.preventDefault(); setOpen(true) }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [])

  return (
    <div className="mx-auto grid max-w-7xl gap-5">
      <PageHeader title="Studio" description="Edit clips by hand: crop speakers, add captions, headlines, templates, music and an outro, then export a 9:16 video.">
        <Button className="rounded-full" onClick={() => setOpen(true)}><Plus /> New project</Button>
      </PageHeader>

      {projects === null ? (
        <Loader2 className="text-muted-foreground size-5 animate-spin" />
      ) : projects.length === 0 ? (
        <EmptyState icon={<Clapperboard />} title="No projects yet" hint="Start with any landscape video — a podcast, stream or interview.">
          <Button className="rounded-full" onClick={() => setOpen(true)}><Plus /> New project</Button>
        </EmptyState>
      ) : (
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
          {projects.map((pr) => (
            <div key={pr.id} onClick={() => navigate(`/studio/${pr.id}`)}
              className="bg-card hover:border-primary group grid cursor-pointer gap-3 rounded-2xl border p-4 transition-colors">
              <div className="flex items-start justify-between gap-2">
                <span className="bg-tint-orange text-tint-orange-fg grid size-10 place-items-center rounded-xl"><Clapperboard className="size-5" /></span>
                <button title="Delete project" className="text-muted-foreground hover:text-destructive rounded-md p-1 opacity-0 group-hover:opacity-100"
                  onClick={async (e) => {
                    e.stopPropagation()
                    if (!confirm(`Delete "${pr.name}" and its files?`)) return
                    await studio.remove(pr.id)
                    refresh()
                  }}>
                  <Trash2 className="size-4" />
                </button>
              </div>
              <div className="min-w-0">
                <p className="truncate font-medium">{pr.name}</p>
                <p className="text-muted-foreground truncate text-xs">{pr.source_name}</p>
              </div>
              <div className="text-muted-foreground flex flex-wrap items-center gap-x-3 gap-y-1 text-xs">
                <span>{pr.aspect} · {pr.layout}</span>
                <span>{duration(pr.duration)}</span>
                <span>{pr.exports} export{pr.exports === 1 ? '' : 's'}</span>
                <span className="ml-auto">{ago(pr.updated_at)}</span>
              </div>
              {pr.source_missing && <p className="text-destructive flex items-center gap-1 text-xs"><TriangleAlert className="size-3.5" /> Video file missing</p>}
            </div>
          ))}
        </div>
      )}
      <NewProjectDialog open={open} onOpenChange={setOpen} hasProjects={!!projects?.length} onCreated={(id) => navigate(`/studio/${id}`)} />
    </div>
  )
}

type Mode = 'link' | 'upload' | 'path' | 'library'

function NewProjectDialog({ open, onOpenChange, hasProjects, onCreated }: {
  open: boolean; onOpenChange: (v: boolean) => void; hasProjects: boolean; onCreated: (id: string) => void
}) {
  const [mode, setMode] = useState<Mode>('link')
  const [path, setPath] = useState('')
  const [link, setLink] = useState('')
  const [lib, setLib] = useState<LibraryVideo[]>([])
  const [importGroup, setImportGroup] = useState('none')
  const [busy, setBusy] = useState<string | null>(null)
  const fileRef = useRef<HTMLInputElement>(null)
  useEffect(() => { if (open && mode === 'library') void studio.library().then(setLib) }, [open, mode])
  const importArgs = importGroup === 'none' ? {} : { import_from: 'last', import_group: importGroup }

  const run = async (label: string, fn: () => Promise<{ id: string }>) => {
    setBusy(label)
    try {
      const p = await fn()
      onOpenChange(false)
      onCreated(p.id)
    } catch (e) {
      toast.error(String(e instanceof Error ? e.message : e))
    } finally {
      setBusy(null)
    }
  }

  /** Download the link on this PC (progress shown), then open the new project */
  const fromLink = () => run('link', async () => {
    let dl = await studio.startLink({ url: link, ...importArgs })
    while (dl.status !== 'done' && dl.status !== 'failed') {
      setBusy(dl.message || 'Downloading…')
      await new Promise((r) => setTimeout(r, 1000))
      dl = await studio.linkStatus(dl.id)
    }
    if (dl.status === 'failed') throw new Error(dl.error || 'Download failed')
    return { id: dl.project_id }
  })

  const modes: { key: Mode; label: string; icon: React.ReactNode }[] = [
    { key: 'link', label: 'Paste a link', icon: <Link2 className="size-4" /> },
    { key: 'upload', label: 'Upload a video', icon: <FileVideo className="size-4" /> },
    { key: 'path', label: 'File on this PC', icon: <FolderOpen className="size-4" /> },
    { key: 'library', label: 'SamClips videos', icon: <Library className="size-4" /> },
  ]
  return (
    <Dialog open={open} onOpenChange={(v) => !busy && onOpenChange(v)}>
      <DialogContent className="sm:max-w-xl">
        <DialogHeader>
          <DialogTitle>New project</DialogTitle>
          <DialogDescription>Pick any 16:9 video to turn into a vertical clip.</DialogDescription>
        </DialogHeader>
        <div className="grid grid-cols-4 gap-2">
          {modes.map((m) => (
            <button key={m.key} onClick={() => setMode(m.key)}
              className={cn('flex flex-col items-center gap-1.5 rounded-xl border p-3 text-xs font-medium', mode === m.key ? 'border-primary bg-primary/5' : 'hover:bg-muted')}>
              {m.icon}{m.label}
            </button>
          ))}
        </div>

        {mode === 'link' && (
          <div className="grid gap-2">
            <p className="text-muted-foreground text-xs">YouTube, Twitch, Kick, X, TikTok, Instagram, Google Drive or a direct .mp4 link — downloaded to this PC, then opened in the editor.</p>
            <input value={link} onChange={(e) => setLink(e.target.value)} placeholder="https://www.youtube.com/watch?v=…"
              onKeyDown={(e) => e.key === 'Enter' && link.trim() && !busy && fromLink()}
              className="bg-muted rounded-md px-3 py-2 font-mono text-xs outline-none focus:ring-1" />
            <Button className="rounded-full" disabled={!link.trim() || !!busy} onClick={fromLink}>Download & open</Button>
          </div>
        )}

        {mode === 'upload' && (
          <div
            onDragOver={(e) => e.preventDefault()}
            onDrop={(e) => {
              e.preventDefault()
              const f = e.dataTransfer.files[0]
              if (f) void run('upload', () => studio.uploadVideo(f, importArgs.import_from, importArgs.import_group, (x) => setBusy(`Uploading… ${Math.round(x * 100)}%`)))
            }}
            onClick={() => fileRef.current?.click()}
            className="bg-muted/40 hover:bg-muted grid cursor-pointer place-items-center gap-1 rounded-xl border-2 border-dashed py-10 text-center"
          >
            <FileVideo className="text-muted-foreground size-6" />
            <p className="text-sm font-medium">Drop a video here or click to choose</p>
            <p className="text-muted-foreground text-xs">MP4, MOV, MKV, WEBM — copied into SamClips' Studio folder</p>
            <input ref={fileRef} type="file" accept="video/*,.mkv" hidden onChange={(e) => {
              const f = e.target.files?.[0]
              e.target.value = ''
              if (f) void run('upload', () => studio.uploadVideo(f, importArgs.import_from, importArgs.import_group, (x) => setBusy(`Uploading… ${Math.round(x * 100)}%`)))
            }} />
          </div>
        )}

        {mode === 'path' && (
          <div className="grid gap-2">
            <p className="text-muted-foreground text-xs">Fastest for big files — nothing is copied. In Explorer: Shift + right-click the file → "Copy as path", then paste.</p>
            <input value={path} onChange={(e) => setPath(e.target.value)} placeholder="C:\Users\you\Videos\podcast.mp4"
              className="bg-muted rounded-md px-3 py-2 font-mono text-xs outline-none focus:ring-1" />
            <Button className="rounded-full" disabled={!path.trim() || !!busy} onClick={() => run('path', () => studio.create({ path, ...importArgs }))}>Open video</Button>
          </div>
        )}

        {mode === 'library' && (
          <div className="grid max-h-72 gap-1 overflow-y-auto">
            {lib.length === 0 && <p className="text-muted-foreground py-6 text-center text-sm">No downloaded SamClips videos on disk.</p>}
            {lib.map((v) => (
              <button key={v.id} onClick={() => run('lib', () => studio.create({ source_id: v.id, ...importArgs }))}
                className="hover:bg-muted flex items-center gap-3 rounded-lg px-3 py-2 text-left">
                <span className="text-muted-foreground w-8 text-xs tabular-nums">#{v.id}</span>
                <span className="min-w-0 flex-1 truncate text-sm">{v.title}</span>
                <span className="text-muted-foreground text-xs">{duration(v.duration)}</span>
              </button>
            ))}
            <p className="text-muted-foreground px-3 pt-1 text-xs">Captions reuse SamClips' transcript — no waiting for Whisper.</p>
          </div>
        )}

        {hasProjects && (
          <label className="flex items-center justify-between gap-3 text-sm">
            <span className="text-muted-foreground">Import settings from last project</span>
            <select value={importGroup} onChange={(e) => setImportGroup(e.target.value)} className="bg-muted rounded-md px-2 py-1 text-xs">
              <option value="none">Start from scratch</option>
              <option value="everything">Everything</option>
              <option value="styling">Styling only</option>
              <option value="music">Music + outro only</option>
              <option value="branding">Branding only</option>
            </select>
          </label>
        )}
        {busy && <p className="text-muted-foreground flex items-center gap-2 text-sm"><Loader2 className="size-4 animate-spin" /> {busy === 'link' || busy === 'path' || busy === 'lib' || busy === 'upload' ? 'Opening video…' : busy}</p>}
      </DialogContent>
    </Dialog>
  )
}
