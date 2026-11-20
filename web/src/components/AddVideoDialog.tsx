// components/AddVideoDialog.tsx — "Make clips" form: link + how many clips + optional
// language / niche / creator. Sends POST /api/sources; the background worker does the rest.
import { Plus } from 'lucide-react'
import { useState, type FormEvent } from 'react'
import { toast } from 'sonner'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from '@/components/ui/dialog'
import { Checkbox } from '@/components/ui/checkbox'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { useAddSource, useTemplates } from '@/hooks/queries'

export function AddVideoDialog() {
  // Dialog open state + form fields
  const [open, setOpen] = useState(false)
  const [url, setUrl] = useState('')
  // Empty = automatic clip count
  const [count, setCount] = useState('')
  const [language, setLanguage] = useState('')
  const [niche, setNiche] = useState('')
  const [creator, setCreator] = useState('')
  // Also ask YouTube's Ask (Gemini) — only for YouTube links, needs the logged-in "ask" bot browser
  const [gemini, setGemini] = useState(false)
  const add = useAddSource()
  const { data: templates } = useTemplates()

  async function submit(e: FormEvent) {
    e.preventDefault()
    try {
      // Empty optional fields are sent as undefined (= auto / no layer)
      const res = await add.mutateAsync({
        url: url.trim(),
        count: count ? Number(count) : undefined,
        language: language || undefined,
        niche: niche || undefined,
        creator: creator || undefined,
        gemini: gemini || undefined,
      })
      toast.success(`Queued video #${res.source_id}`, { description: 'The worker will download and clip it.' })
      setOpen(false)
      setUrl('')
    } catch (err) {
      toast.error('Could not add video', { description: String((err as Error).message) })
    }
  }

  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogTrigger asChild>
        <Button>
          <Plus /> Make clips
        </Button>
      </DialogTrigger>
      <DialogContent className="sm:max-w-lg">
        <form onSubmit={submit} className="grid gap-4">
          <DialogHeader>
            <DialogTitle>Make clips from a video</DialogTitle>
            <DialogDescription>YouTube, Twitch, Kick, Google Drive, a direct link, or a file path on this PC.</DialogDescription>
          </DialogHeader>

          <div className="grid gap-2">
            <Label htmlFor="url">Link or file path</Label>
            <Input id="url" required value={url} onChange={(e) => setUrl(e.target.value)} placeholder="https://www.youtube.com/watch?v=..." />
          </div>

          <div className="grid grid-cols-2 gap-4">
            <div className="grid gap-2">
              <Label htmlFor="count">Clips</Label>
              <Input
                id="count"
                type="number"
                min={1}
                max={50}
                value={count}
                onChange={(e) => setCount(e.target.value)}
                placeholder="auto (by length)"
              />
            </div>
            <div className="grid gap-2">
              <Label htmlFor="lang">Language</Label>
              <Input id="lang" value={language} onChange={(e) => setLanguage(e.target.value)} placeholder="auto (e.g. en, hi)" />
            </div>
            <div className="grid gap-2">
              <Label htmlFor="niche">Niche style</Label>
              <Input id="niche" list="niches" value={niche} onChange={(e) => setNiche(e.target.value)} placeholder="e.g. gta" />
              {/* Suggestions from existing style layers */}
              <datalist id="niches">{templates?.niche.map((t) => <option key={t.name} value={t.name} />)}</datalist>
            </div>
            <div className="grid gap-2">
              <Label htmlFor="creator">Creator style</Label>
              <Input id="creator" list="creators" value={creator} onChange={(e) => setCreator(e.target.value)} placeholder="e.g. ishowspeed" />
              <datalist id="creators">{templates?.creator.map((t) => <option key={t.name} value={t.name} />)}</datalist>
            </div>
          </div>

          {/* Second opinion: YouTube's Ask (Gemini) watches the video and suggests moments too */}
          <div className="flex items-start gap-3">
            <Checkbox id="gemini" checked={gemini} onCheckedChange={(v) => setGemini(v === true)} />
            <div className="grid gap-1">
              <Label htmlFor="gemini">Also ask YouTube's Gemini</Label>
              <p className="text-muted-foreground text-xs">
                YouTube links only. Uses the logged-in "ask" bot browser (max 10 videos a day).
              </p>
            </div>
          </div>

          <DialogFooter>
            <Button type="submit" disabled={add.isPending || !url.trim()}>
              {add.isPending ? 'Adding…' : 'Queue video'}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}
