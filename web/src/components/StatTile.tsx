// components/StatTile.tsx — a number as the chart (dataviz "stat tile" + "hero figure").
//   label: sentence case, no colon · value: semibold, proportional figures (no tabular-nums)
// The hero variant is the ONE big number the overview leads with (≥48px, same sans font).
import type { ReactNode } from 'react'
import { Card, CardContent } from '@/components/ui/card'
import { cn } from '@/lib/utils'

type Props = {
  label: string
  value: ReactNode
  /** Small helper line under the value */
  hint?: ReactNode
  icon?: ReactNode
  hero?: boolean
  className?: string
}

export function StatTile({ label, value, hint, icon, hero, className }: Props) {
  return (
    <Card className={cn('gap-2', className)}>
      <CardContent className="flex h-full flex-col justify-between gap-2">
        <div className="text-muted-foreground flex items-center gap-2 text-sm">
          {icon}
          {label}
        </div>
        <div className={cn('font-semibold tracking-tight', hero ? 'text-5xl' : 'text-3xl')}>{value}</div>
        {hint && <div className="text-muted-foreground text-xs">{hint}</div>}
      </CardContent>
    </Card>
  )
}
