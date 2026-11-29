// components/StatusBadge.tsx — state of a clip / video / job.
// Status colours are reserved for state (good / warning / critical) and always come with an
// icon + a word, so meaning never depends on colour alone. Neutral states stay grey.
import { CheckCircle2, CircleAlert, Clock, Loader2, XCircle } from 'lucide-react'
import { Badge } from '@/components/ui/badge'
import { statusLabel } from '@/lib/format'

type Tone = 'good' | 'warning' | 'critical' | 'neutral' | 'busy'

// Which tone each status word gets
const TONE: Record<string, Tone> = {
  approved: 'good',
  done: 'good',
  pending_review: 'warning',
  queued: 'neutral',
  rejected: 'critical',
  failed: 'critical',
  running: 'busy',
  stopped: 'neutral',
  expired: 'neutral', // not reviewed in time (clip budget) — the moment is kept, render again later
  idle: 'neutral',
  rendering: 'busy',
  downloading: 'busy',
  transcribing: 'busy',
  finding_moments: 'busy',
}

// Icon per tone (busy spins)
const ICON: Record<Tone, React.ReactNode> = {
  good: <CheckCircle2 style={{ color: 'var(--status-good)' }} />,
  warning: <Clock style={{ color: 'var(--status-warning)' }} />,
  critical: <XCircle style={{ color: 'var(--status-critical)' }} />,
  neutral: <CircleAlert className="text-muted-foreground" />,
  busy: <Loader2 className="text-muted-foreground animate-spin" />,
}

export function StatusBadge({ status }: { status: string }) {
  const tone = TONE[status] ?? 'neutral'
  // Outline badge keeps the text in normal ink; only the icon carries the status colour
  return (
    <Badge variant="outline" className="gap-1.5 capitalize">
      {ICON[tone]}
      {statusLabel(status)}
    </Badge>
  )
}
