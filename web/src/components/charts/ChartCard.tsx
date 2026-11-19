// components/charts/ChartCard.tsx — the frame every chart sits in:
// title + one-line description, a Chart/Table switch (every chart has a table twin, so a value
// is never hidden behind colour or hover), and the content area.
import { useState, type ReactNode } from 'react'
import { Card, CardAction, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { ToggleGroup, ToggleGroupItem } from '@/components/ui/toggle-group'

type Props = {
  title: string
  description?: string
  /** The chart itself */
  chart: ReactNode
  /** The same data as a table */
  table: ReactNode
  /** Dim the content while new data loads (instead of flashing a skeleton) */
  refreshing?: boolean
}

export function ChartCard({ title, description, chart, table, refreshing }: Props) {
  // Which view is shown: the chart (default) or its table twin
  const [view, setView] = useState<'chart' | 'table'>('chart')

  return (
    <Card>
      <CardHeader>
        <CardTitle>{title}</CardTitle>
        {description && <CardDescription>{description}</CardDescription>}
        <CardAction>
          <ToggleGroup
            type="single"
            size="sm"
            variant="outline"
            value={view}
            onValueChange={(v) => v && setView(v as 'chart' | 'table')}
            aria-label={`${title}: show as chart or table`}
          >
            <ToggleGroupItem value="chart">Chart</ToggleGroupItem>
            <ToggleGroupItem value="table">Table</ToggleGroupItem>
          </ToggleGroup>
        </CardAction>
      </CardHeader>
      {/* Hold the previous render at reduced opacity while refetching — no layout jump */}
      <CardContent className={refreshing ? 'opacity-60 transition-opacity' : 'transition-opacity'}>
        {view === 'chart' ? chart : table}
      </CardContent>
    </Card>
  )
}
