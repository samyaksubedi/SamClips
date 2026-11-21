// components/campaign/LeaveButton.tsx — 🚪 Leave a joined campaign, with a confirm dialog first.
// Runs the `campaign_leave` worker job: leaves it on the site (Content Rewards), cancels its scheduled
// posts, stops its queued videos, skips its unposted clips, and hides it for good. Live posts stay up.
import { DoorOpen } from 'lucide-react'
import { useState } from 'react'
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
import { useCampaignAction } from '@/hooks/queries'

export function LeaveButton({ id, title, onLeft }: { id: number; title: string; onLeft?: () => void }) {
  const [open, setOpen] = useState(false)
  const act = useCampaignAction()

  function leave() {
    act.mutate(
      { id, action: 'leave' },
      {
        onSuccess: () => {
          setOpen(false)
          toast.info('Leaving the campaign…', { description: 'A confirmation arrives on Telegram.' })
          onLeft?.()
        },
        onError: (e) => toast.error(String(e.message)),
      },
    )
  }

  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogTrigger asChild>
        <Button variant="ghost" className="text-muted-foreground hover:text-destructive rounded-full">
          <DoorOpen /> Leave
        </Button>
      </DialogTrigger>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Leave this campaign?</DialogTitle>
          <DialogDescription>{title}</DialogDescription>
        </DialogHeader>
        <ul className="text-muted-foreground list-disc space-y-1 pl-5 text-sm">
          <li>Leaves it on the clipping site (Content Rewards)</li>
          <li>Cancels its scheduled posts and stops its queued videos</li>
          <li>Skips its clips that aren't posted yet</li>
          <li>Hides it from Campaigns, Discover and alerts for good</li>
          <li>Posts that are already live stay up</li>
        </ul>
        <DialogFooter>
          <Button variant="secondary" className="rounded-full" onClick={() => setOpen(false)}>
            Keep it
          </Button>
          <Button variant="destructive" className="rounded-full" onClick={leave} disabled={act.isPending}>
            <DoorOpen /> Yes, leave
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
